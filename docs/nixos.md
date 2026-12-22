# LibreSBX on NixOS

Choose one installation method. Each includes Python, Git and Microsandbox.
No checkout, separate downloads or `nix-ld` setup are needed.

## Install for your account

With flakes enabled, run this command.

```sh
nix profile add github:lirazsiri/libresbx
```

If flakes are disabled, enable them for this command only.

```sh
nix --extra-experimental-features 'nix-command flakes' profile add github:lirazsiri/libresbx
```

To try LibreSBX first, run `nix run github:lirazsiri/libresbx -- diagnose`.

**Existing legacy profiles.** If you use `nix-env` with a Nixpkgs channel,
keep using it for that profile. Switching profile formats can prevent further
`nix-env` updates. Install with
`nix-env -if https://github.com/lirazsiri/libresbx/archive/main.tar.gz`.

## Install declaratively

In `configuration.nix`, add the module to your existing imports and enable it.

```nix
imports = [
  (builtins.fetchTarball "https://github.com/lirazsiri/libresbx/archive/main.tar.gz"
    + "/nixos.nix")
];
programs.libresbx.enable = true;
```

For a reproducible configuration, replace `main` in the URL with a commit ID.
The module builds with your system's Nixpkgs.

If your system uses flakes, add this input to `flake.nix`.

```nix
inputs.libresbx.url = "github:lirazsiri/libresbx";
```

Include `libresbx` in your `outputs` arguments and add these entries to the
`modules` list in `nixpkgs.lib.nixosSystem`.

```nix
libresbx.nixosModules.default
{ programs.libresbx.enable = true; }
```

Apply the configuration with `sudo nixos-rebuild switch`.

## Run a sandbox

```sh
sbx diagnose
sbx /bin/echo hello
```

ARM64 and AMD64 Linux hosts need read/write access to `/dev/kvm`. Inside a VM,
enable nested virtualization. If access is denied, add `"kvm"` to your user's
`extraGroups`, rebuild and sign out and back in.

## Update

Nix manages LibreSBX and Microsandbox together. Run `nix profile upgrade libresbx`
for a flake profile. For a system flake, run `nix flake update libresbx` and
rebuild. For a tarball, update the revision if pinned, then rebuild or repeat
the `nix-env` command.
