# Runs Jarvis's web reader (the defuddle and smokescreen containers of the
# jarvis repo's docker-compose.yml) as his server does, in a throwaway VM, and
# has it read a page: whether its Chromium renders one inside gVisor, and
# whether what it reaches is what it may. Run it by hand when that compose file,
# the jarvis repo's nix/module.nix or nixpkgs' gvisor changes:
#
#   nix build --impure -L --no-link -f tests/jarvis-reader-vm.nix --argstr jarvis <a checkout of the jarvis repo>
#
# It needs KVM (/dev/kvm writable) and takes about 2 minutes, and downloads the
# images (900 MB) the first time. It belongs to no test tier: make's tiers run
# *.test files only. The build fails unless every check passes; -L prints them.
{ jarvis }:
let
  flake = builtins.getFlake "git+file://${toString ./..}";
  jarvisRepo = builtins.fetchGit "file://${jarvis}";
  pkgs = flake.inputs.nixpkgs.legacyPackages.x86_64-linux;
  lib = pkgs.lib;

  # The images docker-compose.yml pins, by the hashes of their archives.
  image = name: hash: pkgs.dockerTools.pullImage {
    imageName = "ghcr.io/yapit-tts/${name}";
    imageDigest = lib.head (builtins.match ".*image: ghcr.io/yapit-tts/${name}@(sha256:[0-9a-f]+).*"
      (builtins.readFile "${jarvisRepo}/docker-compose.yml"));
    finalImageName = name;
    finalImageTag = "pinned";
    inherit hash;
  };
  images = [
    (image "defuddle" "sha256-ezPp6rbXsyrLRbo/Bu9Qta0WhIaheXEOjduBmjvLesw=")
    (image "smokescreen" "sha256-thOqwKL3U4Ks4n+t4tDF0wgu5IQDTMQdxTwFht5VO2g=")
  ];
  reader = {
    outPath = pkgs.runCommand "jarvis-reader-repo" { nativeBuildInputs = [ pkgs.yq-go ]; } ''
      cp -r ${jarvisRepo} $out && chmod -R u+w $out
      yq -i 'del(.services.jarvis) | .services.defuddle.image = "defuddle:pinned" | .services.smokescreen.image = "smokescreen:pinned"' $out/docker-compose.yml
    '';
    shortRev = "reader";
  };

  # The site's two addresses: one smokescreen takes for the public internet's, and a private one.
  site = "198.41.0.4";
  private = "10.77.0.4";
  page = pkgs.writeText "index.html" ''
    <html><head><title>Ferries</title></head><body><div id="app"></div><script>
      const words = "The ferry leaves the north pier at noon and comes back in the evening when the sea is calm. ".repeat(20);
      fetch("/open.txt").then(r => r.text()).then(t => { document.getElementById("app").innerHTML =
        "<article><h1>Ferries</h1><p>" + words + "</p><p>Its script read " + t + "</p></article>"; });
    </script></body></html>
  '';
in
pkgs.testers.runNixOSTest {
  name = "jarvis-reader";
  nodes.site = {
    networking.firewall.enable = false;
    networking.interfaces.eth1.ipv4.addresses = lib.mkForce [
      { address = site; prefixLength = 24; }
      { address = private; prefixLength = 24; }
    ];
    services.static-web-server = {
      enable = true;
      listen = "[::]:80";
      root = pkgs.runCommand "site" { } "mkdir $out; cp ${page} $out/index.html; printf 'the timetable' > $out/open.txt";
    };
  };
  nodes.server = {
    imports = [ (import "${jarvisRepo}/nix/module.nix" reader) ];
    networking.interfaces.eth1.ipv4.addresses = lib.mkForce [
      { address = "198.41.0.5"; prefixLength = 24; }
      { address = "10.77.0.5"; prefixLength = 24; }
    ];
    services.jarvis = { enable = true; seccomp = "refuse"; };
    systemd.services.jarvis.wantedBy = lib.mkForce [ ];
    systemd.tmpfiles.rules = [ "f /var/lib/jarvis/.env 0600 root root -" ];
    virtualisation = { diskSize = 12288; memorySize = 4096; cores = 4; };
  };
  testScript = ''
    import json
    start_all()
    site.wait_for_unit("static-web-server.service")
    server.wait_for_unit("docker.service")
    server.succeed(${lib.concatMapStringsSep ", " (i: ''"docker load < ${i}"'') images})
    server.succeed("systemctl start jarvis", timeout=200)
    server.wait_until_succeeds("docker inspect -f '{{.State.Health.Status}}' jarvis-defuddle-1 | grep -qx healthy", timeout=60)

    def read(url):
        ask = json.dumps({"url": url})
        said = server.succeed(
            "docker exec jarvis-defuddle-1 node -e 'fetch(\"http://localhost:8001/extract\", {method: \"POST\", headers: "
            "{\"content-type\": \"application/json\"}, body: process.argv[1]}).then(async r => console.log(await r.text()))' "
            f"'{ask}' 2>&1", timeout=90)
        print(url, said)
        return said

    with subtest("a page its own script writes is read"):
        said = read("http://${site}/")
        assert "The ferry leaves the north pier" in said and "Its script read the timetable" in said

    with subtest("a private address the server itself reaches is not"):
        server.succeed("curl -sf -m 10 http://${private}/open.txt")
        assert "north pier" not in read("http://${private}/")
        assert "north pier" in read("http://${site}/"), "the reader is broken, not refused"

    with subtest("the browser runs in gVisor"):
        kernel = server.succeed("docker exec jarvis-defuddle-1 uname -r").strip()
        assert "gvisor" in kernel, kernel
  '';
}
