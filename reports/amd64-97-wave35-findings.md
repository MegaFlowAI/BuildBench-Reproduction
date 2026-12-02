# Six-case historical build-user control

On 2026-12-03 (Asia/Shanghai), [Actions run 46968255352](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46968255352) built six previously unmatched amd64 cases under the unprivileged `abuild` account. The historical Launchpad package builds used `buildd`. This control retained the original source, dependency lock, package build command, and each case's existing CPU and attempt settings. The change is isolated on branch `codex/isa-unmatched-user-20261203` at commit `44c1003106c25ebe97ec672e0b067d93e01922b2`.

| Case | Attempts | Observed result | Historical failure still absent |
| --- | ---: | --- | --- |
| `alertmanager-irc-relay` | 3 | All package builds succeeded. | `TestSendAlertDisconnected` Go timeout. |
| `golang-v2ray-core` | 3 | All package builds succeeded. | `TestCommanderStats` and `TestDialV2Ray` failures. |
| `dqlite` | 5 | All package builds succeeded. | `integration-test` assertion at `test/lib/server.c:66`. |
| `qtorganizer-eds` | 3 | Two builds succeeded; one failed in `collections-test` with exit status 133. | Later `recurrence-test::testCreateDailyEvent` assertion. |
| `qtpim-opensource-src` | 3 | The `signalEmission` test passed each time; OBS post-build `lintian` and Qt/QML diagnostics remained. | `signalEmission(mgr='memory')` timeout. |
| `dnscap` | 6 | Five builds succeeded; one failed in `test4.sh` on a symlink collision. | `anonmask/test3.sh` symlink collision. |

No attempt achieved a strict diagnostic match. The verdict JSON and original build logs from each job were downloaded under `work/amd64-97/wave35-*`. The `qtorganizer-eds` failure in a different test and the `dnscap` collision in a different plugin are not counted as matches. These results rule out the build user as a sufficient explanation for the six mismatches; they do not establish the historical failures' ISA causes.

The historical `alertmanager-irc-relay` timeout stack is blocked in `TestSendAlertDisconnected` at `irc_test.go:484`, waiting for a `JOIN` callback. The test registers that callback only after its earlier session barrier. This is a concrete scheduling-sensitive test path, not evidence of an instruction-set incompatibility.
