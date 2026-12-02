# Remaining 97 amd64 target cases: reproduction audit

Snapshot: 2026-12-02 20:07 Asia/Shanghai. The full case-by-case machine-readable record is [`amd64-97-status.json`](amd64-97-status.json).

All 97 cases have completed at least one GitHub Actions build. At this snapshot, 81 have matched the recorded historical failure, 7 have a different failure diagnostic, and 9 succeeded where the official build failed. The `gcc-9-cross` and `libcrcutil` matches are **local rejudgments of immutable GitHub Actions artifacts** using narrowly scoped comparisons; the original CI verdicts and hashes are preserved in [`amd64-97-gcc9-rejudge.json`](amd64-97-gcc9-rejudge.json) and [`amd64-97-libcrcutil-rejudge.json`](amd64-97-libcrcutil-rejudge.json).

`historical_failure_reproduced` means that the package build reached the same failure diagnostics under the comparison rules. It does **not** establish that the failure was caused by ARM/x86 instruction-set migration. Several official failures are clearly environment, packaging, timing, or test problems. These cannot honestly be certified as ISA compatibility failures merely by recreating their symptoms.

| Case | Current finding |
| --- | --- |
| `grub2-signed` | Official `cmp` found different EFI binaries after downloading from `ftpmaster.internal`; that internal asset is not in the case source input. Replay failure is different. |
| `fenics-dolfinx` | Restoring the ordinary build user lets MPI tests pass, but replay later fails during Doxygen diagram generation; official build failed later in `fakeroot` with `semop(1): Invalid argument`. |
| `eztrace` | A runner-side ptrace policy repair removed the permission denial and two 1500-second MPI test timeouts. Earlier attempts reached all official MPI/OTF2 diagnostics but added trace-directory-exists diagnostics. Three single-CPU and five further ordinary-worker attempts still missed official diagnostics or added OTF2 errors; the strict verdict remains a mismatch. |
| `receptor` | Official `TestCreatePing` fails; replay fails in a different websocket-listener test, even with an ordinary build user. |
| `dnscap` | Official `anonmask/test3.sh` fails at `ln: Already exists`. Across 20 unmodified-source replay attempts in three worker profiles, ten failed in other plugins at the same symlink race and ten succeeded. None failed in the official test. This is a scheduling-sensitive test fault, not established ISA incompatibility. |
| `qtpim-opensource-src` | Official `signalEmission` test times out after 300 seconds. Replay passes that test and builds the binary packages; OBS then fails its post-build `lintian` check on distribution and maintainer metadata. Qt/QML warnings also differ from the official log. The replay failure is therefore a packaging-environment mismatch, not the official timeout. |
| `alertmanager-irc-relay` | Official Go test times out at 10 minutes; three repaired replays completed successfully. |
| `golang-v2ray-core` | Official `TestCommanderStats` and `TestDialV2Ray` fail. Three replays with the catalogued `GOMAXPROCS=2` scheduler profile all succeeded, as did the earlier ordinary-worker replays. |
| `jellyfish` | Official Perl SWIG hash-counter assertions fail. The source test randomizes 1000 mers and values; five further unchanged-source replays all succeeded. The recorded assertion is not established as ISA-caused. |
| `msolve` | Official build is killed after 150 minutes of inactivity; a complete replay builds successfully in about 4 minutes. A previous runner shutdown supplied no build evidence. |
| `zim-tools` | Official `zimcheck-test` exits with SIGSEGV. Five one-CPU replays completed successfully; the replay's `Fail: 0` summary is not a failure. |
| `dqlite` | Official integration test aborts at a server assertion after 993 records. Of five single-CPU attempts, one reproduced every official diagnostic but also failed `unit-test` and `raft-uv-unit-test`; three succeeded and one failed elsewhere. All five two-CPU attempts succeeded, so neither profile yielded a strict match. |
| `gnome-shell` | Official test cannot find `wireplumber`; replay succeeds. |
| `python-pyppmd` | Official build is killed after 150 minutes of inactivity; replay succeeds. |
| `qtorganizer-eds` | Official recurrence test loses an asynchronous EDS add event. The baseline replay and three complete single-CPU replays run this test successfully; the official assertion was not reproduced. |
| `inetutils` | Official `libls.sh` fails; replay succeeds after build-environment repair. |

The `libinsane` single-CPU replay matched the official truncated `workarounds_cache.c.o` object diagnostic on its first attempt, with no missing or extra diagnostics: [matched run](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46865123261). This is a parallel build race, not proof of ISA causality. The baseline run and the latest `eztrace` repair are available at [the baseline run](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46811928366) and [the `eztrace` repair run](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46848178059).

Further unchanged-source probes: `eztrace` [one-CPU, three attempts](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46869596971) and [ordinary worker, five attempts](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46871738081); `dqlite` [one-CPU, five attempts](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46869016313) and [two-CPU, five attempts](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46874559020). All four runs retained the original source and frozen dependency set. Per-attempt verdicts are saved under `work/amd64-97/` in this workspace.

