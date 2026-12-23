# Keeps every user of pc but max off the ports lifelog's daemons listen on: the
# browsing dashboard's 8930, which asks nobody who they are, and Proton Bridge's
# IMAP and SMTP on loopback. The dispatch workers run beside them
# (../agent-user.nix), and pc's own connections to its tailnet address never meet
# the tailnet policy. Which jobs run here: nix/home/lifelog.nix.
{ ... }:
let
  # Shaped as ./container-hub.nix's rule, for its reasons.
  rule = "OUTPUT -p tcp -m multiport --dports 8930,1143,1025 -m addrtype --dst-type LOCAL -m owner ! --uid-owner max -j REJECT --reject-with tcp-reset";
in
{
  networking.firewall = {
    extraCommands = "ip46tables -A ${rule}";
    extraStopCommands = "ip46tables -D ${rule} || true";
  };
}
