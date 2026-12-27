"""Prepare an approved brief's private reference queue or inspect aggregate gaps."""

import json
from collections import Counter

from django.core.management.base import BaseCommand, CommandError
from django.urls import reverse

from ...evidence import SourceError, allowed, permitted_refs
from ...models import Brief
from ...readiness import LABELS
from ...reference_review import FORMATS, _rows, prepare, usable


class Command(BaseCommand):
    help = "Queue original YouTube examples for staff review and show local coverage."

    def add_arguments(self, parser):
        parser.add_argument("brief_id", type=int)
        parser.add_argument("--add", action="append", default=[], metavar="TASK:SOURCE_ID:SELECTOR")

    def handle(self, *args, **options):
        try:
            brief = Brief.objects.get(pk=options["brief_id"], approved=True)
            selections = []
            for raw in options["add"]:
                task, pk, selector = raw.split(":", 2)
                selections.append((task, int(pk), selector))
            if selections:
                prepare(brief, selections)
            examples = [
                r for r in _rows(brief) if usable(r, brief, ("derive", "extract", "display"))
            ]
            saved = [r for r in examples if r.recorded_at]
            candidates = brief.candidates.filter(
                assessment__result__bucket__in=[1, 2]
            ).select_related("assessment")
            qualified = sum(
                bool(c.assessment.result.get("source_refs"))
                and all(
                    permitted_refs(c.assessment.result["source_refs"], u)
                    for u in ("derive", "export")
                )
                for c in candidates
            )
            return json.dumps(
                {
                    "review_path": reverse("reference-review", args=[brief.pk]),
                    "pending": len(examples) - len(saved),
                    "reviewed": len(saved),
                    "examples": Counter(r.task for r in examples),
                    "missing_formats": sorted(set(FORMATS) - {r.format for r in saved}),
                    "missing_labels": {
                        task: sorted(labels - {r.truth for r in saved if r.task == task})
                        for task, labels in LABELS.items()
                    },
                    "languages": sorted({r.language for r in saved}),
                    "code_switching_reviewed": any(r.code_switching for r in saved),
                    "export_permitted": bool(examples)
                    and allowed("gemini", "export")
                    and all(usable(r, brief, ("extract", "derive", "export")) for r in examples),
                    "qualified_creators": qualified,
                    "first_expiry": min(
                        (
                            min(r.source.expires_at, r.video.expires_at).isoformat()
                            for r in examples
                        ),
                        default=None,
                    ),
                },
                sort_keys=True,
            )
        except (ValueError, Brief.DoesNotExist, SourceError) as exc:
            raise CommandError(f"Cannot prepare pilot examples: {exc}") from None
