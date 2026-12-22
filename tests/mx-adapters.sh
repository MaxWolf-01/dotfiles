# Sourced by a test of a tool that reaches the base harnesses through mx's adapters, before it moves HOME: MX_ADAPTERS
# is where they are for the rest of the test, and $adapters too. Skips the file where this host has none.
adapters=$("$(dirname "${BASH_SOURCE[0]}")/../bin/mx-adapters" 2>/dev/null) || skip "mx's adapters are not here (bin/mx-adapters)"
export MX_ADAPTERS=$adapters
unset CLAUDE_CONFIG_DIR XDG_STATE_HOME  # which would name homes outside the test's HOME
