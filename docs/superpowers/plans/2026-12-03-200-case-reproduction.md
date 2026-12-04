# 200-case frozen reproduction workflow Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** 将目标仓库的现有单一 GitHub Actions workflow 扩展为可在 `main` 上一次运行全部 200 个冻结用例，并为每个用例保留可审计的 baseline/patch 证据。

**Architecture:** 沿用现有 `reproduce.yml` 的 workflow_dispatch、冻结 release 资产和 target-arch 矩阵。`select_cases.py` 增加 `all-200` 选择器；每个 job 使用冻结运行时执行 baseline 或指定 PR 的 patch，`collect_evidence.py` 收集结果；汇总 job 对矩阵中的全部 case 逐一判定，缺证据或 mismatch 使汇总失败。

**Tech Stack:** GitHub Actions、Python 3、Bash、Docker、现有 `frozen_release.py`/`run_frozen_case.sh`。

**Spec:** 用户要求（2026-12-03）：目标仓库为 `MegaFlowAI/BuildBench-Reproduction`；在 `main` 的现有单 workflow 上扩展；支持 case ID baseline 与 case ID + patch PR；先完整跑 200 个 baseline，再处理无法精准匹配的 case。

## Global Constraints

- 只修改目标仓库 `MegaFlowAI/BuildBench-Reproduction`，不上传 `BuildBenchChallenge` 工作区内容。
- 继续使用现有 `frozen-cases-v1` release 资产，不把数据集提交到 Git。
- 保持一个 workflow；patch PR 模式只允许一个 case。
- baseline 复现必须以 comparator 的历史失败日志匹配为准；构建成功、缺证据、超时或诊断不匹配都不能算通过。
- workflow 矩阵不超过 GitHub Actions 的 256 job 上限。

## Review Focus

- `all-200` 必须解析为 `cases.json` 中全部且不重复的 200 个 case。
- patch PR 仍必须拒绝多 case selection，并复用同一 workflow。
- 任何失败 job 都要上传可定位的 evidence，汇总不能把缺证据当成成功。
- ARM64 与 x86_64 runner 必须按 catalog 架构选择。
- main 分支 push 与手动 dispatch 的默认 selection 必须一致。

---

### Task 1: Promote the audited runner and evidence scripts

**Files:**
- Modify: `.github/workflows/reproduce.yml`
- Add/modify: `scripts/collect_evidence.py`, `scripts/pilot.py`, `scripts/rejudge_receptor.py`, `scripts/summarize_pilot.py`, `scripts/summarize_200.py`, `scripts/summarize_amd64_97.py`, `tests/test_pilot.py`
- Modify: existing frozen runner/comparator scripts copied from the audited branch

- [ ] Copy only the audited workflow and script changes from the existing reproduction branch, excluding temporary reports and invalid-path source files.
- [ ] Run the focused Python test suite from the repository root and require all tests to pass.

### Task 2: Add all-200 selection and main-branch defaults

**Files:**
- Modify: `scripts/select_cases.py`
- Modify: `.github/workflows/reproduce.yml`

- [ ] Add `all-200` (and `all` alias) mapping to every catalog case, preserving catalog order and deduplicating IDs.
- [ ] Set workflow dispatch default to `all-200`; allow main push to use the same default while retaining explicit case and patch inputs.
- [ ] Keep patch PR validation requiring exactly one matrix entry.
- [ ] Keep matrix parallelism below 256 jobs and retain per-case evidence artifacts.

### Task 3: Verify, publish, and run the baseline wave

**Files:**
- Modify: `README.md` or `docs/frozen-reproduction.md` only if the final invocation needs documenting.

- [ ] Validate YAML and Python locally, including selection output count/architecture and summary behavior with synthetic evidence.
- [ ] Commit the focused change on a branch based on target `main`, push it, and open a PR against `main`.
- [ ] Dispatch `all-200` baseline on GitHub Actions and wait for the summary artifact/run conclusion.
- [ ] Merge only after the workflow itself is green or, for expected historical failures, the summary gives a complete 200-row result with explicit mismatches; then rerun from `main`.
- [ ] Record the first mismatch set (case IDs, category, reason, run URL) for the next repair wave.
