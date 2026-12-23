# The HIP-free tests deploy/Dockerfile.gufo runs before it builds the engine
# (docs/plans/GUFO_ENGINE_PLAN.md G1): Gufo's own state-memory and qwen4exp tests, the
# serving runner's and chat parser's, and the ones our patches add, built from the same patched checkout with
# HIP off. They must pass for the image to build. The kernels and regions are HIP and are
# checked on the box (G1's exit), not here.
#
# Built with `nix build --impure -f tests.nix --argstr src <checkout>`; its output holds the
# CTest log.
{ src }:
let
  flake = builtins.getFlake "git+file://${src}";
  # `checked` configures the whole source tree, tests included; the production package
  # filters tests out of its source.
  checked = flake.packages.x86_64-linux.default.override { checked = true; };
  targets = [
    "qwen4exp_tests"
    "mem_ledger_test"
    "mem_state_declaration_test"
    "mem_remap_barrier_test"
    "mem_shared_cap_test"
    "text_model_runner_test"
    # The chat parser's own test, which patch 0008 extends for `input_video` parts.
    "chat_request_test"
    # The generation parser over its corpus, with the real Qwen scanner and tool grammar,
    # whose expected stream patch 0009 changes.
    "generation_parse_test"
    # The session cache, whose cold pick patch 0010 orders by `cache_sacrificial`
    # and whose RAM checkpoints patch 0011's `cache_ram: false` leaves alone.
    "component_text_cache_test"
    # Which checkpoint goes when the cache is full, which patch 0012 changes.
    "cache_retention_test"
    # How the API reads the cache fields patches 0010 and 0011 add.
    "openai_chat_test"
  ];
in
checked.overrideAttrs (old: {
  pname = "gufo-jbrain-hip-free-tests";
  outputs = [ "out" ];
  cmakeFlags = old.cmakeFlags ++ [
    "-DENGINE_ENABLE_HIP=OFF"
    "-DGUFO_EXTENSIONS=qwen4_35b_a3b"
  ];
  buildPhase = ''
    runHook preBuild
    ninja -j"$NIX_BUILD_CORES" ${builtins.concatStringsSep " " targets}
    runHook postBuild
  '';
  # The tests run here rather than in a check phase, so their log is the output.
  installPhase = ''
    runHook preInstall
    mkdir -p $out
    ctest --output-on-failure -j"$NIX_BUILD_CORES" --no-tests=error \
      -L '^(mem|qwen4exp)$' 2>&1 | tee $out/ctest-mem-qwen4exp.log
    test "''${PIPESTATUS[0]}" -eq 0
    # A suite is one CTest test, or one `<suite>.<case>` for each case once upstream moves it
    # to doctest. One run per suite, so a suite that is renamed away fails here instead of
    # matching nothing.
    for suite in text_model_runner_test chat_request_test component_text_cache_test \
      cache_retention_test openai_chat_test 'generation_parse_.*_test'; do
      ctest --output-on-failure -j"$NIX_BUILD_CORES" --no-tests=error -R "^$suite(\..*)?$" 2>&1 \
        | tee -a $out/ctest-text-model-runner.log
      test "''${PIPESTATUS[0]}" -eq 0
    done
    runHook postInstall
  '';
  doCheck = false;
  doInstallCheck = false;
  # Nothing to wrap: no binary is installed.
  postFixup = "";
})
