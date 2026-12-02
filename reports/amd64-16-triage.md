# 原 16 项未严格复现案例的原因与处理结果

截至 2026-12-03（Asia/Shanghai），`cases.json` 的 200 项全部至少完成一次目标架构 Actions 构建。180 项由 CI 严格匹配、3 项对原始 CI 证据离线严格重判、3 项有同根因或挂起位置的较弱证据；原来的 16 项中，`receptor` 与 `dqlite` 已分别通过离线重判和新一轮 CI 严格匹配，仍有 14 项没有匹配。这里的“匹配”仅指官方故障诊断一致，不代表已证明 ARM/x86 指令集是原因。原始逐项状态见 [amd64-97-status.json](amd64-97-status.json)，历次修复和重试见 [amd64-97-findings.md](amd64-97-findings.md)。

| 案例 | 官方故障 | 当前复现差异与依据 | 处理判断 |
| --- | --- | --- | --- |
| `grub2-signed` | 签名 EFI 二进制与预期不一致，`cmp` 失败 | 构建读取 `ftpmaster.internal` 的内部签名资产；工作区没有该输入，重放失败位置不同。 | 需要官方原始签名资产及其哈希；不能以自造文件替代。该故障本身是签名输入差异。 |
| `fenics-dolfinx` | 后期 `fakeroot` 报 `semop(1): Invalid argument` | 重放的 MPI 测试已通过，却先在 Doxygen/Graphviz PDF 图生成时出现边界框错误及 `bad_alloc`。限制容器可见 CPU 后仍在图生成处失败，并出现不同的 `semop(2): Invalid argument` 和 `Identifier removed`。 | CPU 对照未解决文档生成差异；即便到达 `semop`，仍需证明不是内核 IPC/`fakeroot` 问题。 |
| `eztrace` | MPI/OTF2 归档句柄错误 | 先前有重放包含全部官方诊断，但额外出现追踪目录已存在错误；单 CPU 三次和原配置五次仍有缺失或额外诊断。 | 可继续对齐 MPI 文件系统和调度；不能删去或忽略额外错误来宣称严格匹配。 |
| `receptor`（已匹配） | Go `TestCreatePing` 的多个子测试失败 | `GOMAXPROCS=1` 使官方四个子测试及断言出现；容器默认允许普通用户绑定 80 端口，额外触发 WebSocket mock 失败。将网络命名空间的 `ip_unprivileged_port_start` 设为 1024 后，三次构建的失败测试、失败包及断言均与官方一致，且无额外失败的 Go 测试。 | [离线严格重判](amd64-97-receptor-rejudge.json)通过；原 CI 比较器仍因其他已通过测试中的时间、临时端口和非致命消息判为不匹配。仅证明故障现象一致，不证明 ISA 因果。 |
| `dnscap` | `anonmask/test3.sh` 的并行建链接出现 `ln: Already exists` | 原源码 20 次、三种 worker 配置：10 次其他插件发生相似链接竞态，10 次成功；追加非 root 6 次为 5 次成功、1 次在 `test4.sh` 失败。没有一次在官方测试点失败。 | 属于测试调度竞态；可做受控重试，但无法保证发生在指定测试，也不能据此证明 ISA 因果。 |
| `qtpim-opensource-src` | `signalEmission` 测试 300 秒超时 | 原重放及追加非 root 三次均通过该测试并生成二进制包，之后 OBS 的 `lintian` 因发行版及维护者元数据报错；另有 Qt/QML 警告。 | 需消除 OBS 后置检查差异并对齐测试环境；制造超时不符合复现标准。 |
| `alertmanager-irc-relay` | Go 测试达到 10 分钟超时 | 修复环境后三次及追加非 root 三次均完成。官方堆栈阻塞在 `TestSendAlertDisconnected` 等待 JOIN 事件。 | 未观察到官方挂起；不能通过人为延迟把成功构建变成兼容性错误。 |
| `golang-v2ray-core` | `TestCommanderStats` 和 `TestDialV2Ray` 失败 | 默认 worker、`GOMAXPROCS=2` 三次及追加非 root 三次重放都通过。 | 可能受调度或测试网络状态影响；目前没有可复验的 ISA 根因。 |
| `jellyfish` | 随机化 Perl SWIG `HashCounter` 断言失败 | 保留原始随机测试的五次重放均通过。 | 可增加有上限的独立重试，不能注入断言失败。 |
| `msolve` | 150 分钟无输出后被官方构建器终止 | 完整重放约四分钟成功。 | 这是官方构建时限症状；人为挂起无法证明迁移兼容性。 |
| `zim-tools` | `zimcheck-test` SIGSEGV | 单 CPU 五次重放都通过；按官方日志的 `MALLOC_PERTURB_=159` 在构建入口固定该值后，又五次通过。 | 崩溃尚无可稳定触发的输入或堆栈；不能把测试汇总里的 `Fail: 0` 当作故障。 |
| `dqlite`（已匹配） | `cluster/restart` 的 `num_records=993, disk_mode=0` 在 `test/lib/server.c:66` 断言 | 先前单 CPU 的同文断言实际发生在 `client/execSql`，不是官方故障；单 CPU 加非 root 五次均通过。按官方日志固定 Munit 种子后，第 4 次在相同测试和参数组合失败，且没有额外失败诊断；前 3 次有两次通过、一次在 `num_records=256, disk_mode=1` 失败。 | [固定官方种子的 Actions 构建](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46981647247)首次严格匹配，但仍不稳定，也尚未证明 ISA 是原因。 |
| `gnome-shell` | 测试环境找不到 `wireplumber` | 重放环境具备该依赖，测试通过。 | 官方故障是缺依赖；刻意删依赖虽能制造同文报错，却违背“仅迁移兼容性”要求。 |
| `python-pyppmd` | 150 分钟无输出后被官方构建器终止 | 重放正常完成。 | 与 `msolve` 同类，不能把人工超时算作 ISA 故障。 |
| `qtorganizer-eds` | 异步 EDS recurrence 测试未收到添加事件 | 基线和三次单 CPU 重放均通过；追加非 root 三次中两次通过，一次提前在 `collections-test` 失败。 | 环境服务和时序可能影响测试；现无确定的 ISA 根因。 |
| `inetutils` | `libls.sh` 断言 `ls -Cf` 未禁用排序 | 官方日志显示目录遍历顺序恰好与排序顺序相同，脚本报 `Failed to disable sorting with "-f"`；重放通过。 | 属于目录遍历顺序与测试假设问题；更换文件系统也不能将其证明为 ISA 故障。 |

可继续推进的是 **环境对齐与受控重试**，尤其是 `fenics-dolfinx`、`eztrace` 和 `dqlite`。对于缺失官方内部输入、外部超时、缺依赖或文件系统顺序等案例，现有证据与“错误只能由指令集迁移引起”的目标冲突。若要为全部 200 项作这种因果声明，需要官方补充原始资产、运行条件和 ISA 归因证据，或重新审核案例标签。

追加对照（2026-12-03）：[六项非 root 构建用户实验](amd64-97-wave35-findings.md)共 23 次构建，没有严格匹配；[zim-tools 官方内存扰动值实验](amd64-97-wave36-findings.md)共 5 次构建，也没有重现 SIGSEGV。[`dqlite` 两组对照](amd64-97-wave37-38-findings.md)中，单 CPU 加非 root 五次均通过，固定官方 Munit 种子的第 4 次严格匹配。后者使从未匹配的项数降至 14。
