.PHONY: run install test

run:
	uv run python -m picomail

install:
	uv sync --extra dev

test:
	uv run pytest
