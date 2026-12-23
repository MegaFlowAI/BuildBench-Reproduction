# dqlite: build-user and recorded-seed controls

Case: `launchpad-oracular-arm64-amd64-dqlite-73a783215973`. The official amd64 build uses Munit seed `0xdb5e5b3c` and fails in `cluster/restart`, parameters `num_records=993, disk_mode=0`, at `test/lib/server.c:66`. The error is a generic return code from `dqlite_node_create()`. Identical assertion text in another subtest is not the same fault.

| Control | Actions evidence | Result |
| --- | --- | --- |
| Single CPU plus `abuild` user, original random seed | [wave 37](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46979070791) | All 5 builds succeeded. |
| Single CPU plus the recorded seed, original build user | [wave 38](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46981647247) | Attempt 1 passed; attempt 2 failed at `cluster/restart` with `num_records=256, disk_mode=1`; attempt 3 passed; attempt 4 failed at the exact official test and parameter combination. The job stopped after that strict match. A separate rerun of the same job then passed all five attempts. |

Wave 38 kept the shipped source, tests, package versions, and `dpkg-buildpackage` arguments. Its Automake test compiler wrapper passed `--seed 3680394044` only to `integration-test`; the matched build log confirms `0xdb5e5b3c`. The updated comparator checks the Munit test and parameters in addition to the failure diagnostics. Attempt 4 had no missing or extra failure diagnostics, completed the build stages, and failed the package build with exit code 1. The replay log SHA-256 is `aff48329e0cbe21d2ae428de40468df151b3538f28f73e7465d75807b100c57b`; the official log SHA-256 is `9e04ec04794ec8a23a364acea60666f5769db97a3c29798c300a23da3ce12379`.

Across nine seeded attempts, one strictly matched, one failed in a different parameter combination, and seven passed. The match is intermittent. The assertion itself reveals only that `dqlite_node_create()` returned 1; the exact failing initialization call and any ISA contribution remain unproven. A prior single-CPU attempt with the same assertion text failed in `client/execSql` and also failed two other test programs. That earlier result remains a mismatch and is preserved in `[amd64-97-dqlite-context-rejudge.json](amd64-97-dqlite-context-rejudge.json)`.
