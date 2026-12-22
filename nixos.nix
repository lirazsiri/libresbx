{ config, lib, pkgs, ... }:

{
  options.programs.libresbx.enable = lib.mkEnableOption "LibreSBX";

  config = lib.mkIf config.programs.libresbx.enable {
    environment.systemPackages = [ (import ./. { inherit pkgs; }) ];
  };
}
