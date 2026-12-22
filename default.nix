{ pkgs ? import <nixpkgs> { } }:

let
  inherit (pkgs) lib stdenv;
  project = (builtins.fromTOML (builtins.readFile ./pyproject.toml)).project;
  hashes = {
    aarch64-linux = "32df073f60645ba4be28b10beac30b47b6ea2d1511d42064efc9a49cdf7ead6d";
    x86_64-linux = "7a7b6914f58bc0806585b128ce99b26088b2572a42be87531ef4424281b42572";
  };

  microsandbox = stdenv.mkDerivation rec {
    pname = "microsandbox";
    version = "0.8.7";
    src = pkgs.fetchurl {
      url = "https://github.com/superradcompany/microsandbox/releases/download/v${version}/microsandbox-linux-${stdenv.hostPlatform.uname.processor}.tar.gz";
      sha256 = hashes.${stdenv.hostPlatform.system};
    };
    sourceRoot = ".";
    nativeBuildInputs = [ pkgs.autoPatchelfHook ];
    buildInputs = [ stdenv.cc.cc.lib ];
    installPhase = ''
      install -Dm755 msb "$out/bin/msb"
      for fw in libkrunfw.so.*.*.*; do
        install -Dm644 "$fw" "$out/lib/$fw"
        ln -s "$fw" "$out/lib/$(patchelf --print-soname "$fw")"
        ln -s "$fw" "$out/lib/libkrunfw.so"
      done
    '';
    doInstallCheck = true;
    installCheckPhase = ''
      test "$("$out/bin/msb" --version)" = "msb ${version}"
    '';
  };
in
pkgs.python3Packages.buildPythonApplication {
  pname = project.name;
  inherit (project) version;
  pyproject = true;
  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [
      ./LICENSE
      ./README.md
      ./pyproject.toml
      ./setup.py
      ./sbx.1
      (lib.fileset.fileFilter (file: !(file.hasExt "pyc")) ./src/libresbx)
    ];
  };

  build-system = [ pkgs.python3Packages.setuptools ];
  # The Nix store supplies the CLI and firmware instead of the PyPI SDK.
  pythonRemoveDeps = [ "microsandbox" ];
  dependencies = with pkgs.python3Packages; [ json5 packaging ];
  makeWrapperArgs = [ "--prefix" "PATH" ":" (lib.makeBinPath [ pkgs.git ]) ];

  # Use the matching store runtime even if the user has a standalone msb.
  postPatch = ''
    substituteInPlace src/libresbx/microsandbox_backend.py \
      --replace-fail 'os.path.join(home, ".local", "bin", "msb")' '"${microsandbox}/bin/msb"'
  '';
  # Both static guest binaries are verified byte-for-byte at launch.
  dontStrip = true;
  dontPatchELF = true;
  postInstall = ''
    install -Dm644 sbx.1 "$out/share/man/man1/sbx.1"
    ln -s sbx.1 "$out/share/man/man1/libresbx.1"
  '';
  doInstallCheck = true;
  installCheckPhase = ''
    export HOME="$TMPDIR/home"
    mkdir -p "$HOME"
    "$out/bin/sbx" version
    "$out/bin/libresbx" --dry-run /bin/true > /dev/null
    for helper in dtach dtach-aarch64; do
      cmp "src/libresbx/vendor/dtach/$helper" "$out/${pkgs.python3.sitePackages}/libresbx/vendor/dtach/$helper"
    done
  '';

  passthru = { inherit microsandbox; };
  meta = {
    inherit (project) description;
    license = lib.licenses.gpl3Plus;
    mainProgram = "sbx";
    platforms = builtins.attrNames hashes;
  };
}
