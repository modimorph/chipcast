.PHONY: gate gate-build predict freeze settle report bench-modal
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

# Thin wrappers of the `chipcast` CLI, with the arguments of the plan (v2 S15; issue #33).
# `make -n <target> ...` prints the call without running it. Nothing here spends money unless
# you pass exactly YES_SPEND=1 to bench-modal; without it the launch stops after its checks.
CLI = uv run --frozen python -m chipcast.cli
SUITE ?= v0
PREDICTORS ?= spec_roofline
MODE ?= zero_shot

# make predict CHIP=h100_sxm SUITE=v0 PREDICTORS=spec_roofline,eff_transfer MODE=zero_shot
# (dry run: counts predictions, writes nothing)
predict:
	$(if $(CHIP),,$(error CHIP is required, for example CHIP=h100_sxm))
	$(if $(filter zero_shot,$(MODE)),,$(error MODE=$(MODE): only zero_shot predictions exist yet))
	$(CLI) predict --chip $(CHIP) --suite $(SUITE) --predictors $(PREDICTORS) $(if $(SOURCE_RUN),--source-run $(SOURCE_RUN))

# make freeze CHIP=h100_sxm SUITE=v0 PREDICTORS=...  (stamps the manifest and pushes to ledger)
freeze:
	$(if $(CHIP),,$(error CHIP is required, for example CHIP=h100_sxm))
	$(if $(filter zero_shot,$(MODE)),,$(error MODE=$(MODE): only zero_shot predictions exist yet))
	$(CLI) freeze --chip $(CHIP) --suite $(SUITE) --predictors $(PREDICTORS) $(if $(SOURCE_RUN),--source-run $(SOURCE_RUN))

# The `modal` client is not a project dependency: `uv run --with` supplies it for this one call
# (issue #2). The pin is `MODAL_CLIENT_PIN` in src/chipcast/runner_gate.py; a test keeps both equal.
MODAL_VERSION = 1.6.3

# make bench-modal CHIP=h100_sxm FREEZE_ID=<id> QUESTION="why this chip" [RUN_ID=<id>] [YES_SPEND=1]
bench-modal:
	$(if $(CHIP),,$(error CHIP is required, for example CHIP=h100_sxm))
	$(if $(FREEZE_ID),,$(error FREEZE_ID is required (the freeze to run)))
	$(if $(QUESTION),,$(error QUESTION is required (why this chip is needed; 4090 first)))
	uv run --frozen --with modal==$(MODAL_VERSION) python runners/modal_app.py --launch --chip $(CHIP) --freeze-id $(FREEZE_ID) --question "$(QUESTION)" $(if $(RUN_ID),--run-id $(RUN_ID)) $(if $(filter 1,$(YES_SPEND)),--yes-spend)

# make settle FREEZE_ID=<id> RUN_ID=<id>
settle:
	$(if $(FREEZE_ID),,$(error FREEZE_ID is required))
	$(if $(RUN_ID),,$(error RUN_ID is required))
	$(CLI) settle --freeze-id $(FREEZE_ID) --run-id $(RUN_ID)

# make report NAME=v0.1 TITLE="chipcast v0.1" [SUPPLY_LIMITED=b300]
report:
	$(if $(NAME),,$(error NAME is required))
	$(if $(TITLE),,$(error TITLE is required))
	$(CLI) report --name $(NAME) --title "$(TITLE)" $(if $(SUPPLY_LIMITED),--supply-limited $(SUPPLY_LIMITED))
