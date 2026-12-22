# LibreSBX 1.1.1

Upgrade to pick up Microsandbox 0.7.16. It fixes a
[DNS leak affecting local hostnames](https://github.com/superradcompany/microsandbox/security/advisories/GHSA-8pc9-8q9c-q89w).
Recreate existing sandboxes to run them with the new runtime. Save any
work you need from the guest first.

This release also checks writable mounts and credentials before connecting
to a sandbox and hardens Git synchronization and terminal output.

Use your package manager to update, for example `uv tool upgrade libresbx`
or `pipx upgrade libresbx`. For standalone installations use `sbx update`.

[Installation and verification](https://github.com/lirazsiri/libresbx/blob/v1.1.1/docs/installation.md)
