# LibreSBX 1.1.0

Install the CLI and its private Microsandbox runtime in one step with
`uv tool install libresbx` or `pipx install libresbx`. For a quick
check, run `uvx libresbx doctor`. Use Git for Git projects.

- Python wheels and self-contained archives support Apple silicon macOS 14+
  and glibc 2.28+ Linux on x86-64 and ARM64. Linux needs access to /dev/kvm.
- Debian and RPM packages install both commands and their manual pages.
- The package manager owns upgrades. The shell installer's `sbx update`
  remains available for standalone installations.
- The Codex template trusts the isolated project copy, avoiding the extra
  folder confirmation for that copy.

[Installation and verification](https://github.com/lirazsiri/libresbx/blob/v1.1.0/docs/installation.md)
