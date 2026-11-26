"""Student pipeline: profile -> roles -> company ranking -> (fetch listings) -> job scoring."""
from pathlib import Path
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy import select

from .. import rankings, students
from ..activity import Run
from ..agents import job_lister, job_matcher, matcher, profile_agent, role_advisor
from ..budget import BudgetExceeded
from ..db import engine, job_listings
from ..db import students as students_table
from ..roles import (cohort_domains, cohort_terms, domain_matches, student_families,
                     title_matches)

DOC_TYPES = (".pdf", ".docx", ".txt", ".md")


class StudentState(TypedDict, total=False):
    student_id: str
    refresh_profile: bool
    suggest_roles: bool
    allow_fetch: bool
    no_model: bool
    top_n: int
    profile: dict
    roles: list
    families: list
    company_scores: dict
    top_companies: list
    gaps: list
    top_jobs: list


def _source_folder(sid: str):
    with engine.connect() as conn:
        row = conn.execute(select(students_table.c.source_folder,
                                  students_table.c.roll_number)
                           .where(students_table.c.student_id == sid)).first()
    folder = Path(row[0]) if row and row[0] else None
    return folder, (row[1] if row else None)


def build_student_graph(run: Run, llm, cd):
    """Node names must differ from state keys, hence the verb names."""

    def build_profile(state: StudentState):
        sid = state["student_id"]
        with run.step("profile_agent", "student", sid) as note:
            try:
                rec = students.get(sid)
            except KeyError:
                rec = None
            if rec and not state.get("refresh_profile"):
                note["message"] = "Reused the saved profile."
                return {"profile": rec["profile"]}

            folder, roll = _source_folder(sid)
            if not folder or not folder.exists():
                raise FileNotFoundError(f"No documents folder recorded for {sid}.")
            docs = sorted(p for p in folder.iterdir() if p.suffix.lower() in DOC_TYPES)
            if len(docs) < 2:
                raise FileNotFoundError(f"{folder} needs a resume and a one-pager.")
            resume = next((d for d in docs if d.suffix.lower() == ".pdf"), docs[0])
            onepager = next(d for d in docs if d != resume)

            result, meta = profile_agent.build(resume, onepager, llm=llm)
            if rec and rec["role_detail"]:
                meta["role_detail"] = rec["role_detail"]   # the student's own edits win
            profile = result.profile.model_dump()
            students.save(sid, profile, meta, [c.model_dump() for c in result.conflicts],
                          roll=roll, folder=str(folder))
            note["message"] = f"Rebuilt from documents, {len(result.conflicts)} conflicts."
            return {"profile": profile}

    def set_roles(state: StudentState):
        sid = state["student_id"]
        with run.step("role_advisor", "student", sid) as note:
            current = role_advisor.get_roles(sid)
            if not state.get("suggest_roles") and (len(current) >= 3
                                                   or state.get("no_model")):
                note["message"] = f"Kept the {len(current)} roles the student chose."
            else:
                suggested = role_advisor.suggest(
                    state["profile"], llm=llm, existing=[r["title"] for r in current])
                role_advisor.save_roles(sid, current + suggested)
                current = role_advisor.get_roles(sid)
                note["message"] = f"Added {len(suggested)} suggested roles."
            titles = [r["title"] for r in current]
            note["data"] = {"roles": titles}
            return {"roles": titles, "families": student_families(sid)}

    def rank_companies(state: StudentState):
        sid = state["student_id"]
        with run.step("matcher", "student", sid) as note:
            ranked = matcher.rank(state["profile"], student_id=sid)
            top = ranked.head(state.get("top_n", 30))
            top_ids = [int(c) for c in top["company_id"]]
            scores = {int(c): float(s) for c, s in zip(ranked["company_id"], ranked["score"])}

            fams = state.get("families", [])
            terms, domains = cohort_terms(), cohort_domains()
            wanted = [(terms[f], domains.get(f)) for f in fams if terms.get(f)]
            with engine.connect() as conn:
                rows = conn.execute(select(job_listings.c.company_id,
                                           job_listings.c.title,
                                           job_listings.c.description).where(
                    job_listings.c.company_id.in_(top_ids),
                    job_listings.c.status == "open")).all()
            have = {int(c) for c, t, d in rows
                    if any(title_matches(t, ph) and domain_matches(d, dm)
                           for ph, dm in wanted)}
            gaps = [c for c in top_ids if c not in have]
            rankings.save(sid, "company",
                          [(int(r.company_id), r.company, float(r.score))
                           for r in top.itertuples()], run.run_id)

            note["message"] = (f"Top: {', '.join(top['company'].head(3))}. "
                               f"{len(gaps)} of the top {len(top_ids)} have no listings.")
            note["data"] = {"top5": top[["company", "score"]].head(5).to_dict("records")}
            return {"company_scores": scores, "top_companies": top_ids, "gaps": gaps}

    def route_after_rank(state: StudentState) -> str:
        return "fetch" if state.get("gaps") and state.get("allow_fetch") else "score"

    def fetch_listings(state: StudentState):
        sid = state["student_id"]
        with run.step("job_lister", "student", sid) as note:
            terms = cohort_terms()
            fams = [f for f in state.get("families", []) if f in terms]
            if not fams:
                note["message"] = "No searchable role terms; skipped."
                return {"gaps": state.get("gaps", [])}
            if run.budget.mode == "mock":
                cap = 1e9
            else:
                cap = run.budget.remaining()["credits"]
                if cap <= 0:
                    raise BudgetExceeded("credits", run.budget.used["credits"],
                                         run.budget.limits["credits"])
            per_request = (100 if run.budget.mode == "mock"
                           else max(1, min(100, int(cap / 0.03))))
            result = job_lister.run(state["gaps"], families=fams, client=cd,
                                    credit_cap=cap, per_request=per_request)
            note["message"] = (f"Searched {len(state['gaps'])} companies with no listings: "
                               f"{result['added']} new, {result['updated']} already known.")
            note["data"] = {"errors": result["errors"]}
            return {"gaps": state.get("gaps", [])}

    def score_jobs(state: StudentState):
        sid = state["student_id"]
        with run.step("job_matcher", "student", sid) as note:
            jobs = job_matcher.rank(state["profile"], state.get("company_scores", {}),
                                    families=state.get("families", []), student_id=sid)
            if jobs.empty:
                note["message"] = "No open roles to score."
                return {"top_jobs": []}
            rankings.save(sid, "job",
                          [(int(r.job_id), f"{r.title} at {r.company}", float(r.score))
                           for r in jobs.head(20).itertuples()], run.run_id)
            top = jobs.head(5)[["company", "title", "score"]]
            best = top.iloc[0]
            records = top.to_dict("records")
            note["message"] = (f"{len(jobs)} open roles scored. "
                               f"Best: {best['title']} at {best['company']}.")
            note["data"] = {"top5": records}
            return {"top_jobs": records}

    g = StateGraph(StudentState)
    g.add_node("build_profile", build_profile)
    g.add_node("set_roles", set_roles)
    g.add_node("rank_companies", rank_companies)
    g.add_node("fetch_listings", fetch_listings)
    g.add_node("score_jobs", score_jobs)
    g.add_edge(START, "build_profile")
    g.add_edge("build_profile", "set_roles")
    g.add_edge("set_roles", "rank_companies")
    g.add_conditional_edges("rank_companies", route_after_rank,
                            {"fetch": "fetch_listings", "score": "score_jobs"})
    g.add_edge("fetch_listings", "score_jobs")
    g.add_edge("score_jobs", END)
    return g.compile()
