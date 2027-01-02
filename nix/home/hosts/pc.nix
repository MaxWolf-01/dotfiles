{ pkgs, ... }:
{
  home.username = "max";
  home.homeDirectory = "/home/max";
  home.stateVersion = "24.05";

  imports = [
    ../claude-token.nix
    ../common.nix
    ../container-hub.nix
    ../drain.nix
    ../helferline-mirror.nix
    ../hypervisor.nix
    ../journal-days.nix
    ../lifelog.nix
    ../pc-timers.nix
    ../qingping-cloud.nix
    ../queue.nix
    ../script-logs.nix
  ];

  # No loopback port, since the dispatch workers run beside max here. The
  # socket goes on the tailnet through the serve table pc's system config owns
  # (nix/nixos/pc/container-hub.nix).
  containerHub.url = "https://pc.tail710178.ts.net:8377";
  containerHub.host = "pc";

  tmuxServer.atBoot = true;

  targets.genericLinux.enable = false;

  # Decrypted to tmpfs from ~/.local/secrets/age-key.txt.enc at the first
  # interactive login after a boot (secrets/zshrc).
  home.sessionVariables.SOPS_AGE_KEY_FILE = "/run/user/1000/age-key.txt";

  home.packages = [
    (pkgs.btop.override { cudaSupport = true; })
    # What `yoink fetch --render` draws a page with, and the sandbox it does it in.
    pkgs.chromium
    pkgs.bubblewrap
    # Search in his notes. Its embeddings run on the CPU: the GPU's 4 GB are `gpu-queue`'s to give.
    (pkgs.writeShellScriptBin "memex" ''exec ${pkgs.uv}/bin/uvx --quiet --torch-backend cpu --from 'memex-md[semantic]' memex "$@"'')
  ];
}
