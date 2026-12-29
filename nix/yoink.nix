# bin/yoink with its yoink/ package and scribe/terminal.py, for a user that has no checkout of this repo.
# It finds those packages beside bin/ from its own path, so the package keeps the repo's layout.
{ lib, runCommand, python3 }:
let
  py = python3.withPackages (ps: [ ps.tyro ps.curl-cffi ]);
  yoinkPkg = lib.fileset.toSource {
    root = ../yoink;
    fileset = lib.fileset.fileFilter (f: f.hasExt "py") ../yoink;
  };
in
runCommand "yoink" { meta.mainProgram = "yoink"; } ''
  install -Dm755 ${../bin/yoink} $out/bin/yoink
  sed -i '1s|.*|#!${py}/bin/python3|' $out/bin/yoink
  cp -r ${yoinkPkg} $out/yoink
  install -Dm644 ${../scribe/terminal.py} $out/scribe/terminal.py
''
