# Packages newer than the locked nixpkgs carries. Each entry steps aside once the lock catches up.
final: prev:
let
  agy = prev.lib.importJSON ./antigravity-cli-sources.json;
  platform = prev.stdenvNoCC.hostPlatform;
in
{
  antigravity-cli =
    if prev.lib.versionOlder prev.antigravity-cli.version agy.version then
      prev.antigravity-cli.overrideAttrs {
        inherit (agy) version;
        src = prev.fetchurl agy.platforms.${platform.system}.${platform.libc};
      }
    else
      prev.antigravity-cli;
}
