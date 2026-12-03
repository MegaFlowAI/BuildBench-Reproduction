# BuildBench 200 项复现证据审计

数据范围：`cases.json` 中的全部 200 个唯一案例，逐项对照 [`buildbench-200-audit.json`](buildbench-200-audit.json)。各案例至少已完成一次目标架构 GitHub Actions 构建。

| 证据级别 | 项数 | 说明 |
| --- | ---: | --- |
| Actions 严格匹配 | 180 | 构建到达官方失败，并由当次比较器判定匹配。 |
| 原始 CI 证据离线严格重判 | 3 | `gcc-9-cross`、`libcrcutil`、`receptor`；保留原始日志及哈希。 |
| 同一根因或挂起位置，但细节不同 | 4 | ARM64 的 `html-xml-utils`、`gir2pas`、`sphde`，以及 AMD64 的 `fenics-dolfinx`。 |
| 尚无同根因匹配证据 | 13 | 全部在 amd64 方向；详见 [`amd64-16-triage.md`](amd64-16-triage.md)。 |

因此，按“至少一次严格匹配”计，**17/200 尚未达标**；若把同一根因或挂起位置也计为较弱的复现证据，则仍有 **13/200 尚无匹配证据**。`libinsane` 在单 CPU 配额下首次重放即匹配官方的截断对象文件错误；这证明并行构建竞态可复现，仍不能单独证明 ARM/x86 指令集因果。

ARM64 的三项证据层级见 [`arm64-100-status.md`](arm64-100-status.md)。amd64 的其余 97 项及本轮排查见 [`amd64-97-status.json`](amd64-97-status.json) 和 [`amd64-97-findings.md`](amd64-97-findings.md)。

追加对照：`dqlite` 在早期单 CPU 构建中出现过相同断言文字，但失败在 `client/execSql`，且多出两个失败测试；那次不能计为匹配。比较器已增加 Munit 子测试及参数校验。之后单 CPU 加非 root 的五次均成功；按官方日志固定 Munit 种子后，九次中的一次在官方 `cluster/restart` 的 `num_records=993, disk_mode=0` 严格匹配，且没有额外失败诊断。[完整对照](amd64-97-wave37-38-findings.md)说明该失败仍有随机性。`eztrace` 的单 CPU 三次和原 CPU 配置五次仍未消除诊断差异。

最新对照：重新核对 `fenics-dolfinx` 官方原始日志后，确认官方与重放都在同一张 Doxygen PDF 继承图的边界框错误处失败；之后 `fakeroot` 的信号量收尾诊断不同，因此仍不算全量严格匹配。`receptor` 在 `GOMAXPROCS=1` 与普通用户端口权限对齐后，三次构建都出现与官方相同的 `TestCreatePing` 失败测试和断言，且没有额外失败的 Go 测试；[限定失败测试的离线重判](amd64-97-receptor-rejudge.json)保留原 CI 的不匹配判定和日志哈希。这些证据仍不能证明 ISA 因果。

2026-12-03 的进一步对照：[六项非 root 用户实验](amd64-97-wave35-findings.md) 23 次构建、[zim-tools 官方 `MALLOC_PERTURB_` 值实验](amd64-97-wave36-findings.md) 5 次构建，均未增加严格匹配项；固定官方测试种子的 `dqlite` 对照新增一项严格匹配。对 [`fenics-dolfinx`](amd64-97-fenics-root-audit.md) 的日志复核确认主失败同根因。因此现为 **180 项 Actions 严格匹配、3 项离线严格重判、4 项较弱证据、13 项尚无同根因匹配证据**。
