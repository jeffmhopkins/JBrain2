# Gufo's qwen4exp tests with their GPU kernels, for G1's on-box exit
# (docs/plans/GUFO_ENGINE_PLAN.md G1; deploy/Dockerfile.gufo `--target gputests`): upstream's
# checked package (BUILD_TESTING on, assertions kept) built from the patched checkout with only
# the Qwen4 extension, gfx1151 code only, and the labelled test executables bundled
# (gufo:tools/ci/ctest_bundle.py), the way upstream's own GPU runners get them
# (gufo:tools/ci/linux-checked.nix).
#
# Built with `nix build --impure -f gputests.nix --argstr src <checkout>`.
{ src }:
let
  flake = builtins.getFlake "git+file://${src}";
  checked = flake.packages.x86_64-linux.checked.override {
    ctestLabels = [ "qwen4exp" ];
    gpuTargets = [ "gfx1151" ];
  };
in
checked.overrideAttrs (old: {
  cmakeFlags = old.cmakeFlags ++ [ "-DGUFO_EXTENSIONS=qwen4_35b_a3b" ];
  # Upstream's install check expects discovery and every extension's licence file; this is a
  # test bundle, never shipped, and the tests themselves are the check.
  doInstallCheck = false;
  # Upstream picks its targets with `ninja -t targets all | grep -q` under pipefail. With every
  # test target listed, `grep -q` leaves before ninja has finished writing, the pipe reads as
  # failed, and the install then lacks the shell completions. `-c` reads to the end.
  buildPhase = builtins.replaceStrings [ "| grep -q " ] [ "| grep -c " ] old.buildPhase;
})
