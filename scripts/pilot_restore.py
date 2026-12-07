"""Synthetic data builder and snapshot comparator for the disposable PostgreSQL drill."""

import argparse
import json
import os
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

AS_OF = datetime.fromisoformat("2026-07-15T00:00:00+05:30")


def seed(directory):
    from django.contrib.auth import get_user_model
    from django.test import Client, override_settings

    from contracts.e4.scenario import Pilot
    from sponsor_recommendation.pilot.models import Brief
    from sponsor_recommendation.pilot.review import correct

    if Brief.objects.exists() or get_user_model().objects.exists():
        raise ValueError("The rehearsal needs a fresh synthetic database.")
    with (
        patch(
            "django.utils.timezone.now",
            return_value=datetime.fromisoformat("2026-07-01T10:00:00+05:30"),
        ),
        override_settings(ALLOWED_HOSTS=["testserver"]),
    ):
        client = Client()
        p = Pilot(client, get_user_model(), directory)
        for i in range(3):
            candidate, inventory = p.candidate(f"rehearsal{i}", 2)
            if i == 0:
                inventory["uploads"][0]["placements"][0]["disclosure"] = (
                    "Verified Laptop X sponsorship"
                )
                correct(
                    candidate,
                    p.lead,
                    {"inventory": inventory, "reason": "Reviewer checked original wording."},
                )
                candidate.refresh_from_db()
            assert p.review(candidate, p.decision(candidate)).json()["status"] == "complete"
        delivery = p.deliver()
        assert delivery.status_code == 201 and p.deliver().status_code == 200
        client.force_login(p.owner)
        for slot in delivery.json()["slots"]:
            url = f"/api/slots/{slot['id']}/"
            assert (
                client.put(
                    url + "recognition/", {"response": "No"}, content_type="application/json"
                ).status_code
                == 200
            )
        with patch(
            "django.utils.timezone.now",
            return_value=datetime.fromisoformat("2026-07-14T12:00:00+05:30"),
        ):
            for slot in delivery.json()["slots"]:
                response = client.post(
                    f"/api/slots/{slot['id']}/outreach/",
                    {"sent_on": "2026-07-14", "channel": "email", "pricing_inquiry_sent": True},
                    content_type="application/json",
                    HTTP_IDEMPOTENCY_KEY=f"send-{slot['id']}",
                )
                assert response.status_code == 201
    reconcile()


def reconcile():
    from django.core.management import call_command

    with patch("django.utils.timezone.now", return_value=AS_OF):
        call_command("pilot_maintenance")


def snapshot():
    from django.core.serializers.json import DjangoJSONEncoder

    from sponsor_recommendation.pilot.models import CardReview, Delivery, Outreach, Slot
    from sponsor_recommendation.pilot.reporting import pilot_report

    values = {
        "deliveries": list(
            Delivery.objects.order_by("pk").values(
                "id", "profile__version", "delivered_at", "followup_closed_at"
            )
        ),
        "slots": list(
            Slot.objects.order_by("pk").values(
                "id", "bucket", "rank", "recognition", "channel_id", "review_id"
            )
        ),
        "corrections": list(
            CardReview.objects.filter(status="corrected")
            .order_by("pk")
            .values("id", "assessment_id", "decision", "reason")
        ),
        "outreach": list(
            Outreach.objects.order_by("pk").values("id", "slot_id", "sent_on", "channel")
        ),
        "report": pilot_report(AS_OF),
    }
    return json.loads(json.dumps(values, cls=DjangoJSONEncoder))


def check_snapshot(before, after):
    differing = [
        key for key in sorted(before.keys() | after.keys()) if before.get(key) != after.get(key)
    ]
    if differing:
        raise ValueError("Restore mismatch in " + ", ".join(differing))
    if (
        len(after["slots"]) != 3
        or not after["corrections"]
        or not after["deliveries"][0]["followup_closed_at"]
        or after["report"]["true_requests"] != 3
        or after["report"]["result"] != "pass"
    ):
        raise ValueError("Incomplete rehearsal outcome")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["seed", "restore-check"])
    parser.add_argument("reference", type=Path)
    args = parser.parse_args()
    expected = {"seed": "e7_drill_source", "restore-check": "e7_drill_restored"}[args.operation]
    if os.getenv("PGDATABASE") != expected:
        parser.error(f"Use the disposable PostgreSQL database {expected}.")
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "sponsor_recommendation.settings")
    import django

    django.setup()
    if args.operation == "seed":
        with TemporaryDirectory() as temp:
            seed(Path(temp))
        args.reference.write_text(
            json.dumps(snapshot(), indent=2, ensure_ascii=False), encoding="utf8"
        )
    else:
        reconcile()
        check_snapshot(json.loads(args.reference.read_text(encoding="utf8")), snapshot())
        print(
            "Restore matched the original slots, ranks, scoring profile, review history, outreach and pilot report."
        )


if __name__ == "__main__":
    main()
