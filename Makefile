# The interpreter is chosen here, not on the command line: the project's virtual
# environment when there is one, else python3. `make check PYTHON=.venv/bin/python`
# still works, but an agent CLI that confines reads to its working directories
# resolves that argument before make runs, finds a link to an interpreter outside
# them, and stops for approval on every run. Plain `make check` names no path.
PYTHON ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)

.PHONY: test lint check

test:
	$(PYTHON) -m coverage run -m unittest discover -s tests -t .
	$(PYTHON) -m coverage report

# The CLI lints the skill it runs from, which here is the working tree. $(PYTHON) is
# deliberate: the lint runs under the interpreter the tests ran under (a venv, a CI
# matrix version), not the one the executable's shebang would find.
lint:
	@$(PYTHON) skills/autopilot/bin/autopilot playbook lint

check: test lint
