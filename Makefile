# Run inside the devShell, which carries the tools the tests need: `nix develop -c make test`.
#
# Every *.test file names its tier on a line of its own near its top, which is where these targets read it:
#   # tier: fast                          touches nothing outside the checkout and a scratch directory:
#                                         no browser, desktop, tmux, systemd, network or sleeps
#   # tier: full-path (what it drives)    the real thing, end to end
# `make test` runs the fast files, `make test-full-path` the rest, and both refuse a file that names neither.
# A file exits 77 to skip, after a line `skip: <why>`; one that skips only some of its cases prints a line
# `skip <what>: <why>` for each and passes. The run ends by naming every skip, whole or in part, and every failure.

SHELL := bash

# Every *.test file in the repo, less one deleted but not yet staged.
TESTS = $(wildcard $(shell git ls-files --cached --others --exclude-standard '*.test'))
FAST = $(shell grep -lx '# tier: fast' $(TESTS))
FULL_PATH = $(shell grep -lE '^# tier: full-path( |$$)' $(TESTS))
UNDECLARED = $(filter-out $(FAST) $(FULL_PATH),$(TESTS))
# How many test files run at once; `make test JOBS=1` runs them one by one.
JOBS ?= $(shell nproc)

.PHONY: install test test-full-path

# Seconds a file may run before it is stopped and counted as failed. A script's dependencies install before its clock
# starts, so a cold uv cache does not read as a hang.
test: TIMEOUT = 60
test:
	@$(call run-tier,$(FAST))

test-full-path: TIMEOUT = 600
# Below the fast tier's priority, so a `make test` run beside it keeps the pace its 60 s assume.
test-full-path: NICE = nice -n 10
test-full-path:
	@$(call run-tier,$(FULL_PATH))

# The files run in parallel, and each one's output is printed whole once it ends.
define run-tier
$(if $(UNDECLARED),$(error these files name no tier: $(UNDECLARED)))
results=$$(mktemp -d); \
$(call run-files,-j$(JOBS) --output-sync=target,$(1)) \
skipped=$$(sort "$$results/skipped" 2>/dev/null); partly=$$(sort "$$results/partly" 2>/dev/null); \
failed=$$(sort "$$results/failed" 2>/dev/null); rm -rf "$$results"; \
[ -z "$$skipped" ] || { echo; echo "skipped:"; sed 's/^/  /' <<<"$$skipped"; }; \
[ -z "$$partly" ] || { echo; echo "skipped in part:"; sed 's/^/  /' <<<"$$partly"; }; \
[ -z "$$failed" ] || { echo; echo "failed:"; sed 's/^/  /' <<<"$$failed"; exit 1; }
endef

# Playwright's browser, which the page tests drive.
install:
	uv run --with playwright playwright install chromium-headless-shell

# Seconds a file stopped at its timeout has to end before it is killed.
KILL_AFTER = 10
# Bytes past which no file a test writes grows.
FILE_LIMIT = 2147483648

RUNTIME_DIR := $(wildcard /run/user/$(shell id -u))
NO_USER_BUS = $(if $(RUNTIME_DIR),--perms 0700 --tmpfs $(RUNTIME_DIR)) --setenv DBUS_SESSION_BUS_ADDRESS unix:path=/dev/null
# The agent that signs commits is in the runtime directory, so git signs none here.
UNSIGNED = --setenv GIT_CONFIG_COUNT 1 --setenv GIT_CONFIG_KEY_0 commit.gpgsign --setenv GIT_CONFIG_VALUE_0 false

# Each file runs in a PID namespace of its own (bubblewrap), so nothing it started outlives it, whatever session it
# moved that to, and however the file or the make running it ends. Its TMPDIR is a directory of its own, removed once
# the file has ended, with a path short enough for the unix sockets the tests make under it.
# Some of what a file drives refuses to run in one: `systemctl --user` refuses a caller in another PID namespace than
# the user manager's, and ssh a config file whose owner, root, the namespace's user mapping shows as nobody. A file
# that drives either says so on a line `# runs outside the namespace: <why>` among its first five, and runs in a systemd
# scope of its own instead, killed whole once the file ends. The scope's own deadline kills it where the make running it
# was killed first. A tmux pane runs in a scope of tmux's own, and ends on the hangup its server's death sends it.
# The namespace has no user bus: a tmux asks systemd over it to move its pane, by pid, into a scope, and systemd takes
# the namespace's pid for the host's process of that number, which then dies with the test's scope. The runtime directory
# is empty there too: a process without the bus's address in its environment looks for the socket in it.
# A sub-make given no files would run the default goal instead.
run-files = $(if $(2),$(NICE) $(MAKE) --no-print-directory -k $(1) RESULTS=$$results TIMEOUT=$(TIMEOUT) KILL_AFTER=$(KILL_AFTER) FILE_LIMIT=$(FILE_LIMIT) $(patsubst %,run/%,$(2));)

run/%:
	@$(if $(RESULTS),,$(error run/$* is run by `make test` or `make test-full-path`, which collect its result))
	@echo "== $*"; log="$(RESULTS)/$$(tr / _ <<<'$*').log"; \
	if grep -q '^# /// script' $* && ! uv sync --script $* --quiet; then \
		echo "$*: its dependencies did not install" >> "$(RESULTS)/failed"; exit 0; \
	fi; \
	start=$$(date +%s); unit="test-$$(systemd-escape -- '$*')-$$$$"; scratch=$$(mktemp -d /tmp/t.XXXXXX); \
	( if head -n 5 $* | grep -q '^# runs outside the namespace: '; then \
		TMPDIR=$$scratch systemd-run --user --scope --quiet --collect --unit="$$unit" \
			-p RuntimeMaxSec=$$(( $(TIMEOUT) + $(KILL_AFTER) + 30 )) \
			prlimit --fsize=$(FILE_LIMIT) timeout -k $(KILL_AFTER) $(TIMEOUT) ./$* < /dev/null 2>&1; rc=$$?; \
		systemctl --user kill --signal=SIGKILL "$$unit.scope" 2>/dev/null; \
	  else \
		TMPDIR=$$scratch prlimit --fsize=$(FILE_LIMIT) bwrap --unshare-pid --die-with-parent --dev-bind / / --proc /proc $(NO_USER_BUS) $(UNSIGNED) \
			timeout -k $(KILL_AFTER) $(TIMEOUT) ./$* < /dev/null 2>&1; rc=$$?; \
	  fi; rm -rf "$$scratch"; exit $$rc ) | tee "$$log"; rc=$${PIPESTATUS[0]}; \
	case $$rc in \
		0) grep '^skip ' "$$log" | sed 's|^|$*: |' >> "$(RESULTS)/partly" ;; \
		77) echo "$*: $$(sed -n 's/^skip: //p' "$$log" | tail -1)" >> "$(RESULTS)/skipped" ;; \
		124|137) echo "$*: stopped after $(TIMEOUT) s" >> "$(RESULTS)/failed" ;; \
		*) echo "$*" >> "$(RESULTS)/failed" ;; \
	esac; \
	echo "-- $* took $$(( $$(date +%s) - start ))s"
