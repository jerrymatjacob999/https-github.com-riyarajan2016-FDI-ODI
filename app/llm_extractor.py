"""Deal extraction with Claude (optional; enable with EXTRACTOR=claude).

Claude reads the article and returns structured JSON: whether it is about an
investment, FDI/ODI direction, the entities with their origin, the amount as
written and a two-line summary. The amount text is then converted to USD/INR
by the same parser the rule-based extractor uses.
"""

from __future__ import annotations

import json
import logging

import anthropic

from .config import settings
from .extractor import Extraction, parse_amount
from .geo import STATES, geotag, resolve

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """You analyse Indian business and government news for cross-border investment deals.

Definitions:
- FDI (foreign direct investment): money from a foreign (non-Indian) investor, company or fund into an Indian company, project or state. Funding rounds of Indian startups where any lead or named investor is foreign count as FDI.
- ODI (overseas direct investment): an Indian company, fund or individual investing in, acquiring or setting up a business outside India.
- Domestic: every party is Indian.
- Unclear: an investment story where the direction cannot be told from the text.

Set is_investment_news to false for anything that is not about a specific investment, acquisition, merger, joint venture, funding round, FDI/ODI approval or FDI/ODI policy or data release.

For entities, list every company, fund, government body or person that invests, receives money, acquires, is acquired or partners. Give origin "India" or "Foreign" when the text or well-known facts make it clear, otherwise "Unknown", and the country name when known.

amount_text is the headline deal amount exactly as written in the article (for example "$25 million", "Rs 200 crore", "₹1,500 Cr"), or "" if no amount is disclosed.

location_state is the Indian state or union territory where the Indian side of the deal is: for FDI, the Indian company's headquarters or the project's location in India; for ODI, the Indian investor's headquarters. Use "Unknown" if the article does not say. location_city is the Indian city if stated, otherwise "".

summary is at most two short sentences (under 60 words) saying who is investing how much in whom and why. Use only facts from the article."""

DEAL_SCHEMA = {
    "type": "object",
    "properties": {
        "is_investment_news": {"type": "boolean"},
        "direction": {"type": "string", "enum": ["FDI", "ODI", "Domestic", "Unclear"]},
        "deal_type": {
            "type": "string",
            "enum": [
                "funding", "acquisition", "merger", "joint venture", "investment",
                "policy / approval", "other",
            ],
        },
        "entities": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "role": {
                        "type": "string",
                        "enum": ["investor", "investee", "acquirer", "target", "partner", "other"],
                    },
                    "origin": {"type": "string", "enum": ["India", "Foreign", "Unknown"]},
                    "country": {"type": "string"},
                },
                "required": ["name", "role", "origin", "country"],
                "additionalProperties": False,
            },
        },
        "amount_text": {"type": "string"},
        "summary": {"type": "string"},
        "location_state": {"type": "string", "enum": STATES + ["Unknown"]},
        "location_city": {"type": "string"},
    },
    "required": ["is_investment_news", "direction", "deal_type", "entities", "amount_text", "summary",
                 "location_state", "location_city"],
    "additionalProperties": False,
}

_client: anthropic.Anthropic | None = None


def _get_client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        # Reads ANTHROPIC_API_KEY (or an `ant auth login` profile) from the environment.
        _client = anthropic.Anthropic()
    return _client


class LLMExtractionError(RuntimeError):
    pass


def extract_with_claude(title: str, description: str, text: str, source_name: str) -> Extraction:
    article = (
        f"Source: {source_name}\n"
        f"Headline: {title}\n"
        f"Standfirst: {description}\n\n"
        f"Article text:\n{text or '(not available)'}"
    )
    try:
        response = _get_client().beta.messages.create(
            model=settings.claude_model,
            max_tokens=16000,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": article}],
            output_config={
                "effort": settings.claude_effort,
                "format": {"type": "json_schema", "schema": DEAL_SCHEMA},
            },
            # If a request is declined, the API retries it on a suitable fallback model.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
    except anthropic.AuthenticationError as exc:
        raise LLMExtractionError("Claude API authentication failed - check ANTHROPIC_API_KEY") from exc
    except anthropic.RateLimitError as exc:
        raise LLMExtractionError("Claude API rate limit reached") from exc
    except anthropic.APIStatusError as exc:
        raise LLMExtractionError(f"Claude API error {exc.status_code}: {exc.message}") from exc
    except anthropic.APIConnectionError as exc:
        raise LLMExtractionError("Could not reach the Claude API") from exc

    if response.stop_reason != "end_turn":
        raise LLMExtractionError(f"No usable output (stop_reason={response.stop_reason})")
    text_blocks = [b.text for b in response.content if b.type == "text"]
    if not text_blocks:
        raise LLMExtractionError("Empty response")
    try:
        data = json.loads(text_blocks[-1])
    except json.JSONDecodeError as exc:
        raise LLMExtractionError("Response was not valid JSON") from exc

    amount = parse_amount(data.get("amount_text") or "")
    state = data.get("location_state")
    city = (data.get("location_city") or "").strip() or None
    if state not in STATES:
        state, city = geotag(title, description, text)
    elif city and resolve(city)[0] not in (None, state):
        city = None  # city from a different state: keep the state only
    return Extraction(
        relevant=bool(data["is_investment_news"]),
        direction=data["direction"],
        deal_type=data["deal_type"],
        entities=[e for e in data["entities"] if e.get("name")],
        amount_text=data.get("amount_text") or "",
        amount_usd_m=amount.usd_m if amount else None,
        amount_inr_cr=amount.inr_cr if amount else None,
        summary=data.get("summary") or "",
        extractor=f"claude:{settings.claude_model}",
        state=state,
        city=city,
    )
