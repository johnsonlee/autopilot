PYTHON ?= python3

.PHONY: test lint check

test:
	$(PYTHON) -m coverage run -m unittest discover -s tests -t .
	$(PYTHON) -m coverage report

lint:
	$(PYTHON) skills/autopilot/bin/autopilot playbook lint

check: test lint
