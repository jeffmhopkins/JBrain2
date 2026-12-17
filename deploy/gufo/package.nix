# The Gufo package deploy/Dockerfile.gufo ships: the flake's `default` package, built from the
# patched checkout (deploy/patches/gufo), with only the Qwen4 extension unless told otherwise
# (docs/plans/GUFO_ENGINE_PLAN.md §2 "Image").
#
# Built with `nix build --impure -f package.nix --argstr src <checkout>`: --impure because
# getFlake reads a local checkout whose patch commit has no lock entry anywhere.
{
  src,
  # "*" builds every extension: the G1 throwaway build that shows whether a patch broke a
  # model sharing the patched code (Flash-Next, Qwen3.8 27B). It keeps upstream's install
  # check, which expects every extension's licence file.
  extensions ? "qwen4_35b_a3b",
}:
let
  flake = builtins.getFlake "git+file://${src}";
  # `default`, not `release`: release sets GUFO_EXTENSIONS_FROM_LOCK, which CMake refuses
  # beside an explicit extension list.
  base = flake.packages.x86_64-linux.default;
in
if extensions == "*" then
  base
else
  base.overrideAttrs (old: {
    cmakeFlags = old.cmakeFlags ++ [ "-DGUFO_EXTENSIONS=${extensions}" ];
    # Upstream's check greps for "Extension selection: discovery" and for the DeepSeek
    # extension's licence file; an explicit list reports "explicit" and ships neither.
    # Everything else it checks is kept.
    installCheckPhase = ''
      runHook preInstallCheck
      $out/bin/gufo --version | head -n 1 | grep -q '^gufo version '
      $out/bin/gufo --version | grep -Fx "Extension selection: explicit"
      $out/bin/gufo diagnose --section extensions --json > extensions.json
      grep -Fq '"qwen4_35b_a3b"' extensions.json
      $out/bin/gufo --help >/dev/null
      $out/bin/gufo-server --version | head -n 1 | grep -q '^gufo version '
      $out/bin/gufo-server --help >/dev/null
      test ! -e $out/bin/gufo-kernel-bench
      test -f $out/share/licenses/gufo/LICENSE
      runHook postInstallCheck
    '';
  })
