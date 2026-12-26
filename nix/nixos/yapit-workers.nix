# yapit's pull workers on this host: the one root command max may run without a
# touch, which pulls the workers' images and restarts them. yapit's deploy calls
# it over ssh. The host brings Docker, and for the GPU workers CDI and MPS.
{ config, pkgs, ... }:

let
  # Pinned, since whoever writes a compose file can mount the host's disk.
  compose = pkgs.fetchurl {
    url = "https://raw.githubusercontent.com/yapit-tts/yapit/a1313fafe576983bab40e0bff7e15d24ed99c0ee/docker-compose.worker.yml";
    hash = "sha256-3aZfr7T4fQdHUeR38KHW0AmL2D4Og4pjhYgkg43Zy08=";
  };

  update = pkgs.writeShellApplication {
    name = "yapit-workers-update";
    runtimeInputs = [ config.virtualisation.docker.package pkgs.yq-go ];
    # sudo passes its caller's PATH and HOSTNAME on.
    inheritPath = false;
    runtimeEnv.HOSTNAME = config.networking.hostName;
    text = ''
      mapfile -t known < <(yq '.services | keys | .[]' ${compose})

      if [ "''${1:-}" = --help ]; then
        cat <<USAGE
      Usage: yapit-workers-update [<service>...]

      Pulls the images of the named yapit workers, of all of them when none is
      named, and restarts each one whose image or settings changed.
      The Redis URL they connect to is one line on stdin.

      Services: ''${known[*]}

      Example:  sudo -n yapit-workers-update kokoro-gpu yolo-gpu <<< redis://100.64.0.1:6379/0
      USAGE
        exit 0
      fi

      is_known() {
        local service
        for service in "''${known[@]}"; do
          if [ "$service" = "$1" ]; then return 0; fi
        done
        return 1
      }
      for arg in "$@"; do
        is_known "$arg" || { echo "yapit-workers-update: not a yapit worker: $arg (known: ''${known[*]})" >&2; exit 2; }
      done

      IFS= read -r REDIS_URL || true
      [ -n "$REDIS_URL" ] || { echo "yapit-workers-update: no Redis URL on stdin" >&2; exit 2; }
      export REDIS_URL

      workers() { docker compose -p yapit-worker -f ${compose} "$@" < /dev/null; }
      workers pull "$@"
      workers up -d "$@"
    '';
  };
in
{
  environment.systemPackages = [ update ];

  # yapit's deploy compares this with its own copy.
  environment.etc."yapit/docker-compose.worker.yml".source = compose;

  security.sudo.extraRules = [{
    users = [ "max" ];
    commands = [{
      command = "/run/current-system/sw/bin/yapit-workers-update";
      options = [ "NOPASSWD" ];
    }];
  }];

  # The GPU workers mount this directory, and in /tmp whoever creates a missing
  # path first decides what it is, a link to / included.
  systemd.tmpfiles.rules = [ "d /tmp/nvidia-mps 0777 root root -" ];
}
