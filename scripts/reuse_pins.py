"""Replay an audited native build with exactly the same rebuilt binaries."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

from fetch_pair_evidence import extract, select
from pair_controls import load, verified_rebuild
from rebuild_pins import PLANS, REBUILD_PROFILES, build_recipe


def validate(run, repo, jobs, key):
    if (run["head_repository"]["full_name"] != repo or run["head_branch"] != "main"
            or run["event"] != "workflow_dispatch" or run["path"] != ".github/workflows/reproduce.yml"
            or run["run_attempt"] != 1 or run["status"] != "completed"):
        raise ValueError("Expected completed main workflow on its first attempt")
    matched = [j["conclusion"] for j in jobs if j["name"].startswith(f"rebuild ({key}, ")]
    if matched != ["success"]:
        raise ValueError("Original dependency build not verified")


def expected(folder, key, profile):
    settings = load(folder, "runtime-settings.json")
    lock = load(folder, "effective-lock-baseline-1.json")
    plan = build_recipe(PLANS[key], profile)
    if (profile not in REBUILD_PROFILES or not verified_rebuild(folder, settings, lock)
            or settings.get("rebuilt_dependency_source") != plan["sha256"]
            or build_recipe(PLANS[key], settings["runtime_profile"]) != plan):
        raise ValueError("Rebuild recipe or source pool mismatch")
    audit = load(folder, "installation-audit.json")
    rows = load(folder, "rebuilt-dependencies.json")
    if (audit.get("status") != "verified" or
            any(audit["attempts"]["1"]["installed"].get(r["package"]) != r["version"] for r in rows)):
        raise ValueError("Rebuilt dependencies not verified in the original chroot")
    return {r["filename"]: r["sha256"] for r in rows}


def unpack(stream, digest, plan, binaries, dest):
    if "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest() != digest:
        raise ValueError("Rebuild artifact digest mismatch")
    suffix = f"_{plan['version']}_{plan['arch']}"
    prefix = plan["source"] + suffix
    allowed = {"actual-builder.txt", "compiler-control.txt", "build-packages.tsv",
               "source.sha256", "packages.sha256", prefix + ".buildinfo", prefix + ".changes"}
    binary_version = plan.get("binary_version", plan["version"])
    allowed.update(f"{name}_{binary_version}_{plan['arch']}.deb" for name in plan["pins"])
    with zipfile.ZipFile(stream) as archive:
        names = archive.namelist()
        if ("rebuild-origin.json" in names or len(names) != len(set(names))
                or any("/" in name or "\\" in name for name in names)
                or not binaries.keys() <= allowed.intersection(names)):
            raise ValueError("Unexpected, ambiguous or missing original files")
        dest.mkdir()
        for name in allowed.intersection(names):
            if name.endswith(".deb") and name not in binaries:
                continue
            with archive.open(name) as src, (dest / name).open("xb") as dst:
                shutil.copyfileobj(src, dst)
        for name, sha in binaries.items():
            with (dest / name).open("rb") as src:
                if hashlib.file_digest(src, "sha256").hexdigest() != sha:
                    raise ValueError("Different rebuilt binary: " + name)


def main(dest):
    run, repo = os.environ["REBUILD_RUN"], os.environ["GITHUB_REPOSITORY"]
    if not re.fullmatch("[1-9][0-9]*", run):
        raise ValueError("Invalid run ID")
    row, = json.loads(os.environ["MATRIX"])["include"]
    cid, key = row["case"], row["recipe"]
    profile = row.get("profile", os.environ["REBUILD_PROFILE"])
    api = f"repos/{repo}/actions/runs/{run}"
    def pages(kind):
        return json.loads(subprocess.check_output(
            ["gh", "api", "--paginate", "--slurp", f"{api}/{kind}?per_page=100"]))
    info = json.loads(subprocess.check_output(["gh", "api", api]))
    validate(info, repo, [j for page in pages("jobs") for j in page["jobs"]], key)
    artifacts = pages("artifacts")
    evidence = select(artifacts, {cid})[cid]
    pins, = [a for page in artifacts for a in page["artifacts"]
             if a["name"] == f"pins-{key}-1" and not a["expired"]]
    with tempfile.TemporaryDirectory() as tmp:
        for artifact in (evidence, pins):
            if (artifact["workflow_run"]["head_sha"] != info["head_sha"]
                    or str(artifact["workflow_run"]["id"]) != run):
                raise ValueError("Conflicting workflow run")
            with tempfile.TemporaryFile() as stream:
                subprocess.run(["gh", "api", f"repos/{repo}/actions/artifacts/{artifact['id']}/zip"],
                               stdout=stream, timeout=240, check=True)
                stream.seek(0)
                if artifact is evidence:
                    extract(stream, evidence, cid, info["html_url"], "source", Path(tmp))
                    binaries = expected(Path(tmp) / cid, key, profile)
                else:
                    unpack(stream, pins["digest"], PLANS[key], binaries, dest)
    origin = dict(run=info["html_url"], commit=info["head_sha"], case=cid, binaries=binaries,
                  pins_digest=pins["digest"], evidence_digest=evidence["digest"])
    (dest / "rebuild-origin.json").write_text(json.dumps(origin, indent=2) + "\n")
    print(json.dumps(origin))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
