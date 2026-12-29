# The Blood compiler, a binary release. It moves only by a commit that ran tests/proc-load-compare.test again, because a
# new release can compile a program into one that gives a wrong result without an error.
{ stdenv, fetchurl, autoPatchelfHook }:
stdenv.mkDerivation (finalAttrs: {
  pname = "blood";
  version = "0.0.25";
  src = fetchurl {
    url = "https://github.com/anomalyco/blood/releases/download/v${finalAttrs.version}/blood-${finalAttrs.version}-linux-x86_64.tar.gz";
    hash = "sha256-DF6Qh37aKhdFANvgLzezWwxedxp+YJGbPrQstRf9foQ=";
  };
  sourceRoot = ".";
  nativeBuildInputs = [ autoPatchelfHook ];
  installPhase = ''
    mkdir -p $out/lib/blood $out/bin
    cp -r blood share std-store $out/lib/blood/
    ln -s $out/lib/blood/blood $out/bin/blood
  '';
})
