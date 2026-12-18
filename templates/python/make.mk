setup:
	uv sync

build:
	uv sync
	uv run ruff check .

run:
	uv run {{kebab}}

test:
	uv run pytest

fmt:
	uv run ruff format .
	uv run ruff check --fix .

clean:
	$(call rm_rf,dist build .pytest_cache .ruff_cache)
