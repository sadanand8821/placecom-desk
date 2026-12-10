"""One client for OpenAI-compatible providers (Groq and Gemini), with per-model fallback on
rate limits. Gemini is paid per token, so every Gemini call is paced, checked against daily
and total spend caps before it is sent, and costed from the tokens Google reports."""
import json
import os
import re
import time

from dotenv import load_dotenv
from openai import OpenAI
from pydantic import BaseModel, ValidationError

from ..config import (GEMINI_REASONING, GEMINI_RPM, GPT_OSS_SETTINGS, LLM_FALLBACK_CHAIN,
                      LLM_PROVIDERS, SEARCH_MODEL, SEND_PERSONAL_DATA_TO_LLM)
from ..usage import cost, gemini_allowance, headroom, record

load_dotenv()

PHONE = re.compile(r"(?:\+?\d{1,3}[\s-]?)?\b\d{10}\b|\+\d[\d\s-]{8,}")
EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b")
MIN_HEADROOM = 8000


class LLMError(RuntimeError):
    pass


class RateLimited(LLMError):
    pass


def redact(text: str) -> str:
    return EMAIL.sub("[email removed]", PHONE.sub("[phone removed]", text))


def _failed_generation(err):
    """Groq returns the model's raw output when its JSON check fails."""
    body = getattr(err, "body", None)
    if isinstance(body, dict):
        inner = body.get("error") if isinstance(body.get("error"), dict) else body
        text = inner.get("failed_generation")
        if text:
            return text
    return None


def _recover_text(err):
    """The model's raw output from a rejected JSON response, wherever Groq put it."""
    candidates = [getattr(err, "body", None)]
    resp = getattr(err, "response", None)
    if resp is not None:
        try:
            candidates.append(resp.json())
        except Exception:
            pass
    for body in candidates:
        if not isinstance(body, dict):
            continue
        inner = body.get("error") if isinstance(body.get("error"), dict) else {}
        for d in (body, inner):
            text = d.get("failed_generation")
            if text and text.strip():
                return text
    return None


def _save_raw(err):
    from ..config import ROOT
    resp = getattr(err, "response", None)
    raw = resp.text if resp is not None else str(getattr(err, "body", err))
    out = ROOT / "logs" / "last_failed_generation.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(raw)


def _minute_limit_wait(msg):
    """Seconds to wait when Groq reports a short per-minute limit; None otherwise."""
    low = msg.lower()
    if "too large" in low or not ("per minute" in low or "(tpm)" in low or "(rpm)" in low):
        return None
    m = re.search(r"try again in (?:(\d+)m)?([\d.]+)s", low)
    secs = (int(m.group(1) or 0) * 60 + float(m.group(2))) if m else 30.0
    return secs + 1.0 if secs <= 90 else None


def _gemini_wait(msg):
    """Seconds to wait when Gemini says to slow down; None for a daily limit."""
    low = msg.lower()
    if "per day" in low or "perday" in low or "daily" in low:
        return None
    m = re.search(r"retry in ([\d.]+)s", low) or re.search(r'retrydelay"?:\s*"?(\d+)s', low)
    secs = float(m.group(1)) if m else 20.0
    return secs + 1.0 if secs <= 90 else None


def _is_rate_limit(msg: str) -> bool:
    low = msg.lower()
    return "429" in msg or "rate_limit" in low or "resource_exhausted" in low


class LLM:
    def __init__(self, chain=None, budget=None, allow_search=True):
        self.chain = chain or LLM_FALLBACK_CHAIN
        self.budget = budget
        self.allow_search = allow_search
        self._clients = {}
        self._last_gemini = 0.0
        self.calls = []
        self.provider, self.model = self.chain[0]

    def _client(self, provider):
        if provider not in self._clients:
            cfg = LLM_PROVIDERS[provider]
            key = os.environ.get(cfg["key_env"])
            if not key:
                raise LLMError(f"Set {cfg['key_env']} in the .env file.")
            self._clients[provider] = OpenAI(api_key=key, base_url=cfg["base_url"],
                                             timeout=180.0)
        return self._clients[provider]

    def _one_call(self, provider, model, system, prompt, json_mode, tools, max_tokens):
        kwargs = {}
        gemini = provider == "gemini"
        oss = model.startswith("openai/gpt-oss")
        temperature = 0.3 if tools else 0
        if oss:
            temperature = GPT_OSS_SETTINGS["temperature"]
            kwargs["extra_body"] = {"reasoning_effort": GPT_OSS_SETTINGS["reasoning_effort"]}
        if json_mode and not (oss and not GPT_OSS_SETTINGS["json_mode"]):
            kwargs["response_format"] = {"type": "json_object"}
        if tools:
            kwargs["tools"] = tools
        if gemini:
            # Paced, low reasoning effort, and Google's own default temperature.
            wait = 60 / GEMINI_RPM - (time.monotonic() - self._last_gemini)
            if wait > 0:
                time.sleep(wait)
            self._last_gemini = time.monotonic()
            kwargs["reasoning_effort"] = GEMINI_REASONING
            if max_tokens:
                kwargs["max_tokens"] = max_tokens
        else:
            kwargs["temperature"] = temperature
            if max_tokens:
                kwargs["max_completion_tokens"] = max_tokens
        try:
            r = self._client(provider).chat.completions.create(
                model=model,
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": prompt}], **kwargs)
        except Exception as e:
            msg = str(e)
            if _is_rate_limit(msg):
                record(model, limited=True)
                raise RateLimited(msg[:600]) from e
            recovered = _recover_text(e) if json_mode else None
            if recovered:
                # Groq rejected the JSON but returned what the model wrote. Those
                # tokens were spent, so estimate and record them, then validate here.
                tin, tout = (len(system) + len(prompt)) // 4, len(recovered) // 4
                record(model, tin, tout)
                if self.budget:
                    self.budget.after_llm(tin + tout)
                self.calls.append({"model": model, "in": tin, "out": tout})
                return recovered
            if json_mode and "validate json" in msg.lower():
                # Nothing recoverable. Record the input we paid for, keep the raw
                # error for inspection, and retry once without the JSON check.
                tin = (len(system) + len(prompt)) // 4
                record(model, tin, 0)
                if self.budget:
                    self.budget.after_llm(tin)
                    self.budget.before_llm(tin + (max_tokens or 1500))
                _save_raw(e)
                return self._one_call(provider, model, system, prompt,
                                      False, tools, max_tokens)
            raise
        usage = getattr(r, "usage", None)
        tin = getattr(usage, "prompt_tokens", 0) or 0
        tout = getattr(usage, "completion_tokens", 0) or 0
        total = getattr(usage, "total_tokens", 0) or 0
        if total > tin + tout:          # thinking tokens are billed as output
            tout = total - tin
        record(model, tin, tout)
        if self.budget:
            self.budget.after_llm(tin + tout)
        self.calls.append({"model": model, "in": tin, "out": tout})
        text = r.choices[0].message.content
        if not text:
            raise LLMError("Empty response.")
        return text

    def _run(self, system, prompt, json_mode=False, tools=None, chain=None,
             max_tokens=None):
        if not SEND_PERSONAL_DATA_TO_LLM:
            prompt = redact(prompt)
        errors = []
        for provider, model in (chain or self.chain):
            left = headroom(model)
            if left < MIN_HEADROOM:
                errors.append(f"{model}: only {left} tokens left today")
                continue
            if provider == "gemini":
                estimate = cost(model, (len(system) + len(prompt)) // 4, max_tokens or 2000)
                ok, why = gemini_allowance(estimate)
                if not ok:
                    errors.append(why)
                    continue
            if self.budget:
                self.budget.before_llm((len(system) + len(prompt)) // 4
                                       + (max_tokens or 1500))
            try:
                out = self._one_call(provider, model, system, prompt,
                                     json_mode, tools, max_tokens)
                self.provider, self.model = provider, model
                return out
            except RateLimited as e:
                wait = (_gemini_wait if provider == "gemini" else _minute_limit_wait)(str(e))
                if wait is not None:
                    time.sleep(wait)    # a rejected request costs nothing, so one retry is safe
                    try:
                        return self._one_call(provider, model, system, prompt, json_mode,
                                              tools, max_tokens)
                    except RateLimited as again:
                        e = again
                errors.append(f"{model}: rate limited, not retrying. {e}")
            except Exception as e:
                errors.append(f"{model}: {type(e).__name__}: {str(e)[:400]}")
                time.sleep(2)
        raise LLMError("Every model failed or is out of budget today. "
                       + "; ".join(errors))

    def text(self, system, prompt, max_tokens=None):
        return self._run(system, prompt, max_tokens=max_tokens)

    def search(self, system, prompt, max_tokens=1200):
        """Web search. Only the 120b model has it, so there is no fallback."""
        if not self.allow_search:
            return "Web search is switched off in this run mode."
        return self._run(system, prompt, tools=[{"type": "browser_search"}],
                         chain=[("groq", SEARCH_MODEL)], max_tokens=max_tokens)

    def structured(self, system, prompt, schema, retries=2, max_tokens=None):
        system = (f"{system}\n\nReply with JSON only, matching this schema:\n"
                  f"{json.dumps(schema.model_json_schema(), indent=2)}")
        error = None
        for _ in range(retries):
            body = prompt if not error else (
                f"{prompt}\n\nYour previous reply was invalid:\n{error}\n"
                "Return corrected JSON.")
            raw = self._run(system, body, json_mode=True, max_tokens=max_tokens)
            cleaned = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip()
            start, end = cleaned.find("{"), cleaned.rfind("}")
            if start != -1 and end > start:
                cleaned = cleaned[start:end + 1]
            try:
                return schema.model_validate_json(cleaned)
            except ValidationError as e:
                error = str(e)[:1200]
        raise LLMError(f"Model output failed validation twice: {error}")

    def tokens_used(self):
        return {"in": sum(c["in"] for c in self.calls),
                "out": sum(c["out"] for c in self.calls),
                "calls": len(self.calls)}