# zim-tools historical allocator-value control

The [Actions run 46969081497](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46969081497) tested `zim-tools` on branch `codex/isa-zim-seed-20261203` at commit `a1bb16528e946c01666e559226cf8654f14e7c94`. The official Meson log records `MALLOC_PERTURB_=159` for the failing `zimcheck-test` process, which exited with SIGSEGV. The replay prefixed the unchanged `dpkg-buildpackage` command with `env MALLOC_PERTURB_=159`; the effective OBS buildconfig records that command. Source, frozen dependencies, Meson test command, and the existing single-CPU profile were retained.

All five replay attempts completed successfully. Their verdicts report `unexpected_success`, with the official `Fail: 1` absent and a replay `Fail: 0`. The artifacts are downloaded under `work/amd64-97/wave36-zim/`. Pinning the recorded value at the package-build entry point was not sufficient to reproduce the historical SIGSEGV. The passing build log does not expose the child test's environment, so this control does not independently prove that Meson propagated the value to `zimcheck-test`.

[Meson's test documentation](https://mesonbuild.com/Reference-manual_functions_test.html) describes its default random `MALLOC_PERTURB_` behavior and the environment-variable override. The historical crash remains unproven as an ISA compatibility failure.
