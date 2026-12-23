# ARM64 目标 100 项复现审计

范围：BuildBench 的 100 项 x86_64 → ARM64 任务。原始源码、冻结依赖及官方日志均来自各案例目录；构建在 GitHub Actions ARM64 运行器执行。

- GitHub Actions 判定为相同诊断/结果：**97/100**。
- GitHub Actions 判定为同一并发 LTO 根因、但损坏诊断不同：**1** 项。
- 原证据离线重判，挂起位置相同但终止时限不同：**2** 项。
- 尚未匹配：**0** 项。

这几个数字是不同证据层级，不能合并宣称 100 项都已严格复现。仅 10 个试点另有 ARM64 指令集根因签名核验；其余案例的匹配表示官方故障诊断与重放一致，不能自动证明故障只由指令集迁移造成。

## 未匹配和需注明的案例

- `launchpad-resolute-amd64-arm64-gir2pas-069f38ecdb7b`：两边最后 3 行相同，停在 help2man；官方静默 9000 秒、重放绝对时限 14400 秒。 [原始构建证据](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509)。
- `launchpad-resolute-amd64-arm64-html-xml-utils-fe68b3f14b84`：第 6 次重放与官方都出现两个并行链接写同一 cexport LTO 输出；官方在解析 resolution 记录时损坏，重放在解析 .debug_info 时损坏，故障位置与根因相同但诊断文本不同。 [原始构建证据](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46373529915)。
- `launchpad-resolute-amd64-arm64-sphde-591617b87ae9`：两边最后 3 行相同，停在 sphsinglepcqueue_tt 测试之后；官方静默 9000 秒、重放绝对时限 14400 秒。 [原始构建证据](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509)。

## 全部 100 项

| 序号 | 案例 | 结论 | 证据 | 耗时（秒） |
| ---: | --- | --- | --- | ---: |
| 1 | `launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 192.77 |
| 2 | `launchpad-jammy-amd64-arm64-libayatana-appindicator-be3a9fa69f9d` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 278.66 |
| 3 | `launchpad-jammy-amd64-arm64-libcvd-a731cdae1c71` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 181.47 |
| 4 | `launchpad-jammy-amd64-arm64-libmbim-32c606c4686e` | Actions 匹配 | [Actions 46147171614](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46147171614) | 85.41 |
| 5 | `launchpad-jammy-amd64-arm64-liboqs-df7b6ca57151` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 103.98 |
| 6 | `launchpad-jammy-amd64-arm64-libqalculate-150db9c6c990` | Actions 匹配 | [Actions 46120852987](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46120852987) | 354.33 |
| 7 | `launchpad-jammy-amd64-arm64-mathcomp-bigenough-5d617a6a7d50` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 84.21 |
| 8 | `launchpad-jammy-amd64-arm64-mathcomp-finmap-b4e23c43c92e` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 81.35 |
| 9 | `launchpad-jammy-amd64-arm64-node-re2-836a739b9d33` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 95.66 |
| 10 | `launchpad-jammy-amd64-arm64-python-hug-c0ae7695bec4` | Actions 匹配 | [Actions 46122270372](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46122270372) | 65.46 |
| 11 | `launchpad-jammy-amd64-arm64-r-cran-randomfieldsutils-ff260e110374` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 92.01 |
| 12 | `launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 76.63 |
| 13 | `launchpad-jammy-amd64-arm64-rust-generator-c5207d2ba61d` | Actions 匹配；ISA 根因已核验 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 68.73 |
| 14 | `launchpad-mantic-amd64-arm64-gloo-cuda-4c238c853c4d` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 193.98 |
| 15 | `launchpad-mantic-amd64-arm64-haskell-tldr-e08dd2db85e1` | Actions 匹配 | [Actions 46124303586](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46124303586) | 138.83 |
| 16 | `launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 177.65 |
| 17 | `launchpad-mantic-amd64-arm64-libcrypt-xxhash-perl-101168be0c0f` | Actions 匹配；ISA 根因已核验 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 78.11 |
| 18 | `launchpad-mantic-amd64-arm64-libjodycode-10d297329e6a` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 65.0 |
| 19 | `launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 93.93 |
| 20 | `launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f` | Actions 匹配；ISA 根因已核验 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 81.39 |
| 21 | `launchpad-mantic-amd64-arm64-rust-lcms2-b1d776075162` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 81.94 |
| 22 | `launchpad-mantic-amd64-arm64-rust-mbox-7f096e0caeb4` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 72.98 |
| 23 | `launchpad-noble-amd64-arm64-accounts-qml-module-1a7044e4191b` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 130.17 |
| 24 | `launchpad-noble-amd64-arm64-ecmwflibs-d611bdd10253` | Actions 匹配 | [Actions 46120852987](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46120852987) | 120.03 |
| 25 | `launchpad-noble-amd64-arm64-ectrans-50e45e72102d` | Actions 匹配 | [Actions 46120852987](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46120852987) | 97.22 |
| 26 | `launchpad-noble-amd64-arm64-haskell-copilot-c99-1fb879daa3b8` | Actions 匹配 | [Actions 46124303586](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46124303586) | 180.28 |
| 27 | `launchpad-noble-amd64-arm64-libmceliece-5020df9683fc` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 77.51 |
| 28 | `launchpad-noble-amd64-arm64-mrgingham-11fa7cc8b314` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 115.91 |
| 29 | `launchpad-noble-amd64-arm64-node-node-sass-7e0cbdf8434b` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 106.31 |
| 30 | `launchpad-noble-amd64-arm64-obs-time-source-04ee01f2e706` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 90.8 |
| 31 | `launchpad-noble-amd64-arm64-ocaml-sedlex-8b683e125b12` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 91.89 |
| 32 | `launchpad-noble-amd64-arm64-opentracker-7ffe12a43a08` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 76.12 |
| 33 | `launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 116.86 |
| 34 | `launchpad-noble-amd64-arm64-pytorch-scatter-3844a7fee461` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 130.35 |
| 35 | `launchpad-noble-amd64-arm64-pytorch-sparse-4daff83ac767` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 136.99 |
| 36 | `launchpad-noble-amd64-arm64-rust-apr-22b7493e158e` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 120.0 |
| 37 | `launchpad-noble-amd64-arm64-rust-criterion-cycles-per-byte-82e423f30956` | Actions 匹配；ISA 根因已核验 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 108.9 |
| 38 | `launchpad-noble-amd64-arm64-rust-debian-changelog-d083d1c8308c` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 108.35 |
| 39 | `launchpad-noble-amd64-arm64-wlrctl-5183d65fdbbc` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 70.93 |
| 40 | `launchpad-noble-amd64-arm64-xmbmon-a78a68bcce2f` | Actions 匹配；ISA 根因已核验 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 69.86 |
| 41 | `launchpad-oracular-amd64-arm64-blastem-55dae0e29a61` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 87.65 |
| 42 | `launchpad-oracular-amd64-arm64-buteo-sync-plugins-b5560c677bdb` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 141.06 |
| 43 | `launchpad-oracular-amd64-arm64-castxml-63b80d08bc8a` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 108.91 |
| 44 | `launchpad-oracular-amd64-arm64-libapache2-mod-auth-openidc-c9b2ba1cd30f` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 98.89 |
| 45 | `launchpad-oracular-amd64-arm64-libmaus2-12ed4994dfc2` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 1214.06 |
| 46 | `launchpad-oracular-amd64-arm64-libyuv-91738d032815` | Actions 匹配 | [Actions 46200663165](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46200663165) | 1013.45 |
| 47 | `launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 87.2 |
| 48 | `launchpad-oracular-amd64-arm64-lxqt-qtplugin-de887d7c53b9` | Actions 匹配 | [Actions 46146616533](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46146616533) | 90.54 |
| 49 | `launchpad-oracular-amd64-arm64-ocaml-eb69da357af5` | Actions 匹配 | [Actions 46148516019](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46148516019) | 3018.65 |
| 50 | `launchpad-oracular-amd64-arm64-python-msgspec-6f918d331f35` | Actions 匹配 | [Actions 46124303586](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46124303586) | 73.21 |
| 51 | `launchpad-oracular-amd64-arm64-qtcontacts-sqlite-40ab5e5a848d` | Actions 匹配；受控调度复现 | [Actions 46598342496](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46598342496) | 497.38 |
| 52 | `launchpad-oracular-amd64-arm64-rust-trivialdb-c12a8d677890` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 109.83 |
| 53 | `launchpad-plucky-amd64-arm64-efitools-faf68620bf82` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 66.68 |
| 54 | `launchpad-plucky-amd64-arm64-gcc-15-cross-26cf66d777b8` | Actions 匹配 | [Actions 46146616533](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46146616533) | 1669.27 |
| 55 | `launchpad-plucky-amd64-arm64-harec-2765b2c0fbdc` | Actions 匹配；ISA 根因已核验 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 64.17 |
| 56 | `launchpad-plucky-amd64-arm64-libcrypt-xxhash-perl-9fa2d60e7af5` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 64.61 |
| 57 | `launchpad-plucky-amd64-arm64-libgovirt-627f7c04c776` | Actions 匹配；受控调度复现 | [Actions 46372625383](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46372625383) | 103.85 |
| 58 | `launchpad-plucky-amd64-arm64-libpdl-ccs-perl-2958f3c6131b` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 111.42 |
| 59 | `launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 147.84 |
| 60 | `launchpad-plucky-amd64-arm64-ogamesim-7d713bfb6335` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 81.68 |
| 61 | `launchpad-plucky-amd64-arm64-pam-tmpdir-4c7f2d6dc2cc` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 72.23 |
| 62 | `launchpad-plucky-amd64-arm64-plasma-activities-stats-896eda62b113` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 148.02 |
| 63 | `launchpad-plucky-amd64-arm64-rust-subversion-b3a4b8c35bb2` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 122.62 |
| 64 | `launchpad-plucky-amd64-arm64-tinycbor-835bc0b749b6` | Actions 匹配 | [Actions 46146616533](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46146616533) | 132.03 |
| 65 | `launchpad-plucky-amd64-arm64-west-chamber-eedde5db5d06` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 77.74 |
| 66 | `launchpad-questing-amd64-arm64-golf-baef926efdc3` | Actions 匹配；ISA 根因已核验 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 55.12 |
| 67 | `launchpad-questing-amd64-arm64-grantlee5-0bce498ad116` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 121.99 |
| 68 | `launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7` | Actions 匹配 | [Actions 46124303586](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46124303586) | 144.47 |
| 69 | `launchpad-questing-amd64-arm64-kf6-frameworkintegration-6954dad015fc` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 155.3 |
| 70 | `launchpad-questing-amd64-arm64-ktorrent-ee287a61e3d5` | Actions 匹配 | [Actions 46146616533](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46146616533) | 186.1 |
| 71 | `launchpad-questing-amd64-arm64-mlmmj-67f08081ad07` | Actions 匹配 | [Actions 46200979707](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46200979707) | 1263.88 |
| 72 | `launchpad-questing-amd64-arm64-rocm-llvm-8e2801d0c140` | Actions 匹配 | [Actions 46146882213](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46146882213) | 118.68 |
| 73 | `launchpad-questing-amd64-arm64-xmbmon-ad2ecb4e1183` | Actions 匹配 | [Actions 46146882213](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46146882213) | 63.58 |
| 74 | `launchpad-resolute-amd64-arm64-asmixer-f901ce1ff1a4` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 51.31 |
| 75 | `launchpad-resolute-amd64-arm64-debugedit-dd6b18a03257` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 68.77 |
| 76 | `launchpad-resolute-amd64-arm64-drawterm-dc4b454175ea` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 58.59 |
| 77 | `launchpad-resolute-amd64-arm64-efibootmgr-31ac9a9f7d3c` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 47.98 |
| 78 | `launchpad-resolute-amd64-arm64-gcc-mingw-w64-b0ed8efd1dee` | Actions 匹配 | [Actions 46146616533](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46146616533) | 2471.55 |
| 79 | `launchpad-resolute-amd64-arm64-gir2pas-069f38ecdb7b` | 离线重判：挂起同、时限异 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 14415.82 |
| 80 | `launchpad-resolute-amd64-arm64-gtk3bindings-fa3384ba04fa` | Actions 匹配 | [Actions 46368983166](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46368983166) | 126.78 |
| 81 | `launchpad-resolute-amd64-arm64-gvars3-656b963bbbff` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 70.67 |
| 82 | `launchpad-resolute-amd64-arm64-hippomocks-f6b540954c90` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 68.48 |
| 83 | `launchpad-resolute-amd64-arm64-html-xml-utils-fe68b3f14b84` | Actions：LTO 竞态根因同、诊断异 | [Actions 46373529915](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46373529915) | 442.78 |
| 84 | `launchpad-resolute-amd64-arm64-lib1305-25c2912a1564` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 65.34 |
| 85 | `launchpad-resolute-amd64-arm64-libelas-8f3152c7b0d2` | Actions 匹配 | [Actions 46146616533](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46146616533) | 53.8 |
| 86 | `launchpad-resolute-amd64-arm64-libsieve-3aad69166304` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 165.08 |
| 87 | `launchpad-resolute-amd64-arm64-lua-struct-ea961448ac64` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 71.63 |
| 88 | `launchpad-resolute-amd64-arm64-qmidiarp-273b2ab7f12b` | Actions 匹配；ISA 根因已核验 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 180.94 |
| 89 | `launchpad-resolute-amd64-arm64-rapmap-7cdd6f2b0223` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 106.79 |
| 90 | `launchpad-resolute-amd64-arm64-rust-framework-lib-bfc5c15730b4` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 124.59 |
| 91 | `launchpad-resolute-amd64-arm64-rust-hamming-rs-d570e1d85c81` | Actions 匹配；ISA 根因已核验 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 61.62 |
| 92 | `launchpad-resolute-amd64-arm64-rust-hexyl-0956671a0751` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 113.69 |
| 93 | `launchpad-resolute-amd64-arm64-rust-landlock-48768e1f75d5` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 65.55 |
| 94 | `launchpad-resolute-amd64-arm64-rust-mach-o-sys-143eb83d8722` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 63.02 |
| 95 | `launchpad-resolute-amd64-arm64-rxtx-20f5fb7e3e1c` | Actions 匹配；ISA 根因已核验 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 104.25 |
| 96 | `launchpad-resolute-amd64-arm64-sdpa-be248a545b17` | Actions 匹配 | [Actions 46148516019](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46148516019) | 119.95 |
| 97 | `launchpad-resolute-amd64-arm64-simavr-a0f28da42cb8` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 87.41 |
| 98 | `launchpad-resolute-amd64-arm64-sphde-591617b87ae9` | 离线重判：挂起同、时限异 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 14418.55 |
| 99 | `launchpad-resolute-amd64-arm64-tasmanian-5672de5a510b` | Actions 匹配 | [Actions 46118868509](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46118868509) | 198.67 |
| 100 | `launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889` | Actions 匹配 | [Actions 46148516019](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46148516019) | 486.97 |

## 判定边界

`historical_failure_reproduced` 只表示本项目的比较器在目标 ARM64 上确认了官方故障诊断、构建阶段与退出结果。它不等价于已证明 ISA 是唯一根因。

官方记录本身包含缺少工具或运行时故障，例如 `libmbim` 缺少 `gtkdocize`、`sdpa` 缺少 `wget`、`libgovirt` 测试连接本机服务被拒绝，以及两项 150 分钟静默终止。因此无法据此将全部 100 项都认证为纯指令集兼容性故障。

`libgovirt` 和 `qtcontacts-sqlite` 使用已记录的运行时调度扰动稳定暴露官方竞态，不修改项目源码；这证明可以复现相同外部故障，不等于证明竞态只由 ARM ISA 引起。

离线重判保留了原始 Actions 构建日志和 SHA256；`libyuv` 的同一份构建证据出现 365 个相同失败测试；两项挂起证据记录了官方与重放不同的终止策略。具体字段见同名 JSON。

