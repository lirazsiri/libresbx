# Preserve the tested binaries, Python files and statically linked guest payloads.
%global __os_install_post %{nil}
%global debug_package %{nil}
%global _build_id_links none
Name: libresbx
Version: %{app_version}
Release: 1
Summary: Run coding agents in hardware-isolated microVMs
License: GPL-3.0-or-later
URL: https://github.com/lirazsiri/libresbx
AutoReqProv: no
Requires: glibc >= 2.28, git, ca-certificates

%description
Includes a private Python runtime and Microsandbox. Requires access to /dev/kvm.

%install
mkdir -p "%{buildroot}"
cp -a "%{payload}" "%{buildroot}/usr"

%files
/usr/lib/libresbx
/usr/bin/sbx
/usr/bin/libresbx
/usr/share/man/man1/sbx.1
/usr/share/man/man1/libresbx.1
