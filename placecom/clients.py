"""Returns the right model and data clients for a run's mode, all bound to its budget."""
from .budget import Budget


def get_llm(budget: Budget):
    if budget.mode == "mock":
        from .tools.mock_llm import MockLLM
        return MockLLM(budget)
    from .tools.llm import LLM
    if budget.mode == "cheap":
        return LLM(chain=[("groq", "openai/gpt-oss-20b")], budget=budget,
                   allow_search=False)
    return LLM(budget=budget)


def get_crustdata(budget: Budget):
    if budget.mode == "mock":
        from .tools.mock_crustdata import MockCrustdata
        return MockCrustdata(budget)
    from .tools.crustdata import Crustdata
    return Crustdata(budget=budget)
