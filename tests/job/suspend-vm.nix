# Suspends a throwaway NixOS VM through a job's end, a wait's deadline and a call's window: each is told within a
# second or so of the resume. suspend.test runs its driver.
#
# The VM gets the working tree's bin/job, and the nixpkgs its flake.lock pins.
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
    echo mem > /sys/power/state
    resumed=$EPOCHSECONDS
    sleep 3
    {
        while read -r name exit at; do
            (( at >= resumed && at <= resumed + 1 )) && at="in time" || at="$((at - resumed)) s after the resume"
            echo "$name $exit $at"
        done < <(sort /root/ended)
    } > /root/said.new
    mv /root/said.new /root/said
  '';
in
pkgs.testers.runNixOSTest {
  name = "job-suspend";
  nodes.machine = { lib, pkgs, ... }: {
    # virtiofs, which the VM would share the host's store over, refuses a suspend.
    virtualisation.useNixStoreImage = true;
    virtualisation.sharedDirectories = lib.mkForce { };
    # On the clock source a test VM picks, acpi_pm, no timer fires after the wake.
    boot.kernelParams = lib.mkAfter [ "clocksource=kvm-clock" ];
    environment.systemPackages = with pkgs; [ tmux perl procps util-linux ];
  };
  testScript = ''
    import time

    machine.wait_for_unit("multi-user.target")
    machine.succeed("install -Dm755 ${../../bin/job} /root/bin/job")
    machine.succeed("systemd-run --unit=suspends --setenv=HOME=/root --setenv=PATH=/root/bin:$PATH bash ${script}")
    while "suspended" not in machine.send_monitor_command("info status"):
        time.sleep(0.1)
    # Longer than the deadline and the window have left.
    time.sleep(20)
    machine.send_monitor_command("system_wakeup")
    machine.wait_for_file("/root/said", timeout=60)
    said = machine.succeed("cat /root/said")
    print(said)
    for line in ("deadline exit=5 in time", "end exit=1 in time", "window exit=0 in time"):
        assert line in said, f"no '{line}'"
  '';
}
