"""Hard limits for one pipeline run. Agents check before they act."""
from .config import RUN_LIMITS, RUN_MODE


class BudgetExceeded(RuntimeError):
    def __init__(self, what: str, used, limit):
        self.what, self.used, self.limit = what, used, limit
        super().__init__(f"{what} limit reached: {used} used of {limit}")


class Budget:
    def __init__(self, mode: str | None = None, **overrides):
        self.mode = mode or RUN_MODE
        if self.mode not in RUN_LIMITS:
            raise ValueError(f"Unknown run mode {self.mode!r}. Use {list(RUN_LIMITS)}.")
        self.limits = {**RUN_LIMITS[self.mode], **overrides}
        self.used = {"llm_calls": 0, "tokens": 0, "credits": 0.0, "steps": 0}

    def _check(self, key: str, extra) -> None:
        if self.used[key] + extra > self.limits[key]:
            raise BudgetExceeded(key, self.used[key], self.limits[key])

    def use_step(self) -> None:
        self._check("steps", 1)
        self.used["steps"] += 1

    def before_llm(self, estimated_tokens: int = 0) -> None:
        self._check("llm_calls", 1)
        self._check("tokens", estimated_tokens)

    def after_llm(self, tokens: int) -> None:
        self.used["llm_calls"] += 1
        self.used["tokens"] += int(tokens)

    def before_credits(self, estimated: float) -> None:
        self._check("credits", estimated)

    def after_credits(self, spent: float) -> None:
        self.used["credits"] = round(self.used["credits"] + float(spent), 4)

    def remaining(self) -> dict:
        return {k: round(self.limits[k] - self.used[k], 4) for k in self.used}

    def summary(self) -> str:
        return ", ".join(f"{k} {self.used[k]}/{self.limits[k]}" for k in self.used)
