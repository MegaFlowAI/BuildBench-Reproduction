#!/usr/bin/env python3
"""���ٷ���־��¼�ľ�Ĭʱ�޼��ԭʼ������"""
import json
import mmap
import os
import re
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from threading import Event, Thread

TIMEOUT = re.compile(r"^E: Build killed with signal TERM after (\d+) minutes of inactivity")
PACKAGE_TIME = re.compile(rb"^Package-Time: (\d+)$", re.M)


def historical_limit(reference):
    with Path(reference).open("rb") as handle:
        if handle.seek(0, 2) == 0:
            return None
        with mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as log:
            stamp = b"E: Build killed with signal TERM after "
            if log[:len(stamp)] == stamp:
                offset = 0
            else:
                offset = log.find(b"\n" + stamp) + 1
                if offset == 0:
                    return None
            log.seek(offset)
            if match := TIMEOUT.match(log.readline().decode("utf-8", "replace")):
                return int(match[1]) * 60
    return None


def historical_package_time(reference):
    with Path(reference).open("rb") as handle:
        if handle.seek(0, 2) == 0:
            return None
        with mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as log:
            match = PACKAGE_TIME.search(log)
            return int(match[1]) if match else None


@contextmanager
def mirror_log(path):
    if os.environ.get("BUILDBENCH_LIVE_LOGS") != "1":
        yield
        return

    finished = Event()

    def follow():
        with Path(path).open("rb", buffering=0) as log:
            while True:
                chunk = log.read(65536)
                if chunk:
                    sys.stdout.buffer.write(chunk)
                    sys.stdout.buffer.flush()
                elif finished.wait(0.25):
                    # ���һ�ζ�ȡ���ǽ����˳��� EOF ֮��д������ݡ�
                    chunk = log.read(65536)
                    if not chunk:
                        return
                    sys.stdout.buffer.write(chunk)
                    sys.stdout.buffer.flush()

    thread = Thread(target=follow, daemon=True)
    thread.start()
    try:
        yield
    finally:
        finished.set()
        thread.join()


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--default-timeout":
        limit = historical_limit(sys.argv[2])
        print(7200 if limit is None else max(7200, limit + 7200))
        return 0

    reference, logfile, evidence, container, *command = sys.argv[1:]
    limit = historical_limit(reference)
    with Path(logfile).open("wb") as destination, mirror_log(logfile):
        process = subprocess.Popen(command, stdout=destination, stderr=subprocess.STDOUT)
        if limit is None:
            return process.wait()
        last_write = time.monotonic()
        last_heartbeat = last_write
        previous = 0
        while process.poll() is None:
            time.sleep(2)
            size = Path(logfile).stat().st_size
            now = time.monotonic()
            if now - last_heartbeat >= 300:
                # Keep the Actions runner alive; this goes to the CI console,
                # not to the package log used for historical idle detection.
                print(f"[buildbench] monitoring build; log_bytes={size}", flush=True)
                last_heartbeat = now
            if size != previous:
                previous, last_write = size, now
            elif now - last_write >= limit:
                with Path(logfile).open("rb") as log:
                    if not any(line.startswith(b"BUILD_BENCH_BUILD_STARTED") for line in log):
                        continue
                try:
                    subprocess.run(["docker", "stop", "--signal", "TERM", "--time", "10", container], check=True)
                except subprocess.CalledProcessError:
                    if process.poll() is None:
                        raise
                    return process.returncode
                code = process.wait()
                Path(evidence).write_text(json.dumps({
                    "seconds_without_output": round(now - last_write, 3),
                    "historical_limit_seconds": limit,
                    "container_exit": code,
                }))
                return code
    return process.returncode


if __name__ == "__main__":
    sys.exit(main())
