#!/usr/bin/env bash
set -euo pipefail
# run_validator runs inside command substitution; stop on preparation errors.
shopt -s inherit_errexit

case_dir=$(realpath "$1")
mkdir -p "$2"
workspace=$(realpath "$2")
runtime_image=$3
patch_file=${4:-}
if [[ ${BUILD_SIDE:-target} == source && -n "$patch_file" ]]; then
    echo 'source control requires unpatched inputs' >&2
    exit 2
fi

mkdir -p "$workspace"
python3 scripts/fix_frozen_case.py "$case_dir"
reference="$case_dir/logs/target-failure.log"

run_validator() {
    local root=$1
    local label=$2
    local attempt_number=${label#baseline-}
    if [[ ! "$attempt_number" =~ ^[1-9][0-9]*$ ]]; then
        attempt_number=0
    fi
    local result_root
    result_root=$(mktemp -d "$workspace/result-${label}-XXXXXXXX")
    local output="$result_root/build-output"
    local runtime_case
    runtime_case=$(mktemp -d "$workspace/input-${label}-XXXXXXXX")
    cp -al "$root/source/input" "$runtime_case/input"
    cp -a "$root/config" "$runtime_case/config"
    mkdir "$runtime_case/dependencies"
    for dependency_dir in "$root"/dependencies/ubuntu-*; do
        cp -al "$dependency_dir" "$runtime_case/dependencies/"
    done
    local recorded_go_test_runtime
    recorded_go_test_runtime=$(jq -r --arg id "$(basename "$root")" '.[$id].env.go_test_runtime // empty' cases.json)
    local biopython_case=launchpad-focal-arm64-amd64-python-biopython-46662840e6ac
    if [[ ${BUILD_SIDE:-target} == source || ${RUNTIME_PROFILE:-auto} == paired-native* ]]; then
        : # Do not put an x86 emulator in a native arm64 control.
    elif [[ "$recorded_go_test_runtime" == qemu10-no-fma-bmi2 || "$(basename "$root")" == "$biopython_case" ]]; then
        if [[ ! -x "$workspace/go-test-runtime/qemu-x86_64" ]]; then
            local cpu_model=max,-fma,-bmi2
            if [[ "$(basename "$root")" == "$biopython_case" ]]; then
                cpu_model=qemu64
            fi
            bash scripts/prepare_go_test_runtime.sh "$workspace/go-test-runtime" \
                "$workspace/go-test-runtime.txt" "$cpu_model" >&2
        fi
        cp "$workspace/go-test-runtime/qemu-x86_64" "$runtime_case/input/buildbench-qemu-x86_64"
    elif [[ -n "$recorded_go_test_runtime" ]]; then
        echo "Unsupported frozen Go test runtime: $recorded_go_test_runtime" >&2
        return 1
    fi
    python3 scripts/prepare_frozen_runtime.py "$root" "$runtime_case" "$workspace/runtime-settings.json"
    if [[ ${RUNTIME_PROFILE:-auto} == paired-pool || ${RUNTIME_PROFILE:-auto} == paired-archive ||
          ${RUNTIME_PROFILE:-auto} == paired-native-archive || ${RUNTIME_PROFILE:-auto} == paired-rebuild ||
          ${RUNTIME_PROFILE:-auto} == paired-native-rebuild || ${RUNTIME_PROFILE:-auto} == paired-builder-rebuild ||
          ${RUNTIME_PROFILE:-auto} == source-history-builder-rebuild || ${RUNTIME_PROFILE:-auto} == paired-setup-probe ||
          ${RUNTIME_PROFILE:-auto} == source-history-rebuild ||
          ${RUNTIME_PROFILE:-auto} == paired-snapshot || ${RUNTIME_PROFILE:-auto} == source-snapshot-mode ||
          ${RUNTIME_PROFILE:-auto} == source-ssl-dev-rebuild || ${RUNTIME_PROFILE:-auto} == paired-revision ]]; then
        python3 scripts/source_control.py extend "$root" "$runtime_case" "$workspace" >&2
    fi
    if [[ ${BUILD_SIDE:-target} == source ]]; then
        python3 scripts/source_control.py prepare "$root" "$runtime_case" "$workspace" >&2
    fi
    if [[ ${NATIVE_REPLAY:-false} == true || ${RUNTIME_PROFILE:-auto} == paired-native-path ||
          ${RUNTIME_PROFILE:-auto} == paired-native-buildd-path ||
          ${RUNTIME_PROFILE:-auto} == paired-native-locked ||
          ${RUNTIME_PROFILE:-auto} == paired-native-meson-path ]]; then
        python3 scripts/source_control.py install "$root" "$runtime_case" "$workspace" >&2
    fi
    cp "$workspace/runtime-settings.json" "$workspace/runtime-settings-$label.json"
    cp "$runtime_case/manifest.json" "$workspace/effective-manifest-$label.json"
    cp "$runtime_case/config/dependency-lock.json" "$workspace/effective-lock-$label.json"
    cp "$runtime_case"/config/*buildconfig "$workspace/effective-buildconfig-$label.txt"

    local -a docker_args=()
    local -a timeout_args=()
    local cpus cpuset nofile memory timeout_seconds
    local idle_limit
    cpus=$(jq -r '.reproduction_conditions.cpus // empty' "$workspace/runtime-settings.json")
    cpuset=$(jq -r '.reproduction_conditions.cpuset // .reproduction_conditions.cpuset_cpus // empty' "$workspace/runtime-settings.json")
    nofile=$(jq -r '.reproduction_conditions.nofile // empty' "$workspace/runtime-settings.json")
    memory=$(jq -r '.reproduction_conditions.memory // empty' "$workspace/runtime-settings.json")
    timeout_seconds=$(jq -r '.reproduction_conditions.timeout // empty' "$workspace/runtime-settings.json")
    idle_limit=$(python3 scripts/run_baseline.py --historical-limit "$reference")
    if [[ -n "$idle_limit" ]]; then
        timeout_seconds=$(jq -r '.build.timeout_seconds' "$runtime_case/manifest.json")
        timeout_seconds=$((timeout_seconds + 600))
    fi
    if [[ -n "$cpus" ]]; then
        docker_args+=(--cpus "$cpus")
    fi
    if [[ -n "$cpuset" ]]; then
        docker_args+=(--cpuset-cpus "$cpuset")
    fi
    if [[ -n "$nofile" ]]; then
        docker_args+=(--ulimit "nofile=${nofile}:${nofile}")
    fi
    if [[ -n "$memory" ]]; then
        docker_args+=(--memory "$memory")
    fi
    mapfile -t vars < <(jq -r '.reproduction_conditions.vars // {} | to_entries[] | ["-e", (.key + "=" + (.value | tostring))] | .[]' "$workspace/runtime-settings.json")
    if (( ${#vars[@]} )); then
        docker_args+=("${vars[@]}")
    fi
    mapfile -t sysctls < <(jq -r '.reproduction_conditions.sysctls // {} | to_entries[] | ["--sysctl", (.key + "=" + (.value | tostring))] | .[]' "$workspace/runtime-settings.json")
    if (( ${#sysctls[@]} )); then
        docker_args+=("${sysctls[@]}")
    fi
    if [[ -n "${BUILD_BENCH_TMP_MOUNT:-}" ]]; then
        docker_args+=(--mount "type=bind,src=$BUILD_BENCH_TMP_MOUNT,dst=/tmp")
    fi
    if [[ -n "$timeout_seconds" ]]; then
        timeout_args=(timeout --signal=TERM --kill-after=30 "${timeout_seconds}s")
    fi
    local code=0
    local container_name="buildbench-$(basename "$result_root")"
    local idle_timeout_file="$workspace/idle-timeout-$label.json"
    local validator_log="$workspace/validator-$label.log"
    local started=$SECONDS
    local -a docker_command=(
        docker run --name "$container_name" --rm --network none --privileged "${docker_args[@]}" \
        -e HOME=/tmp -e TMPDIR=/tmp \
        -e BUILD_BENCH_ATTEMPT="$attempt_number" \
        -e BUILD_CASE_ISOLATED_WORKER=1 -e BUILD_CASE_VM_TYPE=chroot \
        --mount "type=bind,src=$runtime_case,dst=$runtime_case,readonly" \
        --mount "type=bind,src=$result_root,dst=$result_root" \
        "$runtime_image" --input "$runtime_case" --output "$output"
    )
    set +e
    if [[ -n "$idle_limit" ]]; then
        BUILDBENCH_LIVE_LOGS=1 \
        BUILDBENCH_MONITOR_LOG="$output/build.log" \
        BUILDBENCH_START_MARKER="$output/build-events.jsonl" \
        python3 scripts/run_baseline.py "$reference" \
            "$validator_log" "$idle_timeout_file" "$container_name" \
            "${timeout_args[@]}" "${docker_command[@]}" >&2
        code=$?
    else
        "${timeout_args[@]}" "${docker_command[@]}" 2>&1 | tee "$validator_log" >&2
        code=${PIPESTATUS[0]}
    fi
    set -e
    docker rm -f "$container_name" >/dev/null 2>&1 || true
    local elapsed=$((SECONDS-started))
    printf '{"elapsed_seconds":%s,"validator_exit":%s}\n' "$elapsed" "$code" > "$workspace/timing-$label.json"
    printf '%s\n' "$code" > "$workspace/validator-$label.exit"
    printf '%s\n' "$result_root" > "$workspace/result-root-$label.txt"
    if [[ -d "$output" ]]; then
        docker run --rm --network none --entrypoint chown \
            --mount "type=bind,src=$output,dst=/output" "$runtime_image" \
            -R "$(id -u):$(id -g)" /output >&2
    fi
    if [[ -f "$idle_timeout_file" ]]; then
        # 监控终止容器后，先恢复输出目录权限，再写入超时判定所需的结果。
        python3 - "$output" "$runtime_case/manifest.json" "$idle_timeout_file" "$elapsed" <<'PY'
import json
import sys
from pathlib import Path

output = Path(sys.argv[1])
manifest = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
idle = json.loads(Path(sys.argv[3]).read_text(encoding="utf-8"))
duration = int(sys.argv[4])
(output / "build-result.json").write_text(json.dumps({
    "schema_version": "1.0",
    "case_id": manifest["case_id"],
    "status": "timeout",
    "build_exit_code": -13,
    "target_arch": manifest["build"]["architecture"],
    "timed_out": True,
    "duration_seconds": duration,
    "idle_timeout_evidence": {**idle, "triggered": True},
    "artifacts": [],
    "message": "build stopped after the historical inactivity interval",
}, indent=2) + "\n", encoding="utf-8")
PY
    fi
    printf '%s\n' "$output"
}

attempts=1
baseline_output=$(run_validator "$case_dir" baseline-1)
if [[ ${BUILD_SIDE:-target} == source ]]; then
    python3 scripts/source_control.py verify "$case_dir" "$baseline_output" "$workspace"
    exit 0
fi
attempts=$(jq -r '.reproduction_conditions.attempts // 1' "$workspace/runtime-settings.json")
[[ "$attempts" =~ ^[1-9][0-9]*$ ]]
matched=false
last_verdict="$workspace/baseline-verdict-1.json"
if python3 scripts/compare_failure_log.py "$case_dir" "$reference" "$baseline_output" \
    "$(cat "$workspace/validator-baseline-1.exit")" "$last_verdict"; then
    matched=true
    cp "$last_verdict" "$workspace/baseline-verdict.json"
fi
if [[ "$matched" != true && "$attempts" -gt 1 ]]; then
    for attempt in $(seq 2 "$attempts"); do
        baseline_output=$(run_validator "$case_dir" "baseline-$attempt")
        last_verdict="$workspace/baseline-verdict-$attempt.json"
        if python3 scripts/compare_failure_log.py "$case_dir" "$reference" "$baseline_output" \
            "$(cat "$workspace/validator-baseline-$attempt.exit")" "$last_verdict"; then
            matched=true
            cp "$last_verdict" "$workspace/baseline-verdict.json"
            break
        fi
    done
fi
if [[ "$matched" != true ]]; then
    cp "$last_verdict" "$workspace/baseline-verdict.json"
    exit 1
fi

if [[ -n "$patch_file" ]]; then
    patched_case="$workspace/patched-case"
    python3 scripts/apply_submission_patch.py "$case_dir" "$patch_file" "$patched_case"
    patched_output=$(run_validator "$patched_case" patched)
    test "$(cat "$workspace/validator-patched.exit")" -eq 0
    python3 - "$patched_output" "$workspace/patched-result.json" "$patched_case/case.json" <<'PY'
import json
import sys
from pathlib import Path

output = Path(sys.argv[1])
target = Path(sys.argv[2])
case = json.loads(Path(sys.argv[3]).read_text())
result_file = output / "build-result.json"
if not result_file.is_file():
    raise SystemExit("patched build produced no build-result.json")
result = json.loads(result_file.read_text())
if result.get("status") != "succeeded" or result.get("build_exit_code") != 0:
    raise SystemExit(f"patched build did not succeed: {result.get('status')} exit={result.get('build_exit_code')}")
artifacts = result.get("artifacts") or []
binary = [item for item in artifacts if item.get("kind") == "binary"]
arch = {"x86_64": "amd64", "aarch64": "arm64"}[case["platform"]["target_arch"]]
valid = [item for item in binary if f"_{arch}." in item["path"] or "_all." in item["path"]]
if not valid:
    raise SystemExit(f"patched build produced no {arch} binary packages: {binary}")
target.write_text(json.dumps({"status": "success", "artifacts": artifacts,
                              "binary_packages": [item["path"] for item in valid]}, indent=2) + "\n")
print("patched build succeeded with", len(valid), "binary packages")
PY
fi

# job 状态与软件构建结果保持一致：
# - 有补丁：基线匹配后，补丁构建成功才退出 0；
# - 无补丁（复现）：基线匹配只说明复现成功，job 状态按原始构建的退出码返回（历史失败 => 红）。
if [[ -z "$patch_file" ]]; then
    baseline_build_exit=$(jq -r '.build_exit_code // empty' "$baseline_output/build-result.json" 2>/dev/null || true)
    if [[ -z "$baseline_build_exit" || "$baseline_build_exit" == "null" ]]; then
        echo "baseline matched but build exit code is unavailable; treating as failure"
        exit 1
    fi
    echo "baseline matched (historical failure reproduced); job status follows build result: exit ${baseline_build_exit}"
    exit "$baseline_build_exit"
fi

