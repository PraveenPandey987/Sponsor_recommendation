"""Calibration packages carry operator-selected anchors and dated human judgments."""

import math
from datetime import date
from itertools import pairwise

LABELS = ("weak", "moderate", "strong")


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _validate_anchors(anchors, count):
    if not isinstance(anchors, list) or len(anchors) < 2:
        raise ValueError("A scale requires at least two anchors.")
    for x, y in anchors:
        if not (_number(x) and x >= 0 and _number(y) and 0 <= y <= 1):
            raise ValueError("Invalid scale anchor.")
        if count and type(x) is not int:
            raise ValueError("Count anchors require whole commenter counts.")
    if anchors[0] != [0, 0] or anchors[-1][1] != 1:
        raise ValueError("Scales must start at zero and reach one.")
    if any(b <= a or v < u for (a, u), (b, v) in pairwise(anchors)):
        raise ValueError("Scale anchors must increase in order.")


def _stratum(package, name):
    values = package[name]
    if not isinstance(values, list) or not values or not all(map(_text, values)):
        raise ValueError(f"Declare the {name} covered by the pilot.")
    return set(values)


def validate_package(package):
    if (
        not _text(package["version"])
        or len(package["version"]) > 128
        or not _text(package["extraction_version"])
    ):
        raise ValueError("Supply a scoring version and extraction version.")
    date.fromisoformat(package["effective_on"])
    niches = _stratum(package, "niches")
    languages = _stratum(package, "regional_languages")
    fit = package["fit"]
    if set(fit) != set(LABELS) or not all(_number(v) and 0 <= v <= 1 for v in fit.values()):
        raise ValueError("Provide a normalized fit anchor for each human label.")
    if not fit["weak"] < fit["moderate"] < fit["strong"]:
        raise ValueError("Fit anchors must increase with strength.")
    _validate_anchors(package["count_anchors"], True)
    _validate_anchors(package["rate_anchors"], False)
    required = {
        "niche": niches,
        "language": languages,
        "format": {"Long-form", "Shorts"},
        "label": set(LABELS),
    }
    seen = {key: set() for key in required}
    for row in package["examples"]:
        if not all(_text(row[k]) for k in ("buyer", "problem", "activity", "video_id", *required)):
            raise ValueError(
                "Each example needs a dated video, buyer, problem, activity and reviewed label."
            )
        date.fromisoformat(row["published_on"])
        if (
            row["niche"] not in niches
            or row["format"] not in required["format"]
            or row["label"] not in LABELS
        ):
            raise ValueError("Reference example outside the declared rubric.")
        replay(package, row["label"], row["distinct"], row["rate_per_1000"])
        for key in seen:
            seen[key].add(row[key])
    missing = sorted(f"{key}={v}" for key, values in required.items() for v in values - seen[key])
    if missing:
        raise ValueError("Missing reference coverage: " + ", ".join(missing))


def _scale(value, anchors, transform):
    for (left, lower), (right, upper) in pairwise(anchors):
        if value <= right:
            fraction = (transform(value) - transform(left)) / (transform(right) - transform(left))
            return lower + fraction * (upper - lower)
    return anchors[-1][1]


def replay(package, label, distinct, rate):
    if type(distinct) is not int or distinct < 0 or not _number(rate) or rate < 0:
        raise ValueError("Expected a distinct count and a nonnegative observed rate.")
    count = _scale(distinct, package["count_anchors"], math.log1p)
    scaled_rate = _scale(rate, package["rate_anchors"], float)
    return {
        "fit": package["fit"][label],
        "scaled_count": count,
        "scaled_rate": scaled_rate,
        "intent": (count + scaled_rate) / 2,
    }
