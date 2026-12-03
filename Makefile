PYTHON ?= python3

.PHONY: test lint check

test:
	$(PYTHON) -m coverage run -m unittest discover -s tests -t .
	$(PYTHON) -m coverage report

# The CLI prefers the skill clone in the Autopilot Home; /dev/null can hold none,
# so this lints the working tree. $(PYTHON) is deliberate here: the lint runs under
# the interpreter the tests ran under (a venv, a CI matrix version), not the one
# the executable's shebang would find.
lint:
	@AUTOPILOT_HOME=/dev/null $(PYTHON) skills/autopilot/bin/autopilot playbook lint

check: test lint
