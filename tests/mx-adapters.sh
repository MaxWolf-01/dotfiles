# Sourced by a test of a tool that reaches the base harnesses through mx's adapters, before it moves HOME: MX_ADAPTERS
# is where they are for the rest of the test, and $adapters too. Skips the file where this host has none.
adapters=$(cd "$(dirname "${BASH_SOURCE[0]}")" && python3 -B -c 'import check; print(check.mx_adapters())') || { echo "$adapters"; exit 77; }
export MX_ADAPTERS=$adapters
agents=${adapters%/mx/adapters}  # the agents checkout they are in, for the scripts of its mx/bin/ and bin/
unset CLAUDE_CONFIG_DIR XDG_STATE_HOME  # which would name homes outside the test's HOME
unset ANTIGRAVITY_CONVERSATION_ID  # and the session the test runs in
