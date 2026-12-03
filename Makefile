PY ?= python

.PHONY: install test lint format live feeds build clean

install:
	$(PY) -m pip install -e ".[all,dev]"

test:
	$(PY) -m pytest

lint:
	$(PY) -m ruff check src tests
	$(PY) -m ruff format --check src tests
	$(PY) -m mypy src

format:
	$(PY) -m ruff format src tests
	$(PY) -m ruff check --fix src tests

live:
	PAPERBRIEF_LIVE=1 $(PY) -m pytest -m live -s

feeds:
	$(PY) -m paperbrief sources check

build:
	$(PY) -m build

clean:
	rm -rf dist build .pytest_cache .mypy_cache .ruff_cache src/*.egg-info
