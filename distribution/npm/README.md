# LibreSBX

Run coding agents in hardware-isolated microVMs. In a Git project the guest works on a private copy. Committed changes come back as remote branches.

```sh
npm install -g libresbx
sbx doctor
sbx /bin/echo hello
```

For a one-off check, run `npx libresbx doctor`. To upgrade, run `npm install -g libresbx@latest`.

Use Node 22.15+ on the 22.x line or Node 24+, and leave optional dependencies enabled. The matching package includes Python and Microsandbox. There are no postinstall scripts. Requires Apple silicon macOS 14+, or Linux ARM64/x86-64 with glibc 2.28+ and accessible KVM. Git projects also need Git. Outside Git, the working directory is writable by the guest.

[Usage, isolation and installation](https://github.com/lirazsiri/libresbx)
