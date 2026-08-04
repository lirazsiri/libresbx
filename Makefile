PREFIX   ?= $(HOME)/.local
MANDIR   ?= $(PREFIX)/share/man/man1
TEST_VENV ?= .venv

.PHONY: install install-cli install-man uninstall test

install: install-cli install-man

install-cli:
	pipx install --force .

install-man:
	install -d $(MANDIR)
	install -m 644 sbx.1 $(MANDIR)/libresbx.1
	install -m 644 sbx.1 $(MANDIR)/sbx.1

uninstall:
	pipx uninstall libresbx
	rm -f $(MANDIR)/libresbx.1 $(MANDIR)/sbx.1

$(TEST_VENV)/.test-dependencies: pyproject.toml setup.py
	python3 -m venv $(TEST_VENV)
	$(TEST_VENV)/bin/python -m pip install --disable-pip-version-check --upgrade '.[test]'
	touch $(TEST_VENV)/.test-dependencies

test: $(TEST_VENV)/.test-dependencies
	PYTHONPATH=$(CURDIR)/src $(TEST_VENV)/bin/python -m pytest tests/ -q -ra
