# bin/tabs' channel into Brave and Chromium: the extension in
# desktop/tabs-chromium, loaded at every launch, and its native messaging host,
# which the browser starts on a pipe of its own. Firefox's is in firefox.nix.
{ pkgs, ... }:
let
  extension = ../../desktop/tabs-chromium;
  # Chromium derives an unpacked extension's id from the `key` in its manifest.
  extensionId = "lapnpeihgengmaaooagnkfnenmpjnmhl";
  host =
    browser:
    pkgs.writeTextDir "etc/chromium/native-messaging-hosts/dev.mwolf.tabs.json" (
      builtins.toJSON {
        name = "dev.mwolf.tabs";
        description = "bin/tabs' channel into ${browser}";
        path = "${pkgs.writeShellScript "tabs-host-${browser}" ''
          exec ${pkgs.python3}/bin/python3 ${extension}/host.py ${browser} "$@"
        ''}";
        type = "stdio";
        allowed_origins = [ "chrome-extension://${extensionId}/" ];
      }
    );
in
{
  programs.chromium = {
    enable = true;
    commandLineArgs = [ "--load-extension=${extension}" ];
    nativeMessagingHosts = [ (host "chromium") ];
  };

  programs.brave = {
    commandLineArgs = [ "--load-extension=${extension}" ];
    nativeMessagingHosts = [ (host "brave") ];
  };
}
