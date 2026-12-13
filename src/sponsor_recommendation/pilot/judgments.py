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

FIT = record_schema(
    evidence_id=TEXT,
    quote=TEXT,
    relevant=FLAG,
    label={"type": "string", "enum": ["weak", "moderate", "strong"]},
    sentence=TEXT,
)
INTENT = record_schema(evidence_id=TEXT, quote=TEXT, buying_intent=FLAG)

TASKS = {
    "fit": (
        "Judge whether this video addresses the buyer's problem in the use context, including "
        "problem-led content without a product mention. Cite its title, description or spoken text. "
        "Give a strong, moderate or weak fit judgment and one grounded explanatory sentence for "
        "a relevant video. For an unrelated video use relevant=false and a blank sentence. "
        "Do not claim an audience location or private demographic data.",
        FIT,
    ),
    "intent": (
        "Return one label per comment ID. Identify real buying, price, suitability or availability "
        "questions tied to the brief's product or buyer problem, including Hindi, Hinglish and regional "
        "languages. Exclude unrelated shopping (e.g. a ring on a cleanser video), praise, requests "
        "about other objects and negated interest. Cite the exact comment in its original language.",
        record_schema(labels={"type": "array", "items": INTENT}),
    ),
    "sponsorship": (
        "Extract each explicitly paid sponsor read or description disclosure once. Exclude ordinary "
        "reviews, self promotion and unexplained affiliate links. Return an empty claims array if none. "
        "Use exact advertiser and product words present in the quote. Set product to null if undisclosed. "
        "Assign scope against the brief's competing product definition and in/out examples. "
        "Use unresolved for ambiguous products. Return null for absent promo codes and landing URLs. "
        "If a possible paid claim is unsupported or disputed, set uncertain to true.",
        record_schema(claims={"type": "array", "items": SPONSOR}, uncertain=FLAG),
    ),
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
        key = (
            row["advertiser"].casefold(),
            (row["product"] or "").casefold(),
            source.get("start"),
            row["evidence_id"] if source.get("start") is None else None,
        )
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


def fit_judgment(document, evidence):
    source = citation(document, {item["id"]: item for item in evidence})
    if (
        set(document) != set(FIT["properties"])
        or type(document["relevant"]) is not bool
        or document["label"] not in ("weak", "moderate", "strong")
        or not isinstance(document["sentence"], str)
    ):
        raise UnsupportedJudgment("invalid_fit")
    sentence = document["sentence"].strip()
    if document["relevant"]:
        if not sentence:
            raise UnsupportedJudgment("missing_fit_sentence")
        # Reject unrelated same-script summaries before showing the proposal to a reviewer.
        quote = document["quote"]
        if quote.isascii() and sentence.isascii():
            words = set(re.findall(r"\w{4,}", quote.casefold())) - {
                "this",
                "that",
                "with",
                "from",
                "video",
                "about",
            }
            if words and not words.intersection(re.findall(r"\w+", sentence.casefold())):
                raise UnsupportedJudgment("unsupported_fit_sentence")
    return {**document, "sentence": sentence, "language": source.get("language", "unknown")}


def intent_labels(document, evidence):
    sources = {item["id"]: item for item in evidence}
    if not isinstance(document.get("labels"), list) or len(sources) != len(evidence):
        raise UnsupportedJudgment("invalid_comment_batch")
    labels = {}
    for row in document["labels"]:
        source = citation(row, sources)
        if (
            set(row) != set(INTENT["properties"])
            or type(row["buying_intent"]) is not bool
            or source["id"] in labels
        ):
            raise UnsupportedJudgment("invalid_comment_label")
        labels[source["id"]] = row
    if labels.keys() != sources.keys():
        raise UnsupportedJudgment("incomplete_comment_batch")
    return labels
