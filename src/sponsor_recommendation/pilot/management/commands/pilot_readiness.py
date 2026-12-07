import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from ...evidence import SourceError
from ...gemini import ExtractionError
from ...readiness import evaluate, freeze, live_sample, prepared_inputs, replay_release


class Command(BaseCommand):
    help = "Collect, replay and release a source-permitted, human-reviewed Gemini pilot sample."

    def add_arguments(self, parser):
        parser.add_argument("operation", choices=("sample", "replay", "freeze"))
        parser.add_argument("manifest")
        parser.add_argument(
            "--recording",
            required=True,
            help="Local signed recording path. Sample creates a new file.",
        )

    def handle(self, *args, **options):
        try:
            manifest = json.loads(Path(options["manifest"]).read_text(encoding="utf-8-sig"))
            inputs = prepared_inputs(manifest)
            path = Path(options["recording"])
            if options["operation"] == "sample":
                if path.exists():
                    raise ValueError("Recording already exists. Replay it or choose a new path.")
                recording = live_sample(manifest, inputs)
                with path.open("x", encoding="utf-8") as stream:
                    json.dump(recording, stream, ensure_ascii=False, indent=2)
                return json.dumps(
                    {
                        "ready": False,
                        "samples": len(recording["results"]),
                        "model": recording["model"],
                    }
                )
            report = evaluate(manifest, inputs, json.loads(path.read_text(encoding="utf-8-sig")))
            if options["operation"] == "freeze":
                report = freeze(manifest, report)
            else:
                report = replay_release(manifest, report)
            return json.dumps(report, ensure_ascii=False, sort_keys=True)
        except (KeyError, TypeError, ValueError, OSError, SourceError, ExtractionError) as exc:
            raise CommandError(f"Pilot readiness unavailable: {exc}") from None
