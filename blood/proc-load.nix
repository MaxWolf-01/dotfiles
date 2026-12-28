# proc-load, compiled, with the driver its tests compare it to bin/proc-load through (proc-load/replay.blood).
{ lib, clangStdenv, callPackage }:
clangStdenv.mkDerivation {
  name = "proc-load";
  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [ ./workspace.blood ./tool ./proc-load ];
  };
  # Clang turns the LLVM code Blood writes into the program.
  nativeBuildInputs = [ (callPackage ./compiler.nix { }) ];
  buildPhase = ''
    runHook preBuild
    # Left to itself Blood takes the clang-21 behind Nix's wrapper, which finds no C library.
    export HOME=$TMPDIR BLOOD_CC=${clangStdenv.cc}/bin/clang
    blood check
    blood build proc_load.main -o proc-load.out
    blood build proc_load.replay.main -o replay.out
    runHook postBuild
  '';
  doCheck = true;
  checkPhase = "blood test";
  installPhase = ''
    install -D proc-load.out $out/bin/proc-load
    install -D replay.out $out/libexec/proc-load-replay
  '';
  meta.mainProgram = "proc-load";
}
