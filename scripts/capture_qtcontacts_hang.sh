#!/usr/bin/env bash
set -euo pipefail

container_name=$1
output=$2
printf 'Waiting for tst_qcontactmanager in %s\n' "$container_name" > "$output"

test_pid=
while true; do
    processes=$(docker top "$container_name" -eo pid,comm 2>/dev/null || true)
    test_pid=$(awk 'NR > 1 && $2 ~ /^tst_qcontact/ { print $1; exit }' <<< "$processes")
    if [[ -n "$test_pid" ]]; then
        break
    fi
    sleep 5
done

printf 'Observed tst_qcontactmanager host PID %s\n' "$test_pid" >> "$output"
started=$SECONDS
# The Docker test runs as buildd, not as the host runner user. kill -0 can
# return EPERM for a live process, so check procfs instead.
while [[ -d "/proc/$test_pid" ]]; do
    if (( SECONDS - started >= 240 )); then
        {
            printf '\nTest process still alive after %s seconds\n' "$((SECONDS - started))"
            date -u '+Capture time: %Y-%m-%dT%H:%M:%SZ'
            printf '\nProcess status:\n'
            cat "/proc/$test_pid/status" || true
            printf '\nThread wait channels:\n'
            for thread in /proc/"$test_pid"/task/*; do
                [[ -d "$thread" ]] || continue
                printf '%s ' "${thread##*/}"
                cat "$thread/wchan" 2>/dev/null || true
                printf '\n'
            done
            printf '\nAll-thread GDB backtrace:\n'
            timeout --signal=TERM --kill-after=5 45s sudo -n gdb -q -nx -batch \
                -ex 'set pagination off' -ex 'thread apply all bt full' -p "$test_pid" || true
        } >> "$output" 2>&1
        exit 0
    fi
    sleep 5
done

printf 'Test process exited before the 240-second stack-capture threshold\n' >> "$output"
