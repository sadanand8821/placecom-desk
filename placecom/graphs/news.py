"""Hiring news pipeline: collect from feeds -> sort and summarise with the small model."""
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from .. import news as store
from ..activity import Run
from ..agents import news_agent as agent


class NewsState(TypedDict, total=False):
    max_batches: int
    fetched: int
    new: int
    scored: int


def build_news_graph(run: Run, llm):

    def collect(state: NewsState):
        with run.step("news_reader", "feeds", "all") as note:
            print("  reading the news feeds...", flush=True)
            items, stats = agent.fetch()
            kept = agent.prefilter(items)
            new, merged = store.add_items(kept)
            ok = sum(1 for v in stats.values() if isinstance(v, int))
            failed = [k for k, v in stats.items() if not isinstance(v, int)]
            note["message"] = (f"Read {len(items)} headlines from {ok} of {len(stats)} feeds; "
                               f"{len(kept)} mention hiring; {new} new, {merged} already seen."
                               + (f" Failed: {', '.join(failed)}." if failed else ""))
            note["data"] = {"feeds": stats}
            return {"fetched": len(items), "new": new}

    def sort(state: NewsState):
        index, total = store.company_index(), 0
        for batch in range(state.get("max_batches", 4)):
            rows = store.unscored(25)
            if not rows:
                break
            print(f"  sorting batch {batch + 1}: {len(rows)} headlines...", flush=True)
            with run.step("news_sorter", "batch", batch + 1) as note:
                verdicts = agent.check(agent.classify(llm, rows), rows, index)
                store.save_verdicts([r["id"] for r in rows], verdicts)
                relevant = sum(1 for v in verdicts.values() if v["relevant"])
                total += len(rows)
                note["message"] = (f"Sorted {len(rows)} headlines: {relevant} about hiring "
                                   "that matters to MBAs.")
        return {"scored": total}

    g = StateGraph(NewsState)
    g.add_node("collect", collect)
    g.add_node("sort", sort)
    g.add_edge(START, "collect")
    g.add_edge("collect", "sort")
    g.add_edge("sort", END)
    return g.compile()
