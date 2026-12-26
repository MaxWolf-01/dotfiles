# Told to a worker by every command it runs while the disk its home is on is nearly full, since a full one fails
# whatever writes next, seldom in words that name the disk.
() {
  local free=$(df --output=avail -BG $HOME 2>/dev/null | tr -dc 0-9)
  (( ${free:-20} >= 20 )) || print -u2 "Disk nearly full: ${free} GB free where $HOME is. A failure from here on may be the disk's; \`worker-leftovers\` clears what it can."
}
