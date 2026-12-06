import json
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from sponsor_recommendation.pilot.calibration import replay, validate_package
from sponsor_recommendation.pilot.models import ScoringProfile


@pytest.fixture
def package():
    return json.loads((Path(__file__).parents[1] / "contracts/e3/fixture_profile.json").read_text())


def test_declared_reference_strata(package):
    validate_package(package)
    package["niches"] = ["ergonomics"]
    package["examples"][1]["niche"] = "ergonomics"
    validate_package(package)
    package["examples"][1]["format"] = "Long-form"
    with pytest.raises(ValueError, match="Shorts"):
        validate_package(package)


@pytest.mark.parametrize(
    "field", ["buyer", "problem", "activity", "published_on", "video_id", "label"]
)
def test_reference_requires_reviewed_dated_evidence(package, field):
    package["examples"][0][field] = ""
    with pytest.raises(ValueError):
        validate_package(package)


@pytest.mark.django_db
def test_freeze_replay_and_reject_edits(package, tmp_path):
    path = tmp_path / "package.json"
    path.write_text(json.dumps(package))
    call_command("scoring_profile", "draft", str(path))
    with pytest.raises(ValueError, match="frozen"):
        ScoringProfile.for_ranking(package["version"])
    call_command("scoring_profile", "freeze", str(path))
    call_command("scoring_profile", "freeze", str(path))
    for _ in range(2):
        profile = ScoringProfile.for_ranking(package["version"])
        result = replay(profile.package, "strong", 5, 0.8)
        assert result == pytest.approx(
            {"fit": 0.8, "scaled_count": 0.4, "scaled_rate": 0.8, "intent": 0.6}
        )
        assert profile.version == "fixture-v1"
    package["rate_anchors"][-1][0] = 2
    path.write_text(json.dumps(package))
    for operation in ("draft", "freeze"):
        with pytest.raises(CommandError, match="frozen"):
            call_command("scoring_profile", operation, str(path))
    assert ScoringProfile.for_ranking(package["version"]).package["rate_anchors"][-1] == [1, 1]


def test_interpolate_count_in_log_space_and_cap_scales(package):
    # log1p(11) sits between the anchors for 5 and 35 distinct commenters.
    import math

    expected = 0.4 + 0.4 * math.log(12 / 6) / math.log(36 / 6)
    assert replay(package, "weak", 11, 3)["scaled_count"] == pytest.approx(expected)
    assert replay(package, "weak", 1000, 3)["intent"] == 1


@pytest.mark.parametrize(
    "field,value",
    [
        ("rate_anchors", [[0, 0], [0, 1]]),
        ("count_anchors", [[0, 0], [1, -1]]),
        ("regional_languages", []),
        ("fit", {"weak": 1, "moderate": 0, "strong": 0}),
    ],
)
def test_invalid_profile_rejected(package, field, value):
    package[field] = value
    with pytest.raises(ValueError):
        validate_package(package)
