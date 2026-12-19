UV ?= uv
FAMILY ?= keygen
LEVEL ?= 0
N ?= 3

.PHONY: image lint test test-full attacks validate view

image:
	docker build -f docker/keygen.Dockerfile -t rlvr-keygen:0.2 .

lint:
	$(UV) run ruff check .
	$(UV) run mypy src/rlvr_coding_env

test:
	$(UV) run pytest -q -m "not slow and not docker"

test-full:
	$(UV) run pytest -q

attacks:
	$(UV) run python qc/run_attacks.py
	$(UV) run python qc/run_attacks.py --level 2
	$(UV) run python qc/run_keygen_attacks.py
	$(UV) run python qc/run_decompile_attacks.py
	$(UV) run python qc/run_formats_attacks.py
	$(UV) run python qc/run_protocol_attacks.py

validate:
	$(UV) run vf-validate $(FAMILY) --runtime.type docker --taskset.level $(LEVEL) -n $(N)

view:
	$(UV) run python tools/view_transcripts.py outputs --open
