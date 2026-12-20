# The Gufo package deploy/Dockerfile.gufo ships: the flake's `default` package, built from the
# patched checkout (deploy/patches/gufo), with only the Qwen4 and Flash-Next extensions unless
# told otherwise (docs/plans/GUFO_ENGINE_PLAN.md §2 "Image", G7).
#
# Built with `nix build --impure -f package.nix --argstr src <checkout>`: --impure because
# getFlake reads a local checkout whose patch commit has no lock entry anywhere.
{
  src,
  # "*" builds every extension: the G1 throwaway build that shows whether a patch broke a
  # model sharing the patched code (Flash-Next, Qwen3.8 27B). It keeps upstream's install
  # check, which expects every extension's licence file.
  # A CMake list: the extensions the engine serves.
  extensions ? "qwen4_35b_a3b;qwen38_flash_next",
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
    # Everything else it checks is kept. Each output goes to a file before it is read: the
    # phase runs under pipefail, so `--version | head -n 1 | grep -q` failed the build with
    # SIGPIPE (141) when grep or head closed the pipe before gufo finished writing.
    installCheckPhase = ''
      runHook preInstallCheck
      $out/bin/gufo --version > version.txt
      case "$(head -n 1 version.txt)" in "gufo version "*) ;; *) echo "unexpected: $(head -n 1 version.txt)" >&2; exit 1 ;; esac
      grep -Fx "Extension selection: explicit" version.txt
      $out/bin/gufo diagnose --section extensions --json > extensions.json
      grep -Fq '"qwen4_35b_a3b"' extensions.json
      grep -Fq '"qwen38_flash_next"' extensions.json
      $out/bin/gufo --help >/dev/null
      $out/bin/gufo-server --version > server-version.txt
      case "$(head -n 1 server-version.txt)" in "gufo version "*) ;; *) echo "unexpected: $(head -n 1 server-version.txt)" >&2; exit 1 ;; esac
      $out/bin/gufo-server --help >/dev/null
      test ! -e $out/bin/gufo-kernel-bench
      test -f $out/share/licenses/gufo/LICENSE
      runHook postInstallCheck
    '';
  })
