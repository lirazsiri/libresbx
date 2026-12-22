# LibreSBX 1.1.2

`sbx --vnc codex` and `sbx --vnc claude` now use the regular public agent images. You no longer need access to a private registry or a separate VNC image.

Only sandboxes created with VNC download Chrome and the desktop from Google and Ubuntu. On ARM64 the first setup downloaded about 300 MB of packages and used about 1 GB of guest disk space. Restarts reuse the installation. LibreSBX checks that noVNC and Chrome DevTools are ready before printing the takeover link.

Open the printed link to control the agent's Chrome window. Keep the passwordless viewer on localhost. One VNC sandbox can use port 6901 at a time.

This release also builds the bundled Linux dtach helpers from source. Upgrade with your package manager or use `sbx update` for standalone installations.

[Changes since 1.1.1](https://github.com/lirazsiri/libresbx/compare/v1.1.1...v1.1.2) · [Installation and verification](https://github.com/lirazsiri/libresbx/blob/v1.1.2/docs/installation.md)
