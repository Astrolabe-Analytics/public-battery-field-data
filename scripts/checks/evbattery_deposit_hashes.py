"""Compare our three held EVBattery archives with both public deposits by checksum.

What it does: computes MD5 and SHA-256 of battery_dataset1/2/3.tar.gz as held under the configured data root,
and compares them with the figshare MD5 and the Mendeley SHA-256 recorded on 2026-12-06 in the private
v14 preparation check (deposit_comparison.json, values copied below so this script runs on its own).
Reads: the held battery_dataset{1,2,3}.tar.gz, located through fielddata.processed.source_paths (released data, so run under the shared read lock).
Writes: reports/checks/evbattery_deposit_hashes.json, and the same JSON to --extra-out if given.
Rerun: python ../battery-field-analysis/scripts/raw_read_lock.py run <task> -- python scripts/checks/evbattery_deposit_hashes.py
"""
import argparse
import hashlib
import json
from pathlib import Path

from fielddata import processed

ROOT = Path(__file__).resolve().parents[2]
DEPOSITS = {  # figshare 10.6084/m9.figshare.23301881 (MD5), Mendeley 10.17632/mcsh4hnb8b.1 (SHA-256)
    "battery_dataset1.tar.gz": (812110847, "2275beb485c85198cb6b6ff33b5c6816",
                                "bf56f38ef1f0c96bb184f085f261f72092d16366c5efb7264df55e68fba16be5"),
    "battery_dataset2.tar.gz": (418251471, "726fb75958e19d1bfed35a945187deb7",
                                "265e3a7b6cedcd8a6c1844c20c9e69f0de7dcdee07f10816c29479791366107f"),
    "battery_dataset3.tar.gz": (177847087, "78121cca0132b80efa93098e6cf3d773",
                                "0b258606d79d6392c0f8c76e74b1f544650ab7fbf29e758f078c2c6ab74630ad"),
}


def hashes(path: Path):
    md5, sha = hashlib.md5(), hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 22), b""):
            md5.update(block)
            sha.update(block)
    return md5.hexdigest(), sha.hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--extra-out", type=Path)
    args = parser.parse_args()
    held = {path.name: path for path in processed.source_paths("evbattery")}
    rows = []
    for name, (size, fig_md5, men_sha) in DEPOSITS.items():
        path = held[name]
        md5, sha = hashes(path)
        rows.append({"file": name, "held_bytes": path.stat().st_size, "deposit_bytes": size,
                     "held_md5": md5, "figshare_md5": fig_md5, "md5_matches_figshare": md5 == fig_md5,
                     "held_sha256": sha, "mendeley_sha256": men_sha, "sha256_matches_mendeley": sha == men_sha})
        print(f"{name}: MD5 match figshare {md5 == fig_md5}, SHA-256 match Mendeley {sha == men_sha}")
    same = all(r["md5_matches_figshare"] and r["sha256_matches_mendeley"] and r["held_bytes"] == r["deposit_bytes"]
               for r in rows)
    result = {"checked": "2026-12-10", "files": rows, "all_match_both_deposits": same,
              "conclusion": ("Each held archive matches the figshare MD5 and the Mendeley SHA-256, so the same bytes "
                             "sit in both deposits." if same else "At least one held archive differs from a deposit.")}
    text = json.dumps(result, indent=1) + "\n"
    out = ROOT / "reports" / "checks" / "evbattery_deposit_hashes.json"
    out.write_text(text, newline="\n")
    if args.extra_out:
        args.extra_out.write_text(text, newline="\n")
    print(result["conclusion"])


if __name__ == "__main__":
    main()
