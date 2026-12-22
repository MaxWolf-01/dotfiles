# Backs Jarvis up in three throwaway VMs, his server, a stand-in for rsync.net
# and pc, and checks what max relies on: his key adds snapshots and can neither
# delete nor overwrite one, pc's copy restores with the password and needs none
# itself, and a backup or a copy that stops is on record as a failure. Run it by
# hand when nix/nixos/jarvis/backup.nix, backup/jarvis_repo_copy.sh or its unit
# in nix/home/pc-timers.nix changes, from the checkout to test:
#
#   nix build --impure -L --no-link -f tests/jarvis-backup-vm.nix
#
# It needs KVM (/dev/kvm writable) and takes about a minute. It belongs to no
# test tier: make's tiers run *.test files only. The build fails unless every
# check passes; -L prints them.
#
# The two forced commands are the ones the cutover puts on rsync.net, whose
# rclone may be older than the one here.
let
  flake = builtins.getFlake "git+file://${toString ./..}";
  pkgs = flake.inputs.nixpkgs.legacyPackages.x86_64-linux;
  lib = pkgs.lib;

  max = flake.nixosConfigurations.pc.config.home-manager.users.max;
  copyUnit = max.systemd.user.services.jarvis-repo-copy.Service;

  keys = pkgs.runCommand "jarvis-backup-keys" { nativeBuildInputs = [ pkgs.openssh ]; } ''
    mkdir $out
    for name in push copy admin; do ssh-keygen -q -t ed25519 -N "" -C $name -f $out/$name; done
  '';
  public = name: lib.removeSuffix "\n" (builtins.readFile "${keys}/${name}.pub");
in
pkgs.testers.runNixOSTest {
  name = "jarvis-backup";

  nodes.storage = {
    environment.systemPackages = [ pkgs.rclone ];
    services.openssh.enable = true;
    users.users.zh5684 = {
      isNormalUser = true;
      openssh.authorizedKeys.keys = [
        ''restrict,command="rclone serve restic --stdio --append-only ./restic-jarvis" ${public "push"}''
        ''restrict,command="rclone serve sftp --stdio --read-only ./restic-jarvis" ${public "copy"}''
        (public "admin")
      ];
    };
  };

  nodes.jarvis = { nodes, ... }: {
    imports = [ ../nix/nixos/jarvis/backup.nix ];
    networking.hosts.${nodes.storage.networking.primaryIPAddress} = [ "zh5684.rsync.net" ];
    environment.systemPackages = with pkgs; [ restic openssh socat curl rclone ];
  };

  nodes.pc = { nodes, ... }: {
    networking.hosts.${nodes.storage.networking.primaryIPAddress} = [ "zh5684.rsync.net" ];
    users.users.max = { isNormalUser = true; uid = 1000; };
    environment.systemPackages = [ pkgs.restic pkgs.jq ];
  };

  testScript = ''
    import json

    workspace = "/var/lib/docker/volumes/jarvis_jarvis-workspace/_data"
    repo = "/home/zh5684/restic-jarvis"
    copy = "/home/max/data/restic/jarvis"
    admin = "restic -o sftp.args='-i /root/admin' -r sftp:zh5684@zh5684.rsync.net:restic-jarvis --password-file /data/backup/password"

    def back_up():
        jarvis.succeed("systemctl start jarvis-backup")

    def fetch():
        """Run pc's unit, its command and its environment, as max; its exit status and what it put on record."""
        status, said = pc.execute("su max -c 'cd; env -i HOME=/home/max ${lib.concatMapStringsSep " " lib.escapeShellArg copyUnit.Environment} ${toString copyUnit.ExecStart}' 2>&1")
        print(said)
        return status, json.loads(pc.succeed("tail -n1 /home/max/logs/runs/jarvis-repo-copy.jsonl"))

    def files(machine, path):
        return set(machine.succeed(f"cd {path} && find config data index keys snapshots -type f").split())

    start_all()
    storage.wait_for_unit("sshd.service")
    storage.wait_for_open_port(22)
    jarvis.succeed(
        "install -d -m 700 /data/backup",
        "install -m 600 ${keys}/push /data/backup/key", "install -m 600 ${keys}/admin /root/admin",
        "echo kelp-ferry-7f3a > /data/backup/password",
        "ssh-keyscan zh5684.rsync.net | tee /data/backup/known_hosts > /root/known", "install -D /root/known /root/.ssh/known_hosts",
        f"mkdir -p {workspace}/.xdg/cache {workspace}/vault && echo remembered > {workspace}/vault/note && echo cached > {workspace}/.xdg/cache/x",
        f"{admin} init",
    )
    pc.succeed(
        "install -d -m 700 -o max -g users /home/max/.ssh /home/max/.dotfiles /home/max/data /home/max/data/restic /home/max/logs",
        "install -m 600 -o max -g users ${pkgs.writeText "ssh-config" max.home.file.".ssh/config".text} /home/max/.ssh/config",
        "install -m 600 -o max -g users ${keys}/copy /home/max/.ssh/jarvis-repo",
        "cp -r ${../bin} /home/max/.dotfiles/bin && cp -r ${../backup} /home/max/.dotfiles/backup",
    )

    with subtest("Jarvis backs his workspace up by himself, his caches left out"):
        back_up()
        listed = jarvis.succeed(f"{admin} ls latest")
        assert "/workspace/vault/note" in listed and "/workspace/.xdg/cache/x" not in listed, listed

    with subtest("his key can neither delete nor overwrite a snapshot or its data"):
        before = storage.succeed(f"cd {repo} && find . -type f ! -path './locks/*' -exec sha256sum {{}} + | sort")
        push = "${pkgs.openssh}/bin/ssh -i /data/backup/key -o UserKnownHostsFile=/data/backup/known_hosts zh5684@zh5684.rsync.net"
        jarvis.fail(f"restic -o rclone.program='{push} serve' -r rclone: --password-file /data/backup/password forget latest --prune")
        jarvis.succeed(f"systemd-run --unit=served socat TCP-LISTEN:8000,bind=127.0.0.1,reuseaddr,fork EXEC:'{push} serve'")
        jarvis.wait_for_open_port(8000, "127.0.0.1")
        ask = "curl -s -m 20 --http2-prior-knowledge -o /dev/null -w '%{http_code}' http://127.0.0.1:8000"
        assert jarvis.succeed(f"{ask}/config").strip() == "200"
        for name in sorted(files(storage, repo)):
            path = name if not name.startswith("data/") else "data/" + name.rsplit("/", 1)[1]
            assert jarvis.succeed(f"{ask}/{path} -X DELETE").strip() == "403", path
            assert jarvis.succeed(f"{ask}/{path} -X POST -d planted").strip() == "403", path
        assert storage.succeed(f"cd {repo} && find . -type f ! -path './locks/*' -exec sha256sum {{}} + | sort") == before

    with subtest("...nor run a command, nor reach another file there"):
        storage.succeed("install -o zh5684 -m 600 /dev/null /home/zh5684/other")
        jarvis.execute(f"timeout 4 {push} rm -rf other restic-jarvis </dev/null")
        jarvis.fail("echo 'rm other' | timeout 10 sftp -b - -i /data/backup/key -o UserKnownHostsFile=/data/backup/known_hosts zh5684@zh5684.rsync.net")
        storage.succeed(f"test -e /home/zh5684/other && test -e {repo}/config")

    with subtest("pc's copy restores with the password, which pc is never given"):
        status, record = fetch()
        assert (status, record["outcome"], record["stats"]["repo_snapshots"]) == (0, "ok", 1), record
        assert files(pc, copy) == files(storage, repo)
        pc.fail("grep -rs kelp-ferry-7f3a /home /etc /root")
        assert pc.succeed(f"echo kelp-ferry-7f3a | restic -r {copy} --no-cache --no-lock dump latest /workspace/vault/note").strip() == "remembered"

    with subtest("pc's key can only read, and only the repository"):
        sftp = "su max -c 'cd; echo \"{}\" | timeout 10 sftp -b - jarvis-repo'"
        pc.succeed(sftp.format("get config got"))
        for request in ("put got config", "put got planted", "rm config", "rename config gone", "get ../other", "get /home/zh5684/other"):
            pc.fail(sftp.format(request))
        pc.execute("su max -c 'timeout 4 ssh jarvis-repo rm -rf restic-jarvis </dev/null'")
        assert files(pc, copy) == files(storage, repo)

    with subtest("what is deleted on rsync.net stays on pc"):
        jarvis.succeed(f"echo more >> {workspace}/vault/note")
        back_up()
        jarvis.succeed(f"{admin} forget --keep-last 1 --prune")
        status, record = fetch()
        assert (status, record["stats"]["repo_snapshots"]) == (0, 2), record
        pc.succeed(f"echo kelp-ferry-7f3a | restic -r {copy} --no-cache --no-lock check --read-data")

    with subtest("a file that arrives damaged is reported, and no snapshot is taken over with it"):
        jarvis.succeed(f"echo again >> {workspace}/vault/note")
        back_up()
        storage.succeed(f"echo garbage > {repo}/data/00/{'0' * 64}")
        status, record = fetch()
        assert (status, record["outcome"]) == (1, "fail") and "not what its name says" in record["reason"], record
        assert pc.succeed(f"ls {copy}/snapshots | wc -l").strip() == "2"
        storage.succeed(f"rm {repo}/data/00/{'0' * 64}")
        pc.succeed(f"rm -f {copy}/data/00/{'0' * 64}")

    with subtest("a copy that cannot reach rsync.net is a failure on record"):
        storage.succeed("iptables -I INPUT -p tcp --dport 22 -j REJECT")
        status, record = fetch()
        assert (status, record["outcome"]) == (1, "fail") and "refused" in record["reason"], record
        storage.succeed("iptables -D INPUT -p tcp --dport 22 -j REJECT")

    with subtest("a backup that stopped is a failure on record, though the copy works"):
        assert fetch()[0] == 0
        pc.succeed("date -s '+3 days'")
        status, record = fetch()
        assert (status, record["outcome"]) == (1, "fail") and "his backup has stopped" in record["reason"], record
  '';
}
