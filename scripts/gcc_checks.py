"""Join disjoint GCC checks only for the pinned Plucky dependency build."""
import hashlib
import json
from pathlib import Path
import re
import sys

BOARDS = {"standard": "unix", "ssp": "unix/-fno-stack-protector"}
TOOLS = ("gcc", "g++")
VECTORS = ("aarch64-sve-acle-asm.exp", "aarch64-sme2-acle-asm.exp")
GROUPS = {"core": TOOLS, "c": ("gcc",), "cxx": ("g++",)}
PARTS = [f"{group}-{board}" for group in GROUPS for board in BOARDS]


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def collect(root, part):
    if part not in PARTS:
        raise ValueError("Unknown GCC test partition")
    group, board = part.split("-")
    result = {}
    for tool in GROUPS[group]:
        path = root / (tool + ".sum")
        text = path.read_text(errors="replace")
        drivers = set(re.findall(r"^Running .*?/testsuite/(\S+\.exp) \.\.\.", text, re.M))
        vectors = {p for p in drivers if Path(p).name in VECTORS}
        prefix = tool + ".target/aarch64/"
        expected = {prefix + "sve/acle/" + VECTORS[0], prefix + "sme2/" + VECTORS[1]}
        if group == "core":
            if vectors or prefix + "aarch64.exp" not in drivers:
                raise ValueError(f"Incomplete or overlapping core suite: {tool}")
        elif drivers != expected:
            raise ValueError(f"Unexpected {tool} vector drivers: {sorted(drivers)}")
        if (set(re.findall(r"^Running target (\S+)", text, re.M)) != {BOARDS[board]}
                or not re.search(r"===\s+" + re.escape(tool) + r"\s+Summary\s+===", text)
                or not re.search(r"^# of expected passes\s+[1-9]", text, re.M)
                or not re.search(r"^PASS: ", text, re.M)):
            raise ValueError(f"Missing target or results in {path}")
        result[tool] = dict(drivers=sorted(drivers), sha256=digest(path),
                            passes=text.count("\nPASS: "), failures=text.count("\nFAIL: "))
    if group == "core":
        # A compiler summary alone does not establish that the library tests ran.
        summary = (root / "test-summary").read_text(errors="replace")
        if not re.search(r"===\s+libstdc\+\+ Summary\s+===", summary):
            raise ValueError("Missing libstdc++ test summary")
    return dict(part=part, board=BOARDS[board], tools=result,
                compilers=digest(root / "compiler.sha256"), packages=digest(root / "build-packages.tsv"))


def verify(folder, tree):
    if not re.fullmatch("[a-f0-9]{64}", tree):
        raise ValueError("Invalid GCC tree hash")
    reports = {}
    for part in PARTS:
        proof = folder / part
        r = collect(proof, part)
        if (proof / "tree.sha256").read_text().strip() != tree:
            raise ValueError("Inconsistent GCC shard identity")
        reports[part] = r
    for key in ("packages", "compilers"):
        if any(r[key] != reports["core-standard"][key] for r in reports.values()):
            raise ValueError("Different " + key + " across GCC checks")
    return dict(tree=tree, checks=reports)


if __name__ == "__main__":
    if sys.argv[1] == "drivers":
        print(" ".join(VECTORS))
    elif sys.argv[1] == "matrix":
        print(json.dumps(PARTS))
    elif sys.argv[1] == "collect":
        print(json.dumps(collect(Path(sys.argv[2]), sys.argv[3]), indent=2))
    elif sys.argv[1] == "verify":
        print(json.dumps(verify(Path(sys.argv[2]), sys.argv[3]), indent=2))
    else:
        raise SystemExit("Unknown GCC evidence operation")
