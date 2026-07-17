PREFIX   ?= $(HOME)/.local
MANDIR   ?= $(PREFIX)/share/man/man1

.PHONY: install uninstall test

install:
	pipx install .
	install -d $(MANDIR)
	install -m 644 sbx.1 $(MANDIR)/libresbx.1
	install -m 644 sbx.1 $(MANDIR)/sbx.1

uninstall:
	pipx uninstall libresbx
	rm -f $(MANDIR)/libresbx.1 $(MANDIR)/sbx.1

test:
	pytest tests/ -v
