# BuildBench 200 项复现证据审计

数据范围：`cases.json` 中的全部 200 个唯一案例，逐项对照 [`buildbench-200-audit.json`](buildbench-200-audit.json)。各案例至少已完成一次目标架构 GitHub Actions 构建。

| 证据级别 | 项数 | 说明 |
| --- | ---: | --- |
| Actions 严格匹配 | 179 | 构建到达官方失败，并由当次比较器判定匹配。 |
| 原始 CI 证据离线严格重判 | 2 | `gcc-9-cross`、`libcrcutil`；保留原始日志及哈希。 |
| 同一根因或挂起位置，但细节不同 | 3 | ARM64 的 `html-xml-utils`、`gir2pas`、`sphde`。 |
| 从未匹配官方故障 | 16 | 全部在 amd64 方向；详见 [`amd64-97-findings.md`](amd64-97-findings.md)。 |

因此，按“至少一次严格匹配”计，**19/200 尚未达标**；若把同一根因或挂起位置也计为较弱的复现证据，则仍有 **16/200 从未匹配**。`libinsane` 在单 CPU 配额下首次重放即匹配官方的截断对象文件错误；这证明并行构建竞态可复现，仍不能单独证明 ARM/x86 指令集因果。

ARM64 的三项证据层级见 [`arm64-100-status.md`](arm64-100-status.md)。amd64 的其余 97 项及本轮排查见 [`amd64-97-status.json`](amd64-97-status.json) 和 [`amd64-97-findings.md`](amd64-97-findings.md)。

追加对照：`dqlite` 在单 CPU 的五次构建中有一次出现全部官方断言，但同时多出两个测试失败；双 CPU 五次均成功。`eztrace` 的单 CPU 三次和原 CPU 配置五次均未消除诊断差异。因此这两项仍未计入严格匹配，统计没有变化。

