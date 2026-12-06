from datetime import date, timedelta

import pytest


def inventory(views, fmt="Long-form"):
    return [
        {
            "video_id": f"{fmt}{i}",
            "published_on": (date(2026, 6, 30) - timedelta(days=i)).isoformat(),
            "format": fmt,
            "views": v,
        }
        for i, v in enumerate(views)
    ]


@pytest.mark.parametrize(
    "values,median,reason",
    [
        ([1000] * 5, 1000, None),
        ([999] * 5, 999, "low_median_views"),
        ([20000] * 4, 20000, "too_few_uploads"),
        ([1, 2, 3, 4, 999, 1001, 2000, 3000, 4000, 5000, 1000000], 1000, None),
        ([1000] * 4 + [None], None, "unknown_views"),
    ],
)
def test_reach_from_latest_format_specific_uploads(values, median, reason):
    from sponsor_recommendation.pilot.qualification import format_reach

    uploads = inventory(values)
    result = format_reach(uploads, "Long-form")["Long-form"]
    assert result["median_views"] == median
    assert result["count"] == min(len(values), 10)
    assert result["reason"] == reason and result["qualified"] == (reason is None)


@pytest.mark.django_db
def test_either_formats_use_full_inventory_within_effective_window(assess_inventory):
    videos = inventory([1200] * 8) + inventory([40000], "Shorts")
    # More than 50 older in-window uploads, outside both requested formats.
    videos += [
        {"video_id": f"x{i}", "published_on": "2026-02-02", "format": "unknown"} for i in range(55)
    ]
    videos += [
        {"video_id": "future", "published_on": "2026-07-01", "format": "Shorts", "views": 10}
    ]
    result = assess_inventory(videos)
    assert len(result["sample"]["ids"]) == 50
    long, short = result["reach"]["Long-form"], result["reach"]["Shorts"]
    assert (long["count"], long["median_views"], long["qualified"]) == (8, 1200, True)
    assert (short["count"], short["median_views"], short["qualified"]) == (1, 40000, False)
