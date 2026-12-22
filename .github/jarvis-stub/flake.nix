{
  description = "Stands in for the private jarvis flake in CI, which cannot fetch it";

  outputs = _: {
    # Takes any setting, so the jarvis host evaluates without its services.
    nixosModules.default = { lib, ... }: {
      options.services.jarvis = lib.mkOption {
        type = lib.types.attrsOf lib.types.anything;
        default = { };
      };
    };
  };
}
