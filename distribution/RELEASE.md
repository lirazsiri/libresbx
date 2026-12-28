# LibreSBX 1.2.1

Install LibreSBX on Windows from regular PowerShell. The installer and `sbx update` now fetch the tested Windows wheel from the GitHub release and check its SHA-256 digest. Windows, Linux and macOS publish to PyPI independently.

Run `sbx --version` to check the installed LibreSBX version. OpenCode can start without an API key when you have no configured model or local Ollama models.

New agent sandboxes default to at most 2 GiB. Windows also accounts for memory already reserved by running VMs. Existing sandboxes keep their size. LibreSBX refreshes host Git refs after image preparation so the first guest checkout includes recent commits.

[Changes since 1.2.0](https://github.com/lirazsiri/libresbx/compare/v1.2.0...v1.2.1) · [Installation and verification](https://github.com/lirazsiri/libresbx/blob/v1.2.1/docs/installation.md)
