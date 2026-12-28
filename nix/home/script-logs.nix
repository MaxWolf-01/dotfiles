# systemd-tmpfiles' daily clean deletes the scripts' old logs. Tested by tests/script-logs.test.
{
  systemd.user.tmpfiles.rules = [ (builtins.readFile ./script-logs.conf) ];
}
