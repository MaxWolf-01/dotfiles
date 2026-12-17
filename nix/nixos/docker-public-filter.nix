# Docker publishes a container's ports through packet rules of its own, which
# the host firewall never sees, so a published port answers on every address,
# the public one included. DOCKER-USER is the chain Docker sends forwarded
# packets through first and never rewrites: the filter lives there. From the
# public interface it passes replies to the containers' own connections and
# the ports listed here, and drops the rest; the tailnet and Docker's own
# bridges are untouched.
{ config, lib, ... }:

let
  cfg = config.dockerPublicFilter;
in
{
  options.dockerPublicFilter = {
    interface = lib.mkOption {
      type = lib.types.str;
      default = "enp1s0";
      description = "The interface the internet arrives on.";
    };
    allowedTCPPorts = lib.mkOption {
      type = lib.types.listOf lib.types.port;
      default = [ ];
      description = "Published ports reachable on the public interface, by the port the client dialled (before Docker's address translation).";
    };
  };

  # The firewall's start runs this, and Docker adds its jump to DOCKER-USER
  # whether it starts before or after it.
  config.networking.firewall.extraCommands = ''
    ip46tables -N DOCKER-USER 2>/dev/null || true
    ip46tables -F DOCKER-USER
    ip46tables -A DOCKER-USER -i ${cfg.interface} -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
    ${lib.concatMapStrings (port: ''
      ip46tables -A DOCKER-USER -i ${cfg.interface} -p tcp -m conntrack --ctorigdstport ${toString port} -j RETURN
    '') cfg.allowedTCPPorts}
    ip46tables -A DOCKER-USER -i ${cfg.interface} -j DROP
    ip46tables -A DOCKER-USER -j RETURN
  '';
}
