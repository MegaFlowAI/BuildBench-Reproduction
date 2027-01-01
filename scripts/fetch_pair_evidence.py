"""Read selected first-attempt build evidence across every artifact page."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import zipfile

if __package__:
    from .installation_audit import audit
else:
    from installation_audit import audit


FILES = {"case.json", "report.json", "host.json", "input-audit.json", "runtime-settings.json",
         "effective-lock-baseline-1.json", "source-verdict.json", "baseline-verdict.json",
         "target-version-pins.json", "rebuilt-dependencies.json", "source-dependencies.json",
         "native-dependencies.json"}


def select(pages, cases):
    expected = {f"evidence-{cid}-attempt-1": cid for cid in cases}
    selected = {}
    for page in pages:
        for artifact in page["artifacts"]:
            cid = expected.get(artifact["name"])
            if cid is None or artifact["expired"]:
                continue
            if cid in selected:
                raise ValueError(f"Ambiguous evidence for {cid}")
            selected[cid] = artifact
    return selected


def extract(stream, artifact, cid, run_url, mode, dest):
    if "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest() != artifact["digest"]:
        raise ValueError(f"Artifact digest mismatch for {cid}")
    stream.seek(0)
    with zipfile.ZipFile(stream) as archive:
        data = {name: archive.read(name) for name in archive.namelist()
                if name in FILES or re.fullmatch(r"effective-buildconfig-baseline-[1-9][0-9]*\.txt", name)}
        report = json.loads(data["report.json"])
        if (report["case_id"] != cid or report.get("mode") != mode or report.get("run_url") != run_url
                or report.get("commit") != artifact["workflow_run"]["head_sha"]):
            raise ValueError(f"Unexpected run, commit, mode or case for {cid}")
        inventory = bool(json.loads(data.get("runtime-settings.json", "{}")).get("inventory_sha256"))
        setup = audit(archive.namelist(), archive.open, report, inventory)
        if setup["status"] != "missing":
            data["installation-audit.json"] = json.dumps(setup).encode()
    folder = dest / cid
    folder.mkdir(exist_ok=True)
    for name, content in data.items():
        (folder / name).write_bytes(content)


def available(run_api, cases, side):
    """Allow a concurrent target to finish uploading without rerunning either build."""
    endpoint = f"{run_api}/artifacts?per_page=100"
    def listed():
        return json.loads(subprocess.check_output(["gh", "api", "--paginate", "--slurp", endpoint]))

    pages = listed()
    selected = select(pages, cases)
    if side == "target":
        for delay in (10, 20, 40, 50, 60):
            if selected.keys() == cases:
                break
            status = json.loads(subprocess.check_output(["gh", "api", run_api]))["status"]
            if status != "completed":
                print(f"Target {status}, waiting {delay}s for {len(cases) - len(selected)} artifacts", flush=True)
                time.sleep(delay)
            # The target can finish between the artifact listing and the status query.
            pages = listed()
            selected = select(pages, cases)
            if status == "completed":
                break
    return len(pages), selected


def main(run, side, dest):
    if not re.fullmatch(r"[1-9][0-9]*", run) or side not in {"source", "target"}:
        raise ValueError("Expected numeric Actions run ID and source or target")
    repo = os.environ["GITHUB_REPOSITORY"]
    run_url = f"https://github.com/{repo}/actions/runs/{run}"
    cases = {item["case"] for item in json.loads(os.environ["MATRIX"])["include"]}
    count, selected = available(f"repos/{repo}/actions/runs/{run}", cases, side)
    dest.mkdir(parents=True, exist_ok=True)
    print(f"Run {run}: {count} pages, {len(selected)}/{len(cases)} selected")
    for cid in sorted(cases - selected.keys()):
        print(f"Missing {side} evidence: {cid}")

    def fetch(cid):
        artifact = selected[cid]
        url = f"repos/{repo}/actions/artifacts/{artifact['id']}/zip"
        for attempt in range(4):
            try:
                with tempfile.TemporaryFile() as stream:
                    subprocess.run(["gh", "api", url], stdout=stream, stderr=subprocess.DEVNULL,
                                   timeout=180, check=True)
                    stream.seek(0)
                    extract(stream, artifact, cid, run_url, "baseline" if side == "target" else "source", dest)
                return
            except (subprocess.SubprocessError, zipfile.BadZipFile):
                if attempt == 3:
                    raise
                time.sleep(2 ** attempt)

    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(fetch, sorted(selected)))
    if cases - selected.keys():
        raise SystemExit(1)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], Path(sys.argv[3]))
