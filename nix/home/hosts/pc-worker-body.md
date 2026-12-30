## Available

@TOOLCHAIN@, plus `nix` with flakes so a project's own `nix develop` works,
rootless `docker` confined to this user, `claude` with the `mx` plugin, and the
public internet. Anything else a project needs comes from its own setup target,
inside the worktree.

A test suite, a build or any other command that fills the machine for minutes runs
through `room run`, which waits until there is room:
`room run --needs 4G -- make test`. What runs without it may hold 3G together
with its shell or its `job`; the kernel ends it past that, and you are told so.
`room list` shows what runs heavy here and what comes next.

This is NixOS: `/usr/bin` holds `env` alone and `/bin` holds `sh` alone.
System binaries are under `/run/current-system/sw/bin`, which a systemd unit
or a script written for another host's PATH has to be given here.

## Belongs elsewhere

- **Work needing GitHub.** No credentials here: `gh` is unauthenticated and
  nothing can push or open a PR. History arrives by push from the orchestrator
  and leaves the same way.
- **Work needing the GPU.** Never a default pick. The card, a GTX 1650 with 4G,
  is here and nothing stops you, but a ticket runs on it only where it says to
  use pc's GPU; otherwise the work goes back. Where it does, every GPU job runs
  through `gpu-run`, which queues it behind every user's and runs them one at a
  time: `job run train -- gpu-run --eta 2h -- room run --needs 6G --processes 2 -- python train.py`. `gpu-queue`
  shows what runs and what waits, and `gpu-run --help` says the rest.
- **Work needing KVM.** `/dev/kvm` belongs to Jarvis's VM alone, so a NixOS VM
  test (`runNixOSTest`, the dotfiles' `tests/*-vm.nix`), a disk image built in a
  VM, or an Android emulator goes to xmg19. Nix refuses such a build here with
  `Required features: {kvm}`.
- **Work needing another machine on the network.** Only the orchestrator's side
  can reach one.
- **Driving a real browser.** Headless renders work; a session you can click
  does not.

## After a reboot

pc comes back with max's age key, SSH key, encrypted datasets and lifelog's volume locked, and
its backups skip until they are unlocked; work here runs regardless. When
`hosts` shows pc up for less than a day, the orchestrator runs
`hosts unlock pc` on zephylux once.
