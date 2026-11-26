"""Company pipeline: (discover companies) -> count hiring -> detect changes ->
(fetch listings) -> find affected students -> re-rank them through the student pipeline."""
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from .. import signals as sig
from ..activity import Run
from ..agents import company_discovery, hiring_monitor, job_lister
from ..budget import BudgetExceeded
from ..roles import cohort_terms, overview
from .student import build_student_graph


class CompanyState(TypedDict, total=False):
    baseline: str
    allow_fetch: bool
    allow_discovery: bool
    max_students: int
    discovered: list
    signals: list
    affected: list
    reranked: list


def _rising(state) -> list[dict]:
    return [s for s in state.get("signals", []) if s["kind"] in sig.POSITIVE]


def _grown(state) -> list[dict]:
    return [d for d in state.get("discovered", []) if d["company_ids"]]


def build_company_graph(run: Run, llm, cd):
    student_graph = build_student_graph(run, llm, cd)

    def discover_companies(state: CompanyState):
        with run.step("company_discovery", "cohort", "all") as note:
            if not state.get("allow_discovery"):
                note["message"] = "Skipped (discovery not requested)."
                return {"discovered": []}
            out = company_discovery.run(cd)
            parts = [f"{r['term']} +{len(r['company_ids'])}"
                     for r in out["results"] if r["company_ids"]]
            msg = (f"{out['thin']} thinly covered role terms. "
                   f"Added {out['added']} companies"
                   + (f" ({'; '.join(parts)})" if parts else "") + ".")
            if out["nothing_found"]:
                msg += (" No postings in India in 90 days for: "
                        + ", ".join(out["nothing_found"]) + ".")
            note["message"] = msg
            note["data"] = out
            return {"discovered": out["results"]}

    def count_hiring(state: CompanyState):
        with run.step("hiring_monitor", "cohort", "all") as note:
            try:
                result = hiring_monitor.run(client=cd)
            except hiring_monitor.AlreadyRunning as e:
                note["message"] = f"Skipped counting ({e}); using stored snapshots."
                return {"signals": []}
            note["message"] = (f"{result['cells_done']} counts saved "
                               f"in {result['requests']} requests.")
            return {"signals": []}

    def detect_changes(state: CompanyState):
        with run.step("signal_detector", "cohort", "all") as note:
            found, d0, d1 = sig.detect(state.get("baseline"))
            if d0 is None:
                note["message"] = ("No earlier snapshot to compare with yet; "
                                   "signals start after the next day's run.")
                return {"signals": []}
            sig.save(found, d1)
            rising = [s for s in found if s["kind"] in sig.POSITIVE]
            top = sorted(rising, key=lambda s: s["current"] - s["previous"], reverse=True)[:3]
            biggest = "; ".join(f"{s['company']} {s['role_family']} "
                                f"{s['previous']}->{s['current']}" for s in top)
            note["message"] = (f"{d0} vs {d1}: {len(rising)} rises, "
                               f"{len(found) - len(rising)} drops."
                               + (f" Biggest: {biggest}." if top else ""))
            note["data"] = {"signals": found[:50]}
            return {"signals": found}

    def route_after_detect(state: CompanyState) -> str:
        if _rising(state) and state.get("allow_fetch"):
            return "fetch"
        if _rising(state) or _grown(state):
            return "affected"
        return "done"

    def fetch_listings(state: CompanyState):
        with run.step("job_lister", "cohort", "signals") as note:
            rising = _rising(state)
            terms = cohort_terms()
            fams = sorted({s["role_family"] for s in rising if s["role_family"] in terms})
            ids = sorted({s["company_id"] for s in rising})
            if not fams:
                note["message"] = "No searchable role terms in the signals."
                return {"signals": state["signals"]}
            if run.budget.mode == "mock":
                cap, per_request = 1e9, 100
            else:
                cap = run.budget.remaining()["credits"]
                if cap <= 0:
                    raise BudgetExceeded("credits", run.budget.used["credits"],
                                         run.budget.limits["credits"])
                per_request = max(1, min(100, int(cap / 0.03)))
            result = job_lister.run(ids, families=fams, client=cd,
                                    credit_cap=cap, per_request=per_request)
            note["message"] = (f"Fetched listings at {len(ids)} companies with rising "
                               f"hiring: {result['added']} new, "
                               f"{result['updated']} already known.")
            return {"signals": state["signals"]}

    def find_affected(state: CompanyState):
        with run.step("trigger", "cohort", "changes") as note:
            fams = {s["role_family"] for s in _rising(state)}
            fams |= {d["key"] for d in _grown(state)}
            ov = overview()
            ids = [] if ov.empty else sorted(set(ov.loc[ov["key"].isin(fams), "student_id"]))
            chosen = ids[:state.get("max_students", 5)]
            note["message"] = (f"{len(fams)} role terms changed (rising hiring or new "
                               f"companies), affecting {len(ids)} students; "
                               f"re-ranking {len(chosen)}.")
            note["data"] = {"students": ids, "terms": sorted(fams)}
            return {"affected": chosen}

    def rerank_students(state: CompanyState):
        done = []
        for sid in state.get("affected", []):
            student_graph.invoke({"student_id": sid, "refresh_profile": False,
                                  "suggest_roles": False, "allow_fetch": False, "no_model": True,
                                  "top_n": 30})
            done.append(sid)
        with run.step("trigger", "cohort", "rerank") as note:
            note["message"] = (f"Re-ranked {len(done)} students after the changes: "
                               f"{', '.join(done) or 'none'}.")
        return {"reranked": done}

    g = StateGraph(CompanyState)
    g.add_node("discover_companies", discover_companies)
    g.add_node("count_hiring", count_hiring)
    g.add_node("detect_changes", detect_changes)
    g.add_node("fetch_listings", fetch_listings)
    g.add_node("find_affected", find_affected)
    g.add_node("rerank_students", rerank_students)
    g.add_edge(START, "discover_companies")
    g.add_edge("discover_companies", "count_hiring")
    g.add_edge("count_hiring", "detect_changes")
    g.add_conditional_edges("detect_changes", route_after_detect,
                            {"done": END, "fetch": "fetch_listings",
                             "affected": "find_affected"})
    g.add_edge("fetch_listings", "find_affected")
    g.add_edge("find_affected", "rerank_students")
    g.add_edge("rerank_students", END)
    return g.compile()
