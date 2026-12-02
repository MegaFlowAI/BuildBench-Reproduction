# Remaining 97 amd64 target cases: reproduction audit

Snapshot: 2026-12-02 15:49 Asia/Shanghai. The full case-by-case machine-readable record is [`amd64-97-status.json`](amd64-97-status.json).

All 97 cases have been submitted to GitHub Actions. At this snapshot, 79 have matched the recorded historical failure, 6 have a different failure diagnostic, 11 succeeded where the official build failed, and 1 original build is still running. The `gcc-9-cross` match is a **local rejudgment of an immutable GitHub Actions artifact** using a narrowly scoped diagnostic normalization; its original CI verdict and hashes are preserved in [`amd64-97-gcc9-rejudge.json`](amd64-97-gcc9-rejudge.json).

`historical_failure_reproduced` means that the package build reached the same failure diagnostics under the comparison rules. It does **not** establish that the failure was caused by ARM/x86 instruction-set migration. Several official failures are clearly environment, packaging, timing, or test problems. These cannot honestly be certified as ISA compatibility failures merely by recreating their symptoms.

| Case | Current finding |
| --- | --- |
| `grub2-signed` | Official `cmp` found different EFI binaries after downloading from `ftpmaster.internal`; that internal asset is not in the case source input. Replay failure is different. |
| `fenics-dolfinx` | Restoring the ordinary build user lets MPI tests pass, but replay later fails during Doxygen diagram generation; official build failed later in `fakeroot` with `semop(1): Invalid argument`. |
| `eztrace` | Official MPI trace reports invalid OTF2 archive handles. The initial replay was blocked by root-user MPI refusal; the ordinary-user repair build is still running. |
| `receptor` | Official `TestCreatePing` fails; replay fails in a different websocket-listener test, even with an ordinary build user. |
| `dnscap` | Official `test3.sh` fails; the replay fails `test4.sh` across repeated attempts. |
| `qtpim-opensource-src` | Official `signalEmission` test times out after 300 seconds; replay has Qt/QML warnings and a different failure path. |
| `alertmanager-irc-relay` | Official Go test times out at 10 minutes; three repaired replays completed successfully. |
| `golang-v2ray-core` | Official `TestCommanderStats` and `TestDialV2Ray` fail; replay succeeds. |
| `libinsane` | Official parallel build links a truncated object file; three replays succeed. |
| `jellyfish` | Official Perl SWIG hash-counter assertions fail; replay succeeds. |
| `msolve` | Official build is killed after 150 minutes of inactivity; a complete replay builds successfully in about 4 minutes. A previous runner shutdown supplied no build evidence. |
| `zim-tools` | Official symlink test fails; replay succeeds. |
| `dqlite` | Official integration test fails; replay succeeds. |
| `gnome-shell` | Official test cannot find `wireplumber`; replay succeeds. |
| `python-pyppmd` | Official build is killed after 150 minutes of inactivity; replay succeeds. |
| `qtorganizer-eds` | Official recurrence test fails; replay succeeds. |
| `inetutils` | Official `libls.sh` fails; replay succeeds after build-environment repair. |
| `libcrcutil` | Official build is killed after 150 minutes of inactivity; the original GitHub Actions build is still running. |

The active long build and the ongoing `eztrace` repair are linked from the case records or [the baseline run](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46811928366) and [the `eztrace` repair run](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46829666384). The other mismatch and success findings are evidence of **nonmatching reproduction**, not unresolved counts that can be assumed to match later.

