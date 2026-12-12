"""Migrate verified manifest fingerprints using unchanged retained-code evidence.

Reads Git source snapshots and manifest/source/part metadata only, never data rows.
Writes backed-up manifests and an incremental migration CSV. --comment-only RELEASE ... re-stamps copies
whose loader changed only in comments since --revision (default HEAD). No verification marker
or column statistic is created, replaced or weakened.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib
import io
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import tokenize
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from fielddata import processed
from fielddata.registry import PACKAGES

BASELINE = "2898b1a19227a78bf1f1d84f3bc72b0766955a13"
STRICT_RELEASES = {"cao", "xie", "schaeffer", "bilfinger2025", "evbattery", "zhang2023"}
FIELDS = ["release", "unit", "result", "old_loader_sha256", "new_loader_sha256",
          "baseline_revision", "old_retained_code_sha256", "new_retained_code_sha256",
          "manifest_before_sha256", "detail"]


def snapshot(revision, root):
    """Write fielddata/ as it was at revision into root, file by file from Git objects.

    git cat-file --filters applies the same working-tree conversion as git archive, so hashes match the
    earlier archive-based snapshots. No archive is built or opened (one-way-in rule).
    """
    names = subprocess.run(["git", "ls-tree", "-r", "-z", "--name-only", revision, "fielddata"], cwd=ROOT,
                           check=True, capture_output=True).stdout.decode("utf-8").split("\0")
    for name in filter(None, names):
        target = Path(root) / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(subprocess.run(["git", "cat-file", "--filters", f"{revision}:{name}"], cwd=ROOT,
                                          check=True, capture_output=True).stdout)


def whole_file_hash(package, root):
    base = root / "fielddata"
    loader = base / "loaders" / f"{package.replace('-', '_')}.py"
    files = {loader, *(base / name for name in
                       ("_standard.py", "counting.py", "registry.py", "__init__.py", "config.py"))}
    files.update((base / "loaders").glob("_*.py"))
    schema = loader.with_name(loader.stem + "_SCHEMA.md")
    if schema.exists():
        files.add(schema)
    files.update(loader.parent.glob(loader.stem + "*.csv"))
    digest = hashlib.sha256()
    for path in sorted(files):
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def migrate(output, baseline=BASELINE, reader_module=None, retry_previous=False):
    counts = {}
    latest = {}
    if output.exists():
        with output.open(encoding="utf-8", newline="") as stream:
            latest = {(row["release"], row["unit"]): row for row in csv.DictReader(stream)}
    retry = {key for key, row in latest.items() if row["result"] == "not migrated"}
    with tempfile.TemporaryDirectory(prefix="copy-fingerprint-code-") as temporary:
        old_root = Path(temporary)
        snapshot(baseline, old_root)
        legacy = runpy.run_path(str(old_root / "fielddata" / "processed.py"))
        historical = {}

        def historical_evidence(package, manifest):
            revision = manifest["code_version"].get("revision")
            if not revision:
                return None
            if revision not in historical:
                folder = old_root / revision
                snapshot(revision, folder)
                historical[revision] = folder
            folder = historical[revision]
            legacy_hash = whole_file_hash(package, folder)
            if manifest["code_version"].get("loader_sha256") != legacy_hash:
                return None
            return revision, processed._Fingerprint(folder, package).digest()

        with output.open("a", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            if stream.tell() == 0:
                writer.writeheader()
            for package in PACKAGES:
                old_v2 = legacy["_Fingerprint"](old_root, package).digest()
                old_v1 = whole_file_hash(package, old_root)
                previous = processed._Fingerprint(old_root, package).digest()
                current = processed.loader_hash(package)
                directory = processed.cache_root() / package
                if retry_previous and not any(key[0] == package for key in retry):
                    continue
                for unit_dir in sorted(directory.glob("unit=*")):
                    path = unit_dir / "manifest.json"
                    if not path.is_file():
                        continue
                    before = path.read_bytes()
                    manifest = json.loads(before)
                    if retry_previous and (package, manifest["unit"]) not in retry:
                        continue
                    stored = manifest.get("code_version", {}).get("loader_sha256", "")
                    producer, retained = baseline, previous
                    tied = stored in {old_v1, old_v2}
                    if manifest.get("verified") is True and stored != current and not tied:
                        evidence = historical_evidence(package, manifest)
                        if evidence is not None:
                            producer, retained = evidence
                            tied = True
                    row = dict(release=package, unit=manifest["unit"], old_loader_sha256=stored,
                               new_loader_sha256=current, baseline_revision=producer,
                               old_retained_code_sha256=retained, new_retained_code_sha256=current,
                               manifest_before_sha256=hashlib.sha256(before).hexdigest(), detail="")
                    if manifest.get("verified") is not True or not manifest.get("column_stats"):
                        row["result"] = "not previously fully verified"
                    elif stored == current:
                        row["result"] = "already current"
                    elif not tied:
                        row.update(result="not migrated", detail="Stored producer cannot be tied to baseline source.")
                    elif retained != current:
                        row.update(result="not migrated", detail="Retained package code or schema changed.")
                    else:
                        try:
                            with patch.object(processed, "loader_hash", return_value=stored):
                                processed.ready_manifest(package, manifest["unit"])
                        except (processed.StaleProcessed, OSError, KeyError, ValueError) as error:
                            row.update(result="not migrated", detail=str(error))
                        else:
                            backup = unit_dir / "_to_delete" / "manifest-before-package-fingerprint-v3.json"
                            backup.parent.mkdir(exist_ok=True)
                            if backup.exists() and backup.read_bytes() != before:
                                raise ValueError(f"{package} {manifest['unit']}: migration backup already differs")
                            if not backup.exists():
                                shutil.copy2(path, backup)
                            manifest["code_version"]["loader_sha256"] = current
                            manifest["code_version"]["loader_fingerprint"] = "v3 package-specific branches"
                            manifest["fingerprint_migration"] = dict(
                                baseline_revision=producer, previous_loader_sha256=stored,
                                retained_code_sha256=current,
                                manifest_before_sha256=row["manifest_before_sha256"],
                                basis="Producer hash tied to baseline; identical retained core and package code "
                                      "tokens, own loader/schema and registry; source/part signatures unchanged. "
                                      "Existing verification and statistics preserved without data re-verification.")
                            target = path.with_suffix(".fingerprint.tmp")
                            target.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
                            target.replace(path)
                            row["result"] = "migrated without re-verification"
                    writer.writerow(row)
                    stream.flush()
                    latest[(package, manifest["unit"])] = row
                print(f"{package}: manifest migration inspected", flush=True)
    if reader_module:
        check_reader(reader_module, output.with_suffix(".strict.json"))
    for row in latest.values():
        key = (row["release"], row["result"])
        counts[key] = counts.get(key, 0) + 1
    summary = [{"release": package, "result": result, "copies": count}
               for (package, result), count in counts.items()]
    output.with_suffix(".summary.json").write_text(json.dumps(summary, indent=2) + "\n",
                                                   encoding="utf-8", newline="\n")


def check_reader(module_name, output):
    reader = importlib.import_module(module_name)
    checked = {}
    for package in sorted(STRICT_RELEASES):
        count = 0
        for unit_dir in (processed.cache_root() / package).glob("unit=*"):
            path = unit_dir / "manifest.json"
            if not path.is_file():
                continue
            manifest = json.loads(path.read_text(encoding="utf-8"))
            if manifest.get("verified") is not True:
                continue
            with patch.object(processed, "iter_load", return_value=iter(())) as selected, \
                    patch.object(processed, "raw_frames", side_effect=AssertionError("Original read prohibited")):
                list(reader.frames(package, manifest["unit"]))
                selected.assert_called_once()
            count += 1
        if not count:
            raise ValueError(f"{package}: no fully verified copies accepted by the strict reader")
        checked[package] = count
    output.write_text(json.dumps(dict(metadata_only=True, accepted=checked), indent=2) + "\n",
                      encoding="utf-8", newline="\n")
    print("Strict-reader metadata acceptance: " + json.dumps(checked), flush=True)


def code_tokens(source: bytes) -> list[tuple[int, str]]:
    """The loader's Python tokens without comments, blank-line tokens and the encoding marker."""
    skip = {tokenize.COMMENT, tokenize.NL, tokenize.ENCODING}
    return [(token.type, token.string) for token in tokenize.tokenize(io.BytesIO(source).readline)
            if token.type not in skip]


def comment_only_evidence(package, old_root, new_root):
    """Fingerprints (old, new) when the release's loader changed only in comments, else (None, None, reason).

    Two proofs: the loader's code tokens are identical, and putting the new loader into the old fielddata tree
    reproduces the new fingerprint exactly, so every other fingerprint input is byte-equal.
    """
    relative = Path("fielddata") / "loaders" / f"{package.replace('-', '_')}.py"
    old_source, new_source = (Path(old_root) / relative).read_bytes(), (Path(new_root) / relative).read_bytes()
    old = processed._Fingerprint(Path(old_root), package).digest()
    new = processed._Fingerprint(Path(new_root), package).digest()
    if code_tokens(old_source) != code_tokens(new_source):
        return None, None, "Loader code tokens differ, not only comments."
    with tempfile.TemporaryDirectory(prefix="comment-only-mixed-") as temporary:
        mixed = Path(temporary)
        shutil.copytree(Path(old_root) / "fielddata", mixed / "fielddata")
        (mixed / relative).write_bytes(new_source)
        if processed._Fingerprint(mixed, package).digest() != new:
            return None, None, "Fingerprint inputs other than the loader file differ."
    return old, new, ""


def restamp_comment_only(path, old, new, revision, ready):
    """Re-stamp one verified manifest from old to new after ready(stored) accepts it. Returns (result, detail)."""
    path = Path(path)
    before = path.read_bytes()
    manifest = json.loads(before)
    stored = manifest.get("code_version", {}).get("loader_sha256", "")
    if manifest.get("verified") is not True or not manifest.get("column_stats"):
        return "not previously fully verified", ""
    if stored == new:
        return "already current", ""
    if stored != old:
        return "not migrated", f"Stored loader hash {stored[:12]} is not the {revision} fingerprint."
    try:
        ready(stored)
    except (processed.StaleProcessed, OSError, KeyError, ValueError) as error:
        return "not migrated", str(error)
    backup = path.parent / "_to_delete" / "manifest-before-comment-only-fingerprint.json"
    backup.parent.mkdir(exist_ok=True)
    if backup.exists() and backup.read_bytes() != before:
        raise ValueError(f"{path}: comment-only backup already differs")
    if not backup.exists():
        shutil.copy2(path, backup)
    record = dict(kind="comment-only loader edit", source_revision=revision, previous_loader_sha256=stored,
                  new_loader_sha256=new, manifest_before_sha256=hashlib.sha256(before).hexdigest(),
                  basis="Loader code tokens identical apart from comments; every other fingerprint input "
                        "byte-equal (the new loader in the old tree reproduces the new fingerprint); source/part "
                        "signatures unchanged. Existing verification and statistics preserved without data "
                        "re-verification.")
    if "fingerprint_migration" in manifest:
        record["previous_migration"] = manifest["fingerprint_migration"]
    manifest["code_version"]["loader_sha256"] = new
    manifest["fingerprint_migration"] = record
    target = path.with_suffix(".fingerprint.tmp")
    target.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
    target.replace(path)
    return "migrated without re-verification", ""


def migrate_comment_only(packages, output, revision="HEAD"):
    """Re-stamp verified copies of releases whose loader changed only in comments since revision."""
    fields = ["release", "unit", "result", "old_loader_sha256", "new_loader_sha256", "source_revision", "detail"]
    counts = {}
    with tempfile.TemporaryDirectory(prefix="comment-only-old-") as temporary, \
            output.open("a", encoding="utf-8", newline="") as stream:
        old_root = Path(temporary)
        snapshot(revision, old_root)
        writer = csv.DictWriter(stream, fieldnames=fields)
        if stream.tell() == 0:
            writer.writeheader()
        for package in packages:
            old, new, reason = comment_only_evidence(package, old_root, ROOT)
            if new is not None and new != processed.loader_hash(package):
                old, new, reason = None, None, "Working-tree fingerprint differs from loader_hash."
            for unit_dir in sorted((processed.cache_root() / package).glob("unit=*")):
                path = unit_dir / "manifest.json"
                if not path.is_file():
                    continue
                unit = json.loads(path.read_bytes())["unit"]
                if new is None:
                    result, detail = "not migrated", reason
                else:
                    def ready(stored, package=package, unit=unit):
                        with patch.object(processed, "loader_hash", return_value=stored):
                            processed.ready_manifest(package, unit)
                    result, detail = restamp_comment_only(path, old, new, revision, ready)
                writer.writerow(dict(release=package, unit=unit, result=result, old_loader_sha256=old or "",
                                     new_loader_sha256=new or "", source_revision=revision, detail=detail))
                stream.flush()
                counts[(package, result)] = counts.get((package, result), 0) + 1
            print(f"{package}: comment-only migration inspected", flush=True)
    for (package, result), count in sorted(counts.items()):
        print(f"  {package}: {result}: {count}")
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "reports" / "checks" / "copy_fingerprint_migration.csv")
    parser.add_argument("--baseline", default=BASELINE)
    parser.add_argument("--reader-module")
    parser.add_argument("--retry-previous", action="store_true")
    parser.add_argument("--comment-only", nargs="+", metavar="RELEASE",
                        help="Re-stamp these releases' verified copies after a comment-only loader edit since --revision.")
    parser.add_argument("--revision", default="HEAD", help="Source revision the stored fingerprints were made from.")
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.comment_only:
        output = args.output.with_name("copy_fingerprint_comment_only.csv")
        counts = migrate_comment_only(args.comment_only, output, args.revision)
        if any(result == "not migrated" for _, result in counts):
            sys.exit(1)
    else:
        migrate(args.output, args.baseline, args.reader_module, args.retry_previous)
