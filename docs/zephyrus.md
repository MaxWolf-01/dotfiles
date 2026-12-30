# zephyrus

ASUS ROG Zephyrus M16 GU603ZW (hostname zephylux): i9-12900H, RTX 3070 Ti
Laptop GPU, Ubuntu with standalone Home Manager.

## Ports

| Port | Wired to | Output |
|---|---|---|
| Thunderbolt 4 (USB-C, bolt icon) | iGPU | `DP-1`, `DP-2`; a dock's monitors also on `DP-4` to `DP-6` |
| USB-C 3.2 (DP and bolt icons) | dGPU | `DP-3`; a dock's monitors on the outputs it opens under it (`DP-4`, `DP-5`) |
| HDMI | dGPU | `HDMI-A-1` |

Measured on 2026-09-28 by which card reads the monitor's EDID; the dGPU's
power state does not reroute a port. A monitor on a dGPU port keeps the dGPU in
D0. Two monitors on the iGPU need both on the Thunderbolt port, through an MST
hub or a Thunderbolt dock. The ThinkPad Thunderbolt 4 Dock there drives the LG
ultrawide at 3440x1440@100 and the Arzopa at 2560x1600@60 (2026-10-01).

The dock belongs on the Thunderbolt port. On the USB-C 3.2 port it works as a
USB-C dock, and its monitors land on the dGPU: the dGPU stays awake, monitors
are slow to come up, and pages and images render slowly, since mutter's shared
iGPU/dGPU path fails here ("No EGL display") and it copies every frame
instead (2026-10-06). `boltctl list` says which port the dock is on: on the
Thunderbolt port it reads `authorized`, on the other `disconnected`.

The kernel names an output `cardN-<output>`, and N changes between boots: the
dGPU was `card2` on 2026-09-28 and `card1` on 2026-09-29. `dgpu status` lists
this boot's names for the dGPU's outputs and which have a monitor on them.
Every GPU's outputs:

    for c in /sys/class/drm/card*-*; do echo "${c##*/} $(cat $c/status)"; done

## Heat

The CPU and dGPU share heat pipes. `mode` caps the CPU; nothing caps
the dGPU. `nvidia-smi -pl` is unsupported, and with `nv_temp_target` at 75 °C,
`nv_dynamic_boost` at 5 W and clocks locked to 900 MHz (`nvidia-smi -lgc`), a
CUDA load still took it from 66 °C to 86 °C in 5 s at 70-80 W.

The dGPU cuts the power at 98 °C (`nvidia-smi -q -d TEMPERATURE`): the screen
goes black at once and the journal just stops. That happened three times
between 2026-09-20 and 2026-09-26, each time during a CUDA job. GPU compute
belongs on pc or a pod.

## Battery

On battery the laptop hibernates itself at 8 % (`./setup critical_battery`).
A hibernate here has taken up to about 4.5 minutes: freeing RAM into swap alone took 166 s and 218 s on 2026-12-15, and then the image is written.
At about 25 W, 5 % of the worn 63 Wh battery left a minute or two to spare, and less where the gauge reads high near empty.
At 15 % `battery-hibernate-warning` says that it will, and about how many minutes away that is at the current draw.

## A reset with nothing in the journal

When the journal just stops and the laptop boots again by itself, the last rows of `~/.local/state/host-recorder/<day>.csv` tell the ordinary causes apart: `ac` 0 with `bat_pct` near 0 is a flat battery, a hot `pkg_c` is heat.
Neither means the chipset reset it, and the firmware left a crash record in the ACPI BERT table.
The kernel only logs `BERT: [Hardware Error]: Skipped 1 error records`, because the firmware leaves the record's status field at 0.

Intel's `iclg` ([intel/crashlog](https://github.com/intel/crashlog), built with `cargo build --release --manifest-path app/Cargo.toml`) decodes it, once the table's bytes carry a `BERR` prefix:

    mkdir -p ~/logs/bert && { printf BERR; sudo cat /sys/firmware/acpi/tables/data/BERT; } > ~/logs/bert/$(date +%F).berr
    iclg triage ~/logs/bert/*.berr

On 2026-11-07, idle at 47 °C on AC, it read `CRASHLOG_REASON.PMC.21440010H`: a global reset by the PMC, the chipset's power controller, with no CPU core's error captured.
`iclg` holds no decode tables for this chip (product `0x36`), so the reason code stays opaque.
The laptop runs BIOS 310; ASUS's last for it is 311 (2023-02).

## A kernel panic

`kernel.panic` is 0, so a panic holds its message on screen until a hard reset, and nothing of it reaches the journal.
kdump (`./setup kdump`) boots a spare kernel on a panic, which writes the kernel log and a filtered, compressed memory dump to `/var/crash/<timestamp>/` and reboots; it keeps the newest three.
`dmesg.<timestamp>` there is the panic's log, the first thing to read.

rasdaemon (`./setup rasdaemon`) records the hardware errors the machine survives, such as ones the CPU corrected itself.
`sudo ras-mc-ctl --summary` counts them by kind and `sudo ras-mc-ctl --errors` lists each with its time and the unit that reported it; repeated errors from one unit point at failing hardware.

On 2026-11-30, before kdump was on, the laptop panicked with `Timeout: Not all CPUs entered broadcast exception handler`: a fatal machine check (a hardware error the CPU reports itself), where some cores never reached the handler that reads the error registers, so the error itself was never logged.
It was on AC at 66 °C, the kernel log showed nothing before it, the firmware left no BERT record, and the reset cleared the error registers.

## The discrete GPU

The NVIDIA driver powers the dGPU down to D3cold whenever nothing uses it, and
`bin/dgpu` keeps it that way by locking its device files, on AC and on
battery alike, unless a monitor is on one of the dGPU's ports. The dock at the
desk drives its monitors through the Thunderbolt port, which is the iGPU's, so
docked the dGPU stays locked. `dgpu --help` has the commands, the terms and
what runs it when; `./setup dgpu_runtime_pm` installs it.

The lock evicts nothing. A program that opened the dGPU while it was unlocked
keeps it awake until it exits; logging out and in again clears the session's,
and from the next boot the lock is in place before gdm starts. A `dgpu unlock`
typed by hand stands until the next hotplug on the dGPU, driver load, wake
or boot.

`watch dgpu status` is the instrument: card, power state, lock, the dGPU's
outputs, power source.

### What holds

Measured on 2026-09-23, driver 580.178, kernel 7.0.0-34:

- Idle on AC, unlocked: D3cold. Idle on battery, locked: D3cold. The card
  goes to sleep within seconds of its last user exiting, on either.
- gnome-shell holds handles on the card (`nvidia-smi` lists it with 3 MiB)
  and that does not keep it awake.
- On driver 580, the first monitor on a dGPU port in a boot kept the card in
  D0 until the next reboot, logout or no logout. The plug makes nvidia-drm
  create a console framebuffer on the card (`fb1: nvidia-drmdrmfb` in
  `journalctl -k`), 580 blocks power-off for as long as that framebuffer is
  mapped, and the driver never removes it after the unplug
  (NVIDIA/open-gpu-kernel-modules#759; debugfs on 2026-10-31 showed it as the
  only thing on the card). 595 blocks power-off only while the kernel writes
  to it: on 2026-11-04, on 595.99.02, the card went back to D3cold within
  one boot after hours with monitors on dGPU ports.
- At login, logind gives the user an ACL entry on the render node
  (`user:max:rw-`), which the lock does not clear, so `dgpu status` reads
  "unlocked" on a locked card. Opening the render node and querying its driver
  leaves the card in D3cold (2026-10-16); `/dev/nvidia*` carry no ACL and stay
  locked. `agent/tickets/dgpu-lock-survives-logind-acl.md`.
- Resume from hibernate: D3cold, locked.
- A locked card refuses `nvidia-smi` ("Insufficient Permissions") and every
  other open made as the user.
- `sudo nvidia-smi` still reads the card, since root ignores permission bits,
  and wakes it for as long as it runs; it no longer rewrites the device files
  to 0666 (`NVreg_ModifyDeviceFiles=0`, set by the setup step).

### What wakes it

Anything that opens the device files while they are unlocked, for as long as
it holds them:

- NVML readers: `nvidia-smi`, btop's GPU panel (drop `gpu0` from
  `shown_boxes` to keep btop from waking it), `nvtop`.
- CUDA, a Vulkan or EGL app that picks the dGPU, GNOME's "Launch using
  Graphics Card".
- A monitor on a dGPU port (see Ports), for as long as it is connected.
- `dgpu`'s probe of the dGPU's outputs, on a change of its card and after a
  wake, where gnome-shell's own probe follows and would wake it anyway.

The NVIDIA kernel driver also wakes it by itself, for about 20 s, on two
platform events, locked or not:

- A power-profile switch (the fan key cycles quiet, balanced, performance,
  one wake per step). The firmware notifies `\_SB.NPCF`, and the driver's
  NVPCF handler takes a runtime-PM reference to pass the event on.
- A charger plug or unplug, through the driver's power-source handler.

No module parameter guards either handler (580.178.04 and 615.71.09 alike),
and `nvidia-powerd` plays no part: with it stopped, a profile switch still
woke the card in 0.6 s (2026-10-28). A drop in battery percentage does not
wake it on this model. NVIDIA's fix for the NVPCF wake is PR #1299 on
open-gpu-kernel-modules (issue #1300), open as of 2026-10-28; it leaves the
charger wake alone.

Who holds it right now:

    r=$(readlink -f /dev/dri/by-path/pci-0000:01:00.0-render)
    for p in /proc/[0-9]*; do ls -l $p/fd 2>/dev/null | grep -E "/dev/nvidia|$r" | sed "s|^|$(cat $p/comm) |"; done | awk '{print $1, $NF}' | sort | uniq -c

The driver's own view: `cat /proc/driver/nvidia/gpus/0000:01:00.0/power`.
`dgpu`'s runs at boot and on a driver load: `journalctl -b -u dgpu-auto`; after
a wake: `journalctl -b -u dgpu-resume`, and the sleep hook's unlock under
`journalctl -b -u 'systemd-*suspend*' -u 'systemd-*hibernate*'`.
History: the host recorder's `dgpu_port` column (D3cold or D0 every 5 s).

### Traps

- **A monitor on a dGPU port with the card locked.** gnome-shell draws that
  monitor through the dGPU; its next frame fails with `Failed to create EGL
  image from buffer object for secondary GPU` and the session hangs until a
  hard reset, which an unlock afterwards does not undo. On 2026-09-29 a resume
  from hibernate on battery did this. `dgpu` never locks while a dGPU output
  reads `connected` or `unknown`. An output reads what the driver's last probe
  found, and after a hotplug or a wake nvidia-drm leaves that probe to
  gnome-shell, so a monitor just plugged in still reads `disconnected`. `dgpu`
  therefore probes the outputs itself before any decision that could lock: on
  a change of the dGPU's card, from udev before the event reaches gnome-shell;
  after a wake, from the `dgpu-resume` unit once the NVIDIA driver has
  resumed, with the dGPU unlocked by a sleep hook before user processes are
  thawed. At boot and on a driver load it probes only a dGPU in D0, since in
  D3cold the dGPU drives no monitor; during a wake, that decision waits for
  `dgpu-resume`. It cannot stop a `dgpu lock` typed by hand under a monitor,
  nor an installed copy that differs from `bin/dgpu` (`dgpu status` says so;
  `dgpu install` replaces it).
- **Hot-plugging a monitor on a dGPU port.** Plugging a monitor into HDMI or
  the USB-C 3.2 port of a running session crashed gnome-shell, locked or not
  (2026-09-23, 09-30, 10-30): the screen freezes, about 30 s later
  gnome-shell aborts, and you are back at the login screen with everything
  unsaved gone. A session that starts with the monitor in works from the
  start, and so does a monitor on the Thunderbolt port. The journal shows
  `fb1: nvidia-drmdrmfb` at the plug, then `intel: the execbuf ioctl keeps
  returning ENOMEM`. Since `MUTTER_DEBUG_MULTI_GPU_FORCE_COPY_MODE` in
  `nix/home/hosts/zephyrus.nix` and driver 595 arrived together, hotplugs on
  both dGPU ports have come up without a crash (2026-11-02); which of the two
  fixed it is not known. The bug: `agent/tickets/hdmi-hotplug-crashes-gnome-shell.md`.
- **A kernel upgrade without its NVIDIA modules.** Ubuntu phases updates, and
  `apt upgrade` can install `linux-image-X` while holding back
  `linux-modules-nvidia-595-open-X`. Booting that kernel leaves the card on
  the bus with no driver, which is the one state nothing can power down;
  `dgpu status` then says "no dGPU with a driver bound". Before rebooting into
  a new kernel: `ls /lib/modules/<version>/kernel/nvidia-595-open/nvidia.ko`,
  and if it is missing, `sudo apt install linux-modules-nvidia-595-open-generic`.
  Unattended upgrades did the same on 2026-12-13, and `./setup kernel_by_hand`
  now keeps it off kernels. On that boot the idle laptop warmed from 41 °C to
  78 °C in 15 minutes and died, and died again under CPU load 80 minutes later.
  Switching driver series does the same to every older kernel: apt removes
  the old series' modules for all of them, so only kernels that get the new
  series' modules still have a driver.
- **The firmware switch (`dgpu_disable`, Armoury Crate's Eco mode).** Not
  used, and not to be used: on this BIOS both directions run a method
  (`AGOF`/`AGON`) that waits without bound for the card's PCIe link, and Linux
  has powered the root port down by then, so each direction times out after
  30 s. A failed switch-on leaves a "dGPU off" flag in CMOS that can hide the
  card at the next boot. supergfxctl's Integrated mode is that switch; it was
  removed for this reason.
- **A wake that kills the card.** On 2026-09-29 a monitor unplug made the
  driver wake the card, its firmware never came back (Xid 119, then 154), and
  the next hibernate hung in `nvidia-sleep.sh` with the lid shut until the
  power cut out. On 2026-10-28 a profile switch woke it, the GSP firmware
  crashed (Xid 120) and failed to boot again (Xid 154), and three minutes
  later the laptop powered off hard, the journal stopping mid-line; likely
  the dGPU's 98 °C cutoff, unmeasured. Reported on open-gpu-kernel-modules
  issue #1284. `dgpu-wedge-watch` (`nix/home/timers.nix`) tells max to
  reboot when the kernel logs it; only a reboot recovers the card. It happened
  again on 2026-12-26, as the dock was plugged in. The crash is accepted (max,
  2026-12-30): keeping the card off costs a command before each use of its
  ports, and the closed kernel module without GSP firmware, which would
  probably avoid the crash, ends with driver 595 in March 2027 and leaves the
  older 580. Driver 620 still has the crash (open-gpu-kernel-modules #1294).
- **The dock's monitors black after a resume.** On 2026-10-06 the
  thunderbolt driver tore down both DisplayPort tunnels right after a resume
  (`(DP): not active, tearing down` in `journalctl -k`), and the dock's
  monitors stayed black until it was replugged. Replug it into the Thunderbolt
  port; that night it went into the USB-C 3.2 port instead (see Ports).
- **A suspend that never wakes.** On 2026-11-11 and 2026-11-26 the laptop
  went into s2idle and did not come back; the kernel log ends on
  `PM: suspend entry (s2idle)` and only a hard reset recovered it, the screen
  showing the text console. Nothing after the suspend entry reached the disk,
  so where it stopped is unknown. The likeliest cause is the Realtek RTS525A
  SD card reader (`0000:2d:00.0`, root port `00:1c.6`): on most resumes its
  link does not come up (`Data Link Layer Link Active not set`) and its
  resume times out (`rtsx_pci … pci_pm_resume returns -110`). The slot is
  unused, so `./setup card_reader_off` keeps its drivers unloaded (since
  2026-11-27). If a suspend hangs again regardless, boot with
  `no_console_suspend` so the console shows the step it stopped at.
- **`reboot -h 0`** is not a thing on systemd; `reboot`.

## What can reach it

sshd listens on every interface, which `ss` shows and which looks open; `ufw` (`net_harden` in `setup`) drops whatever does not arrive on `tailscale0`, so read `sudo ufw status` for what is reachable. Inside the tailnet that firewall stops nothing, and ssh is key-only (`ssh_harden` in `setup`).
