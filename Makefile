.PHONY: gate gate-build
# Base of the diff for the diff gates (protected paths, diff budget, attribution, secrets).
BASE ?= origin/main
GATE_FLAGS ?=

# `make gate` is strict: a commit that edits a protected path fails it.
# Build phase (the owner, 17 Nov 2026): `make gate-build` adds --build-phase, which turns protected-path,
# diff-budget and similar findings into "ALLOWED (build phase)" lines while the tag v0.1.0 is absent
# on origin. It has no effect once the tag exists. See DECISIONS.md "S10 build-phase behavior".
gate:
	uv run --frozen ruff check .
	uv run --frozen ruff format --check .
	uv run --frozen pytest -q
	uv run --frozen python gates/run_gates.py --base $(BASE) $(GATE_FLAGS)

gate-build:
	$(MAKE) gate GATE_FLAGS=--build-phase
