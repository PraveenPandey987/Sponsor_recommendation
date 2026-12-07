"""Schema definitions and deterministic checks for short, cited text judgments."""

import re
from urllib.parse import urlsplit


class UnsupportedJudgment(ValueError):
    """A result needs reviewer adjudication before it can support a claim."""


def record_schema(**fields):
    return {
        "type": "object",
        "properties": fields,
        "required": list(fields),
        "additionalProperties": False,
    }


TEXT = {"type": "string"}
FLAG = {"type": "boolean"}
OPTIONAL_TEXT = {"type": ["string", "null"]}
SPONSOR = record_schema(
    evidence_id=TEXT,
    quote=TEXT,
    advertiser=TEXT,
    product=OPTIONAL_TEXT,
    scope={"type": "string", "enum": ["direct", "adjacent", "unresolved"]},
    promo_code=OPTIONAL_TEXT,
    landing_url=OPTIONAL_TEXT,
)

TASKS = {
    "sponsorship": (
        "Extract each explicitly paid sponsor read or description disclosure once. Exclude ordinary "
        "reviews, self promotion and unexplained affiliate links. Return an empty claims array if none. "
        "Use exact advertiser and product words present in the quote. Set product to null if undisclosed. "
        "Assign scope against the brief's competing product definition and in/out examples. "
        "Use unresolved for ambiguous products. Return null for absent promo codes and landing URLs. "
        "If a possible paid claim is unsupported or disputed, set uncertain to true.",
        record_schema(claims={"type": "array", "items": SPONSOR}, uncertain=FLAG),
    )
}


def citation(row, sources):
    if not isinstance(row, dict) or not isinstance(row.get("evidence_id"), str):
        raise UnsupportedJudgment("missing_citation")
    source = sources.get(row["evidence_id"])
    quote = row.get("quote")
    if not source or not isinstance(quote, str) or not quote.strip() or quote not in source["text"]:
        raise UnsupportedJudgment("unsupported_citation")
    return source


def sponsor_claims(document, evidence):
    if document.get("uncertain") is not False or not isinstance(document.get("claims"), list):
        raise UnsupportedJudgment("ambiguous_disclosure")
    sources = {e["id"]: e for e in evidence}
    claims = []
    seen = set()
    for row in document["claims"]:
        source = citation(row, sources)
        # Common explicit denials and bare English mentions require a human decision.
        quote = row["quote"].casefold()
        if re.search(r"\b(no|not|never|isn['’]t)\s+(?:a\s+)?(?:paid|sponsor\w*|an ad)\b", quote):
            raise UnsupportedJudgment("disputed_disclosure")
        if quote.isascii() and not re.search(
            r"\b(sponsor\w*|paid|partnership|partnered|promotion|advertisement|ad|brought to you by)\b",
            quote,
        ):
            raise UnsupportedJudgment("missing_disclosure")
        if set(row) != set(SPONSOR["properties"]) or row["scope"] not in (
            "direct",
            "adjacent",
            "unresolved",
        ):
            raise UnsupportedJudgment("invalid_claim")
        for key in ("advertiser", "product", "promo_code", "landing_url"):
            value = row[key]
            if value is None and key != "advertiser":
                continue
            if (
                not isinstance(value, str)
                or not value.strip()
                or value.casefold() not in row["quote"].casefold()
            ):
                raise UnsupportedJudgment("unsupported_claim")
        if row["landing_url"]:
            try:
                url = urlsplit(row["landing_url"])
                valid = url.scheme in ("http", "https") and url.hostname
            except ValueError:
                valid = False
            if not valid:
                raise UnsupportedJudgment("invalid_landing_url")
        key = (row["advertiser"].casefold(), (row["product"] or "").casefold(), source.get("start"))
        if key in seen:
            continue
        seen.add(key)
        claims.append(
            {
                **row,
                "paid": True,
                "scope": row["scope"] if row["product"] else "unresolved",
                "disclosure": row["quote"],
                "timestamp": source.get("start"),
                "end": source.get("end"),
                "language": source.get("language", "unknown"),
                "source_refs": source.get("source_refs", []),
            }
        )
    return claims
