# A script from bin/ as a package a root unit or udev rule can run: its shebang
# into the store, and the given packages ahead on its PATH, since neither a
# unit's nor udev's PATH reaches max's profile.
{ pkgs, lib }:
name: runtimeInputs:
pkgs.runCommand name { nativeBuildInputs = [ pkgs.makeWrapper ]; buildInputs = [ pkgs.bash ]; } ''
  install -Dm755 ${../../../bin + "/${name}"} $out/bin/${name}
  patchShebangs --host $out/bin
  wrapProgram $out/bin/${name} --prefix PATH : ${lib.makeBinPath runtimeInputs}
''
