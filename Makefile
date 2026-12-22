PYTHON ?= python3
PREFIX   ?= $(HOME)/.local
MANDIR   ?= $(PREFIX)/share/man/man1
TEST_VENV ?= .venv
TEST_REQUIREMENTS ?= requirements-test.txt
TEST_STAMP := $(TEST_VENV)/.test-environment
TEST_INPUTS := pyproject.toml setup.py $(TEST_REQUIREMENTS)

.PHONY: install install-cli install-man uninstall test-bootstrap test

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

test-bootstrap:
	$(PYTHON) -m venv $(TEST_VENV)
	$(TEST_VENV)/bin/python -m pip install --disable-pip-version-check --requirement $(TEST_REQUIREMENTS)
	$(TEST_VENV)/bin/python -m pip install --disable-pip-version-check --no-build-isolation --no-deps --editable .
	@temporary=$(TEST_STAMP).tmp; \
	{ $(PYTHON) -c 'import os, sys; print(os.path.realpath(sys.executable), sys.version, sys.implementation.cache_tag)'; \
	  $(TEST_VENV)/bin/python -c 'import os, sys; print(os.path.realpath(sys.executable), sys.version, sys.implementation.cache_tag)'; \
	  $(TEST_VENV)/bin/python -c 'import hashlib, pathlib, sys; [print(hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest(), p) for p in sys.argv[1:]]' $(TEST_INPUTS); } > "$$temporary"; \
	mv "$$temporary" $(TEST_STAMP)

test:
	@test -x $(TEST_VENV)/bin/python -a -f $(TEST_STAMP) || { \
		echo "Test environment is missing; run 'make test-bootstrap'." >&2; \
		exit 2; \
	}
	@expected=$$({ \
		$(PYTHON) -c 'import os, sys; print(os.path.realpath(sys.executable), sys.version, sys.implementation.cache_tag)'; \
		$(TEST_VENV)/bin/python -c 'import os, sys; print(os.path.realpath(sys.executable), sys.version, sys.implementation.cache_tag)'; \
		$(TEST_VENV)/bin/python -c 'import hashlib, pathlib, sys; [print(hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest(), p) for p in sys.argv[1:]]' $(TEST_INPUTS); \
	}); \
	actual=$$(cat $(TEST_STAMP)); \
	test "$$actual" = "$$expected" || { \
		echo "Test environment is stale; run 'make test-bootstrap'." >&2; \
		exit 2; \
	}
	PYTHONPATH=$(CURDIR)/src $(TEST_VENV)/bin/python -m pytest tests/ -q -ra

.PHONY: release
release:
	$(PYTHON) distribution/maintain.py "$(VERSION)"
	$(MAKE) apt

.PHONY: apt
apt:
	$(PYTHON) distribution/apt.py --publish "$(VERSION)"

.PHONY: ppa
ppa:
	$(PYTHON) distribution/ubuntu.py "$(VERSION)" --upload
