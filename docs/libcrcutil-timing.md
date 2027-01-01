# libcrcutil 的 AMD64 静默位置

Ubuntu Plucky 的 `libcrcutil 1.0-5.4` 从 ARM64 迁移至 AMD64。官方日志最后一节为 `CRC-128-u128/u128/u64-4-canonical`，打印 4、8、16 字节三行后，因连续 150 分钟没有输出而终止。复核需同时检查节名、已完成的行、实际静默时间和退出记录。即使静默达标，多打印 32 字节一行也算失配。

## 为什么停止位置会变化

从冻结归档解出原包，按 Debian 配方应用随包补丁，使用冻结的 GCC 14.2.0 和重放日志中的编译参数重建。在服务器单独调试这个原始测试程序。主机动态库与 Actions 容器可能不同，调试运行仅用于解释机制。

- `tests/rdtsc.h` 的 GNU AMD64 分支用内联汇编读取时间戳计数器，只声明了 EAX 输出。指令还写入 EDX，覆盖 RDX 原值。
- `tests/unittest.h` 的 `PerfTestMeasure` 在这些长度下应重复 1,000 次。上述实例的机器码把循环变量放在 RDX。第二次 `rdtsc` 后执行 `add $1,%rdx`、`cmp %rax,%rdx`、`jne`，比较的是计数器高 32 位加 1 与 1,000。
- 用 GDB 分别在该指令之后和比较指令处读取寄存器。4 字节测试连续三次观测到高位 3,885,184，低位分别为 3,547,323,369、3,679,491,429、3,686,882,085。三次比较的循环变量均为 3,885,185，上限均为 1,000。调试没有改写寄存器，也没有将调试日志用于判分。

因此，这段机器码只有在计数器高位等于 999 的时间窗口内才能正常退出循环。窗口跨度是 2³² 个计数器刻度。每个长度先跑 MemSpeed，再执行其余六项测试并输出一行。如果 16 字节的 MemSpeed 赶上窗口，而 32 字节的 MemSpeed 错过，就会停在官方位置。机器启动时间、计数器频率、调度和运行速度均可能影响结果。官方未记录实际计数器，无法据此反推当时的 CPU 配额。

## 与真实构建交叉核对

下表把每一行六种方法的最小每字节计数之和乘以字节数、重复次数和 1,000，再除以 2³²。重复次数取 `min(10000, ceil(134217728 / (1000 × 字节数)))`。这是忽略调度和额外开销的估算，仅用于解释趋势。

| 运行 | 前两行累计 | 前三行累计 | 实际末行 |
| --- | ---: | ---: | ---: |
| 官方参考 | 0.840 | 1.635 | 16 |
| [原生命令，EPYC 7763](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/52866847734/job/163662252593) | 0.732 | 1.450 | 16 |
| [全量，EPYC 9V45](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/52917124642) | 0.483 | 0.952 | 32 |
| [Xeon 6975P-C](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/52951365879) | 0.392 | 0.787 | 32 |
| [Xeon 8573C](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/52976945011) | 0.435 | 0.876 | 32 |
| [EPYC 9V45，单核](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/53003811728) | 0.452 | 0.897 | 32 |

早期通过拦截输出造成静默的运行全部排除，包括 52889210031。提交 `9f9df6b` 已移除该逻辑。上表原生匹配记录的静默时长为 9,000.677 秒，单次命中尚不能证明稳定。

## 双端复核

在现有工作流中选择单例 `launchpad-plucky-arm64-amd64-libcrcutil-df3791b75863` 和 `runtime_profile=native-750m`。两端都为整个容器分配 0.75 核 CPU 时间，保留 `-b`、`-j4` 和完整测试。配额是实验设定。目标主机在容器外采集 `host-tsc-start.json`、`host-tsc-collect.json`，只读计数器。判分仍依据原始构建日志和验证器证据。

[ARM64 源端](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/53036735564)产出两个原生包和一个文档包，两个退出码均为零。[AMD64 目标端](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/53036722251)到达同一节后连 4 字节都未完成，静默 9,000.661 秒，判定失配。[配对报告](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/53058184235)使用两次原始证据。

目标主机开始时计数器已为 5,413,527,340,818，高 32 位为 1,260。根据首尾两次读数估算频率为 2.445 GHz，窗口在准备环境之前约 457 秒就已关闭。这轮无法检验配额对窗口内进度的影响。

后续仅在无补丁的 `native-750m` 目标实验中检查初值。如果高 32 位已达到 1,000，保留主机读数并终止准备，报告 `host_window_expired`，不算构建失败或匹配。无法读取计数器时照常构建。默认重放、补丁和源端构建均不受影响。

提交 `28fc721` 的[目标端](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/53058346736)初始高位为 51，计数频率约 2.300 GHz，估算窗口在初次读数后 1,770.08 至 1,771.95 秒。构建日志在本节第 4、8、16 字节行分别记录构建开始后 1,752、1,753、1,754 秒，随后静默 9,000.668 秒。主机读数早于构建日志起点。此轮前三行的累计估算为 0.848，最小耗时没有涵盖 CPU 配额引起的等待，不能单靠这一估算预测停止位置。

[同提交源端](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/53058487545)验证了两个 ARM64 包，依赖无缺口。[重新配对](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/53078889155)核实原始判定、运行设置和构建命令，结果为 `paired`。因此 `native-replay` 在两端选用该配额。当前证据只支持这次配对，不保证所有主机都能重现。
