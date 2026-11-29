# Repo-root gates. Each registered unit (scripts/make/units.json) keeps its own
# Makefile; this file only decides which of them need to run.
#
#   make check          affected units' `make check`, skipping same-tree passes
#   make quality-gates  affected units' `make quality-gates`; reuses a `check`
#                       pass when the unit's quality-gates is just check
#
# Knobs: MAKE_FULL=1 (all units), MAKE_BASE=<ref> (default origin/main),
# MAKE_NO_CACHE=1 (ignore pass markers), MAKE_SKIP=<unit,...> (explicit skip).
# main, release/* and MAKE_FULL (1/true/yes/on) run every unit and never read
# pass markers. The pass-cache key and fail-closed rules: scripts/make/README.md.

PYTHON ?= python3
GATE := PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/make/gate.py

.PHONY: check quality-gates install clean build publish

check:
	@$(GATE) run --target check

quality-gates:
	@$(GATE) run --target quality-gates

install:
	@echo "Install per unit: make -C <unit dir> install"

clean:
	rm -rf .cache/pass

build: check
	@echo "Source-only repository; units build from their own directories"

publish:
	@echo "Publish through a reviewed repository merge"
