#!/usr/bin/env python3
"""根据逗号分隔的 case ID 列表生成 Actions 矩阵。"""
import json
import sys
from pathlib import Path

from pilot import ROOT, pilots, case_path, read_json
from rebuild_pins import PLANS, REBUILD_PROFILES, build_recipe, recipe_for

CASES = json.loads((ROOT / "cases.json").read_text(encoding="utf-8"))
RUNNERS = {
    "24.04": {"arm64": "ubuntu-24.04-arm", "amd64": "ubuntu-24.04"},
    "22.04": {"arm64": "ubuntu-22.04-arm", "amd64": "ubuntu-22.04"},
}
# 这些用例在 Ubuntu 22.04 的实测签名优于 Ubuntu 24.04。
CASE_RUNNER_UBUNTU = {
    # Same Doxygen failure and fakeroot exit 2; 24.04 also produced SIGABRT.
    "launchpad-mantic-arm64-amd64-fenics-dolfinx-d7bc0ff9f8a5": "22.04",
    "launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889": "22.04",
    # Both native wheel installers share one build directory at parallel=4.
    "launchpad-resolute-arm64-amd64-libselinux-0960c210997c": "22.04",
    "launchpad-focal-arm64-amd64-libinsane-d2cacbf5f310": "22.04",
    "launchpad-focal-arm64-amd64-pyfftw-f9b533c96808": "22.04",
}

selection = sys.argv[1].strip() if len(sys.argv) > 1 else ""
runner_ubuntu = sys.argv[2] if len(sys.argv) > 2 else "auto"
runtime_profile = sys.argv[3].strip() if len(sys.argv) > 3 else "auto"
if runner_ubuntu != "auto" and runner_ubuntu not in RUNNERS:
    raise SystemExit(f"不支持的 Ubuntu runner 版本: {runner_ubuntu}")
if selection in {"all", "all-200"}:
    ids = list(CASES)
elif selection in {"pilot", "isa-10"}:
    ids = list(pilots())
elif selection in {"arm64", "x86_64-to-aarch64"}:
    ids = [case for case, details in CASES.items() if details["architecture"] == "arm64"]
elif selection == "amd64-remaining-97":
    already_reproduced = {
        "launchpad-noble-arm64-amd64-python-intbitset-0ede6db7f446",
        "launchpad-resolute-arm64-amd64-pybigwig-56ac842288ce",
        "launchpad-noble-arm64-amd64-lua-luv-e9dbd90452a8",
    }
    ids = [case for case, details in CASES.items()
           if details["architecture"] == "amd64" and case not in already_reproduced]
elif selection == "amd64-repair-wave1":
    ids = json.loads((ROOT / "reports/amd64-97-wave1.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave2":
    ids = json.loads((ROOT / "reports/amd64-97-wave2.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave3":
    ids = json.loads((ROOT / "reports/amd64-97-wave3.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave4":
    ids = json.loads((ROOT / "reports/amd64-97-wave4.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave5":
    ids = json.loads((ROOT / "reports/amd64-97-wave5.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave6":
    ids = json.loads((ROOT / "reports/amd64-97-wave6.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave7":
    ids = json.loads((ROOT / "reports/amd64-97-wave7.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave8":
    ids = json.loads((ROOT / "reports/amd64-97-wave8.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave9":
    ids = json.loads((ROOT / "reports/amd64-97-wave9.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave10":
    ids = json.loads((ROOT / "reports/amd64-97-wave10.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave11":
    ids = json.loads((ROOT / "reports/amd64-97-wave11.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave12":
    ids = json.loads((ROOT / "reports/amd64-97-wave12.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave13":
    ids = json.loads((ROOT / "reports/amd64-97-wave13.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave14":
    ids = json.loads((ROOT / "reports/amd64-97-wave14.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave15":
    ids = json.loads((ROOT / "reports/amd64-97-wave15.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave16":
    ids = json.loads((ROOT / "reports/amd64-97-wave16.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave17":
    ids = json.loads((ROOT / "reports/amd64-97-wave17.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave18":
    ids = json.loads((ROOT / "reports/amd64-97-wave18.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave19":
    ids = json.loads((ROOT / "reports/amd64-97-wave19.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave20":
    ids = json.loads((ROOT / "reports/amd64-97-wave20.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave21":
    ids = json.loads((ROOT / "reports/amd64-97-wave21.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave22":
    ids = json.loads((ROOT / "reports/amd64-97-wave22.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave23":
    ids = json.loads((ROOT / "reports/amd64-97-wave23.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave24":
    ids = json.loads((ROOT / "reports/amd64-97-wave24.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave25":
    ids = json.loads((ROOT / "reports/amd64-97-wave25.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave26":
    ids = json.loads((ROOT / "reports/amd64-97-wave26.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave27":
    ids = json.loads((ROOT / "reports/amd64-97-wave27.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave28":
    ids = json.loads((ROOT / "reports/amd64-97-wave28.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave29":
    ids = json.loads((ROOT / "reports/amd64-97-wave29.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave30":
    ids = json.loads((ROOT / "reports/amd64-97-wave30.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave31":
    ids = json.loads((ROOT / "reports/amd64-97-wave31.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave32":
    ids = json.loads((ROOT / "reports/amd64-97-wave32.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave33":
    ids = json.loads((ROOT / "reports/amd64-97-wave33.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave34":
    ids = json.loads((ROOT / "reports/amd64-97-wave34.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave37":
    ids = json.loads((ROOT / "reports/amd64-97-wave37.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "amd64-repair-wave38":
    ids = json.loads((ROOT / "reports/amd64-97-wave38.json").read_text(encoding="utf-8"))["case_ids"]
elif selection == "repair-1":
    ids = [case for case in CASES if case in {
        "launchpad-jammy-amd64-arm64-python-hug-c0ae7695bec4",
        "launchpad-jammy-amd64-arm64-libqalculate-150db9c6c990",
        "launchpad-noble-amd64-arm64-ectrans-50e45e72102d",
        "launchpad-noble-amd64-arm64-ecmwflibs-d611bdd10253",
    }]
elif selection == "repair-2":
    ids = ["launchpad-jammy-amd64-arm64-python-hug-c0ae7695bec4"]
elif selection == "repair-3":
    ids = ["launchpad-jammy-amd64-arm64-python-hug-c0ae7695bec4"]
elif selection == "repair-4":
    ids = [case for case in CASES if case in {
        "launchpad-mantic-amd64-arm64-haskell-tldr-e08dd2db85e1",
        "launchpad-noble-amd64-arm64-haskell-copilot-c99-1fb879daa3b8",
        "launchpad-oracular-amd64-arm64-python-msgspec-6f918d331f35",
        "launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7",
    }]
elif selection == "repair-5":
    ids = [case for case in CASES if case in {
        "launchpad-oracular-amd64-arm64-lxqt-qtplugin-de887d7c53b9",
        "launchpad-plucky-amd64-arm64-tinycbor-835bc0b749b6",
        "launchpad-plucky-amd64-arm64-gcc-15-cross-26cf66d777b8",
        "launchpad-questing-amd64-arm64-ktorrent-ee287a61e3d5",
        "launchpad-resolute-amd64-arm64-libelas-8f3152c7b0d2",
        "launchpad-resolute-amd64-arm64-gcc-mingw-w64-b0ed8efd1dee",
    }]
elif selection == "repair-6":
    ids = [case for case in CASES if case in {
        "launchpad-questing-amd64-arm64-rocm-llvm-8e2801d0c140",
        "launchpad-questing-amd64-arm64-xmbmon-ad2ecb4e1183",
    }]
elif selection == "repair-7":
    ids = [case for case in CASES if case in {
        "launchpad-jammy-amd64-arm64-libmbim-32c606c4686e",
        "launchpad-resolute-amd64-arm64-sdpa-be248a545b17",
    }]
elif selection == "repair-8":
    ids = [case for case in CASES if case in {
        "launchpad-oracular-amd64-arm64-libyuv-91738d032815",
        "launchpad-oracular-amd64-arm64-ocaml-eb69da357af5",
        "launchpad-resolute-amd64-arm64-sdpa-be248a545b17",
        "launchpad-questing-amd64-arm64-mlmmj-67f08081ad07",
        "launchpad-resolute-amd64-arm64-gtk3bindings-fa3384ba04fa",
        "launchpad-oracular-amd64-arm64-qtcontacts-sqlite-40ab5e5a848d",
        "launchpad-plucky-amd64-arm64-libgovirt-627f7c04c776",
        "launchpad-resolute-amd64-arm64-html-xml-utils-fe68b3f14b84",
        "launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889",
    }]
elif selection == "repair-9":
    ids = [case for case in CASES if case in {
        "launchpad-oracular-amd64-arm64-libyuv-91738d032815",
        "launchpad-oracular-amd64-arm64-qtcontacts-sqlite-40ab5e5a848d",
        "launchpad-plucky-amd64-arm64-libgovirt-627f7c04c776",
        "launchpad-questing-amd64-arm64-mlmmj-67f08081ad07",
        "launchpad-resolute-amd64-arm64-gtk3bindings-fa3384ba04fa",
        "launchpad-resolute-amd64-arm64-html-xml-utils-fe68b3f14b84",
    }]
elif selection == "repair-10":
    ids = ["launchpad-questing-amd64-arm64-mlmmj-67f08081ad07"]
elif selection == "repair-11":
    ids = [case for case in CASES if case in {
        "launchpad-oracular-amd64-arm64-qtcontacts-sqlite-40ab5e5a848d",
        "launchpad-plucky-amd64-arm64-libgovirt-627f7c04c776",
        "launchpad-resolute-amd64-arm64-gtk3bindings-fa3384ba04fa",
        "launchpad-resolute-amd64-arm64-html-xml-utils-fe68b3f14b84",
    }]
elif selection == "repair-12":
    ids = ["launchpad-resolute-amd64-arm64-html-xml-utils-fe68b3f14b84"]
elif selection == "repair-13":
    ids = ["launchpad-plucky-amd64-arm64-libgovirt-627f7c04c776"]
elif selection == "repair-14":
    ids = ["launchpad-resolute-amd64-arm64-html-xml-utils-fe68b3f14b84"]
elif selection == "repair-15":
    ids = ["launchpad-oracular-amd64-arm64-qtcontacts-sqlite-40ab5e5a848d"]
elif selection == "repair-16":
    ids = ["launchpad-oracular-amd64-arm64-qtcontacts-sqlite-40ab5e5a848d"]
elif selection == "repair-17":
    ids = ["launchpad-oracular-amd64-arm64-qtcontacts-sqlite-40ab5e5a848d"]
elif selection == "repair-18":
    ids = ["launchpad-oracular-amd64-arm64-qtcontacts-sqlite-40ab5e5a848d"]
elif selection == "supplement-amd64-3":
    ids = [case for case in CASES if case in {
        "launchpad-noble-arm64-amd64-python-intbitset-0ede6db7f446",
        "launchpad-resolute-arm64-amd64-pybigwig-56ac842288ce",
        "launchpad-noble-arm64-amd64-lua-luv-e9dbd90452a8",
    }]
elif selection == "supplement-amd64-repair-1":
    ids = [case for case in CASES if case in {
        "launchpad-noble-arm64-amd64-python-intbitset-0ede6db7f446",
        "launchpad-resolute-arm64-amd64-pybigwig-56ac842288ce",
        "launchpad-noble-arm64-amd64-lua-luv-e9dbd90452a8",
    }]
elif selection == "supplement-amd64-lua-final":
    ids = ["launchpad-noble-arm64-amd64-lua-luv-e9dbd90452a8"]
elif selection == "stability-7":
    ids = [case for case in CASES if case in {
        "launchpad-noble-arm64-amd64-python-intbitset-0ede6db7f446",
        "launchpad-resolute-amd64-arm64-html-xml-utils-fe68b3f14b84",
        "launchpad-resolute-arm64-amd64-pybigwig-56ac842288ce",
        "launchpad-noble-amd64-arm64-ectrans-50e45e72102d",
        "launchpad-noble-amd64-arm64-libmceliece-5020df9683fc",
        "launchpad-noble-arm64-amd64-lua-luv-e9dbd90452a8",
        "launchpad-resolute-amd64-arm64-simavr-a0f28da42cb8",
    }]
elif selection == "stability-race-2":
    ids = [case for case in CASES if case in {
        "launchpad-resolute-amd64-arm64-html-xml-utils-fe68b3f14b84",
        "launchpad-noble-arm64-amd64-lua-luv-e9dbd90452a8",
    }]
else:
    ids = [item.strip() for item in selection.split(",") if item.strip()]
if not ids:
    raise SystemExit("selection 不能为空：请填一个或多个 case ID，用英文逗号分隔")
unknown = [item for item in ids if item not in CASES]
if unknown:
    raise SystemExit(f"未知 case ID: {unknown}")
selected_ids = list(dict.fromkeys(ids))
side = sys.argv[4] if len(sys.argv) > 4 else "target"
replay = {}
if runtime_profile == "native-replay":
    # Pin one recipe before the job starts. Never switch recipes on failure.
    replay = read_json(ROOT / "scripts/native-replay.json")
    revisions = read_json(ROOT / "scripts/packaging-revisions.json")
    shared_profiles = {"paired-pool", "native-750m", "paired-rebuild", "paired-revision",
                       "paired-archive", "paired-native-buildd-path"}
    allowed = shared_profiles | {"source-history-auto", "source-history-builder-rebuild",
               "source-serial-probe", "source-setup-probe", "source-native-probe",
               "source-ssl-dev-probe", "source-ssl-dev-rebuild", "source-no-lto-probe", "source-pins-probe",
               "source-gnat-link-probe"}
    for cid, entry in replay.items():
        if (cid not in CASES or entry["profile"] not in allowed or
                (entry["profile"] == "paired-revision" and cid not in revisions) or
                (entry["profile"] == "paired-native-buildd-path" and
                 (not isinstance(entry.get("target_run"), int) or entry["target_run"] <= 0)) or
                (entry["profile"] == "native-750m" and "native-750m" not in (CASES[cid].get("variants") or {})) or
                not isinstance(entry.get("source_run"), int) or entry["source_run"] <= 0):
            raise SystemExit(f"Invalid native replay entry: {cid}")
elif runtime_profile in {"paired-snapshot", "source-snapshot-mode"}:
    snapshots = read_json(ROOT / "scripts/snapshot-controls.json")
    if set(selected_ids) - snapshots.keys() or (runtime_profile == "source-snapshot-mode" and side != "source"):
        raise SystemExit("Expected a recorded archive control and a valid build side")
    if runtime_profile == "source-snapshot-mode" and any(
            snapshots[c].get("archive") == "ubuntu" for c in selected_ids):
        raise SystemExit("Ubuntu snapshot controls require the same build scope on both sides")
elif runtime_profile == "paired-revision":
    revisions = read_json(ROOT / "scripts/packaging-revisions.json")
    for cid in selected_ids:
        if cid not in revisions:
            raise SystemExit(f"No audited packaging revision for {cid}")
elif runtime_profile == "paired-binary-probe":
    history = read_json(ROOT / "cases/source-build-history.json")
    for cid in selected_ids:
        source = history.get(cid, {})
        if CASES[cid]["mode"] != "-B" or source.get("status") != "successful" or source.get("mode") != "-b":
            raise SystemExit(f"Expected an arch-only target and successful full native build: {cid}")
elif runtime_profile in {"source-mode-probe", "source-archive-probe", "source-full-probe", "source-native-probe",
                       "source-archive-native-probe", "source-archive-mode-probe", "source-recipe-probe", "source-tmpfs-probe",
                       "source-builder-probe", "source-pins-probe", "source-pins-mode-probe", "source-setup-probe",
                       "source-serial-probe", "source-no-lto-probe", "source-ssl-dev-probe", "source-ssl-dev-rebuild",
                       "source-gnat-link-probe", "source-history-auto", "source-history-builder-rebuild",
                       "source-history-rebuild"}:
    if side != "source":
        raise SystemExit("Source probes are restricted to source controls")
elif runtime_profile == "paired-native-rocm-docs":
    from prepare_frozen_runtime import HIPRAND
    if set(selected_ids) != {HIPRAND}:
        raise SystemExit("No verified offline ROCm metadata for this selection")
elif runtime_profile == "paired-native-tmpfs":
    from prepare_frozen_runtime import TMPFS_BUILD_CASES
    if set(selected_ids) - TMPFS_BUILD_CASES:
        raise SystemExit("No audited scratch size for this selection")
elif runtime_profile in {"paired-native-meson", "paired-native-meson-path"}:
    from prepare_frozen_runtime import GNOME_SHELL, LIBGOVIRT
    if set(selected_ids) - {GNOME_SHELL, LIBGOVIRT}:
        raise SystemExit("No paired Meson seed control for this selection")
elif runtime_profile not in {"auto", "paired-pool", "paired-archive", *REBUILD_PROFILES, "paired-native",
                             "paired-native-locked", "paired-native-2", "paired-native-4",
                             "paired-native-buildd", "paired-native-buildd-path", "paired-native-archive", "paired-native-one-cpu",
                             "paired-native-cpu0", "paired-native-cpu0-1", "paired-native-cpu0-2",
                             "paired-native-cpu0-serial", "paired-native-two-cores", "paired-native-layout", "paired-native-path",
                             "paired-native-batch", "paired-native-batch-cpu0", "paired-native-seed", "paired-setup-probe"}:
    if len(selected_ids) != 1:
        raise SystemExit("命名 runtime profile 每次只能用于一个 case")
    variants = CASES[selected_ids[0]].get("variants") or {}
    if runtime_profile not in variants:
        raise SystemExit(f"case 没有名为 {runtime_profile!r} 的 runtime profile")
if side not in {"source", "target"}:
    raise SystemExit("side must be source or target")
matrix = []
for case in selected_ids:
    ubuntu = CASE_RUNNER_UBUNTU.get(case, "24.04") if runner_ubuntu == "auto" else runner_ubuntu
    arch = CASES[case]["architecture"]
    if side == "source":
        platform = read_json(case_path(case) / "case.json")["platform"]
        native = {"aarch64": "arm64", "x86_64": "amd64"}
        if native[platform["target_arch"]] != arch or native[platform["source_arch"]] == arch:
            raise SystemExit(f"Inconsistent migration direction: {case}")
        arch = native[platform["source_arch"]]
    row = {"case": case, "runner": RUNNERS[ubuntu][arch]}
    if runtime_profile == "native-replay":
        profile = replay.get(case, {}).get("profile", "auto")
        # Only explicitly shared controls can change a target. Packaging
        # revisions remain archive controls even when both builds agree.
        row["profile"] = profile if side == "source" or profile in shared_profiles else "auto"
        if profile == "source-history-builder-rebuild" and side == "target":
            row["profile"] = "paired-builder-rebuild"
    if row.get("profile", runtime_profile) in {"source-history-builder-rebuild", "source-history-rebuild"}:
        entry = read_json(ROOT / "cases/source-build-history.json").get(case, {})
        if (entry.get("status") != "successful" or entry.get("mode") != "-B"
                or CASES[case]["mode"] != "-b"):
            raise SystemExit(f"Expected successful arch-only source and full target: {case}")
    if row.get("profile", runtime_profile) in REBUILD_PROFILES:
        row["recipe"] = recipe_for(CASES[case])
        plan = build_recipe(PLANS[row["recipe"]], row.get("profile", runtime_profile))
        if runtime_profile == "native-replay" and plan.get("compiler_control"):
            if not (side == "source" and row["profile"] == "source-ssl-dev-rebuild"
                    and replay[case].get("dependency_compiler_control") == plan["compiler_control"]
                    and plan.get("binary_sha256")):
                raise SystemExit(f"Dependency compiler controls require explicit selection: {case}")
    matrix.append(row)
if len(matrix) > 256:
    raise SystemExit("矩阵超过 GitHub Actions 256 个 job 的上限")
print(json.dumps({"include": matrix}))

