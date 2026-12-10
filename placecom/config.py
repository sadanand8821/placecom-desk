import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()
ROOT = Path(__file__).resolve().parents[1]
DATABASE_URL = os.environ.get("DATABASE_URL", f"sqlite:///{ROOT}/data/placecom.db")

COUNTRY = "India"
WINDOW_DAYS = 30
MAX_CREDITS_PER_RUN = 5.0
JOB_SEARCH_RPM = 30          # confirmed limit on this account
REQUEST_SPACING = 60 / JOB_SEARCH_RPM + 0.5
ROLE_FAMILIES = {
    "all_roles": None,
    "product": "Product Manager",
    "program": "Program Manager",
    "growth": "Growth",
    "strategy": "Strategy",
}

LLM_PROVIDER = os.environ.get("LLM_PROVIDER", "xai")
LLM_PROVIDERS = {
    "xai": {
        "base_url": "https://api.x.ai/v1",
        "key_env": "XAI_API_KEY",
        "model": os.environ.get("XAI_MODEL", "grok-4-fast"),
    },
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "key_env": "GROQ_API_KEY",
        "model": os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b"),
    },
}
SEND_PERSONAL_DATA_TO_LLM = False   # strip phone and personal email before any call
# Tried in order. Each Groq model has its own daily token budget.
LLM_FALLBACK_CHAIN = [
    ("groq", "openai/gpt-oss-120b"),
    ("groq", "openai/gpt-oss-20b"),
]
SEARCH_MODEL = "openai/gpt-oss-120b"

# mock = fake model, no spend. cheap = small model, tight caps. full = real runs.
RUN_MODE = os.environ.get("RUN_MODE", "mock")
RUN_LIMITS = {
    "mock":  {"llm_calls": 500, "tokens": 10_000_000, "credits": 0.0,  "steps": 200},
    "cheap": {"llm_calls": 12,  "tokens": 40_000,     "credits": 2.0,  "steps": 40},
    "full":  {"llm_calls": 40,  "tokens": 150_000,    "credits": 15.0, "steps": 80},
}

# Mock runs use a copy of the database, so nothing they write touches real data.
# Keyed on the environment variable itself, so the dashboard and daily run are unaffected.
if os.environ.get("RUN_MODE") == "mock":
    # Always a local copy, even once DATABASE_URL points at Neon.
    DATABASE_URL = os.environ.get("MOCK_DATABASE_URL",
                                  f"sqlite:///{ROOT}/data/placecom_mock.db")

# Settings for the gpt-oss models, from the test on 26 Nov: at temperature 0 the 20b
# model returned empty answers; at temperature 1 with low reasoning it worked.
# JSON mode is off because our own validation handles the output, and Groq's JSON
# check was an extra way to fail.
GPT_OSS_SETTINGS = {"temperature": 1, "reasoning_effort": "low", "json_mode": False}

# Hiring changes are only compared from this date, when exact-phrase counting began.
SIGNALS_BASELINE = "2026-11-26"


def _sqlalchemy_url(url: str) -> str:
    """Neon gives postgresql://...; SQLAlchemy's psycopg driver needs postgresql+psycopg://."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


DATABASE_URL = _sqlalchemy_url(DATABASE_URL)


# ---------- Gemini (paid API key), with hard caps ----------
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")
LLM_PROVIDERS["gemini"] = {
    "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
    "key_env": "GEMINI_API_KEY",
    "model": GEMINI_MODEL,
}
GEMINI_CHAIN = [("gemini", GEMINI_MODEL)]
# Paid-tier prices in USD per million tokens, as (input, output). Output includes thinking.
# Google doubles these on 1 January 2027, so the second pair applies from that day.
GEMINI_PRICES = {
    "gemini-3.8-flash": {"until_2026": (0.75, 3.75), "from_2027": (1.50, 7.50)},
}
GEMINI_DAILY_USD = float(os.environ.get("GEMINI_DAILY_USD", "2.0"))
GEMINI_TOTAL_USD = float(os.environ.get("GEMINI_TOTAL_USD", "5.0"))
GEMINI_DAILY_TOKENS = 3_000_000
GEMINI_DAILY_CALLS = 400
GEMINI_RPM = 20            # spacing between calls, well under the paid tier's per-minute limit
GEMINI_REASONING = "low"   # keeps thinking tokens, which are billed as output, small
