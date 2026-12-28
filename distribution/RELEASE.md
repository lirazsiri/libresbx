# LibreSBX 1.2.0

LibreSBX now runs on Windows x64. Install it from a regular PowerShell window. The installer sets up uv, Python and Microsandbox for your account and finds Git even when it is outside PATH. If Git is missing, the installer adds a private copy.

If Windows Hypervisor Platform is off, the installer requests administrator approval to enable it. Restart when prompted, then run `sbx doctor` and start a sandbox in regular PowerShell.

Windows supports isolated Git workspaces, detachable terminals, clipboard transfers, port forwarding and synchronization hooks. Run `sbx . /bin/bash` to open a shell in the current project's sandbox.

OpenCode can now select a free model without an API key when no model is configured and no local Ollama model is available.

This release also preserves the template command when reconnecting to a sandbox and supports the new npm 12 response format when caching Linux agent binaries.

[Changes since 1.1.2](https://github.com/lirazsiri/libresbx/compare/v1.1.2...v1.2.0) · [Installation and verification](https://github.com/lirazsiri/libresbx/blob/v1.2.0/docs/installation.md)
