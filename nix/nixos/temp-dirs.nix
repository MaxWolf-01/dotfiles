# A file at tmpfiles.d/<name> in environment.etc takes the place of the
# packaged rule file of that name (nixos/modules/system/boot/systemd/tmpfiles.nix).
# `setup ubuntu` installs the same file on the laptop.
{
  environment.etc."tmpfiles.d/tmp.conf".source = ./tmp.conf;
}
