PYTHON ?= python
.DEFAULT_GOAL := check

.PHONY: install lint format format-check test django-check check run

install:
	"$(PYTHON)" -m pip install -e ".[dev]"

lint:
	"$(PYTHON)" -m ruff check .

format:
	"$(PYTHON)" -m ruff format .

format-check:
	"$(PYTHON)" -m ruff format --check .

test:
	"$(PYTHON)" -m pytest

django-check:
	"$(PYTHON)" manage.py check

check: lint format-check django-check test

run:
	"$(PYTHON)" manage.py runserver
