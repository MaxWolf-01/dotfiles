# Runs pc's lifelog volume (nix/nixos/pc/lifelog.nix) and its unlock in a
# throwaway NixOS VM. It checks what max relies on: made once, the volume holds
# what is written into it across a restart; until `hosts unlock pc` sent its key
# nothing of it can be read, and nothing can be written where it will be
# mounted; and it takes no more of the NVMe than it holds. Run it by hand when
# that module or host-unlock.nix changes, from the checkout to test:
#
#   nix build --impure -L --no-link -f tests/lifelog-volume-vm.nix
#
# It needs KVM (/dev/kvm writable) and takes about 2 minutes. It belongs to no
# test tier: make's tiers run *.test files only. The build fails unless every
# check passes; -L prints them.
#
# The VM gets the checkout's committed and staged files and the nixpkgs its
# flake.lock pins.
let
  flake = builtins.getFlake "git+file://${toString ./..}";
  pkgs = flake.inputs.nixpkgs.legacyPackages.x86_64-linux;
  lib = pkgs.lib;
  laptop = (flake.homeConfigurations.zephyrus.extendModules { modules = [ { lifelogOn = "pc"; } ]; }).config;
  # What `hosts unlock pc` runs on pc for it, as max, the key on its stdin.
  unlockStep = lib.findFirst (s: lib.last s.run == "lifelog") null
    (lib.findFirst (m: m.name == "pc") null laptop.machines).unlock;
  mount = laptop.lifelog.mount;
  module = import ../nix/nixos/pc/lifelog.nix { inherit pkgs; inherit (flake.nixosConfigurations.pc._module.args) utils; };
in
pkgs.testers.runNixOSTest {
  name = "lifelog-volume";
  nodes.pc = {
    imports = [ ../nix/nixos/pc/lifelog.nix ../nix/nixos/pc/host-unlock.nix ];
    users.users.max = { isNormalUser = true; extraGroups = [ "wheel" ]; };
    users.users.agent.isNormalUser = true;
    # A test VM's disks take the place of a config's own unless they are given here.
    virtualisation.fileSystems.${mount} = module.fileSystems.${mount};
    virtualisation.diskSize = 4096;
  };
  testScript = ''
    import shlex

    image = "/var/lib/lifelog/volume.img"
    mount = "${mount}"
    # What pc's own processes are told backwards is on its disk forwards only if the volume let it out.
    secret = "private-diary-7f3a"

    def as_user(user, command):
        return f"su - {user} -c {shlex.quote(command)}"

    def unlock(key="the-volumes-key"):
        return as_user("max", f"printf %s {key} | ${lib.concatStringsSep " " unlockStep.run}")

    def on_pcs_disk(*texts):
        """Which of the texts pc's disk holds, read from outside it."""
        pc.succeed("sync")
        found, tail = set(), b""
        with open(f"{pc.state_dir}/pc.qcow2", "rb") as disk:
            while chunk := disk.read(1 << 24):
                found |= {text for text in texts if text.encode() in tail + chunk}
                tail = chunk[-64:]
        return found

    pc.wait_for_unit("multi-user.target")

    with subtest("before it is made, the unlock says what is missing"):
        status, said = pc.execute(unlock() + " 2>&1")
        assert status != 0 and "lifelog-volume create" in said, said

    with subtest("without a key none is made"):
        pc.fail("lifelog-volume create < /dev/null")
        pc.fail(f"ls {image}*")

    with subtest("it is made once, open and max's own, and a second try leaves it alone"):
        pc.succeed("printf %s the-volumes-key | lifelog-volume create")
        assert pc.succeed(f"stat -c '%U %a' {mount}").strip() == "max 700"
        pc.succeed(as_user("max", f"echo {secret[::-1]} | rev > {mount}/diary"))
        before = pc.succeed(f"stat -c %i {image}")
        pc.fail("printf %s other | lifelog-volume create")
        assert pc.succeed(f"stat -c %i {image}") == before
        assert pc.succeed(f"cat {mount}/diary").strip() == secret
        pc.fail(as_user("agent", f"ls {mount}"))
        for path in (image, "/dev/mapper/lifelog"):
            pc.fail(as_user("max", f"head -c 1 {path}"))

    with subtest("max's sudo runs the unlock without a password, and not the making"):
        said = pc.fail(as_user("max", "sudo -n /run/current-system/sw/bin/lifelog-volume create < /dev/null 2>&1"))
        assert "password is required" in said, said

    with subtest("the NVMe gets back what is deleted in it"):
        def taken():
            return int(pc.succeed(f"du -BM {image}").split("M")[0])
        pc.succeed(f"head -c 700M /dev/urandom > {mount}/big; sync")
        full = taken()
        pc.succeed(f"rm {mount}/big; sync")
        pc.wait_until_succeeds(f"test $(du -BM {image} | cut -dM -f1) -lt {full - 500}", timeout=60)

    with subtest("after a restart it is locked: unreadable, and nothing can be written in its place"):
        pc.succeed("echo readable-control-7f3a > /root/control")
        pc.shutdown()
        pc.start()
        pc.wait_for_unit("multi-user.target")
        pc.fail(f"mountpoint -q {mount}")
        pc.fail(as_user("max", f"touch {mount}/stray"))
        assert on_pcs_disk("readable-control-7f3a", secret) == {"readable-control-7f3a"}
        pc.fail(unlock("wrong"))
        pc.fail(f"mountpoint -q {mount}")

    with subtest("the unlock brings back what it held, and a second one changes nothing"):
        pc.succeed(unlock())
        assert pc.succeed(as_user("max", f"cat {mount}/diary")).strip() == secret
        pc.succeed(as_user("max", f"tail -f {mount}/diary > /dev/null 2>&1 & echo"))
        pc.succeed(unlock())
        assert pc.succeed(f"cat {mount}/diary").strip() == secret
  '';
}
