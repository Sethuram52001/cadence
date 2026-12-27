PYTHON ?= $(if $(wildcard .venv/bin/python3),.venv/bin/python3,python3)
.PHONY: verify hygiene check-python test build

verify: hygiene test build

check-python:
	@$(PYTHON) -m cadence --help > /dev/null

test: check-python
	$(PYTHON) -m unittest discover
	@if command -v node >/dev/null; then node --test tests/iphone-auth.test.mjs; \
	elif test -n "$$CI"; then echo "Node.js required for iPhone simulations in CI"; exit 1; \
	else echo "Skipping iPhone simulations (Node.js unavailable)"; fi

build: check-python
	$(PYTHON) tools/build.py
	$(PYTHON) build/cadence.pyz --help > /dev/null

hygiene:
	@git diff --check HEAD
	@set -e; \
	tracked=$$(git ls-files --cached --ignored --exclude-per-directory=.gitignore); \
	if test -n "$$tracked"; then \
		printf 'Tracked files match repository ignore rules:\n%s\n' "$$tracked" >&2; \
		exit 1; \
	fi
	@for path in .agents/skills/example/SKILL.md .scratch/example/spec.md .env .env.local .cadence/history; do \
		git check-ignore -q --no-index "$$path" || { echo "Expected Git to ignore $$path" >&2; exit 1; }; \
	done
	@echo "Repository hygiene checks passed."
