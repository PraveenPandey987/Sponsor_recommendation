import json
import os
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from ...gemini import DEFAULT_MODEL, ExtractionError, GeminiFlash
from ...product_profiles import propose
from ...retrieval import evaluate


class Command(BaseCommand):
    help = "Generate an editable seller profile or replay a versioned retrieval experiment."

    def add_arguments(self, parser):
        modes = parser.add_subparsers(dest="mode", required=True)
        draft = modes.add_parser("draft")
        draft.add_argument("input")
        draft.add_argument("--gemini", action="store_true", help="Use configured Gemini Flash.")
        replay = modes.add_parser("replay")
        replay.add_argument("input")
        replay.add_argument("--scales", required=True)

    def handle(self, *args, **options):
        try:
            payload = json.loads(Path(options["input"]).read_text(encoding="utf-8-sig"))
            if options["mode"] == "draft":
                flash = (
                    GeminiFlash(
                        os.getenv("GEMINI_API_KEY"), os.getenv("GEMINI_MODEL") or DEFAULT_MODEL
                    )
                    if options.get("gemini")
                    else None
                )
                result = propose(payload, flash=flash)
            else:
                scales = json.loads(Path(options["scales"]).read_text(encoding="utf-8-sig"))
                result = evaluate(payload, scales)
        except (KeyError, TypeError, OSError, ValueError, ExtractionError) as exc:
            raise CommandError(str(exc)) from exc
        return json.dumps(result, indent=2, ensure_ascii=True)
