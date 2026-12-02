"""Ridgeway Restaurant Supply order reader.

Sends a customer's email address and the text of their email to Claude, using
the system prompt in ridgeway/order-prompt.txt followed by ridgeway/catalog.csv
and ridgeway/standing-orders.csv. Prints Claude's JSON reply, then the input
tokens, output tokens, and how many seconds the call took.

Usage:
    .venv/bin/python week-07/orders.py \
        --from orders@blueherondiner.example \
        --email "Just send our usual order. Thanks!" \
        [--model claude-sonnet-5]

The Anthropic API key is read from the API_KEY environment variable
(a GitHub Codespaces secret). It is never written to disk.
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

import anthropic

DEFAULT_MODEL = "claude-sonnet-5"
DATA_DIR = Path(__file__).resolve().parent / "ridgeway"
PROMPT_FILE = DATA_DIR / "order-prompt.txt"
CATALOG_FILE = DATA_DIR / "catalog.csv"
STANDING_FILE = DATA_DIR / "standing-orders.csv"

# Structured outputs guarantee the reply is valid JSON with exactly these fields.
REPLY_SCHEMA = {
    "type": "object",
    "properties": {
        "lines": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "sku": {"type": "string"},
                    "quantity": {"type": "integer"},
                },
                "required": ["sku", "quantity"],
                "additionalProperties": False,
            },
        },
        "needs_person": {"type": "boolean"},
        "note": {"type": "string"},
    },
    "required": ["lines", "needs_person", "note"],
    "additionalProperties": False,
}


def build_system_prompt() -> str:
    """The order prompt, followed by the catalog and the standing orders."""
    prompt = PROMPT_FILE.read_text(encoding="utf-8").strip()
    catalog = CATALOG_FILE.read_text(encoding="utf-8").strip()
    standing = STANDING_FILE.read_text(encoding="utf-8").strip()
    return (f"{prompt}\n\n"
            f"Catalog (catalog.csv):\n{catalog}\n\n"
            f"Standing orders (standing-orders.csv):\n{standing}\n")


def make_client() -> anthropic.Anthropic:
    api_key = os.environ.get("API_KEY")
    if not api_key:
        sys.exit("Error: the API_KEY environment variable is not set "
                 "(it should come from your Codespaces secrets).")
    return anthropic.Anthropic(api_key=api_key)


def read_order(sender: str, email: str, model: str = DEFAULT_MODEL,
               client: anthropic.Anthropic | None = None) -> tuple[dict, int, int, float]:
    """Send one order email to Claude.

    Returns (reply JSON, input tokens, output tokens, seconds the call took).
    """
    client = client or make_client()
    user_text = f"From: {sender}\n\n{email}"

    start = time.perf_counter()
    response = client.messages.create(
        model=model,
        max_tokens=16000,
        system=build_system_prompt(),
        messages=[{"role": "user", "content": user_text}],
        output_config={"format": {"type": "json_schema", "schema": REPLY_SCHEMA}},
    )
    seconds = time.perf_counter() - start

    if response.stop_reason == "refusal":
        raise RuntimeError("Claude declined to read this email.")
    if response.stop_reason == "max_tokens":
        raise RuntimeError("The reply was cut off before it finished.")

    text = next(b.text for b in response.content if b.type == "text")
    return (json.loads(text), response.usage.input_tokens,
            response.usage.output_tokens, seconds)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Ridgeway order reader: turns an emailed order into order lines.")
    parser.add_argument("--from", dest="sender", required=True,
                        help="The customer's email address.")
    parser.add_argument("--email", required=True,
                        help="The text of the customer's email.")
    parser.add_argument("--model", default=DEFAULT_MODEL,
                        help=f"Claude model to use (default: {DEFAULT_MODEL}).")
    args = parser.parse_args()

    try:
        reply, in_tokens, out_tokens, seconds = read_order(
            args.sender, args.email, args.model)
    except anthropic.AuthenticationError:
        sys.exit("Error: the API key in API_KEY was rejected.")
    except anthropic.NotFoundError:
        sys.exit(f"Error: model {args.model!r} was not found.")
    except anthropic.RateLimitError:
        sys.exit("Error: rate limited by the API; try again shortly.")
    except anthropic.APIStatusError as e:
        sys.exit(f"Error: API returned {e.status_code}: {e.message}")
    except anthropic.APIConnectionError:
        sys.exit("Error: could not connect to the Anthropic API.")
    except RuntimeError as e:
        sys.exit(f"Error: {e}")

    print(json.dumps(reply, indent=2, ensure_ascii=False))
    print(f"Input tokens:  {in_tokens}")
    print(f"Output tokens: {out_tokens}")
    print(f"Seconds:       {seconds:.2f}")


if __name__ == "__main__":
    main()
