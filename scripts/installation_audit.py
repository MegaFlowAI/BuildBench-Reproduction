"""Audit package setup separately from the historical build verdict."""
import gzip
import hashlib
import json
import re

LOG = re.compile(r"result-baseline-([1-9]\d*)-[\w-]+/build\.log(\.gz)?")
LOCK = re.compile(r"effective-lock-baseline-([1-9]\d*)\.json")


def installation(stream, pins):
    """Use debootstrap's inner root when present; don't merge in OBS bootstrap packages."""
    obs = {f"{n}-{v}": n for n, v in pins.items()}
    seq, errors, retrieved, configured = [], [], {}, set()
    total = 0
    finalized = inner = done = False
    for raw in stream:
        line = re.sub(r"^\[\s*\d+s\] ", "", raw.decode("utf-8", "replace").rstrip())
        if line.startswith("dpkg-buildpackage:"):
            break
        step = re.fullmatch(r"\[(\d+)/(\d+)\] (?:installing|keeping) (\S+)", line)
        if step:
            total = int(step[2])
            if int(step[1]) != len(seq) + 1 or step[3] not in obs:
                errors.append(line)
            seq.append(obs.get(step[3]))
        if line == "now finalizing build dir...":
            finalized = True
        if line.startswith("I: Retrieving "):
            inner = True
            parts = line.split()
            if len(parts) == 4:
                name, version = parts[2:]
                if retrieved.setdefault(name, version) != version:
                    errors.append(line)
        config = re.fullmatch(r"I: Configuring ([a-z0-9+.-]+?)(?::\w+)?\.\.\.", line)
        if config:
            inner = True
            configured.add(config[1])
        if line == "I: Base system installed successfully.":
            done = inner = True
            break
    if inner:
        names = configured
        errors.extend(sorted(n for n in names if n not in pins or retrieved.get(n) != pins[n]))
        complete = done
    else:
        names = set(seq) - {None}
        complete = finalized and len(seq) == total
    return dict(engine="debootstrap" if inner else "obs", complete=bool(names and complete and not errors),
                installed={n: pins[n] for n in sorted(names) if n in pins},
                unconfirmed=sorted(retrieved.keys() - configured), errors=errors)


def audit(names, opener, report):
    logs, locks = {}, {}
    for name in names:
        match = LOG.fullmatch(name) or LOCK.fullmatch(name)
        if match:
            group = logs if LOG.fullmatch(name) else locks
            if match[1] in group:
                return {"status": "ambiguous"}
            group[match[1]] = name
    expected = {"1"} | {k.split("-")[-1] for k in report.get("timings", {})
                        if re.fullmatch(r"timing-baseline-[1-9]\d*", k)}
    if logs.keys() != locks.keys() or logs.keys() != expected:
        return {"status": "missing"}
    attempts = {}
    for number, path in sorted(logs.items()):
        with opener(locks[number]) as fh:
            records = json.load(fh)["dependencies"]
        pins = {r["package"]: r["version"] for r in records}
        with opener(path) as fh:
            if path.endswith(".gz"):
                with gzip.GzipFile(fileobj=fh) as unzipped:
                    row = installation(unzipped, pins)
            else:
                row = installation(fh, pins)
        attempts[number] = row
    status = "verified"
    if not all(a["complete"] for a in attempts.values()):
        status = "incomplete"
    elif any(a["installed"] != attempts["1"]["installed"] for a in attempts.values()):
        status = "changed_between_attempts"
    return dict(status=status, attempts=attempts)


def from_folder(folder, report):
    cached = folder / "installation-audit.json"
    if cached.exists():
        return json.loads(cached.read_bytes())
    names = [p.relative_to(folder).as_posix() for p in folder.glob("result-baseline-*/build.log*")]
    names.extend(p.name for p in folder.glob("effective-lock-baseline-*.json"))
    return audit(names, lambda name: (folder / name).open("rb"), report)


def compare(left, right, source_lock, target_lock, settings):
    result = {"source": left["status"], "target": right["status"], "status": "unverified"}
    if (left["status"], right["status"]) != ("verified", "verified"):
        return result
    a, b = (item["attempts"]["1"]["installed"] for item in (left, right))
    sp, tp = ({r["package"] for r in lock["dependencies"]} for lock in (source_lock, target_lock))
    diff = sorted(n for n in sp & tp if a.get(n) != b.get(n))
    required = settings.get("shared_toolchains", [])
    unconfirmed = [n for n in required if n not in a or n not in b]
    missing = [n for n, version in settings.get("shared_install", {}).items()
               if a.get(n) != version or b.get(n) != version]
    contract = settings.get("native_closure", {})
    edges = []
    for parent, version, child, pin in contract.get("requires", []):
        edges.append(dict(parent=parent, dependency=child, version=pin,
                          source_installed=a.get(parent) == version and a.get(child) == pin,
                          target_parent=b.get(parent), target_dependency=b.get(child)))
    def digest(packages):
        return hashlib.sha256(json.dumps(packages, sort_keys=True).encode()).hexdigest()
    result.update(status="common_pins_differ" if diff or unconfirmed or missing else "common_pins_aligned",
                  source_count=len(a), target_count=len(b), common_count=len(a.keys() & b.keys()),
                  source_only=sorted(a.keys() - b.keys()), target_only=sorted(b.keys() - a.keys()),
                  source_digest=digest(a), target_digest=digest(b), common_pin_differences=diff,
                  missing_toolchains=unconfirmed, missing_required=missing, native_edges=edges)
    return result
