# Suspends a throwaway NixOS VM through a job's end, a wait's deadline and a call's window: each is told within a
# second or so of the resume. Run it by hand when how bin/job waits changes, from the checkout to test:
#
#   $(nix build --impure --no-link --print-out-paths -f tests/job/suspend-vm.nix driver)/bin/nixos-test-driver
#
# It needs KVM (/dev/kvm writable by you) and takes about a minute. It belongs to no test tier: make's tiers run *.test files
# only. The VM gets the working tree's bin/job, and the nixpkgs its flake.lock pins.
let
  checkout = ./../..;
  flake = builtins.getFlake "git+file://${toString checkout}";
  pkgs = flake.inputs.nixpkgs.legacyPackages.x86_64-linux;
  script = pkgs.writeText "suspends" ''
    timed() { local name=$1; shift; "$@" > /root/$name.out 2>&1; echo "$name exit=$? $EPOCHSECONDS" >> /root/ended; }
    began=$EPOCHSECONDS
    job run long -- sleep 600
    job run ends -- bash -c "until (( EPOCHSECONDS >= $began + 12 )); do sleep 0.1; done; exit 3"
    timed deadline job wait long --deadline 12 &
    timed end job wait ends --deadline 300 &
    timed window job call window --within 12 -- sleep 600 &
    sleep 3
    # The kernel's own test of a suspend: it stops the clocks and all processes as a suspend does, and resumes by itself
    # after the delay, which this VM does not do from a real one.
    echo core > /sys/power/pm_test
    echo 20 > /sys/module/suspend/parameters/pm_test_delay
    read -r up _ < /proc/uptime
    echo "clocks before: since boot $up, awake $(awk '/^now at/ {print $3; exit}' /proc/timer_list)" > /dev/ttyS0
    echo mem > /sys/power/state
    read -r up _ < /proc/uptime
    echo "clocks after: since boot $up, awake $(awk '/^now at/ {print $3; exit}' /proc/timer_list)" > /dev/ttyS0
    resumed=$EPOCHSECONDS
    sleep 3
    {
        while read -r name exit at; do
            (( at >= resumed && at <= resumed + 1 )) && at="in time" || at="$((at - resumed)) s after the resume"
            echo "$name $exit $at"
        done < <(sort /root/ended)
    } > /dev/ttyS0
  '';
in
pkgs.testers.runNixOSTest {
  name = "job-suspend";
  nodes.machine = { lib, pkgs, ... }: {
    # virtiofs, which the VM would share the host's store over, refuses a suspend.
    virtualisation.useNixStoreImage = true;
    virtualisation.sharedDirectories = lib.mkForce { };
    boot.kernelParams = [ "no_console_suspend" ];
    environment.systemPackages = with pkgs; [ tmux perl procps util-linux ];
  };
  testScript = ''
    machine.wait_for_unit("multi-user.target")
    machine.succeed("install -Dm755 ${../../bin/job} /root/bin/job")
    machine.succeed("systemd-run --unit=suspends --setenv=HOME=/root --setenv=PATH=/root/bin:$PATH bash ${script}")
    for line in ("deadline exit=5 in time", "end exit=1 in time", "window exit=0 in time"):
        machine.wait_for_console_text(line, timeout=60)
  '';
}
