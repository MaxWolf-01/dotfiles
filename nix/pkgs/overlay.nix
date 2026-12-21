# Packages newer than the locked nixpkgs carries. Each entry steps aside once the lock catches up.
final: prev:
let
  agy = prev.lib.importJSON ./antigravity-cli-sources.json;
in
{
  antigravity-cli =
    if prev.lib.versionOlder prev.antigravity-cli.version agy.version then
      prev.antigravity-cli.overrideAttrs {
        inherit (agy) version;
        src = prev.fetchurl { inherit (agy) url hash; };
      }
    else
      prev.antigravity-cli;
}
