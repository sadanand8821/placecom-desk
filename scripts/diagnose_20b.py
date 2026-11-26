"""Tries the real profile-extraction request on the 20b model under different settings."""
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv
load_dotenv(ROOT / ".env")

from openai import OpenAI
from pydantic import ValidationError

from placecom.agents import profile_agent
from placecom.models import Profile
from placecom.tools.llm import redact

c = OpenAI(api_key=os.environ["GROQ_API_KEY"], base_url="https://api.groq.com/openai/v1")

print("Models available to this key:")
try:
    print("  " + ", ".join(sorted(m.id for m in c.models.list().data)))
except Exception as e:
    print("  could not list:", e)

folder = ROOT / "data" / "students" / "39BM38_sadanand_singh"
docs = sorted(p for p in folder.iterdir() if p.suffix.lower() in (".pdf", ".docx"))
resume = next(d for d in docs if d.suffix.lower() == ".pdf")
onepager = next(d for d in docs if d != resume)
both = (f"<resume>\n{profile_agent.read_document(resume)[:40000]}\n</resume>\n\n"
        f"<one_pager>\n{profile_agent.read_document(onepager)[:20000]}\n</one_pager>")
system = (profile_agent.EXTRACT_SYSTEM + "\n\nReply with JSON only, matching this schema:\n"
          + json.dumps(Profile.model_json_schema(), indent=2))
prompt = redact(f"{both}\n\nBuild the profile.")

configs = [
    ("B: temperature 1, low reasoning, JSON mode", True),
    ("C: temperature 1, low reasoning, no JSON mode", False),
]
for label, json_mode in configs:
    kwargs = {"extra_body": {"reasoning_effort": "low"}}
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    print(f"\n{label}")
    try:
        r = c.chat.completions.create(
            model="openai/gpt-oss-20b", temperature=1,
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": prompt}], **kwargs)
    except Exception as e:
        print("  rejected:", str(e)[:300])
        continue
    ch = r.choices[0]
    content = ch.message.content or ""
    extra = getattr(ch.message, "model_extra", None) or {}
    reasoning = getattr(ch.message, "reasoning", None) or extra.get("reasoning") or ""
    u = r.usage
    print(f"  finish={ch.finish_reason}  tokens in={u.prompt_tokens} out={u.completion_tokens}  "
          f"answer={len(content)} chars  reasoning={len(reasoning)} chars")
    cleaned = re.sub(r"^```(?:json)?|```$", "", content.strip(), flags=re.M).strip()
    a, b = cleaned.find("{"), cleaned.rfind("}")
    if a != -1 and b > a:
        cleaned = cleaned[a:b + 1]
    try:
        p = Profile.model_validate_json(cleaned)
        print(f"  valid profile: {p.full_name}, {p.primary_function}, {len(p.skills)} skills")
    except ValidationError as e:
        print("  not a valid profile:", str(e)[:300])
    if not content and reasoning:
        print("  reasoning ends with:", reasoning[-300:].replace("\n", " "))
