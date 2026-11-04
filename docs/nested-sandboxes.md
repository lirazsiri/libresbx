# Nested sandboxes

Use `sbx --nested` to allow a sandbox to launch a second hardware-isolated VM.
The outer host needs Microsandbox 0.7.13 or newer and nested virtualization
support. The guest needs Linux Microsandbox, LibreSBX, Git, and permission to
open `/dev/kvm`. The flag enables virtualization; it does not install tools.

Nesting is opt-in and invocation-only (`--save` is rejected). A nested request
has a separate reuse identity from an ordinary sandbox. Unsupported hardware
fails at creation rather than silently running without virtualization.

One level was verified on an Apple M5 running macOS 27 with Microsandbox
0.7.13: macOS → Linux → Linux. Enabling nesting again in the second Linux VM
was rejected by the runtime. Arbitrary depth is not supported by this setup.
Exposing KVM adds a guest kernel interface and allows inner VM allocation;
there is no performance guarantee. Budget memory for both Linux levels.

## Prepare a development guest on Apple Silicon

The following recipe uses the current checkout's Python sources and the
upstream Linux ARM64 runtime. Review and approve the upstream binary's source
according to your installation policy before using it. No downloaded installer
script is needed. The archive's checksum is the digest published for the
[immutable 0.7.13 release](https://github.com/superradcompany/microsandbox/releases/tag/v0.7.13).

From the LibreSBX checkout, choose a permanent directory for the inputs:

```sh
nested_assets="$HOME/.local/share/libresbx/nested-dev"
mkdir -p "$nested_assets"
nested_source="$(pwd -P)/src"
curl -fL https://github.com/superradcompany/microsandbox/releases/download/v0.7.13/microsandbox-linux-aarch64.tar.gz -o "$nested_assets/msb.tar.gz"
echo "bd95fbc51954c2c20077c782262157bf5aed17b3717c5d4494d9d34035f3432c  $nested_assets/msb.tar.gz" | shasum -a 256 -c -
```

Stop if checksum verification fails. Create a guest command and template:

```sh
cat > "$nested_assets/sbx" <<'SH'
#!/bin/sh
export PYTHONPATH=/opt/libresbx/src
exec python3 -m libresbx.cli "$@"
SH
chmod +x "$nested_assets/sbx"
cat > "$nested_assets/template" <<EOF_TEMPLATE
FROM node:22-bookworm
COPY "$nested_assets/msb.tar.gz" /tmp/msb.tar.gz
COPY "$nested_source" /opt/libresbx/src
COPY "$nested_assets/sbx" /usr/local/bin/sbx
RUN mkdir -p /opt/msb/bin /opt/msb/lib && tar xzf /tmp/msb.tar.gz -C /opt/msb/bin msb && tar xzf /tmp/msb.tar.gz -C /opt/msb/lib libkrunfw.so.5.6.1 && ln -sf libkrunfw.so.5.6.1 /opt/msb/lib/libkrunfw.so.5 && ln -sf /opt/msb/bin/msb /usr/local/bin/msb
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*
RUN python3 -c "import site,pathlib; p=pathlib.Path(site.getsitepackages()[0]); p.mkdir(parents=True,exist_ok=True); (p/'libresbx-dev.pth').write_text('/opt/libresbx/src')"
CMD ["/bin/bash"]
EOF_TEMPLATE
sbx --nested --memory 6G --cpus 4 -t "$nested_assets/template"
```

This template runs as guest root, which can access `/dev/kvm`. For a non-root
image, grant only the intended guest user access to that device. Do not bind
host runtime sockets or directories to make nesting work.

Inside the outer sandbox:

```sh
mkdir -p /tmp/inner-project
cd /tmp/inner-project
sbx -t python:3.12-slim-bookworm run -- uname -a
sbx ls
```

Use the printed inner sandbox name with `sbx exec NAME -- COMMAND`, `sbx stop
NAME`, and `sbx rm NAME`. `sbx exec` restarts a stopped VM. Inner VM files and
state belong to the outer guest, so removing the outer VM removes them too.
Stopping the outer VM interrupts inner workloads; restart inner VMs explicitly
when returning. Template preparation copies source once; use `--refresh` when
intentionally updating the guest tools after editing the host source.
