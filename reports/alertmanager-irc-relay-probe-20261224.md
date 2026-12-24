# alertmanager-irc-relay：单核调度探针（2026-12-24）

案例：`launchpad-groovy-arm64-amd64-alertmanager-irc-relay-6dae554a134b`，目标架构 amd64。

## 官方故障与源码

官方日志在 `TestSendAlertDisconnected` 中依次记录收到 `JOIN #foo`、`JOIN #bar`、`JOIN #baz`，三条消息都报 `No handler for command 'JOIN', skipping`。约 10 分钟后 Go 报 `panic: test timed out after 10m0s`，堆栈位于 `irc_test.go:484` 的 `testStep.Wait()`。

原始源码 `irc_test.go:453–484` 显示：测试先等待 `USER` 会话屏障结束，之后才注册 `JOIN` 回调，最后等待 `#baz` 的回调解除 `testStep`。若 `JOIN` 在注册前全部到达，等待便无法结束。该事件顺序直接解释官方超时；它是测试同步窗口的证据，尚无证据表明 ARM/x86 指令集迁移是原因。官方和冻结重放均使用 Go `1.14.4-1ubuntu2`，测试命令均为 `go test -vet=off -v -p 4`。

## 本次重放

[GitHub Actions 51552534036](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/51552534036) 使用提交 `c61bd663b1d884b443d44eba8df4444e11617886`。只在该 case 的容器中设置单核亲和性与 `GOMAXPROCS=1`，保持项目源码、依赖版本和测试命令不变，最多尝试 5 次。

| 尝试 | 构建耗时 | 包构建 | `TestSendAlertDisconnected` | 本测试内缺失 `JOIN` handler |
| --- | ---: | --- | --- | ---: |
| 1 | 162 秒 | 成功 | 通过 | 0 |
| 2 | 161 秒 | 成功 | 通过 | 0 |
| 3 | 161 秒 | 成功 | 通过 | 0 |
| 4 | 161 秒 | 成功 | 通过 | 0 |
| 5 | 161 秒 | 成功 | 通过 | 0 |

证据包中五份 `baseline-verdict-*.json` 都为 `unexpected_success`；`report.json` 总结为 `status=mismatch`，`build_exit_code=0`。Actions 页面显示失败，是因为重放没有产生官方预期的包构建失败，并非五次测试都失败。

此前的默认及非 root 重放也多次通过本测试；本次单核探针进一步排除了“只需限制一个 Go 调度线程即可复现”的解释。探针配置未保留为默认重放设置。当前状态仍是**未匹配官方故障**。继续判断 ISA 因果关系需要可对照的官方 CPU 调度、Go 环境或事件时序证据；通过延迟处理器注册或强制挂起制造 10 分钟超时不构成有效复现。
