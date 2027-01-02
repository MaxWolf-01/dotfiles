# Monitoring

Every scheduled job here — backups, syncs, the DNS audit, yapit's weekly
report — writes down what it did. A notification is reserved for something that
needs a person and will not resolve itself.

Five layers carry the rest:

| Layer | What it holds | Where |
| --- | --- | --- |
| Job run log | one JSON line per run: outcome, why, the run's own numbers | `~/logs/runs/<unit>.jsonl`, appended by `bin/run-log` |
| Run output | what a run printed, for 90 days | `~/logs/runs/output/<unit>/`, kept by `bin/run-log exec` |
| Past days' journals | the journal of the laptop, pc and xmg19, one file a day, for a year | `~/logs/journal/<machine>/`, kept by `bin/journal-days`; xmg19's is on the laptop |
| Overdue watchdog | the one job whose purpose is to alert: one email naming every unit that stopped succeeding | `bin/overdue-check`, daily on both hosts |
| Dashboards | one static HTML page per topic, rebuilt on a timer, read when there is time | `~/Documents/dashboards/` |

The split answers two ways this setup failed before. A message on every green
run teaches you to swipe the channel away, and the red one goes with it. A job
that skips — locked dataset, phone away, unreachable backup target — exits 0
having done nothing, which from the outside is indistinguishable from a run
that worked; phone backups were dead for months that way, and the incident is
in `secrets/backup/README.md`. Only the job itself knows which of the two it
did, so it writes that down, and the watchdog reads the record instead of the
exit code.

## An alert arrived

Alerts are email, delivered by `bin/alert-send`; the channel — who sends, who
receives, over what — is `secrets/monitoring/alert.conf`, and the reasoning is
`decisions/0002-alerts-by-email.md`. Senders that keep a job run log record
what became of the delivery as `stats.alert` in their line; the watchdog goes
further and logs its run as `fail` when its alert could not be delivered, so a
dead channel shows as a red row here and, once its ok lines stop, as an alert
from the other host.

Everything that can send one, and where it points:

| Subject | Sender | What it means | Where to look next |
| --- | --- | --- | --- |
| `❌ <unit> - Backup Failed` | `backup/restic_backup.sh` | that run left no snapshot; the message carries restic's own error | the same run is a `fail` line in `~/logs/runs/<unit>.jsonl`, whose `output` is what the run printed |
| `⚠️ <unit> - Integrity Check Failed` | `backup/restic_backup.sh` | `restic check` found damage in the repository; the message, the attachment, and the `output` the job run log names carry restic's full output | `/backup-audit <unit>`, which opens the repo and reports what is broken |
| `🕸️ <n> overdue: <unit> +<rest>` / `🕸️ <n> expiring: <credential file> +<rest>` / `🕸️ <n> unchecked: <unit> +<rest>` | `bin/overdue-check` | under `Overdue:`, a unit or repo with no successful run inside its bound. Under `Expiring:`, a credential in `creds/env/` near the date its `<NAME>__VALID_UNTIL` gives, a Claude Code setup-token's `CLAUDE__VALID_UNTIL` among them (how near: `overdue-check --help`). Under `Could not check:`, one whose evidence could not be read at all: a repository that answers but cannot be opened, a credential with no date, or an age key still locked after a reboot | overdue: the unit's job run log, then its bound (below). Expiring: the line names the renewal. Could not check: `/backup-audit`, which opens the repositories |
| `⚠️ Yapit health` | `scripts/report.sh` in `~/repos/code/yapit-tts/yapit` | the week's report found issues | the report itself, on the yapit dashboard |
| `❌ / ⚠️ / ✅ yapit deploy: <commit>` | `scripts/deploy.sh`, run by hand from the yapit repo | a production deploy failed partway (`❌`), went out unverified or left a worker host behind (`⚠️`), or shipped (`✅`) — deploys are rare and hand-run, so completion mails too | the mail names what went wrong; then the deploy terminal output and `/opt/yapit/deploys.log` on yapit-prod |
| `✅ / ❌ instagram-saves: ...` | `secrets/scripts/instagram-saves --logged-in --record`, daily on zephylux (the `instagram-saves` unit in `timers.nix`) | every saved post that needed a login was requested (`✅`, once per export; the timer stays and idles until the next one), or the run broke (`❌`). A refused session mails nothing; a week of runs that download nothing is an overdue mail | the job run log on zephylux, whose `reason` says why the Firefox session was refused, then `ledger.tsv` in `~/data/encrypted/instagram-saves` on pc. A refused session is fixed by logging in to Instagram in Firefox on zephylux |
| `💶 Officebuddy <invoice>: <amount> due <date>` / `⚠️ Officebuddy invoice unreadable: <subject>` | `bin/officebuddy-invoice`, daily where lifelog runs | not an alarm: a new Officebuddy invoice to pay, with a QR code George scans (`💶`), or one whose PDF could not be read for certain or names another account than the invoices before it, so it carries no code (`⚠️`); check it before paying it by hand | the invoice PDF attached to the mail; `⚠️` names the message to `notmuch show` |
| `💶 <product>: €<price> at <shop> (target €<target>)` | `bin/price-watch`, daily on pc | not an alarm: a product on `secrets/price-watch.toml` fell to its target price, in stock; once per crossing | the product page the mail links; past prices in `~/.local/state/price-watch/observations.jsonl` on pc |
| `💶 Deal: <title>, €<price> (<site>)` | `bin/deal-scout`, 4× daily on pc | not an alarm: a new listing on one of the sites in `secrets/deal-scout.toml` (or a previously seen one whose price dropped clearly) was judged a strong deal against what the same card is offered for used, Geizhals' price for a new one and its 1-year history, launch price, and max's note, and again on its own page's text and pictures; `Mind:` says the price may be for one piece of several, or an old one; once per price level | the listing and Geizhals links in the mail; seen history in `~/.local/state/deal-scout/seen.jsonl` and runs in `~/logs/runs/deal-scout.jsonl` on pc |
| `❌ memory-test: <host>'s RAM fails, <n> errors` | `bin/memory-test --record`, weekly on pc (`nix/nixos/pc/hardware-alerts.nix`) | `stressapptest` found bits the RAM did not keep: everything the host writes, backups included, may be silently wrong until the RAM is replaced | the failing addresses in the mail; the run in `~/logs/runs/memory-test.jsonl` |
| `🗄️ ZFS … for <pool> on <host>` / `🗄️ ZFS device fault for pool <pool> on <host>` | zed on pc, through `nix/nixos/pc/hardware-alerts.nix` | ZFS found data errors, a scrub or resilver finished on an unhealthy pool, or a disk faulted, degraded or went missing; at most one per event class an hour | `zpool status -v <pool>` on the host |
| `💽 <smartd's subject>` | smartd on pc, through `nix/nixos/pc/hardware-alerts.nix` | a tank disk or the NVMe reported a SMART problem: failing health, new reallocated or pending sectors, a failed self-test, or a critical temperature; repeated after 1, 2, 4, … days while it lasts | `sudo smartctl -a <device>` on pc; with ZFS still healthy, order a replacement disk |
| `🗄️ tank on pc is <n>% full` | `zpool-fill-check`, weekly on pc (`nix/nixos/pc/hardware-alerts.nix`) | tank passed 75%; ZFS slows down past ~80% | `zfs list -o name,used -s used -r tank`; grow the pool or free space |
| `✅ <unit>: done, unplug the disk` / `❌ <unit>: <what failed>` | `bin/cold-backup --notify <disk>`, started on pc by plugging in a cold disk (`nix/nixos/pc/cold-backup.nix`); the unit is the disk's `unit` in `nix/nixos/pc/cold-disks.json` | that disk's cold copy finished and it can come out, or it did not update | `journalctl -u <unit>` on pc; the run in `~/logs/runs/<unit>.jsonl` |
| `CF firewall sync failed` | `scripts/sync-cf-firewall.sh`, hourly cron on yapit-prod | the Hetzner firewall could not be updated with current Cloudflare IPs | `/var/log/cf-firewall-sync.log` on the VPS |

Nothing else sends on its own. A green backup, a skipped one, an integrity
check whose connection dropped under it, a newly blocked domain, an exit node
rotation: job run log and dashboard only. `🔍` in a
yapit title means the report had no readable status line, so the setup could
not tell whether the agent found anything and says so rather than staying
quiet.

## Job run logs

The envelope and the vocabulary are in `bin/run-log --help`: `ok`, `skip`, `fail`,
the reason a skip or a fail must carry, and the per-job `stats` object. Each
host writes its own logs and nothing collects them into one place, so pc's are
read over ssh by whatever needs them.

```bash
jq -R 'fromjson?' ~/logs/runs/working-rsyncnet.jsonl  # every run, oldest first
jq -R 'fromjson? | select(.outcome != "ok")' ~/logs/runs/*.jsonl  # everything that did not work
ssh pc cat logs/runs/phone-sync.jsonl | jq -R 'fromjson?'
zstdcat "$(tail -n 1 ~/logs/runs/working-rsyncnet.jsonl | jq -r .output)"  # what the last run printed
```

`-R 'fromjson?'` passes over a line that does not parse. A full disk or a crash
leaves half-written ones, and a plain `jq .` stops at the first.

A `skip` says a precondition the job does not control was absent, so it
deliberately did nothing: expected, and never an alert on its own. A skip
streak that never ends becomes visible through the watchdog bound below.

Not to be confused with the model run log, `~/logs/agent/runs.jsonl`: one line
per model run made through the mx plugin's `model-runs`, and what it cost;
`model-runs report` rolls it up per call site.

## "unit X hasn't run in N days — is that a problem?"

`secrets/monitoring/overdue.conf` is the written answer, one line per unit and
host; its header says what each column is for. `bin/overdue-conf` defines and
validates that syntax, and every reader goes through it — the watchdog and the
three dashboard collectors — so a line cannot mean two things. Restic repos are
not in that file: each carries its own bound as `max_age_days` in
`secrets/backup/restic/<repo>/_common`. The prunes on
rsync.net are in it, as `<unit>-prune`: max runs `restic-prune` by hand, and the
overdue mail says when the next one is due.

```bash
overdue-check --dry-run          # the full check, printed, sends nothing
overdue-check --help             # bounds, hosts, what counts as a success
systemctl --user start overdue-check.service
```

A red `overdue-check.service` means the watchdog itself could not run. Finding
something overdue is exit 1, which the units count as success — the email is
how that gets reported, not the unit's state.

Both hosts run the check daily and each judges the other's units over ssh
(`nix/home/timers.nix`, `nix/home/pc-timers.nix`). pc runs the bounds as
written; zephylux adds `--extra-days 7`, so pc alerts first and zephylux only
speaks up about what pc stopped saying — one message out of a healthy setup,
and a dead pc still surfaces a week later.

A host or backup target that cannot be reached is skipped rather than alerted,
and printed on stdout only. That silence is bounded: a repository the probe
cannot open is dated from the job run log of whichever host makes that backup, and
an outage outlasting the repo's `max_age_days` alerts with the unreachability
named. A repository nothing can date (no job run log on the host that backs it up)
is reported, not skipped. An rsync.net repository the other host backs up into
cannot be opened from here, so it is dated by when its snapshot directory last
changed, which a prune does too. The mechanics are in the comments at the top of
`bin/overdue-check`.

## Dashboards

Five pages: `backups.html`, `dns-vpn.html`, `yapit.html`, `activity.html` and `finance.html`, each in
`~/Documents/dashboards/`.
The activity and finance pages are rebuilt where lifelog runs (`nix/home/lifelog.nix`): on pc they lie in the
lifelog home, and pc's hub lists them.
The index of them, and of every other page a job rewrites (the retros, the
update review), is the reports entry on the container hub's home. A job adds its
page by naming it in its run log line (`run-log --page`). A click on a report's
"seen" there appends a line to `~/logs/looks.jsonl`. The browsing-time page is
not on it: a server renders it on request, so no run line names it. The pages
do not link each other.

Each page is one self-contained file written by its own collector,
`secrets/scripts/dashboard-<topic>`, on a timer.
Three go hourly.
The two that re-read years of records each run go less often: the activity
page daily, the finance page twice a day, after each Erste fetch.
`dashboard-<topic> --help` says what that page reads and from where;
`--json` prints the same data unrendered, where the collector has one. They live
in `~/Documents` because Firefox runs firejailed and can see that directory, and
a symlink into `~/.dotfiles` dangles inside the jail.

The activity page watches no job. It draws when this machine was
in use, from the records the day left behind anyway — editor and browser
heartbeats, browser history, agent prompts, commits, the phone, sleep — as a
raster of every day against the hour of day, one day or one week in detail, a
weekday punchcard and monthly hours. It shares the shape of the others because
the shape is what makes a page durable: one file, one collector, one timer, one
bound.

The finance page watches no job either. It draws what max earns, spends and
owns since 2019, every figure from lifelog's finance views, and an explorer
panel beside the charts lists the bookings behind any figure clicked. Its
header gives the age of each source the views read, and marks one too old to
pass for current. Erste is fetched twice a day; the other sources are exports
max makes by hand, which `secrets/lifelog/lifelog/catalog.toml` lists. It is the
one page that carries code it did not write: trellis, its panel library. The
collector fetches trellis and the page's fonts once, pinned by hash, and puts
them inside the file.

Every figure on a page, repository sizes included, was measured by the job that
wrote it down: a collector reads records, never a restic repository, and the
buttons copy prompts and commands to the clipboard for you to run. A source
that cannot be read keeps its last reading and the header says how old it is,
which is how the backups page survives pc being asleep.

```bash
systemctl --user start dashboard-backups.service   # rebuild now
dashboard-backups --json | jq '.repos[] | select(.state != "ok")'
```

Each collector logs its own runs and carries a bound in `overdue.conf`, so a
page that silently stopped refreshing is itself an overdue unit.

## A row is red

The row's note names the cause; it comes from the job run log line the job wrote.
From there:

1. `jq -R 'fromjson?' ~/logs/runs/<unit>.jsonl` — the failing run in full, including the
   path to whatever log it left behind.
2. `journalctl --user -u <unit>.service` — what the process printed, when the
   job run log line is missing or says nothing useful. On pc, prefix with
   `ssh pc`, and drop `--user` for the YouTube download and the memory test,
   the watched units that run as system services. For a day the journal no
   longer holds, `zstdgrep <unit> ~/logs/journal/<machine>/<day>*.log.zst`.
3. `/backup-audit [unit|host]` — the deep pass for backups, and the only thing
   here that opens the repositories: are the snapshots the job run logs claim
   really there, is anything damaged, what changed. It costs minutes, so it
   runs on demand; the dashboard's buttons copy the prompt that starts it. A
   Claude Code command in this repo, `.claude/commands/backup-audit.md`.

## Adding a job to all this

1. Have the job call `bin/run-log` on every path it can end on, including the
   ones where it deliberately does nothing. Reach it by a path relative to the
   script — systemd units pin their own PATH and none of them carries `~/bin`.
   Where what it prints is worth more than the journal's days, run it under
   `run-log exec`, as the first lines of `backup/phone_sync.sh` do; its unit's
   PATH then needs `gnugrep` and `zstd` beside `jq`.
2. Add its line to `secrets/monitoring/overdue.conf`.
3. Run it once. A unit with no successful run on record reads as overdue from
   the moment its line exists, so seeding it stops the next morning's alert
   being about the line you just added.
4. If it rewrites a page of its own, name it in its run log line (`--page`, and
   `--headline` for the numbers on it a reader acts on), and it is on the hub's home.
5. If it belongs on a page, add its row to that topic's collector. Bounds,
   cadence and which host runs what are read from the config, the job run log and
   the timer files — a collector states none of them itself.
