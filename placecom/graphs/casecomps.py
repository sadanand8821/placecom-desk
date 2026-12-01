"""Case competition pipeline: plan -> search (results saved at once) -> extract and check
-> store -> verify. A paid search is never lost: unread results carry over to the next run."""
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from .. import casecomps as store
from ..activity import Run
from ..agents import casecomp_scout as scout

EXTRACT_ALLOWANCE = 15000   # tokens always available to read results already paid for
VERIFY_NEEDS = 20000        # page checks only run with at least this much budget left


class ScoutState(TypedDict, total=False):
    user_query: str
    n_queries: int
    verify_limit: int
    queries: list
    records: list
    summary: dict


def build_casecomp_graph(run: Run, llm):

    def plan(state: ScoutState):
        with run.step("casecomp_scout", "search", "plan") as note:
            queries = scout.plan_queries(state.get("user_query"), n=state.get("n_queries", 1))
            note["message"] = (("Searching for: " + "; ".join(queries)) if queries else
                               "No search this run; reading saved results and checking PPO claims.")
            return {"queries": queries}

    def search(state: ScoutState):
        for q in state.get("queries", []):
            with run.step("casecomp_scout", "query", q[:60]) as note:
                text = scout.search(llm, q)
                if "switched off" in text:
                    note["message"] = "Web search is off in this mode."
                    continue
                store.save_notes(q, text)
                note["message"] = f"Read {len(text)} characters of results and saved them."
        return {"queries": state.get("queries", [])}

    def extract(state: ScoutState):
        with run.step("casecomp_extractor", "search", "extract") as note:
            pending = store.pending_notes(limit=4)
            if not pending:
                note["message"] = "No unread search results."
                return {"records": []}
            notes = "\n\n".join(f"## Search: {p['query']}\n{p['notes']}" for p in pending)
            extra = ""
            if run.budget.remaining()["tokens"] < EXTRACT_ALLOWANCE:
                run.budget.limits["tokens"] = run.budget.used["tokens"] + EXTRACT_ALLOWANCE
                extra = (f" The search used more than planned, so {EXTRACT_ALLOWANCE:,} tokens "
                         "were allowed to read results already paid for.")
            comps = scout.extract(llm, notes)
            records, dropped, downgraded = scout.validate(comps, notes)
            store.mark_extracted([p["id"] for p in pending])
            closed = sum(1 for r in records if r["status"] == "closed")
            note["message"] = (f"Read {len(comps)} competitions from {len(pending)} saved "
                               f"searches ({closed} already closed); kept {len(records)}, dropped "
                               f"{dropped} without a usable link, and marked {downgraded} PPO "
                               "claims 'not stated' because their quote wasn't in the results."
                               + extra)
            return {"records": records}

    def save(state: ScoutState):
        with run.step("casecomp_store", "search", "save") as note:
            added, updated = store.upsert(state.get("records", []),
                                          state.get("user_query") or "routine")
            closed = store.refresh_status()
            note["message"] = f"{added} new, {updated} updated, {closed} closed after their deadline."
            return {"summary": {"added": added, "updated": updated, "closed": closed}}

    def route(state: ScoutState) -> str:
        return "verify" if state.get("verify_limit", 0) > 0 else "done"

    def verify(state: ScoutState):
        summary = dict(state.get("summary", {}))
        if run.budget.remaining()["tokens"] < VERIFY_NEEDS:
            with run.step("casecomp_auditor", "competition", "skipped") as note:
                note["message"] = ("Page checks skipped: not enough of this run's budget left. "
                                   "The next scan will check them.")
            return {"summary": {**summary, "checked": 0}}
        rows = store.to_verify(state.get("verify_limit", 2))
        if not rows:
            with run.step("casecomp_auditor", "competition", "none") as note:
                note["message"] = "No unconfirmed PPO or PPI claims to check."
        for r in rows:
            with run.step("casecomp_auditor", "competition", r["id"]) as note:
                note["message"] = f"{r['name']}: {store.record_check(r['id'], scout.verify(llm, r['url']))}."
        return {"summary": {**summary, "checked": len(rows)}}

    g = StateGraph(ScoutState)
    g.add_node("plan", plan)
    g.add_node("search", search)
    g.add_node("extract", extract)
    g.add_node("save", save)
    g.add_node("verify", verify)
    g.add_edge(START, "plan")
    g.add_edge("plan", "search")
    g.add_edge("search", "extract")
    g.add_edge("extract", "save")
    g.add_conditional_edges("save", route, {"verify": "verify", "done": END})
    g.add_edge("verify", END)
    return g.compile()
