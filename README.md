# Sponsor Recommendation

Django scaffold for the YouTube creator-discovery pilot. The application lives in `src/sponsor_recommendation/` and its tests in `tests/`. The pilot backlog is tracked in [GitHub Issues](https://github.com/PraveenPandey987/Sponsor_recommendation/issues).

## Local setup

Use Python 3.12 or later. From the repository root, create and activate a virtual environment.

**Windows PowerShell**

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
```

**macOS or Linux**

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[dev]"
```

## Development commands

| Task | GNU Make | Python equivalent |
|---|---|---|
| Install development dependencies | `make install` | `python -m pip install -e ".[dev]"` |
| Lint | `make lint` | `python -m ruff check .` |
| Format | `make format` | `python -m ruff format .` |
| Verify formatting | `make format-check` | `python -m ruff format --check .` |
| Check Django configuration | `make django-check` | `python manage.py check` |
| Run tests | `make test` | `python -m pytest` |
| Start the local server | `make run` | `python manage.py runserver` |

Run `make check` for linting, formatting verification, Django checks and pytest together. The Makefile uses the active environment’s `python`. To select another interpreter, pass `PYTHON=/path/to/python`.

Open `http://127.0.0.1:8000/health/` to check the running application. It returns `{"status":"ok"}`. This is a process liveness check and requires no database or provider credentials. The included settings are for local development and tests. Pilot persistence and deployment settings belong to subsequent work.
