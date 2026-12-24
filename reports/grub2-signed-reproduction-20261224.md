# grub2-signed：官方失败点复核（2026-12-24）

案例：`launchpad-focal-arm64-amd64-grub2-signed-cfe07d1b84a1`，目标架构 amd64。

## 早期差异

早期重放在 `./download-signed grub2-common current grub2 uefi` 中报 `KeyError: 'grub2-common'`，未进入官方失败的 `make check`。该结果保存在 [旧版逐项状态](amd64-97-status.json)；不能用它代表当前分支。

## 环境修复和输入来源

- 从公开的 Ubuntu Focal 包源恢复 `grub2-common` `2.04-1ubuntu26.11`，按固定大小和 SHA-256 校验后加入该 case 的冻结依赖池。记录见 `cases/recovered-packages.json`。
- 官方构建从 `ftpmaster.internal` 下载签名资产，原始内部文件不在案例输入中。当前重放使用从公开的 `grub-efi-amd64-bin` `2.04-1ubuntu44` 和 `grub-efi-amd64-signed` `1.167+2.04-1ubuntu44` 包恢复的 UEFI 文件，打包为校验过的冻结资产；来源与哈希见该 case 的 `asset.json`。运行时的 `download-signed` 替身只负责加载这些文件，不修改项目源代码或 `make check`。
- 比较器检查 `cmp` 命令、两个文件路径、**第 162 字节、第 2 行**的差异，以及包构建失败阶段。它接受 `cmp` 输出中 `byte` 与 `char` 的措辞差异，不以泛化的错误数量单独判定成功。

## 验证结果

在 [GitHub Actions 第 51548741593 次运行](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/51548741593)（提交 `094db4763fe5cdd8303460253e5efe5c39d807c2`）中：

| 项目 | 官方日志 | 重放日志 |
| --- | --- | --- |
| 构建命令 | `cmp current/grubx64.efi /usr/lib/grub/x86_64-efi/monolithic/grubx64.efi` | 同一命令 |
| 首个文件差异 | `differ: byte 162, line 2` | `differ: char 162, line 2` |
| 失败阶段 | `make check` → `dh_auto_test` → `dpkg-buildpackage` 失败 | 相同阶段 |
| `grub2-common` 异常 | 无 | 无 |

该次运行的 `baseline-verdict.json` 为 `historical_failure_reproduced`，`grub2_signed_cmp_signature.matched` 为 `true`，无额外失败诊断。单独构建的早一轮 [第 51547429740 次运行](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/51547429740)也在同一字节失败；当时比较器尚未识别该 `cmp` 行，所以机械判定仍为 `diagnostic_mismatch`。两轮构建均约 98 秒。

**结论范围：**已复现官方日志中的构建失败位置和文件差异偏移。公开包恢复的文件不是可核验的 `ftpmaster.internal` 原始资产；现有证据也不能证明这个签名输入差异由 ARM/x86 指令集迁移导致。`historical_failure_reproduced` 在这里表示故障现象匹配，不表示 ISA 因果关系已成立。
