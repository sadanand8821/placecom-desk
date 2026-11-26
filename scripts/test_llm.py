import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import BaseModel, Field

from placecom.tools.llm import LLM, LLMError, redact


class RoleGuess(BaseModel):
    role: str = Field(description="One job title")
    reason: str = Field(max_length=200)
    confidence: float = Field(ge=0, le=1)


sample = "Reach me on +91-9667899303 or someone@example.com about the role."
print("Redaction:", redact(sample))

llm = LLM()
print(f"Provider: {llm.provider}  Model: {llm.model}")

try:
    print("Plain text:", llm.text("Answer in one short sentence.",
                                  "What does a product manager do?"))
    guess = llm.structured(
        "You map candidate backgrounds to job titles.",
        "Backend engineer, 3 years in banking tech, then co-founded a consumer "
        "health app, built an ML model and ran growth marketing. Now doing an MBA.",
        RoleGuess)
    print("Structured:", guess.model_dump())
except LLMError as e:
    print("Failed:", e)

print("Tokens:", llm.tokens_used())