# LibreSBX 1.2.2

LibreSBX now stops a sandbox after the last command or session exits, freeing its memory. The next run starts the same sandbox with your work intact.

Use `sbx --keepalive opencode` to leave it running for one launch, or `sbx --keepalive --save` to make that the project default. Existing `keepalive` settings still apply. Use `--autostop` to override them for a single run.

The Windows installer is now tested on a clean Windows system after each release, including automatic installation of Git when it is missing.

[Changes since 1.2.1](https://github.com/lirazsiri/libresbx/compare/v1.2.1...v1.2.2) · [Installation and verification](https://github.com/lirazsiri/libresbx/blob/v1.2.2/docs/installation.md)
