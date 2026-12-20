{
  description = "mr-deed development environment";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    flake-utils.url = "github:numtide/flake-utils";
  };

  outputs = { self, nixpkgs, flake-utils }:
    flake-utils.lib.eachDefaultSystem (system:
      let
        pkgs = import nixpkgs { inherit system; };
      in
      {
        devShells.default = pkgs.mkShell ({
          packages = [
            pkgs.python311
            pkgs.uv
            pkgs.just
            # the 3d-model copier's OpenSCAD backend; the snapshot build, since the 2021.01 release has no
            # `--backend=manifold` (CGAL booleans take minutes on real parts). solidcraft-cli has no package:
            # install the release binary or `pip install solidcraft` (see `just doctor`)
            pkgs.openscad-unstable
          ];

          shellHook = ''
            echo "mr-deed dev shell - python $(python3 --version | cut -d' ' -f2), uv $(uv --version | cut -d' ' -f2)"
            echo "Run 'just install' once, then 'just --list' for available shortcuts."
            for tool in codex claude; do
              command -v "$tool" >/dev/null 2>&1 || echo "note: '$tool' not on PATH (needed by the hermes agent's --tool $tool)"
            done
          '';
        } // pkgs.lib.optionalAttrs pkgs.stdenv.isLinux {
          # wheels that uv installs (numpy, scipy, manifold3d, ...) link against libstdc++ and zlib from the
          # usual FHS paths, which NixOS does not have
          LD_LIBRARY_PATH = pkgs.lib.makeLibraryPath [ pkgs.stdenv.cc.cc.lib pkgs.zlib ];
        });
      });
}
