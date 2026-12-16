{ lib, ... }:
let
  # max's phone hotspot (a Samsung Galaxy A55). Android announces a hotspot as
  # metered only sometimes, and the backups hold while the connection is
  # metered (backup/wait_until_idle.py --help). The 4G routers he meets are
  # not here: their data is not his.
  ssids = [ "a55" ];
in
{
  # The profiles live in /etc/NetworkManager, which only NetworkManager writes,
  # so each switch marks the ones there are through nmcli, as the desktop's
  # user; a network the laptop has not joined yet is marked by the switch after.
  home.activation.meteredWifi = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    if [[ -x /usr/bin/nmcli ]]; then
      for ssid in ${lib.escapeShellArgs ssids}; do
        found=
        while IFS=: read -r uuid type; do
          [[ $type == 802-11-wireless ]] || continue
          { read -r profileSsid; read -r metered; } \
            < <(/usr/bin/nmcli -g 802-11-wireless.ssid,connection.metered connection show "$uuid") || true
          [[ $profileSsid == "$ssid" ]] || continue
          found=1
          [[ $metered == yes ]] && continue
          run /usr/bin/nmcli connection modify "$uuid" connection.metered yes \
            || echo "metered wifi: could not mark $ssid metered; backups will run over it until a switch from the desktop does"
        done < <(/usr/bin/nmcli -g UUID,TYPE connection show)
        [[ $found ]] || echo "metered wifi: no profile for $ssid yet; switch again once the laptop has joined it"
      done
    fi
  '';
}
