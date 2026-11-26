"""A stand-in for the real model. Spends nothing; estimates what a real call would cost."""
import json

from pydantic import ValidationError

from ..config import ROOT
from .llm import LLMError

FIXTURES = ROOT / "data" / "fixtures" / "llm"


def _fake(schema: dict, defs: dict, name: str = "value"):
    """Builds the smallest valid value for a JSON schema."""
    if "$ref" in schema:
        return _fake(defs[schema["$ref"].split("/")[-1]], defs, name)
    if "anyOf" in schema:
        options = [s for s in schema["anyOf"] if s.get("type") != "null"]
        return _fake(options[0], defs, name) if options else None
    if "enum" in schema:
        return schema["enum"][0]
    if "const" in schema:
        return schema["const"]
    kind = schema.get("type")
    if kind == "object":
        return {k: _fake(v, defs, k) for k, v in schema.get("properties", {}).items()}
    if kind == "array":
        n = max(schema.get("minItems", 1), 1)
        n = min(n, schema.get("maxItems", n))
        return [_fake(schema.get("items", {}), defs, name) for _ in range(n)]
    if kind == "string":
        text = f"mock {name.replace('_', ' ')}".ljust(schema.get("minLength", 0), "x")
        return text[:schema.get("maxLength", 500)]
    if kind in ("integer", "number"):
        low = schema.get("minimum", 0)
        if "exclusiveMinimum" in schema:
            low = schema["exclusiveMinimum"] + 1
        value = min(low, schema.get("maximum", low + 10))
        return int(value) if kind == "integer" else float(value)
    if kind == "boolean":
        return False
    return None


class MockLLM:
    provider = "mock"
    model = "mock"

    def __init__(self, budget=None):
        self.budget = budget
        self.calls = []

    def _count(self, system: str, prompt: str, out_tokens: int) -> None:
        estimate = (len(system) + len(prompt)) // 4 + out_tokens
        if self.budget:
            self.budget.before_llm(estimate)
            self.budget.after_llm(estimate)
        self.calls.append({"model": "mock", "in": estimate - out_tokens, "out": out_tokens})

    def text(self, system, prompt, max_tokens=None):
        self._count(system, prompt, max_tokens or 300)
        return "Mock response: no model was called."

    def search(self, system, prompt, max_tokens=1200):
        # A real search loop costs far more than this, since pages are resent each round.
        self._count(system, prompt, max_tokens)
        return "Mock research notes: web search is not run in mock mode."

    def structured(self, system, prompt, schema, retries=2, max_tokens=None):
        js = schema.model_json_schema()
        self._count(system + json.dumps(js), prompt, max_tokens or 1500)
        fixture = FIXTURES / f"{schema.__name__}.json"
        if fixture.exists():
            try:
                return schema.model_validate_json(fixture.read_text())
            except ValidationError as e:
                print(f"[mock] {fixture.name} no longer fits the schema, "
                      f"using synthetic data: {str(e)[:120]}")
        try:
            return schema.model_validate(_fake(js, js.get("$defs", {}), schema.__name__))
        except ValidationError as e:
            raise LLMError(f"Mock could not build a valid {schema.__name__}: {str(e)[:300]}")

    def tokens_used(self):
        return {"in": sum(c["in"] for c in self.calls),
                "out": sum(c["out"] for c in self.calls),
                "calls": len(self.calls)}
