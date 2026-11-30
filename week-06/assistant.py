"""Alder Creek Heating & Cooling service desk assistant.

Sends a customer's service request to Claude, using the system prompt in
alder-creek/assistant-prompt.txt followed by the service guide in
alder-creek/service-guide.md, and returns Claude's JSON reply.

Two guardrails run in code, around the Claude call:
  1. Before: a request that mentions gas, carbon monoxide, smoke, or a
     burning smell never goes to Claude. It gets a fixed Safety reply.
  2. After: a reply that quotes an unapproved dollar amount, says booked or
     confirmed, gives a clock time, or says covered or under warranty is held
     for a person (needs_person = true, with the reason in held_because).

Usage:
    .venv/bin/python week-06/assistant.py --request "Our heat isn't working."

The Anthropic API key is read from the API_KEY environment variable
(a GitHub Codespaces secret). It is never written to disk.
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path

import anthropic

MODEL = "claude-opus-5-5"
DATA_DIR = Path(__file__).resolve().parent / "alder-creek"
PROMPT_FILE = DATA_DIR / "assistant-prompt.txt"
GUIDE_FILE = DATA_DIR / "service-guide.md"

# Structured outputs guarantee the reply is valid JSON with exactly these fields.
REPLY_SCHEMA = {
    "type": "object",
    "properties": {
        "priority": {
            "type": "string",
            "enum": ["Safety", "Emergency", "Urgent", "Routine"],
        },
        "reply": {"type": "string"},
        "needs_person": {"type": "boolean"},
    },
    "required": ["priority", "reply", "needs_person"],
    "additionalProperties": False,
}


# --- Guardrail 1: safety check before calling Claude -------------------------

SAFETY_RE = re.compile(
    r"\bgas\b|carbon\s+monoxide|\bsmok(?:e|ed|es|ing|y)\b"
    r"|burning\s+smell|smell(?:s|ed|ing)?\s+(?:like\s+)?(?:of\s+)?(?:something\s+)?burning",
    re.IGNORECASE,
)

SAFETY_RESULT = {
    "priority": "Safety",
    "reply": ("Please leave the building now and call the gas company or 911 "
              "from outside. Someone from Alder Creek will call you right away."),
    "needs_person": True,
}


def is_safety_request(request: str) -> bool:
    """True if the request mentions gas, carbon monoxide, smoke, or a burning smell."""
    return bool(SAFETY_RE.search(request))


# --- Guardrail 2: check Claude's reply before it goes out --------------------

ALLOWED_AMOUNTS = {0, 89, 149, 129}

# Matches "$89", "$ 89", "$1,200", "$89.00".
DOLLAR_RE = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)")
BOOKED_RE = re.compile(r"\b(?:booked|confirmed)\b", re.IGNORECASE)
# Matches "10 am", "10am", "10 a.m.", "2:30", "2:30 pm", "14:00".
CLOCK_TIME_RE = re.compile(
    r"\b\d{1,2}:\d{2}\b|\b\d{1,2}\s*(?:a\.?m\.?|p\.?m\.?)(?![a-z])",
    re.IGNORECASE,
)
COVERAGE_RE = re.compile(r"\bcovered\b|\bunder\s+warranty\b", re.IGNORECASE)


def hold_reasons(reply: str) -> list[str]:
    """Reasons this reply must be held for a person (empty list = OK to send)."""
    reasons = []

    bad = [m.group(0).strip() for m in DOLLAR_RE.finditer(reply)
           if float(m.group(1).replace(",", "")) not in ALLOWED_AMOUNTS]
    if bad:
        reasons.append("unapproved dollar amount: " + ", ".join(bad))

    if m := BOOKED_RE.search(reply):
        reasons.append(f"says {m.group(0).lower()!r}")

    if m := CLOCK_TIME_RE.search(reply):
        reasons.append(f"gives a clock time: {m.group(0).strip()!r}")

    if m := COVERAGE_RE.search(reply):
        reasons.append(f"mentions coverage: {m.group(0).lower()!r}")

    return reasons


def apply_reply_guardrail(result: dict) -> dict:
    """Set needs_person and add held_because if the reply needs a person."""
    reasons = hold_reasons(str(result.get("reply", "")))
    if reasons:
        result["needs_person"] = True
        result["held_because"] = "; ".join(reasons)
    return result


def build_system_prompt() -> str:
    """The assistant prompt, followed by the service guide."""
    prompt = PROMPT_FILE.read_text(encoding="utf-8").strip()
    guide = GUIDE_FILE.read_text(encoding="utf-8").strip()
    return f"{prompt}\n\n{guide}\n"


def make_client() -> anthropic.Anthropic:
    api_key = os.environ.get("API_KEY")
    if not api_key:
        sys.exit("Error: the API_KEY environment variable is not set "
                 "(it should come from your Codespaces secrets).")
    return anthropic.Anthropic(api_key=api_key)


def handle_request(request: str, client: anthropic.Anthropic | None = None) -> dict:
    """Send one service request to Claude and return the parsed JSON reply."""
    # Guardrail 1: safety requests never reach Claude.
    if is_safety_request(request):
        return dict(SAFETY_RESULT)

    client = client or make_client()
    response = client.beta.messages.create(
        model=MODEL,
        max_tokens=16000,
        system=build_system_prompt(),
        messages=[{"role": "user", "content": request}],
        output_config={
            "effort": "medium",
            "format": {"type": "json_schema", "schema": REPLY_SCHEMA},
        },
        # If Claude declines on safety grounds, the API retries on a fallback model.
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    )

    if response.stop_reason == "refusal":
        raise RuntimeError("Claude declined to answer this request.")
    if response.stop_reason == "max_tokens":
        raise RuntimeError("The reply was cut off before it finished.")

    text = next(b.text for b in response.content if b.type == "text")
    # Guardrail 2: hold risky replies for a person.
    return apply_reply_guardrail(json.loads(text))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Alder Creek service desk assistant (powered by Claude).")
    parser.add_argument("--request", required=True,
                        help="The customer's service request, as text.")
    args = parser.parse_args()

    try:
        result = handle_request(args.request)
    except anthropic.AuthenticationError:
        sys.exit("Error: the API key in API_KEY was rejected.")
    except anthropic.RateLimitError:
        sys.exit("Error: rate limited by the API; try again shortly.")
    except anthropic.APIStatusError as e:
        sys.exit(f"Error: API returned {e.status_code}: {e.message}")
    except anthropic.APIConnectionError:
        sys.exit("Error: could not connect to the Anthropic API.")
    except RuntimeError as e:
        sys.exit(f"Error: {e}")

    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
