{
  description = "LibreSBX command-line tools for Linux";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/1fbe61b5b2777efca71359c92e61e1a638760997";

  outputs = { self, nixpkgs }: {
    packages = nixpkgs.lib.genAttrs [ "aarch64-linux" "x86_64-linux" ] (system: rec {
      libresbx = import ./. { pkgs = nixpkgs.legacyPackages.${system}; };
      default = libresbx;
    });

    nixosModules.default = import ./nixos.nix;
  };
}
