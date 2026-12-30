max's machines, rebuildable from version control: dotfiles (public) for config, `secrets/` for anything private or security-relevant.
What can't be rebuilt from here is debt.
He is learning Nix: explain what you do there and suggest improvements.

Read `README.md` and `secrets/README.md` before anything else, `secrets/backup/README.md` too for backups, and check which host you are on.
Read the config behind a thing before you debug it or answer about it.

## What this file holds

Every session pays for every line here, so a line earns its place by a rule, a trap, or a tool agents keep forgetting, said once and in one line.
Everything else is found where it lives: `ls bin` (the names say what is there), a script's `--help` or header, the comments of a `.nix` file, `docs/`.
A new script, timer or service adds no line here; it gets a good name and a good `--help`.

## Rules

- This repo is public. Work details (repos, stack, infrastructure) go in no commit, PR, issue, comment or code without max's yes to that very detail; the company's name is fine, and `secrets/` may hold them.
- `secrets/` is a git repo of its own inside this one, and so is `agent/` (tickets, ADRs, glossary, research). Commit with `git -C` and an absolute path, never by `cd`.
- Timers, backups, notifications, anything that can fail unattended, is reviewed work and never "just config".
- Nix flakes see only files git tracks: `git add` a new one before any build.
- Before a web search on anything Nix (options, packages, builtins, manual, wiki), ask the `rime` MCP server.
- Nothing secret goes in a file Nix manages, since it ends in the world-readable `/nix/store`. Credentials are sops files in `secrets/creds/`: `with-secrets --list`.
- Never change a `stateVersion`.
- Never add a notification to a scheduled job before reading in `docs/monitoring.md` why it is silent.
- Never send mail, and never speak to Proton Bridge directly: read the mirror with `notmuch`.
- Never add `Domains=~.` to a resolved config: it ties with tailscaled's and silently turns DNS filtering off.

## Traps

- `nix/home/` is one module per concern, `nix/home/hosts/` one file per machine, `nix/nixos/<host>/` a NixOS machine's system.
- `hmswitch` applies Home Manager on zephylux, `nswitch` the system on pc and xmg19, `deploy <host>` another machine's from here.
- `zsh/zshrc` is baked in and needs a switch; what it sources (`zsh/aliases`, `zsh/functions`) and all of `bin/` are live.
- A tmux keybinding changes in `nix/home/tmux.nix` and in `docs/tmux-cheatsheet.md`.
- A NixOS service finds only the programs its `path` names: `agent/knowledge/nixos-systemd-gotchas.md`.
- A unit that runs `claude` puts the profile's `bin` ahead of `~/.local/bin` and sets `CLAUDE_ACCOUNT_SWITCH=ignore` (`keep` where it renews a session): `ownLogin` in `nix/home/timers.nix`, `nix/home/claude-token.sh`.
- After pc or xmg19 rebooted, run `hosts unlock <host>` on zephylux; Jarvis, a VM on pc, is down until then.
- The hub, `job`, and whatever prompts or runs agents live in the agents repo (`~/repos/github/MaxWolf-01/agents`); here are only their units, timers and keybindings. So does the global Claude config; `.claude/` here is this repo's own.

## Writing a script

- Only what must change the current shell (`cd`, `export`) is a function in `zsh/functions`; the rest is a script in `bin/`.
- Name it for what it serves, not for its verb (`restic-config-name`): every name shares one completion list.
- An error message of an unattended script says what failed, why, and what to check.
- Its tests are in `tests/`, not beside it in `bin/`: `tests/<tool>.test`, or `tests/<tool>/` for several. `nix develop -c make test` on every change; the Makefile's header has the tiers, `tests/check.{sh,py}` the helpers.

## Read before you touch

| Touching | Read |
| --- | --- |
| DNS, a captive portal | `docs/dns.md` |
| scheduled jobs, dashboards, a red one | `docs/monitoring.md` |
| sudo, the YubiKeys | `docs/sudo-touch.md` |
| the file drop on pc, the one service open to the internet | `docs/sftpgo.md` |
| mwolf.dev, the vault's publishing, its media | `docs/publishing.md` |
| a machine's hardware | `docs/<host>.md` |
| a new NixOS machine | `docs/nixos-new-machine.md` |
