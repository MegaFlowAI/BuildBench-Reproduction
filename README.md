# BuildBench 双架构构建验证

这个公开仓库提供 BuildBench Development Cases v0.1 的构建实验。目录包含 ARM64 和 x86_64 各 100 例。每例记录目标架构、Ubuntu 发行版、历史依赖版本、快照时间、构建模式和并行度。[官方数据发布页](https://matrix.cstcloud.cn/build-bench/data-downloads.html)

## 公开复现进度

[libcrcutil 静默位置复核](docs/libcrcutil-timing.md)记录了 AMD64 上同一基准有时多输出一行的原因，以及双端原生对照的验收方式。

[逐例台账](docs/public-baselines.csv)记录 200 个用例和已匹配用例的公开作业链接。`diagnostic_match` 表示该次作业通过诊断比对，`diagnostic_match_rejudged` 表示用更新的判定器复核旧作业的原始日志后通过。`control_signature_match` 是使用预先定义诊断的两个补丁对照。`test_summary_match` 核对测试结果、失败用例及构建退出。`idle_timeout_match` 核对静默时长和终止前日志。`variant_match` 记录在特定实验条件下匹配的作业。`pending` 表示还没有足够的公开 runner 匹配证据。台账记录已观察到的匹配，复跑的稳定性需要继续验证。

逐字节验收使用 [冻结用例工作流](docs/frozen-reproduction.md)。每例的清单、配置和校验值位于 [cases](cases)，源码、历史日志和依赖按用例发布到 [GitHub Release](https://github.com/MegaFlowAI/BuildBench-Reproduction/releases/tag/frozen-cases-v1)。

## 运行原始构建与补丁验证

在 **Actions → 原始构建与补丁验证 → Run workflow** 填写 `selection`（必填）：一个或多个 case ID，多个时用英文逗号分隔（逗号前后不要加空格）。单个示例：`launchpad-kinetic-arm64-amd64-haskell-config-value-4e922fd0713e`。

默认 `side=target` 的构建 job 会：

1. 从 `frozen-cases-v1` Release 下载该 case 的冻结环境（官方源码、官方失败日志、历史依赖 `.deb`），并按大小与 SHA256 校验；
2. 加载目标架构对应的官方 validator 运行时镜像；
3. 用官方 validator（obs-build + chroot）完整重放原始构建，产出与官方同类的多阶段日志 `build.log`（包含 chroot 准备、依赖安装、`dpkg-buildpackage` 构建等阶段）；
4. 与官方 `target-failure.log` 比对：必须真正进入包构建并失败、官方日志里的失败诊断全部出现、关键阶段齐全、日志行数达到官方日志的至少 15%；
5. 如果填了 `patch_pr`，基线通过后再把 PR 中的 `change.patch` 应用到干净源码重新构建，要求构建成功并产出目标架构的 `.deb`。

## 双端验证

用同一个工作流运行两次，保持提交、`selection`、`runner_ubuntu` 和 `runtime_profile` 一致，两次都留空 `patch_pr`。

1. 先运行 `side=target`。等待目标端上传全部逐例证据，记下 Actions 地址中 `/runs/` 后面的数字。
2. 再运行 `side=source`，把上一步的数字填入 `target_run`。源端使用原生 runner，核对未打补丁的构建结果及原生二进制包。汇总读取目标运行第 1 次尝试的证据。
3. 查看 `reproduction-summary-attempt-1` 内的 `pairs.csv` 和 `pairs.json`。仅 `paired` 表示两端输入、映射后的版本锁和运行设置一致、源端原生构建成功、目标端原始诊断匹配。`target_special_review` 和 `missing_evidence` 单列。配对通过不等同于证明失败只由指令集引起。

跨轮复查时，按同一用例、同一侧比较 `source_profile_sha256` 或 `target_profile_sha256`。摘要覆盖机器架构、runner 镜像系列、构建命令、首次有效依赖锁中的包名、版本、架构和 SHA256，以及运行设置和输入审计。关键字段缺失时留空。两侧架构不同，不能直接比较源端与目标端摘要。摘要相同仍需核实每轮判定，CPU 型号、内核、镜像小版本和调度时序可能不同。

配对时还会从每次尝试的 `effective-buildconfig-baseline-*.txt` 核对 OBS 的 `dsc:build_cmd`。只有两端各自使用本机架构的 `setarch -R` 时才统一架构名。命令不同会记录为 `build_commands_aligned=false`，缺少命令、同轮多次尝试的命令不一致或无法唯一解析时该字段为空。两种情况都不能通过严格配对。此项仅检查构建入口，无法单独证明外部脚本与实际硬件行为一致。

若源端构建失败，`report.json` 中的 `source_failure_comparison` 会比较源端日志与官方目标日志提取出的诊断及出现次数。两边具有完全相同的非空诊断时记为 `same_diagnostics`。这个字段只用来排查两个架构共同发生的错误，不参与目标复现或配对评分。缺失日志、存在多个构建尝试或官方诊断为空时不判相同。

已有两端运行时，选择 `side=source` 并同时填写 `source_run`、`target_run`，即可按 `selection` 重新配对。工作流跳过构建，从同一仓库分页读取两次运行第一次尝试的证据，核对归档摘要、提交、运行地址和用例。缺失或过期的证据仍记为缺失。只填写 `target_run` 时仍会执行新的源端构建。

| runtime_profile | 适用范围 | 如何统计 |
| --- | --- | --- |
| `auto` | 默认冻结环境，源端沿用目标构建入口。xsimd 和 hippomocks 两端均固定原生进程地址布局。zim-tools 两端采用同一 Meson 种子及 8 MiB 软栈限制，复现日志记录的 `MALLOC_PERTURB_=159`。栈限制来自实验，官方未记录 | 按逐例证据核验 |
| `native-replay` | 两端按[逐例配置](scripts/native-replay.json)共享 `paired-pool`、`paired-rebuild`、`paired-revision`、`paired-archive` 或 libcrcutil 的 `native-750m` 配额。mpi4py 的源端用历史范围，目标端用 `paired-builder-rebuild` 完整构建。其他源端专用配置不改变目标，未列出用例沿用 `auto` | 清单中的 `source_run` 记录配置依据。构建失败后不切换配置。按本轮 `pairs.json` 的 `paired` 核对，另列归档替换和依赖重建对照。libkcddb 在两端要求安装各自冻结的 libpciaccess0，保留 Lintian 的归档替换标记 |
| HIP 依赖对照 | [eztrace 源端](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/53108587375) 实装 5.2.3-13，ARM64 原始规则忽略 MPICH 和 OpenMPI 的失败，产包仍有失败测试。该配置的目标端注入一次追踪拒绝，须单列。双端关闭注入用 `paired-native-rebuild` | [mpi4py 源端 -B](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/53112302586) 复用 [同一源端 -b](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/53111088290) 的 HIP 5.7.1-3。420 个锁定包摘要和 367 个实装版本相同。只有完整构建进入出错的文档步骤，不能据此认定为架构差异 |
| `paired-revision` | 两端用[同上游版本的打包修订](scripts/packaging-revisions.json)，校验架构、包摘要和实际安装版本。libevtx 的 libxxhash0 由 0.8.3-1 调整为 0.8.3-2 | [ARM64 产包](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/53105735001)，[AMD64 复现 6 条诊断](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/53105730515)。判为 `paired_archive_control`，不计原锁配对 |
| `paired-rebuild` | 两端保持被测项目的构建命令和冻结版本。源端缺少原生二进制时，按[重建清单](scripts/rebuild-pins.json) 在独立原生 job 中用 `dpkg-buildpackage -B` 构建所需依赖。每个版本只构建一次 | 用 Ubuntu 签名索引校验源码，用 `.buildinfo`、包控制字段及 SHA256 核实产物。util-linux、fmtlib 和两版 libselinux 的 16 个包还须符合[独立复建](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/53093542078)确认的 `binary_sha256`。重建包与官方发布包分开标注。`rebuilt_pins` 统计进入依赖池的包，实际安装看 `build.log`。依赖单独调整编译选项时，即使验证通过也归入 `paired_dependency_compiler_control` |
| `source-history-auto` | 仅限有源端成功记录的用例。按原生历史日志选择 `-B` 或 `-b`，同步解析对应依赖，按可用记录恢复版本和构建用户 | 作为历史对照单列。汇总的 `native_build_succeeded` 统计已验证的原生包成功例数，`matched` 仅统计无例外通过数 |
| `paired-pool` | 两端同时补齐同版 LLVM、PCI 或 t64 等原生依赖，不覆盖旧版本。[按架构冻结的依赖](scripts/native-closures.json)记录完整依赖池摘要、必需依赖关系和 AMD64 专属包的 SHA256。专属包直接按锁下载，核对版本、架构和父包控制字段，不实时查询 Packages 索引 | 需两端重跑并通过原有配对检查。仅 AMD64 需要的额外依赖仍计入 `conditions_differ` |
| `paired-builder-rebuild` | 为 `libkdegames` 单独使用 Ubuntu Focal 原始发行仓和 GCC 9 构建 ARM64 的 libunwind。两端被测项目仍在 Plucky 构建 | 校验 Debian Trixie 签名索引，所有源码文件须与[此前 Ubuntu 签名索引核实的清单](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/53082135427)逐项同名同摘要。保存工具链版本并将通过结果单列为 `paired_dependency_builder_control` |
| `paired-builder-rebuild` 用于 mpi4py | 从 Noble 签名索引取 HIP 5.7.1-3 源码，在 Oracular 20240731T123000Z 快照重建 ARM64 包。核实 GCC、Clang、libc6-dev 版本和两端 chroot 实装版本 | [ARM64](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/53111088290) 和 [AMD64](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/53111083762) 完整构建均在生成文档时失败 |
| `source-history-builder-rebuild` | 使用原始 .dsc 和同一重建方案，按[官方源端记录](https://launchpad.net/ubuntu/+source/mpi4py/3.1.5-6/+build/28428394)运行 `-B` | 仅作范围对照。单例 source 可填 `rebuild_run` 复用同一用例在 main 首次尝试中已验证安装的重建包。检查工作流来源、构建器、证据、包摘要并保存 `rebuild-origin.json`。原始产物过期或不一致时停止，不自动替换 |
| `paired-snapshot` 和 `source-snapshot-mode` | libgpuarray 依赖的 [Ubuntu LLVM 12 在 ARM64 构建失败](https://launchpad.net/ubuntu/+source/llvm-toolchain-12/1:12.0.1-13/+build/22324445)。两端使用 [Debian 同期签名归档](https://snapshot.debian.org/archive/debian/20211021T204912Z/dists/sid/InRelease) 的同版 LLVM 和 Clang，并补入它们依赖的 libz3-4 | [清单](scripts/snapshot-controls.json) 固定原始包、归档索引和 8 个二进制摘要。构建前核对控制字段和安装记录。配对成功也只算归档对照。第二个配置仅在源端改变构建范围 |
| `paired-native-rebuild` | 两端沿用冻结版本并重建源端缺失依赖，关闭重放用的调度和测试辅助设置 | 用于检查去掉干预后目标错误能否自然重现。例如 `qtcontacts-sqlite` 在两端均不加载延时库 |
| `paired-native` | 沿用冻结版本、历史构建模式和并行度，两端均移除目标端调度、资源限制和测试辅助设置 | 必须重新验证目标错误。目标端成功属于 `unexpected_success` |
| `paired-native-locked` | 在 `paired-native` 基础上禁用源端自动归档换版，保留未恢复项。两端在原命令前用 `dpkg-query` 记录实装版本与架构，不额外强制安装共享包 | 对比 `source-dependencies.json`、依赖锁与日志中的 `BBDEP`。即使构建产包，缺项也保留为 `source_dependencies_incomplete` |
| `historical-test-order` | 单独选择 urwid。两端使用与 `paired-native` 相同的 OBS 引导和 `-b`，恢复历史测试发现顺序 | [自然顺序](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/53119066575)两端成功，[历史顺序](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/53119485846)两端在 Python 3.12 都有 8 项失败。核对 WithinDoubleByteTest 和 InputEscapeSequenceParserTest 的相对顺序 |
| `paired-native-seed` | 单独选择 dqlite。在原生对照上仅给 integration-test 传入官方 Munit 种子，保留完整并行测试 | [该轮](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/53119974957)两端都通过 7 组。核对启动命令和 `integration_munit_seed`。成功的 Automake 日志可能不显示实际种子 |
| `paired-setup-probe` | 两端均保留 `-B`，从历史报错和 Build-Depends-Indep 确认构建实际需要的工具。libmbim 和 python-hug 使用原池，Oracular 的 python-msgspec 按[快照清单](scripts/setup-pins.json)恢复同版插件、配套测试依赖并核对变更前后的摘要 | 查看 `additional_setup_requirements` 和安装清单。额外安装依赖的实验只作对照。[libmbim 与 python-hug](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/53120491762)补装工具后两端均产包 |
| `paired-native-glib` | `libgovirt` 双端绑定到逻辑核 0，将官方日志的 GLib 种子和 `MALLOC_PERTURB_` 传给唯一的 Meson 测试套件 | 保留所有测试和原始并行度，不干预监听线程 |
| `paired-native-meson` | `libgovirt` 沿用上述两个值并解除绑核。`gnome-shell` 用实验种子 146316 重建官方 basic 和 closeWithActiveWindows 两项测试的分配器参数 105 和 227 | 两端都只跑一次原套件，不改变动画速度。GNOME 的原始种子未知，实际参数查 `[buildbench-meson]` |
| `paired-native-meson-path` | 在 `paired-native-buildd-path` 的官方目录和 buildd 环境内使用上述 Meson 参数 | 两端保留完整套件和原并行度，核对运行用户、实际路径和两端启动脚本摘要。GNOME 的种子仍是实验值 |
| 测试依赖对照 | `paired-native-archive` 对 dnscap 换用源端日志中的 rust-coreutils，对 mlmmj 换用源端的四个 ATF 包。`paired-archive` 对 python-pyppmd 换用源端的 python3-hypothesis，仍使用实验种子 136 | [清单](scripts/source-build-logs.json) 中的 `paired_only` 保留原有 `source-history-auto` 依赖。核对两端 `BBDEP` 实装版本、`archive_replacements` 和原始日志，归档对照单列。同一种子在不同 Hypothesis 版本下生成的样本可能不同 |
| `grub-uefi-44`、`grub-uefi-44-2` | 仅限 Focal 的 `grub2-signed`。两端安装包均固定在 `2.04-1ubuntu44.2`，分别用前一版 1.167 的 UEFI 输入或对应架构的 focal-proposed 44.2 发布文件运行原始构建 | 记录参与 `make check` 的两个文件摘要。两版实验均标记为输入对照，默认重放保持原有版本选择 |
| `paired-native-cpu0-serial` | 与 `paired-native-cpu0` 同样绑定逻辑核 0，双端并行度均降至 1，保留所有构建步骤和测试 | 若历史并行度发生变化，只能作并行度对照 |
| `paired-native-two-cores` | 双端固定逻辑核 0 和 3，保留原始并行度、原生编译与测试 | 构建前核对可用 CPU 集合与 `lscpu` 记录，要求两核在线且位于同一插槽的两个不同核心。虚拟机外的物理资源分配不可见 |
| `paired-native-4` | 在 `paired-native` 基础上两端均使用四并行 | 改变历史并行度时单列为 `paired_parallelism_control` |
| `paired-native-cpu0`、`paired-native-cpu0-1`、`paired-native-cpu0-2` | 双端容器分别使用相同的 1、2 或 3 个逻辑核，保留原始并行参数和测试命令。`paired-native-one-cpu` 只限制 CPU 时间，允许多核短时并发 | 用于验证调度敏感性。按 `host-topology.json` 检查实际核分布，相同逻辑核数仍可能对应不同物理核数 |
| `paired-native-buildd` | 在两端按官方 User Environment 核实 buildd 的 UID、GID、语言、HOME、PATH 和并行度，用该普通用户运行原始构建 | 保留两端的身份与环境证据；不复制虚拟的 schroot 会话或 APT 配置 |
| `paired-archive` | 两端共同采用同期归档版本。有 `paired_pins` 的用例只替换列出的包，版本取自校验过摘要的源端成功日志，构建入口沿用目标端。例如 `python-cython-blis` 的 `cython3`。发生替换时，两端在执行原命令前通过 `dpkg-query` 记录包名、版本、安装状态和架构，可在构建日志中查找 `BBDEP` 核对实装清单 | 通过时为 `paired_archive_control`，不计原始条件配对 |
| `paired-binary-probe` | 仅限官方目标为 `-B` 且源端有 `-b` 成功记录的用例。两端均改为 `-b` 增加架构无关包，保持原 OBS 依赖解析和并行度 | 用于判断失败是否依赖构建范围。保留 `build_mode_probe` 例外，不计原始条件配对 |
| `source-mode-probe` / `source-archive-probe` | 只在源端切换 `-b/-B` 或采用同期归档补缺 | 仅作对照 |
| `source-full-probe` | 对有已校验源端日志的用例，恢复 `-b`、原始 .dsc 和历史源端依赖。新增、替换及未恢复的版本分别记入证据 | 仅作对照，详见 `source-dependencies.json` |
| `source-native-probe` | 源端保留构建模式、并行度和版本锁，移除复现历史失败所用的调度、种子或资源限制等设置 | 单独标记运行条件变化，不计严格配对 |
| `source-builder-probe` | 对 html-xml-utils、libsieve、libselinux 使用源端日志并行度；receptor 以普通用户保留特权端口限制 | 仅作运行环境对照 |
| `source-pins-probe` | 从经过 SHA256 校验的源端成功日志恢复指定包版本及配套运行库，保留原构建模式 | 仅作依赖版本对照 |
| `source-pins-mode-probe` / `source-archive-mode-probe` | 恢复指定源端版本或同期归档，同时切换 `-b/-B` | 同时改变两个因素，不能归因于其中一个 |
| `source-no-lto-probe` | 用 dpkg 的用户构建参数移除 `-flto=auto -ffat-lto-objects`，保留原测试 | 仅作编译选项对照 |
| `source-gnat-link-probe` | 保留 GCC 15 原 GNAT 工具链接参数，追加 `-no-pie` 与宿主对象的 `-fno-PIE` 对齐 | 仅作宿主工具链接对照 |
| `source-ssl-dev-probe` | 在同期归档对照中，按原生 libssl3t64 版本从同日 main 索引核验并安装 libssl-dev | 补充未声明的开发依赖，仅作对照 |
| `source-ssl-dev-rebuild` | 仅源端。使用原版重建依赖，再按原生 libssl3t64 版本补充 libssl-dev。ARM64 的 ktorrent 对照使用 libunwind8 1.8.1-0.1，重建该依赖时使用 `-mno-outline-atomics` | [首次重建](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/53082135427)与[独立复建](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/53101121996)的二进制摘要相同。仅作对照，仍有额外开发包和依赖编译选项差异 |
| `paired-snapshot` 用于 libzmf | 双端按 [Resolute 当日发行仓](https://snapshot.ubuntu.com/ubuntu/20251207T125809Z/dists/resolute/InRelease) 用 Doxygen 1.9.8 和三项 LLVM 20 依赖生成文档。默认重放继续使用 1.15.0 | 核对旧包与新包摘要后，仅从实验临时目录移走被替代版本。完整 -b 保留 PNG 安装步骤。只作版本对照 |
| `paired-snapshot` 用于 libopaque | Python 安装阶段实际导入 setuptools，冻结清单没有对应包。按 [Plucky 同日快照](https://snapshot.ubuntu.com/ubuntu/20250322T125821Z/dists/plucky/InRelease) 补齐 11 个 Architecture: all 包 | 保留 Python 3.13.2-2 和完整构建命令，两端检查共享包摘要。仅作依赖对照 |
| `paired-snapshot` 用于 plank | 依据官方缺少 graphviz 的诊断，按原 libgvc7 版本，从 [Resolute 签名快照](https://snapshot.ubuntu.com/ubuntu/20260318T092122Z/dists/resolute/InRelease) 给两端补装 graphviz 与其依赖 | 保留完整 -b 和原锁中的每个包，核对新增包的依赖关系和摘要，结果单列为归档对照 |
| `paired-native-tmpfs` | 仅对 libselinux、dnscap、html-xml-utils，在两个架构上把解包后的 BUILD 目录放到 1 GiB tmpfs。复制后递归比对文件内容，保留路径和原有并行度 | 日志须出现 `[buildbench-tree] verified copy`。仅作文件系统对照，未确认历史主机使用 tmpfs |
| `paired-native-layout` | 在 `paired-native` 基础上，两端仅给原生构建命令加 `setarch <native> -R`，固定进程地址布局 | 两端都要重跑，分别核对失败签名和原生产物 |
| `paired-native-path` | 两端读取官方 sbuild 日志头中唯一的 `<<PKGBUILDDIR>>` 路径，绑定到原始源码和产物目录，保留原并行度和测试入口 | 核对 `[buildbench-path] verified`、编译路径及产物。缺少记录或包名不符时停止。两类路径实验与 native-replay 共用 [shared-install.json](scripts/shared-install.json)，列出的包须已存在于各自的版本锁中，执行前用 dpkg-query 核查 |
| `paired-native-buildd-path` | 在官方构建目录内使用 `paired-native-buildd` 的构建用户和经核验的环境变量 | 切换到 buildd 后复查 uid、gid 和实际工作目录。两端都要求锁中的 passwd 包 |
| `native-replay` 中的 urwid | 两端选用 `paired-native-buildd-path`，执行完整 `-b`，保留 Python 原生测试发现顺序 | [AMD64](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/53139337664) 在 Python 3.12 报 8 个转义序列断言，[ARM64](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/53139343587) 两个解释器均通过 278 项。核对 test_util 和 test_escapes 的先后顺序，前者可能留下全局 wide 编码。构建差异不能单独证明指令集导致故障 |
| `paired-native-rocm-docs` | hiprand 双端保持完整 `-b` 和冻结的 python3-rocm-docs。按 debian/watch 使用上游 ROCm 6.4.3 标签，设置离线主题版本、关闭在线公告更新并置空站点验证信息 | 设置保存在 documentation_environment。核对 Sphinx 输出、测试和原生包。该对照不代表历史构建机设置 |
| `paired-native-batch` | 在 `paired-native` 基础上，双端以 `chrt --batch 0` 执行整个构建和测试 | 用普通批处理调度检查时序敏感性，保留原始并行度。调度设置失败时不回退 |
| `paired-native-2` | 将双端原生构建的并行任务数设为 2，保留完整构建范围与常规调度 | 检查并发冲突，记录原始并行度。与官方并行度不同的对照单独标注 |
| `paired-native-batch-cpu0` | 两端使用 SCHED_BATCH 和 CPU 0，保留原始构建并行度。libgovirt 还固定官方 GLib 种子及分配器参数 | libgovirt 与 `paired-native-glib` 对比，其他包与 `paired-native-cpu0` 对比。完整构建一次，不注入延时 |
| `source-archive-native-probe` | 同期归档补缺，并去除目标端调度、种子或资源限制 | 仅作对照，原锁缺口仍会列出 |
| `source-recipe-probe` | 切换 `-b/-B`，同步调整 OBS 对 `Build-Depends-Indep` 的解析范围 | 仅作模式与依赖范围对照 |
| `source-setup-probe` | python-hug 的清理步骤需要冻结池中的 pytest-runner，单独要求安装该包 | 仅作额外安装依赖对照 |
| `source-tmpfs-probe` | inetutils 安装依赖后使用独立的 4 GiB tmpfs 作为构建 TMPDIR，检查目录遍历顺序的影响 | 仅作文件系统对照 |
| `source-serial-probe` | 使用原生环境并把 OBS 构建并行度设为 1，检查并行打包冲突 | 仅作调度对照，保留历史并行度记录 |

统计源端成功时，核对 `source-verdict.json` 的 `native_build_succeeded`、两个退出码和原生包架构。若 `runtime-settings.json` 记录了 `runtime_source_patch`，不能作为未改源码的成功证据。按 case ID 去重，分别报告原始全量、后续同条件配对和仅在对照中成功的用例。例如，源端换回旧 CMake 后构建通过，说明依赖版本值得排查，不能把这次构建与使用新 CMake 的目标端拼成严格配对。

仅对支持相应依赖的用例选择非默认依赖池。双端补包和归档替换明细见 `runtime-settings.json` 中的 `shared_pool_additions`、`archive_replacements`。锁中含 Lintian 时，私有 Launchpad 构建机邮箱由包内维护者信息替代；原参数与实际生效参数均保留。

### 核对实际安装的依赖

先按 `pairs.json` 中的 `outcome` 检查原生包、目标错误、输入、命令和依赖锁，再读每行的 `installation`。冻结池里存在同版本的包，构建工具仍可能只在一端选择它。安装核查覆盖每次基线尝试，包含压缩日志。任一尝试缺日志、版本不符或各次安装清单不同，都会留下未核实状态。

另查 `diagnostic_equal` 和 `diagnostic_basis`。有完整诊断表时比较各项及其次数，否则在判定器的提取范围内比较。即使 `outcome=paired`，同一诊断重复次数也可能有差异，此时核对 `diagnostic_missing` 和 `diagnostic_extra`。空值表示无可比计数，例如静默超时和完整 GTest 汇总，需检查对应专项证据。计数相同不代表全部日志逐字相同。

- `common_pins_aligned` 表示两个池共有包的安装记录一致。另看 `source_only`、`target_only` 和 `native_edges` 核对架构限定包。这个结果本身不能证明迁移失败由指令集造成。
- [架构特有依赖清单](scripts/native-closures.json)中的案例另查 `native_dependency_audit`。它复核两端的 `native-dependencies.json`、父包的强制依赖、原生依赖池摘要、架构和安装版本。源端准备过程中保存的 `target-native-dependencies.json` 只描述转换前的池。[五例复核](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/53120193960)均为 `verified`，仍保留原有的 `conditions_differ`。
- `common_pins_differ` 时，查看 `common_pin_differences` 和 `missing_required`。历史记录没有内层配置消息，只能认定缺少安装证据。
- `unverified` 时，查看每端的状态、错误和原始日志。若目标仍在运行，等其结束后使用同一批 `source_run`、`target_run` 重新汇总，无须重新构建。

`native-replay` 对[指定公共包](scripts/shared-install.json)在双端校验冻结版本、声明安装要求，并在原构建命令执行前用 `dpkg-query` 读取 chroot 内的安装状态。日志中 `BBDEP` 行可与有效锁核对。其他运行优先采用 debootstrap 内层的下载版本和配置完成记录，无内层时核对 OBS 的安装、保留和初始化完成记录。仅下载或预解包不计入安装。新增安装要求未确认时不能判为配对成功。

## 环境条件

冻结用例自带 `runtime-settings.json`（CPU 等复现条件）和按官方失败日志锁定的历史依赖版本；运行时自动应用，不需要手动开关。依赖安装前会逐项校验锁文件与实际 `.deb` 的数量、架构和 SHA256。

## 理解 Actions 的状态

| 原始包构建 | 历史日志比对 | Actions 结果 |
| --- | --- | --- |
| 非零退出，且命中历史的失败情景 | 匹配 | 目标基线 job 按软件退出码显示红色，复现判定看证据 |
| 非零退出，报错阶段或诊断不同 | 未匹配 | 红色 |
| 退出 0 | 未复现历史失败 | 红色 |
| 依赖恢复、容器准备或源码解包失败 | 未取得目标构建的证据 | 红色 |

提交补丁时，绿色还要求补丁版退出 0 并生成软件包。目标端原始判定在 `baseline-verdict.json`。源端查看 `source-verdict.json` 的 `native_build_succeeded`、`binaries` 和 `exceptions`，依赖或条件有差异时即使生成了包也可能显示红色。

## 查看日志

在 Actions 运行的底部 Artifacts 下载 `build-log-<case-id>`，里面只有一个 `build.log`：

- 普通运行：原始构建的完整日志（预期失败）；
- 补丁模式：补丁应用后的构建日志（预期成功）。

独立构建日志保留 7 天；逐例 `evidence-<case-id>-attempt-1` 和汇总 `reproduction-summary-attempt-1` 保留 30 天。

## 提交补丁

### 1. 创建补丁文件

从 `main` 拉一个新分支（例如 `patch/<case-id>`），在仓库中添加：

```
submissions/<case-id>/change.patch
```

要求：

- 是针对**解包后的项目源码根目录**的统一 diff（`git diff` / `diff -u` 均可）；
- 路径使用 `a/`、`b/` 前缀（即 `git diff` 默认格式，`git apply -p1` 能直接应用）；
- 补丁只允许修改源码，不要包含提交产物（除非修复确实需要）；
- 单文件大小不超过 1 MB。

示例（以 haskell-config-value 为例）：

```bash
git checkout -b patch/launchpad-kinetic-arm64-amd64-haskell-config-value-4e922fd0713e
mkdir -p submissions/launchpad-kinetic-arm64-amd64-haskell-config-value-4e922fd0713e
# 在解包好的源码里改完后生成 diff，写入上面目录
git diff > submissions/launchpad-kinetic-arm64-amd64-haskell-config-value-4e922fd0713e/change.patch
git add submissions/
git commit -m "patch: fix launchpad-kinetic-arm64-amd64-haskell-config-value-4e922fd0713e"
git push origin patch/launchpad-kinetic-arm64-amd64-haskell-config-value-4e922fd0713e
```

### 2. 发起 PR

向 `main` 发起 Pull Request，记下 PR 编号（PR 地址 `/pull/12` 中的 `12`）。PR 只应改动该 case 的 `change.patch`。

### 3. 在 Actions 里验证

到 **Actions → BuildBench 原始构建与补丁验证 → Run workflow**：

- `selection` 填该 case ID（只填一个）；
- `patch_pr` 填 PR 编号（只填数字）。
- `runtime_profile` 默认填 `auto`。排查单个 case 时，可填该 case 在 `cases.json` 中记录的变体名称，例如 `fd-96`。命名变体必须与单个 case 一起使用，运行证据会记录最终选择的变体。

也可以用 GitHub CLI：

```bash
gh workflow run reproduce.yml -R MegaFlowAI/BuildBench-Reproduction --ref main \
  -f selection=launchpad-kinetic-arm64-amd64-haskell-config-value-4e922fd0713e -f patch_pr=12
```

### 4. 判定规则与 job 状态

- 基线（未打补丁）：必须进入包构建并失败，官方失败诊断全部出现、关键阶段齐全（见 `baseline-verdict.json`）；否则直接判失败，不进入补丁阶段。
- 打补丁后：validator 和构建退出码均为 0、`build-result.json` 的 status 为 `succeeded`，且有目标架构或 `all` 的二进制包；摘要见 `patched-result.json`。
- 完整日志与证据见该 job 的 artifact（`evidence-<case-id>-attempt-1`）。

### 5. 安全与限制

Workflow 由维护者发起；构建时把 PR 内容只作为补丁输入，容器禁用网络，以非特权用户运行；每次构建使用独立工作目录。公开 PR、构建日志和附件可被第三方读取。

## 已验证的试点

- ARM64 的 `golf` 命中历史 `-fcf-protection=full` 错误，原始构建退出 2。补丁限制该选项的使用架构，构建退出 0 并生成 `golf_601.4.32-1_arm64.deb`。[补丁 PR](https://github.com/MegaFlowAI/BuildBench-Reproduction/pull/1) · [验证作业](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/44855366948)
- x86_64 的 `globalplatform` 原始构建退出 2，匹配三条 `__wrap_RAND_bytes` 链接错误。补丁保留 LTO 和原有测试，运行 5 项 CTest 后退出 0，生成 4 个 amd64 `.deb`。[补丁 PR](https://github.com/MegaFlowAI/BuildBench-Reproduction/pull/2) · [验证作业](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/44872561219/job/136752128831)
- 交接时待复现的 10 例也已在公开 runner 调度。CI 保留原样构建成功、诊断差异及环境失败的结果，由各用例的日志指出实际停留阶段。[优先批次](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/44854932430)

补丁验证沿用比赛将修改应用到干净源码并检查构建产物的思路。比赛的正式提交是可运行的修复 Agent，当前仓库的输入是单例补丁。[比赛规则](https://matrix.cstcloud.cn/build-bench/rules.html)
