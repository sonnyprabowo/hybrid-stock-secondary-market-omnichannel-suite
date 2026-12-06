PYTHON ?= python3

.PHONY: fmt lint hygiene test verify sim plan deploy teardown

fmt:
	tofu fmt -recursive infra

lint:
	tofu fmt -check -recursive infra
	$(PYTHON) -X utf8 -B scripts/check_repo_hygiene.py --root . --json

hygiene:
	$(PYTHON) -X utf8 -B scripts/check_repo_hygiene.py --root . --json

test:
	$(PYTHON) -X utf8 -B -m unittest discover -s tests -v

verify:
	$(PYTHON) -X utf8 -B scripts/verify_repo.py --quick

sim:
	$(PYTHON) -X utf8 -B scripts/run_local_sim.py --mode quick --json

plan:
	bash scripts/lifecycle.sh preview --env dev --dry-run --json

deploy:
	bash scripts/lifecycle.sh create --env dev --dry-run --json

teardown:
	bash scripts/teardown.sh --env dev --dry-run
