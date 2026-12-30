# bin/touch-receipt with the keys it takes receipts from, for a machine or user that has no checkout of this repo.
# It finds the keys by their path from its own, so the package keeps the repo's layout.
{ runCommand, python3 }:
runCommand "touch-receipt" { buildInputs = [ python3 ]; meta.mainProgram = "touch-receipt"; } ''
  install -Dm755 ${../bin/touch-receipt} $out/bin/touch-receipt
  install -Dm644 ${./yubikey/touch-receipt-signers} $out/nix/yubikey/touch-receipt-signers
  patchShebangs $out/bin
''
