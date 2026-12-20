.PHONY: test lint image chart tf demo-up demo-release demo-bad demo-down

VENV ?= .venv
PYTHON ?= python3

$(VENV):
	$(PYTHON) -m venv $(VENV) && $(VENV)/bin/pip install -q -r app/requirements-dev.txt

lint: $(VENV)
	cd app && ../$(VENV)/bin/ruff check . && ../$(VENV)/bin/ruff format --check .

test: $(VENV)
	cd app && ../$(VENV)/bin/pytest -q

image:
	docker build -t ai-pulse:dev app

chart:
	for e in staging prod local; do helm lint deploy/charts/ai-pulse -f deploy/envs/$$e/values.yaml; done

tf:
	terraform fmt -check -recursive terraform
	for d in terraform/bootstrap terraform/envs/prod; do terraform -chdir=$$d init -backend=false -input=false >/dev/null && terraform -chdir=$$d validate; done

demo-up:      ; ./local/demo.sh up
demo-release: ; ./local/demo.sh release
demo-bad:     ; ./local/demo.sh bad
demo-down:    ; ./local/demo.sh down
