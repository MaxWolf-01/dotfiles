# A login from the laptop forwards its YubiKey agent, and sshd points SSH_AUTH_SOCK at it. That agent holds the
# YubiKeys' sk keys alone, so git and ssh from here would find no key in it and fall back to this host's key file and
# its passphrase. So SSH_AUTH_SOCK goes back to this host's own agent, and SUDO_TOUCH_AGENT names the forwarded one, for
# a sudo in a tmux this login starts (sudo-touch-relay.py).
if [[ ${SSH_AUTH_SOCK:-} == $HOME/.ssh/agent/s.*.sshd.* && -S $SSH_AUTH_SOCK ]]; then
  export SUDO_TOUCH_AGENT=$SSH_AUTH_SOCK
  [[ -S ${XDG_RUNTIME_DIR:-}/ssh-agent ]] && export SSH_AUTH_SOCK=$XDG_RUNTIME_DIR/ssh-agent
fi
