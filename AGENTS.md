## Philosophy

Everything rebuildable from version control. Dotfiles (public) for all config. `secrets/` is a separate private git repo living as a subdir — committed and pushed independently. It holds anything private or security-relevant; passwords/keys are additionally sops-encrypted on top. If it can't be rebuilt from VC, it's debt.

I'm learning Nix — explain what you do and suggest improvements proactively.

For device inventory, infrastructure, and backup architecture: always read `secrets/README.md` and `secrets/backup/README.md` before working on infra-related tasks. SSH aliases are defined in `nix/home/common.nix` (programs.ssh.matchBlocks).

## Git: Two Repos

`secrets/` is a **separate git repo** nested inside dotfiles. They share no history. When committing or running git commands, always use absolute paths or verify `git rev-parse --show-toplevel` to avoid operating on the wrong repo. Never `cd` into `secrets/` and forget — shell state persists between commands.

- Dotfiles: `git -C ~/.dotfiles ...`
- Secrets: `git -C ~/.dotfiles/secrets ...`

Dotfiles are not exempt from branch discipline: the mechanical-vs-review seam applies here like everywhere — infra-shaped work (timers, backups, notifications, anything with failure modes) is never "just config".

## Credentials

Every SOPS-encrypted credential lives in `secrets/creds/`, split into `env/` (named
variables, reached by `with-secrets <name> <command>`), `raw/` (one value, printed by
`sops -d`) and `notes/` (text a human reads). `with-secrets --list` shows every file and
the variables it defines without decrypting anything. The naming rule and how to add one:
`secrets/README.md`, under Credentials.

## Getting Started

‼️‼️‼️

ALWAYS read README.md and secrets/README.md to get a quick high-level overview of the project structure / setup / usage flow.
ALWAYS read the nix config files etc. first when debugging anything/before answering anything, etc.
And check which host you're on.
NEVER include any work related details whatsoever in commit messages, PRs, issues, or comments, code, ... unless you got an explicit yes on a specific detail, then that detail is allowed. In the private repo, it's fine, and can be documented. The mere mention of the company and stuff like that is ofc fine, but no details about repos, stacks, infrastructure, etc. are allowed. 

‼️‼️‼️

**IMPORTANT: Nix flakes only see git-tracked files.** When creating new `.nix` files, `git add` them BEFORE running `hmswitch`/`nswitch`/any flake command — otherwise the build fails with "path does not exist".

## Issue Tracker

`agent/` is the mx agent repo: a private git repo of its own (branch `dotfiles` of `MaxWolf-01/agent-repos`), which this public repo ignores. The tickets, show directories, prototypes, research, the ADRs (`agent/decisions/`), the glossary (`agent/GLOSSARY.md`) and the map of glossaries (`agent/GLOSSARY-MAP.md`) are committed there with `git -C agent`, never here; `decisions`, `GLOSSARY.md` and `GLOSSARY-MAP.md` at this repo's root are links into it. The mx `tracker` skill has the conventions.

## Claude Code Config

Global `~/.claude` config lives in `~/repos/github/MaxWolf-01/agents` (`claude/`), not here. `.claude/` in this repo is dotfiles-local.

The container hub, `job`, and anything else that prompts agents or runs them is harness machinery and lives in the agents repo (`mx/bin/`, `mx/services/`, `bin/`); here are the units, timers and bindings that run it. Read that repo's `AGENTS.md` and the tickets in flight in its `agent/tickets/` before changing any of it.

`claude` on PATH is a wrapper in front of the real one (`nix/home/claude-token.sh` says how). On zephylux the personal profile runs on its own `/login` and every other profile on its account's token; `clawd use <account>` puts the personal profile's new sessions on that account's setup-token, and `clawd use personal` brings them back (`clawd --help`); on pc each profile always runs on its account's token. A unit that runs claude puts `${config.home.profileDirectory}/bin` ahead of `~/.local/bin`, or it skips the wrapper, and sets `CLAUDE_ACCOUNT_SWITCH=ignore` (`ownLogin` in `timers.nix`), or the switch moves it too. The worker users on pc and xmg19 get their account's token from `clawd push`.

## Scripts (`bin/`)

`bin/` contains standalone scripts on `$PATH` (`~/bin`). These are available everywhere — interactive shells, Claude Code, cron, systemd timers, ssh. Prefer scripts over shell functions for anything that doesn't need to modify the current shell's state (cd, export, source, etc.).

`bin/` holds one-off utilities (clipboard, archive extraction, gitignore-aware tree), restic/backup helpers, and vault publishing tools. Before writing a new tool, `ls ~/bin` — a header comment at the top of each script says what it does. If a common operation is needed repeatedly, add a new script here.

Shell functions that need to affect the current shell (cd, set, source, disown) stay in `zsh/functions`.

Guidelines:
- Include a shebang (`#!/usr/bin/env bash` or `#!/usr/bin/env zsh` if zsh features are needed)
- Include informative error messages — especially for unattended scripts (timers, cron). Print what failed, why, and what to check.
- Python CLIs: use tyro (load `/mx:tyro-cli` skill first).
- Name a helper for the subsystem it serves, not for its verb: `restic-config-name`, not `config-name`. Everything here shares one flat namespace and one tab-completion list.
- A test for a script in a `$PATH` directory (`bin/`, `secrets/scripts/`, `secrets/bin/`) lives in that repo's `tests/`, not beside it — a `.test` file on `$PATH` is autocomplete noise. Everywhere else (`backup/`, for one) a test sits beside what it tests. A tool with one test file has `tests/<tool>.test`; one with several keeps them in `tests/<tool>/`.
- `nix develop -c make test` runs the fast tests, on every change; `nix develop -c make test-full-path` runs the rest. Every `.test` file names its tier, and the Makefile's header says what each tier holds. A test sources `tests/check.sh` or imports `tests/check.py` rather than writing its own copy of what they hold.

## Tmux

Config managed by Home Manager (`nix/home/tmux.nix`). After changes:
```bash
hmswitch && tmux source ~/.config/tmux/tmux.conf
```
Or: `hmswitch` then `Ctrl+a r` inside tmux.

**Scripted layouts:** When creating detached sessions (`new-session -d`), tmux uses a tiny default size (~80x24). Pass terminal dimensions to get correct proportions:
```bash
tmux new-session -d -s "$SESSION" -x "$(tput cols)" -y "$(tput lines)"
```

**When changing keybindings:** Update `docs/tmux-cheatsheet.md` to match!

## Home Manager

Structure:
- `flake.nix` defines all hosts. PC is a NixOS system (with HM as a module); laptops are HM standalone.
- `nix/home/` holds one Home Manager module per concern: a program (`firefox.nix`, `ghostty.nix`, `tmux.nix`, ...), a desktop layer (`desktop.nix`, `gnome.nix`, `wayland.nix`), a toolchain (`dotnet.nix`), the systemd user timers (`timers.nix` and `pc-timers.nix`, one file per host that has them; a timer more than one host runs is a module of its own, such as `helferline-mirror.nix`), a user (`worker.nix`), the list of machines every host tool reads (`machines.nix`), and `common.nix` for what every machine gets. `ls nix/home/` is the index; each module's own options say what it sets.
- `nix/home/hosts/` is per-machine: stateVersion, the imports that pick the tier below, the options a module declares where what it does differs by host (`containerHub`, `sessionCopies`, `tmuxServer`), and, on a host that holds the age key, where it is (`SOPS_AGE_KEY_FILE`). A worker user's record, the hand-written half of its `HOST.md`, sits in `<host>-<user>/`, by the machine's name in `machines.nix`, whatever its config file is called (`zephylux-max/` beside `zephyrus.nix`).
- `docs/<host>.md` is a machine's hardware: which port drives which GPU, thermal limits, traps.
- `nix/nixos/<host>/` is a NixOS host's system config (pc, xmg19); `nix/nixos/` itself holds the modules both import.

Host tiers:
- **CLI** (common.nix): every machine — shell, dev tools, restic, etc.
- **Workstation** (+ desktop.nix, gnome.nix, display server): zephyrus
- **Server / NixOS** (nix/nixos/<host>/): headless. PC is the backup hub and runs pc-timers.nix; xmg19 is a low-trust worker host and a backup target; both carry the GPU queue

Setup flow:
- `./setup host <name>` — sets NIX_HOST, creates dirs. On non-NixOS: also installs Nix + runs first HM switch.
- Non-NixOS (zephyrus): `hmswitch` for subsequent changes
- NixOS (pc, xmg19): `nswitch` (`sudo nixos-rebuild switch --flake ...`; refuses on a non-NixOS host) — rebuilds system + HM together

### Key Nix Concepts

**Pure vs Impure:**
- Pure: references files within the flake (e.g., `../../zsh/zshrc`) — Nix controls them, builds are reproducible
- Impure: references runtime paths (e.g., `${config.home.homeDirectory}/.dotfiles/...`) — Nix can't verify they exist
- Prefer pure paths. Impure is okay for live editing (symlinks that should update without hmswitch)

**stateVersion:**
- Per-machine, set to HM version first installed on that host
- NEVER change it — Nix uses it for data migrations
- On fresh OS install, set to current HM version

**builtins.readFile vs source:**
- `builtins.readFile ../../file` — bakes content in, changes require hmswitch, but rollback restores old content
- `source ~/.dotfiles/file` in initContent — runtime, changes apply immediately, rollback doesn't restore
- If your baked file sources other files, those sourced files are still runtime (hot reload works)

**Credentials:**
- Never put secrets in Nix-managed files (they go to /nix/store, could leak via binary caches)
- Use sops-nix/agenix for secrets, or keep them outside Nix entirely

**zshrc is pure now:**
- Changes to `zsh/zshrc` require `hmswitch` to take effect
- But files it sources (like `zsh/aliases`) are runtime — changes apply on new shell, no hmswitch needed

## NixOS Systemd Services

Custom systemd services need explicit `path` for any package whose binaries the daemon spawns by name. NixOS services get a minimal default PATH — see `agent/knowledge/nixos-systemd-gotchas.md`.

## NixOS on a New Machine

See `docs/nixos-new-machine.md` (disko + nixos-facter + nixos-anywhere).

## Hosts

`hosts` shows every worker user with its machine's live state, and its
subcommands act on the machines (`hosts --help`). `hosts unlock <host>`, run on
zephylux, unlocks what a rebooted xmg19 or pc keeps locked: run it whenever
either was rebooted. Jarvis runs in a VM on pc (`nix/nixos/pc/jarvis-vm.nix`) and
is down until pc is unlocked. What each one's unlock opens is its
`unlock` in `nix/home/machines.nix`.

## sudo by a YubiKey touch

sudo takes a YubiKey touch before the password: pam_u2f on zephylux, and on pc
and xmg19 pam_rssh through a second ssh agent, forwarded only there, that holds
only the YubiKeys' sk keys. Setup, the checks and how to back out:
`docs/sudo-touch.md`.

## SFTPGo File Drop

The only service on pc with a public (non-tailnet) surface. Manage accounts with
`bin/sftpgo-user`. Bootstrap, operational traps and how to debug a dead public
URL: `docs/sftpgo.md`. Why each setting is what it is: `nix/nixos/pc/sftpgo.nix`.

## Sharing a page

`bin/share` puts an HTML page, a file or a folder online at `share.mwolf.dev`,
behind a random path, until `share rm` takes it down; it runs on the laptop,
which holds the share root. What it refuses goes to the SFTPGo drop.
`share --help` says how.


## DNS

Tailnet-wide: every device resolves through Quad9's filtering resolver, pushed
with `tailnet dns push` (`bin/tailnet`) from `secrets/tailscale/dns.json`.
Servers (pc, jarvis, yapit-prod) are opted out. Never add `Domains=~.` to a
resolved config — it ties with tailscaled's own catch-all and silently defeats
filtering. `dns-blocked` answers "is this domain blocked, or does it not exist";
`dns-filter off` turns filtering off on zephylux for a few minutes. Chain,
gotchas, and the captive-portal escape (`portal`): `docs/dns.md`.

Mullvad exit node: `vpn` (`bin/vpn`). Its watcher service (`vpn watch`) is the
one process that changes the exit node, and the `vpn` commands are its clients.
It moves off a node Cloudflare blocks for Chrome-family clients (Electron apps
break, browsers work), one that reports itself offline, and one that goes
silent; what it does and why: `vpn --help`. A slow or lossy node it never moves
off; it turns the dot amber instead.
The watcher also publishes the exit node's state, shown as a dot in the top bar
by the GNOME extension in `desktop/vpn-dot`.

## Monitoring

Scheduled jobs record every run in `~/logs/runs/<unit>.jsonl` (`bin/run-log`)
and notify only what needs a person: restic failures, and `bin/overdue-check`
for anything that stopped succeeding. Never add a notification to a job without
reading why it is silent first. Layers, bounds, the dashboards, and what to do
when one of them goes red: `docs/monitoring.md`.

## Lifelog

Lifelog, its collectors, the mail and WhatsApp copies and `jarvis-sync` run on one
machine: `lifelogOn` in `nix/home/lifelog.nix` says which, and moving them is that
word and `lifelog-carry` (`--help`). On pc they live in the lifelog home, a home
directory of its own on the encrypted dataset, so a `~/data/...` or
`~/Documents/lifelog` of theirs is below it. From either machine, `lifelog-home
<command>` runs a command there (`lifelog-home --help`), and `lifelog` and `notmuch`
go there by themselves. What only the laptop has, `lifelog-push` carries to pc every
30 min. pc keeps none of it readable until it is unlocked: the jobs skip, and say so.

## Mail

max's Proton mailbox is mirrored to `~/data/proton-mail` (where lifelog runs, every
15 min) and searchable with `notmuch` (`notmuch search`, `notmuch show`;
`proton-mail-mirror` pulls now). `lifelog mail` reads it as one row per
message, its body as text; Jarvis reads the same view of the copy `jarvis-sync`
ships. Read the local copy; never talk to Bridge's
IMAP or SMTP directly, and never send mail. Setup and limits:
`nix/home/proton-mail.nix`.

## WhatsApp

The phone's newest WhatsApp backup is mirrored, decrypted, to `~/data/whatsapp`
(where lifelog runs, hourly, `whatsapp-chat mirror`); `lifelog-home whatsapp-chat`
prints a chat from it, and `lifelog whatsapp` reads it as one row per message, which Jarvis
reads from the copy `jarvis-sync` ships. The backup key never leaves that machine.
`whatsapp-chat --help` says how.

## Phone usage

`phone-usage-collect` (hourly, where lifelog runs) records the phone's app usage for lifelog; its `--help` says how.

## Recordings

`rec` records the best microphone plugged in; `rec --help` says how.

## Location

`locations-collect` (hourly, where lifelog runs) pulls the phone's GPSLogger fixes from the endpoint in `secrets/location-endpoint/` into lifelog; its `--help` and `secrets/location-endpoint/setup` say how.

## Knowledge Base Publishing

The Obsidian knowledge vault (`~/repos/obsidian/knowledge-base/`, separate repo with its own CLAUDE.md) publishes selectively to a Quartz site via:

- **`vault-triage`** (`~/bin/`) — curses TUI for triaging unpublished notes into whitelist or blacklist
- **`vault-sync`** (`~/bin/`) — copies whitelisted notes to the quartz repo's `content/` dir, and uploads the media they reference to R2 instead (below)
- **Pre-push hook** (`git/hooks/quartz-sync-pre-push`) — runs `vault-sync` under `with-secrets cloudflare-mwolf-dev-workers` when pushing the vault, then commits and pushes the quartz repo; a failed upload aborts the push, and so does a Quartz checkout whose `quartz.config.ts` sets no `mediaBaseUrl`
- **`whitelist.json`** and **`blacklist.txt`** live in the vault repo (data, not tooling)

The quartz repo (`~/repos/obsidian/quartz-knowledge-base/`) deploys to the Cloudflare
Worker `mwolf-dev` on push to `v4` (`.github/workflows/deploy.yml`). The Worker serves
mwolf.dev and www.mwolf.dev, and that repo's `wrangler.jsonc` says how.

The site's images, videos, `.mp3` recordings and PDFs live in the R2 bucket `mwolf-dev-media` on max's
Cloudflare account, flat by file name, and the site links them at
`https://media.mwolf.dev/<file name>` (Quartz's `mediaBaseUrl`). The bucket is
reached only through that custom domain; its `r2.dev` URL is off. It was made
with two R2 API calls: `POST accounts/<id>/r2/buckets` (location hint `weur`),
then `POST .../r2/buckets/mwolf-dev-media/domains/custom`. It only grows: media
no note references any more stays. A file changed under the same name keeps its
URL, so Cloudflare's cache serves the old bytes for a few hours.

## What stays outside Nix

- Ubuntu-specific apt packages (libfuse2, ubuntu-drivers, ubuntu-restricted-extras) — system-level
- NVIDIA drivers — `sudo ubuntu-drivers install` via `./setup ubuntu`

# Rime MCP

ALWAYS reach for the `rime` MCP server before a web search when adding or changing ANYTHING Nix: options, builtins, packages, flake introspection, manual and wiki lookups. The server lists its own tools. Web search is for tutorials, hard debugging, and community patterns the docs do not cover.
