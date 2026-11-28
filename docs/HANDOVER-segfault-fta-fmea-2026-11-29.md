# 交接：Segmentation fault (core dumped) 的故障树（FTA）与 FMEA 流程设计

更新时间：2026-11-29（Asia/Shanghai）
交接对象：Codex
公开仓库：<https://github.com/MegaFlowAI/BuildBench-Reproduction>
实验仓库（服务器）：`/data/home/liuzhaofeng/GitHub/BuildBenchChallenge`

## 0. 一句话目标

以 `Segmentation fault (core dumped)` 这一类构建/测试崩溃为第一个样本域，建立一套**可计算的故障树（FTA）+ FMEA 流程**：从失败日志稳定抽取证据 → 映射到故障树分支 → 用 FMEA 表驱动 agent 的修复动作选择与检索路由，并在 BuildBench 冻结环境里验证。

## 1. 背景与已确认事实

### 1.1 当前流水线

- 原始构建复现：GitHub Actions，`target-arch` 冻结环境（obs-build + chroot），入口 `.github/workflows/reproduce.yml`。
- 补丁验证：PR 里放 `submissions/<case-id>/change.patch`，dispatch 时传 `patch_pr=<编号>`。
- Agent：服务器 LangGraph ReAct + DeepSeek-V4.1-Flash（`http://127.0.0.1:28080/v1`），`experiments/langgraph/run_local10.py` / `run_public200.py`，支持 `--context-file` 注入外部上下文。
- 检索预实验：KB 用 starter kit `docs.jsonl.gz`（780 条 Launchpad bug report），query 用失败日志中的强错误行，char 4-gram TF-IDF 取 top-3。

### 1.2 已确认的数据事实（200 个 dev case 官方日志）

统计口径：`cases/<direction>/<case>/logs/target-failure.log.gz`（压缩后解压全文，正则计数）。

| 模式 | 命中 case 数 |
|---|---|
| `Segmentation fault` | 5 |
| `core dumped` | 10 |
| `SIGSEGV` | 50 |
| `Aborted` | 7 |
| `assertion` | 34 |
| `E: Build killed with signal TERM`（超时被杀） | 2（pyppmd、gir2pas） |

命中 `Segmentation fault` 的 5 例：

- `launchpad-noble-arm64-amd64-lua-luv-e9dbd90452a8`
- `launchpad-plucky-arm64-amd64-libevtx-1ee53325da7e`
- `launchpad-plucky-arm64-amd64-zvbi-45b23e3a5d27`
- `launchpad-jammy-amd64-arm64-libcvd-a731cdae1c71`
- `launchpad-resolute-amd64-arm64-simavr-a0f28da42cb8`

### 1.3 知识库覆盖

| 语料 | 条数 | 含 `Segmentation fault` | 含 `core dumped` | 含 `SIGSEGV` |
|---|---|---|---|---|
| starter-kit `docs.jsonl.gz` | 780 | 50 | 11 | 18 |
| `runs/lp-arch-bugs/bugs/*.json`（原始爬取） | 5801 | 278 | 96 | 120 |
| `runs/lp-arch-bugs/filtered/bugs.jsonl` | 987 | 80 | 24 | 33 |

**结论：segfault 类失败不是“KB 没覆盖”，而是“检索排序把通用构建脚手架当成了相似性”。**

### 1.4 libevtx 案例（必须复现的分析对象）

case：`launchpad-plucky-arm64-amd64-libevtx-1ee53325da7e`
日志：3894 行；错误块在 L3788–L3851。

```
L3790: FAIL: test_tools.sh
L3801: # FAIL:  1
L3807: FAIL: test_tools.sh
L3810: Testing: info_handle (PASS)
L3811: ./test_runner.sh: line 422: 47865 Segmentation fault (core dumped) ${TEST_EXECUTABLE} ...
L3841: make[4]: *** [Makefile:1588: test-suite.log] Error 1
L3849: dh_auto_test: error: make -j4 check ... returned exit code 2
L3851: dpkg-buildpackage: error: debian/rules binary subprocess returned exit status 2
```

- 失败类型：**测试阶段运行时崩溃**（autotools test-suite），不是编译错误，也不是 traceback。
- 当前检索 top-3（char4 TF-IDF，全库）：`lpbug-1792600`（cross-toolchain-base，0.198）、`lpbug-2166847`（kicad），`lpbug-2119291`（mesa gtk4）。
  - 第一名共享 152 个 4-gram，但全是 `make[N]: ***`、`Error`、`[Makefile:`、`dh_auto_*` 之类脚手架文本，属于**伪相似**。
- 路由过滤实验（同一 scoring）：
  - 只保留“崩溃类”文档 → `Segmentation fault in cc1plus`、`gcc-4.6 crashed`、`gambc FTBFS 段错误` 等；
  - 只保留 `test_failure` 签名 → `mesa gtk4`、`cmake 测试失败`、`go tests aarch64`；
  - **崩溃 ∩ 测试失败 → 第一名 `lpbug-2170633` "chr FTBFS: editor test crashes (SIGSEGV)"**，这才是对口例子。

### 1.5 端到端预实验（local10，10 例）

- 检索上下文版：8 例产出补丁，Actions 上 4 成功（libbpp-core、libbpp-qt、libunwind、rust-subversion），1 例补丁无效（libevtx），3 例基线 mismatch 无法判定。
- 无上下文对照组：5 个基线可比 case 中 3 成功（libbpp-core、libbpp-qt、libevtx）；libunwind、rust-subversion 失败。
- 结论：检索对中/难例有帮助，但 **libevtx 上检索提供了错误上下文，反而拖累**；需要“路由 + 低置信拒答”。

### 1.6 基线 mismatch 的三类根因（并行任务，FTA 需要区分“环境故障”）

| case | 现象 | 根因 |
|---|---|---|
| python-intbitset | replay 仅 21 行 | 依赖解析失败 `nothing provides libssl3t64 >= 3.0.0 needed by wget`，冻结依赖池缺包 |
| html-xml-utils | replay 没有 LTO 报错、测试反而 PASS | 构建 flags/环境与官方不同（需对比 buildconfig LTO） |
| pybigwig | 报错一致但比对判 missing | `/bin/ld` vs `/usr/bin/ld` 路径差异 + 多余行，normalizer 可修 |

**FMEA 必须把“环境/基线故障”和“代码/测试故障”分开，否则会把环境噪声当作根因。**

## 2. 问题定义

### 2.1 顶事件（Top Event）

`TE-1：目标架构构建/测试以 segmentation fault（或等价崩溃信号）失败，且日志中出现可定位的崩溃证据。`

等价信号集合（建议同时纳入）：

- `Segmentation fault`、`core dumped`、`SIGSEGV`
- `Aborted (core dumped)`、`assertion ... failed`（区分：断言失败不等于段错误，但可同属“运行时崩溃”父类）
- `test_runner.sh: line N: ... Segmentation fault`
- `E: Build killed with signal TERM`（超时被杀，单独分支，不与 segfault 混）

### 2.2 故障树分层（建议 4 层）

```
TE-1 段错误导致构建/测试失败
├── G1 崩溃发生在哪个阶段？
│   ├── B1 编译期（cc1/cc1plus/as/ld 自身崩溃）
│   ├── B2 链接/优化期（LTO/插件/汇编器）
│   ├── B3 测试期（test-suite 可执行文件崩溃）  ← libevtx
│   ├── B4 安装/后处理期（dh_* 脚本、解释器、打包工具）
│   └── B5 环境异常（OOM/超时/容器限制/信号注入）← 超时 case 归这里，不归 segfault
├── G2 崩溃对象是什么？
│   ├── C1 编译器/工具链进程（gcc、ld、ghc、rustc…）
│   ├── C2 被测程序/测试二进制
│   ├── C3 Python/解释器进程（import 时崩溃）
│   └── C4 构建脚本自身（test_runner.sh 等）
├── G3 触发机制（候选根因，需证据支持）
│   ├── M1 架构/ABI 不一致（跨架构：arm64↔amd64、指针宽度、对齐）
│   ├── M2 编译 flags 组合（LTO、-O3、-fPIE、-Bsymbolic、-march）
│   ├── M3 未定义行为/越界（代码缺陷）
│   ├── M4 依赖库版本/ABI 变化（libstdc++、glibc、子模块）
│   ├── M5 资源限制（内存、栈、文件描述符、并发）
│   ├── M6 测试自身不可移植（写死 amd64、时序、/proc 假设）
│   └── M7 工具链缺陷（编译器 ICE）
└── 叶子：可观测证据 + 可执行修复动作
```

叶子节点必须绑定三类信息：

1. **证据模式**（日志正则/结构化字段，例如 `test_runner.sh: line \d+: .*Segmentation fault`）；
2. **验证方法**（在冻结 validator 环境复现、gdb/core、`-fsanitize=address`、最小复现）；
3. **修复动作**（FMEA 的 recommended action，如加 `-fno-strict-aliasing`、禁用 LTO、skip 测试、升级依赖、改测试代码）。

## 3. FMEA 设计

### 3.1 范围

不是产品 FMEA，而是 **agent 修复流程的 FMEA**：对“崩溃类失败 → 根因假设 → 修复动作”的每个环节做失效模式分析，输出可执行的检测/缓解手段。

### 3.2 表格字段（建议 CSV/JSON，便于 Codex 处理）

| 字段 | 含义 |
|---|---|
| `id` | FMEA 行 ID（如 `SF-TEST-001`） |
| `stage` | 阶段（compile/link/test/install/env） |
| `failure_mode` | 失效模式（如“测试二进制在 x86_64 上段错误”） |
| `effect` | 对构建的影响（构建失败/测试失败/静默错误） |
| `severity` | 1–10 |
| `potential_cause` | 对应 FTA 的 M 分支 |
| `evidence_pattern` | 日志正则/字段，用于检测 |
| `occurrence` | 在 200 dev 集的频次（先填实际值） |
| `detection` | 检测方法（日志匹配/复跑/ASAN） |
| `rpn` | `severity × occurrence × detection`（detection 1=容易检测…10=难） |
| `recommended_action` | agent/人工的修复动作 |
| `validation` | 如何验证修复（target-arch Actions / 本地 validator） |
| `owner/status` | 责任人/状态 |

### 3.3 种子行（初版，Codex 需补齐与验证）

| id | stage | failure_mode | effect | sev | cause | evidence | occurrence | detection | rpn | action |
|---|---|---|---|---|---|---|---|---|---|---|
| SF-TEST-001 | test | test-suite 可执行文件段错误 | 构建失败 | 8 | M1/M3 | `Segmentation fault (core dumped)` + `FAIL: .*\.sh` | 5/200（`Segmentation fault`） | 日志正则 | 中 | 定位崩溃测试，禁用/修正该测试或修代码 |
| SF-TEST-002 | test | 测试脚本 line N 崩溃 | 构建失败 | 8 | M6/M1 | `test_runner\.sh: line \d+: .*Segmentation fault` | libevtx 等 | 日志正则 | 中 | 复跑单测，判断是测试假设还是代码 UB |
| SF-LINK-001 | link | LTO/链接器崩溃 | 构建失败 | 7 | M2 | `lto-wrapper failed` / `internal compiler error` | 需统计 | 日志正则 | 中 | 关闭 LTO 或调整 flags |
| SF-COMP-001 | compile | 编译器 ICE/段错误 | 构建失败 | 7 | M7/M2 | `internal compiler error` / `cc1plus.*Segmentation` | 需统计 | 日志正则 | 中 | 换 flags/禁用优化/改代码 |
| SF-PY-001 | test | Python 导入崩溃 | 构建失败 | 7 | M4/M3 | `Segmentation fault` + `import` | 需统计 | 日志+复跑 | 较难 | 升级/固定依赖，定位 C 扩展 |
| SF-ENV-001 | env | 构建超时被杀 | 构建失败（假崩溃） | 6 | M5 | `E: Build killed with signal TERM` | 2/200 | 日志正则 | 易 | 提高 timeout/降低并行；不归 segfault |

### 3.4 RPN 与优先级

- 先用**实际频次**（200 dev 集 + 5801 bug 库）替代拍脑袋的 occurrence；
- detection 依据“日志是否可直接匹配、是否需复跑”打分；
- RPN 前 30% 的行优先给 agent 实现“自动检测 + 建议动作”。

## 4. 实施步骤（给 Codex 的任务分解）

### P0 数据与标签（必须先做）

1. 从 200 条官方日志中抽取所有崩溃类事件：正则集合 + 上下文窗口（锚点前 80 行），产出 `runs/segfault-events/events.jsonl`，字段：`case_id, line_no, signal, stage_guess, snippet, test_name, binary_path, exit_code`。
2. 统计并人工复核 5 个 segfault case 的真实根因（读上游 patch/Launchpad 讨论），填 `cause_truth` 字段。建议先做 libevtx、lua-luv、zvbi、libcvd、simavr。
3. 从 KB（starter-kit 780 + lp-arch-bugs 5801）中检索同信号报告，建立 `bug_id → cause 分类` 映射表。

### P1 故障树落地

1. 用 P0 的标签反推 FTA：每个事件落到 `stage × object × mechanism` 三元组；统计各叶子频次。
2. 产出 `docs/fta-segfault.md`：树结构（Mermaid/缩进）、每个叶子的证据模式、复现命令、修复动作。
3. 对每个叶子给出“可自动判定”的规则（正则/字段/退出码）；不可自动判定的标注“需复跑/ASAN”。

### P2 FMEA 落地

1. 按 §3.2 字段生成 `docs/fmea-segfault.csv`（或 JSON），种子行先覆盖 6 类。
2. 用 P0 频次填 occurrence；根据“日志可检测性 + 复跑成本”填 detection；计算 RPN。
3. 输出“Top-N 高风险行 → agent 动作映射表”（例如：命中 SF-TEST-001 → 建议先 `DEB_BUILD_OPTIONS=nocheck` 验证是否仅测试问题）。

### P3 检索 v2（与 FTA/FMEA 联动）

1. query 与文档先做**脚手架过滤**：去掉 `make[N]: ***`、`dh_auto_*: error`、`[Makefile:...]`、`returned exit code`、`Error` 等通用行，保留测试名/符号名/崩溃关键字。
2. **签名路由**：用 errorloc 事件类型（test_crash/test_failure/compile_error/link_error/python_error…）过滤候选；再在候选内用 BM25/IDF 精排。
3. **低置信拒答**：若 top-1 与 query 无特异 token 重合（只有通用词），不返回上下文，退回无上下文 agent（对照组证明 libevtx 无上下文能修好）。
4. 用 local10 重跑评测：至少 libevtx 的 top-1 应变成“测试崩溃/SIGSEGV”类报告（如 `lpbug-2170633`），而不是 cross-toolchain-base。

### P4 验证与回归

1. 崩溃类 case 走 Actions `target-arch` 验证补丁；基线 mismatch 的 case 要单独标注（见 §1.6），不要计入修复成功率。
2. 指标：事件抽取召回率、FTA 叶子覆盖率、FMEA RPN 与真实根因一致率、检索 top-1 对口率、agent 修复成功率。

## 5. 关键约束

- 不改官方 `target-failure.log`；不改冻结 Release 资产。
- 补丁只通过 PR 的 `submissions/<case>/change.patch` 提交。
- 基线 mismatch 的 case（python-intbitset、html-xml-utils、pybigwig）先修环境或标记排除，不要用来评价 agent。
- 不要用整份日志做检索/聚类，先提取事件与证据行。
- 所有统计数字要能从原始日志重算（脚本放 `scripts/`，产物进 `runs/`）。

## 6. 参考

- 端到端检索实验：`runs/langgraph/local10-retr-e2e-20261128`、`runs/langgraph/local10-noctx2-20261128`、`runs/langgraph/local10-fixctx-20261128`
- 相关 PR：#19–#34（检索/对照/重试补丁验证）
- 交接文档：`docs/HANDOVER-DSH-2026-11-27.md`
- libevtx 日志：`cases/aarch64-to-x86_64/launchpad-plucky-arm64-amd64-libevtx-1ee53325da7e/logs/target-failure.log.gz`
- 检索改进验证：崩溃 ∩ test_failure 过滤后 top-1 为 `lpbug-2170633`（chr editor test SIGSEGV）
