{ pkgs ? import <nixpkgs> { } }:

let
  inherit (pkgs) lib stdenv;
  project = (builtins.fromTOML (builtins.readFile ./pyproject.toml)).project;
  hashes = {
    aarch64-linux = "32df073f60645ba4be28b10beac30b47b6ea2d1511d42064efc9a49cdf7ead6d";
    x86_64-linux = "7a7b6914f58bc0806585b128ce99b26088b2572a42be87531ef4424281b42572";
  };

  # Use the same compiler as the wheel builders on both Nix hosts.
  zigWheel = {
    aarch64-linux = {
      url = "https://files.pythonhosted.org/packages/91/72/bb7c4f098ba3e535fa2ebefd9f26327ba63fb0672562959255cb5dd37aff/ziglang-0.17.1-py3-none-manylinux_2_17_aarch64.manylinux2014_aarch64.musllinux_1_1_aarch64.whl";
      sha256 = "b7c5f02fccd40f89b999ee16a1f5ddced56e6182370f8affe494bcf8a28cf07e";
    };
    x86_64-linux = {
      url = "https://files.pythonhosted.org/packages/59/e3/2a34676370a11c36b7cd04ffb2439c1089c0530cf4b01408c77cf7f8d9c3/ziglang-0.17.1-py3-none-manylinux_2_12_x86_64.manylinux2010_x86_64.musllinux_1_1_x86_64.whl";
      sha256 = "ea6cc5d87b033cf0aedfbc8f9549a908cae6c50ac31f1698188fa48a74524b54";
    };
  };
  ziglang = pkgs.python3Packages.buildPythonPackage {
    pname = "ziglang";
    version = "0.17.1";
    format = "wheel";
    src = pkgs.fetchurl zigWheel.${stdenv.hostPlatform.system};
    dontStrip = true;
    doCheck = false;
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
      ./distribution/build-guest-tools.py
      ./sbx.1
      (lib.fileset.fileFilter (file: !(file.hasExt "pyc")) ./src/libresbx)
    ];
  };

  build-system = [ pkgs.python3Packages.setuptools ziglang ];
  preBuild = ''
    export ZIG_GLOBAL_CACHE_DIR="$TMPDIR/zig-cache"
  '';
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
