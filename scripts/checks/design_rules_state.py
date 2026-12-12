"""Compare loader hashes and verified-copy readiness before and after a refactor.

Reads code and manifest/source/part stat metadata only, never measurement rows.
Writes JSON snapshots or a public-safe comparison report. Does not stamp copies.
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter
from datetime import date
import hashlib
import json
from pathlib import Path
import sys
import subprocess

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from fielddata import processed
from fielddata.registry import PACKAGES
from scripts.checks import design_rules


def snapshot() -> dict:
    hashes, copies, inventory = {}, {}, {}
    for package in PACKAGES:
        hashes[package] = processed.loader_hash(package)
        counts = Counter()
        for path in sorted((processed.cache_root() / package).glob("unit=*/manifest.json")):
            content = path.read_bytes()
            manifest = json.loads(content)
            counts["copies"] += 1
            if manifest.get("verified") is not True:
                counts["unverified"] += 1
                continue
            unit = manifest["unit"]
            state = "ready"
            try:
                processed.ready_manifest(package, unit)
            except (processed.StaleProcessed, OSError, KeyError, ValueError) as error:
                state = "not ready"
                if manifest.get("code_version", {}).get("loader_sha256") != hashes[package]:
                    counts["stale_hash"] += 1
                else:
                    counts["invalid_metadata"] += 1
                counts[f"error_{type(error).__name__}"] += 1
            counts["verified"] += 1
            counts[state] += 1
            copies[f"{package}/{unit}"] = {
                "state": state, "manifest_sha256": hashlib.sha256(content).hexdigest(),
            }
        inventory[package] = dict(counts)
    return {"hashes": hashes, "copies": copies, "inventory": inventory,
            "snapshot_date": date.today().isoformat()}


def compare(before: dict, after: dict) -> dict:
    fingerprints = [p for p in sorted(before["hashes"].keys() | after["hashes"].keys())
                    if before["hashes"].get(p) != after["hashes"].get(p)]
    copies = [key for key in sorted(before["copies"].keys() | after["copies"].keys())
              if before["copies"].get(key) != after["copies"].get(key)]
    return {
        "metadata_only": True, "releases": len(after["hashes"]),
        "snapshot_date": after["snapshot_date"],
        "fingerprints_changed": fingerprints, "copies_changed": copies,
        "verified_copies_checked": len(after["copies"]),
        "hashes_before": before["hashes"], "hashes_after": after["hashes"],
        "inventory_before": before["inventory"], "inventory_after": after["inventory"],
    }


def code_changes(revision: str) -> dict:
    files = subprocess.run(["git", "ls-tree", "-r", "--name-only", revision, "--", "fielddata"],
                           cwd=ROOT, check=True, capture_output=True, text=True).stdout.splitlines()
    before = []
    own = {f"{package.replace('-', '_')}.py" for package in PACKAGES}
    old_processed = ""
    for file in files:
        path = Path(file)
        if path.suffix != ".py" or path.parent.name == "loaders" and path.name in own:
            continue
        source = subprocess.run(["git", "show", f"{revision}:{file}"], cwd=ROOT,
                                check=True, capture_output=True, text=True).stdout
        before.extend((file, line, package) for line, package in design_rules.hits(
            source, set(PACKAGES), registry=path.name == "registry.py"))
        if file == "fielddata/processed.py":
            old_processed = source

    def conditions(source):
        function = next(node for node in ast.parse(source).body
                        if isinstance(node, ast.FunctionDef) and node.name == "source_paths")
        return {(ast.unparse(node.test), node.lineno) for node in ast.walk(function)
                if isinstance(node, (ast.If, ast.IfExp)) and any(
                    isinstance(item, ast.Name) and item.id == "package" for item in ast.walk(node.test))}

    old = conditions(old_processed)
    new = {condition for condition, _ in conditions((ROOT / "fielddata" / "processed.py").read_text(encoding="utf-8"))}
    moved = [{"file": "fielddata/processed.py", "line_before": line, "condition": condition,
              "destination": "fielddata/processed_inputs.json"}
             for condition, line in sorted(old, key=lambda item: item[1]) if condition not in new]
    for index in range(10, len(moved) + 1, 10):
        print(f"done {index} of {len(moved)}", flush=True)
    return {"baseline_revision": revision, "starting_hits": len(before),
            "final_hits": len(design_rules.check()), "branches_moved": moved,
            "starting_by_file": dict(Counter(file for file, _, _ in before)),
            "final_by_file": dict(Counter(row["file"] for row in design_rules.check()))}


def existing_timings() -> dict:
    result = {}
    for package in PACKAGES:
        seconds = []
        marked = 0
        for path in (processed.cache_root() / package).glob("unit=*/manifest.json"):
            manifest = json.loads(path.read_text(encoding="utf-8"))
            if manifest.get("verified") is not True:
                continue
            marked += 1
            value = manifest.get("verification_seconds")
            if isinstance(value, (int, float)) and value >= 0:
                seconds.append(value)
        if marked:
            result[package] = {"marked_copies": marked, "copies_with_saved_verification_seconds": len(seconds),
                               "saved_verification_minutes": sum(seconds) / 60}
    return result


def baseline_failure_inputs(revision: str) -> dict:
    paths = [
        "scripts/checks/test_decisions.py", "fielddata/registry.py", "fielddata/package_facts.csv",
        "tests/test_one_way_in.py", "scripts/checks/migrate_copy_fingerprints.py",
        "tests/test_validation_generators.py", "scripts/facts/differences_appendix.py",
        "scripts/facts/validation_inputs.py", "fielddata/loaders/validation",
        "docs/RELEASE_PAPER_DIFFERENCES.md", "data/card_summaries.json", "data/card_summaries.md",
        "docs/descriptor/paper_claims.csv", "docs/descriptor/TABLE4_release_vs_paper.md",
    ]
    changed = subprocess.run(["git", "diff", "--name-only", revision, "--", *paths],
                             cwd=ROOT, check=True, capture_output=True, text=True).stdout.splitlines()
    return {"baseline_revision": revision, "paths_checked": paths, "changed_inputs": changed}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--code-baseline", help="Git source revision for the branch-move inventory")
    args = parser.parse_args()
    current = snapshot()
    result = compare(json.loads(args.before.read_text(encoding="utf-8")), current) if args.before else current
    if args.code_baseline:
        result["code_changes"] = code_changes(args.code_baseline)
        result["existing_verification_timings"] = existing_timings()
        result["preexisting_failure_inputs"] = baseline_failure_inputs(args.code_baseline)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8", newline="\n")
    if args.before:
        print(f"Releases: {result['releases']}; verified copies checked: {result['verified_copies_checked']}; "
              f"fingerprints changed: {len(result['fingerprints_changed'])}; "
              f"copy metadata/readiness changed: {len(result['copies_changed'])}")
        return int(bool(result["fingerprints_changed"] or result["copies_changed"]))
    print(f"Saved metadata-only baseline for {len(current['hashes'])} releases and "
          f"{len(current['copies'])} verified copies.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
