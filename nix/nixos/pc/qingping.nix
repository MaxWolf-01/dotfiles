{ config, lib, pkgs, ... }:

# The air monitors in the flat report to a broker here, and qingping-store keeps
# every frame they send, a line each, which qingping-pull copies to the laptop for
# lifelog to read (its catalog's qingping source). A monitor is pointed at the
# broker once, on Qingping's developer platform: bin/qingping-setup walks max
# through it.
#
# A monitor speaks Qingping's binary CG protocol. Its protocol page documents no
# answer to an upload, and no open-source reader of it sends one, so the broker and
# mosquitto_sub are all that runs; lifelog decodes the frames.

let
  store = config.home-manager.users.max.lifelog.qingping;
  # Where it is while lifelogOn names the other machine.
  elsewhere = lib.remove store [ "/home/max/data/qingping" "/var/lib/qingping" ];
  # Both files only ever grow, so of two copies the larger is the later one.
  carry = pkgs.writeShellScript "qingping-store-carry" ''
    set -eu
    export PATH=${lib.makeBinPath [ pkgs.coreutils ]}
    size() { stat -c %s "$1" 2>/dev/null || echo 0; }
    for file in qingping.jsonl qingping-cloud.jsonl; do
      from=${toString elsewhere}/$file to=${store}/$file
      [ "$(size "$from")" -gt "$(size "$to")" ] || continue
      cp -p "$from" "$to.new"
      mv "$to.new" "$to"
    done
  '';
  # The password qingping-store logs in with, made on pc the first time it starts:
  # nothing else needs it, so nothing keeps it but pc.
  storeKey = "/var/lib/qingping-store-key";
in
{
  services.mosquitto = {
    enable = true;
    # A monitor's QoS is its firmware's choice; queued anyway, a frame that
    # arrives while qingping-store restarts still reaches it.
    settings.queue_qos0_messages = true;
    listeners = [
      {
        port = 1883;
        users = {
          # What the monitors log in as. The password is creds/raw/qingping-mqtt,
          # for the developer platform's form; the broker reads only its hash, so it
          # starts after a reboot with the age key still locked.
          qingping = {
            hashedPasswordFile = "/home/max/.dotfiles/secrets/qingping/mqtt-hash";
            acl = [ "write qingping/+/up" "read qingping/+/down" ];
          };
          qingping-store = {
            passwordFile = "${storeKey}/password";
            acl = [ "read qingping/+/up" ];
          };
        };
      }
    ];
  };

  # The flat's network, where the monitors are, and nowhere else: tailscale0 is
  # trusted on pc, so the broker is refused there ahead of that trust. The
  # firewall rebuilds nixos-fw on every start, so the insert never doubles.
  networking.firewall.interfaces.enp4s0.allowedTCPPorts = [ 1883 ];
  networking.firewall.extraCommands = ''
    ip46tables -I nixos-fw 1 -i tailscale0 -p tcp --dport 1883 -j nixos-fw-refuse
  '';

  systemd.services.qingping-store-key = {
    description = "Make the password qingping-store logs in to the broker with";
    unitConfig.ConditionPathExists = "!${storeKey}/password";
    serviceConfig = {
      Type = "oneshot";
      StateDirectory = "qingping-store-key";
      StateDirectoryMode = "0700";
      UMask = "0077";
    };
    # mosquitto_sub reads the options file as it would a command line, which keeps
    # the password out of what ps shows every user on pc.
    script = ''
      pw=$(head -c 18 /dev/urandom | ${pkgs.coreutils}/bin/base64 | tr '+/' '-_')
      printf '%s\n' '-u qingping-store' "-P $pw" >"$STATE_DIRECTORY/mosquitto_sub.new"
      printf '%s\n' "$pw" > "$STATE_DIRECTORY/password.new"
      mv "$STATE_DIRECTORY/mosquitto_sub.new" "$STATE_DIRECTORY/mosquitto_sub"
      mv "$STATE_DIRECTORY/password.new" "$STATE_DIRECTORY/password"
    '';
  };

  systemd.services.mosquitto = {
    requires = [ "qingping-store-key.service" ];
    after = [ "qingping-store-key.service" ];
  };

  systemd.tmpfiles.rules = [ "d ${store} 0750 max users -" ];

  systemd.services.qingping-store = {
    description = "Keep every frame the air monitors send";
    wantedBy = [ "multi-user.target" ];
    requires = [ "mosquitto.service" ];
    after = [ "mosquitto.service" ];
    unitConfig.RequiresMountsFor = [ store ] ++ elsewhere;
    serviceConfig = {
      User = "max";
      Group = "users";
      LoadCredential = "mosquitto_sub:${storeKey}/mosquitto_sub";
      # Outside the walls below, which hide the other folder.
      ExecStartPre = "+${carry}";
      # mosquitto_sub reads its options from $XDG_CONFIG_HOME/mosquitto_sub.
      Environment = "XDG_CONFIG_HOME=%d";
      # A persistent session (-c with its own client id) at QoS 1: the broker
      # holds what arrives while this is down, and hands it over on reconnect.
      ExecStart = pkgs.writeShellScript "qingping-store" ''
        exec ${pkgs.mosquitto}/bin/mosquitto_sub -h 127.0.0.1 -p 1883 -i qingping-store -c -q 1 \
          -t 'qingping/+/up' -F '{"received":%U,"topic":"%t","frame":"%x"}' >> ${store}/qingping.jsonl
      '';
      Restart = "always";
      RestartSec = 10;

      NoNewPrivileges = true;
      ProtectSystem = "strict";
      ProtectHome = "tmpfs";
      BindPaths = [ store ];
      PrivateTmp = true;
      PrivateDevices = true;
      ProtectKernelTunables = true;
      ProtectKernelModules = true;
      ProtectControlGroups = true;
      RestrictAddressFamilies = [ "AF_INET" "AF_INET6" ];
    };
  };
}
