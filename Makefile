PYTHON ?= python3

.PHONY: test scan sim preview teardown

test:
	$(PYTHON) -X utf8 -B -m unittest discover -s tests -v

scan:
	$(PYTHON) -X utf8 -B scripts/cleanroom_scan.py --root . --json

sim:
	$(PYTHON) -X utf8 -B scripts/run_local_sim.py --mode quick --json

preview:
	bash scripts/lifecycle.sh preview --env dev --dry-run --json

teardown:
	bash scripts/teardown.sh --env dev --dry-run
