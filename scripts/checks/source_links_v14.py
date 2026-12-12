"""Source-link check for v1.4 (final rebuild, queue row 61, 2026-12-11). Metadata only: nothing is downloaded.

For every admitted release:
  1. The data record URL (and a second deposit, where the registry lists one) still resolves: an HTTP request that
     follows redirects and reads at most the response headers and the first bytes.
  2. Where the release has an automatic route (Zenodo, figshare, GitHub, Mendeley Data, Stanford Digital Repository,
     TUM data server, or direct file links), the publisher's current file list is read through the same resolver the
     download command uses (fielddata.fetch.resolve_files) and compared with fielddata/reference_checksums.csv:
     every recorded top-level file must still be listed, with the recorded size, and with the recorded checksum where
     the publisher gives one in the same algorithm. Files the publisher lists that the registry does not record are
     reported as new.
Manual releases (no machine-readable file list) get check 1 only. Three details of the hosts are handled:
  - a registry row that names several files with their sizes ("vin1.csv, vin5.csv", "2366, 3791") is split per file;
  - papers (PDFs) are left out of the download resolver, so recorded PDFs are not expected in its list;
  - GitHub lists a Git LFS file by its small pointer; the pointer (about 130 bytes) is read for the real size and
    SHA-256. This is the only content read, and it is metadata.

Reads: fielddata/registry.py, fielddata/reference_checksums.csv, publisher metadata over the network.
Writes: reports/checks/source_links_v14.csv (one row per check) and reports/checks/source_links_v14.md.
Run: python scripts/checks/source_links_v14.py
Exit code 1 if any recorded file is missing, or its size or checksum changed, or a record does not resolve.
"""
from __future__ import annotations

import csv
import sys
import time
from collections import defaultdict
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fielddata import fetch  # noqa: E402
from fielddata.registry import PACKAGES  # noqa: E402

OUT_CSV = ROOT / "reports" / "checks" / "source_links_v14.csv"
OUT_MD = ROOT / "reports" / "checks" / "source_links_v14.md"
FIELDS = ["package", "check", "target", "result", "detail"]
AGENT = {"User-Agent": "public-battery-field-data/1.0 (source-link check)"}
FAIL = {"unreachable", "missing", "size changed", "checksum changed"}


def resolves(url: str) -> tuple[str, str]:
    for method in ("HEAD", "GET"):
        try:
            request = Request(url, method=method, headers={**AGENT, "Range": "bytes=0-0"} if method == "GET" else AGENT)
            with urlopen(request, timeout=60, context=fetch._SSL) as response:
                return "ok", f"HTTP {response.status} at {response.geturl()}"
        except HTTPError as error:
            if method == "GET" or error.code not in (403, 405, 400, 404, 501):
                if error.code in (401, 403, 429):   # reachable, but the host refuses automated requests
                    return "ok (host refuses automated reads)", f"HTTP {error.code}"
                return "unreachable", f"HTTP {error.code}"
        except (URLError, TimeoutError, OSError) as error:
            return "unreachable", f"{type(error).__name__}: {error}"[:200]
    return "unreachable", "no response"


def recorded_files(package: str) -> dict[str, dict]:
    rows = {}
    with fetch.CHECKSUMS.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            name = row["file"].replace("\\", "/")
            if row["package"] != package or " :: " in name or "*" in name or fetch._is_paper(name):
                continue
            names = [n.strip() for n in name.removeprefix("data/").split(",")]
            sizes = [s.strip() for s in (row["bytes_when_recorded"] or "").split(",")]
            for i, single in enumerate(names):
                rows[single] = {**row, "bytes_when_recorded": sizes[i] if len(sizes) == len(names) else
                                (row["bytes_when_recorded"] if len(names) == 1 else "")}
    return rows


def lfs_pointer(item) -> tuple[int, str] | None:
    """A GitHub LFS pointer (under 200 bytes): its stated size and sha256, read from the pointer text."""
    if item.size is None or item.size > 200 or "github" not in item.url:
        return None
    try:
        with urlopen(Request(item.url, headers=AGENT), timeout=60, context=fetch._SSL) as response:
            text = response.read(400).decode("utf-8", "replace")
    except (HTTPError, URLError, OSError):
        return None
    if not text.startswith("version https://git-lfs"):
        return None
    fields = dict(line.split(" ", 1) for line in text.splitlines() if " " in line)
    return int(fields["size"]), fields["oid"].removeprefix("sha256:")


def match(name: str, recorded: dict[str, dict]) -> str | None:
    name = name.replace("\\", "/").lstrip("/")
    if name in recorded:
        return name
    for key in recorded:
        if key.endswith("/" + name) or name.endswith("/" + key):
            return key
    base = PurePosixPath(name).name
    hits = [key for key in recorded if PurePosixPath(key).name == base]
    return hits[0] if len(hits) == 1 else None


def check_files(package: str, plan, out: list) -> None:
    recorded = recorded_files(package)
    try:
        remote = fetch.resolve_files(plan)
    except Exception as error:  # noqa: BLE001  (recorded as a failed resolution)
        out.append([package, "file list", plan.record_url, "unreachable", f"{type(error).__name__}: {error}"[:200]])
        return
    if not remote:
        out.append([package, "file list", plan.record_url, "not checked", "the host gives no machine-readable file list"])
        return
    seen = set()
    for item in remote:
        key = match(item.name, recorded)
        if key is None:
            out.append([package, "file", item.name, "not recorded", f"listed by the publisher, not in "
                        f"reference_checksums.csv (size {item.size})"])
            continue
        seen.add(key)
        row = recorded[key]
        problems = []
        pointer = lfs_pointer(item) if row["bytes_when_recorded"] and int(row["bytes_when_recorded"]) > 200 else None
        if pointer:
            item = fetch.RemoteFile(item.name, item.url, pointer[0], f"sha256:{pointer[1]}")
        if item.size is not None and row["bytes_when_recorded"] and int(row["bytes_when_recorded"]) != int(item.size):
            problems.append(("size changed", f"recorded {row['bytes_when_recorded']}, publisher now {item.size}"))
        if item.api_checksum and ":" in item.api_checksum:
            algorithm, value = item.api_checksum.split(":", 1)
            if algorithm.lower() == row["algorithm"].lower() and value.lower() != row["publisher_value"].lower():
                problems.append(("checksum changed", f"{algorithm} recorded {row['publisher_value']}, publisher now {value}"))
        if problems:
            for result, detail in problems:
                out.append([package, "file", key, result, detail])
        else:
            same = "size and checksum" if item.api_checksum and item.api_checksum.split(":")[0].lower() == row["algorithm"].lower() \
                else "size" if item.size is not None else "name"
            out.append([package, "file", key, "same", f"{same} match the registry"])
    for key in sorted(set(recorded) - seen):
        out.append([package, "file", key, "missing", "recorded in reference_checksums.csv, not in the publisher's list"])


def main() -> int:
    out: list[list] = []
    for package in sorted(PACKAGES):
        entry = PACKAGES[package]
        urls = {k: v for k, v in entry["urls"].items() if k.startswith("data") and isinstance(v, str) and v.startswith("http")}
        for key, url in sorted(urls.items()):
            result, detail = resolves(url)
            out.append([package, f"record ({key})", url, result, detail])
        plan = fetch.plan_package(package, to=ROOT / "_unused_destination")
        if plan.automatic:
            check_files(package, plan, out)
        else:
            out.append([package, "file list", plan.record_url, "not checked", "manual route, no machine-readable file list"])
        print(f"done {len(set(r[0] for r in out))} of {len(PACKAGES)} releases", flush=True)
        time.sleep(0.5)
    with OUT_CSV.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(FIELDS)
        writer.writerows(out)
    failures = [r for r in out if r[3] in FAIL]
    new = [r for r in out if r[3] == "not recorded"]
    new_by = defaultdict(int)
    for r in new:
        new_by[r[0]] += 1
    by_package = defaultdict(lambda: defaultdict(int))
    for r in out:
        by_package[r[0]][r[3]] += 1
    lines = ["# Source-link check, v1.4", "",
             "Generated by `python scripts/checks/source_links_v14.py` (metadata only, nothing downloaded), "
             f"{time.strftime('%Y-%m-%d')}. Each release's data record was requested, and for releases with an "
             "automatic route the publisher's current file list was compared with `fielddata/reference_checksums.csv`.", "",
             f"Releases: {len(PACKAGES)}. Records that do not resolve: "
             f"{sum(1 for r in out if r[1].startswith('record') and r[3] == 'unreachable')}. "
             f"Recorded files missing, resized or with a changed checksum: {len([r for r in failures if r[1] == 'file'])}. "
             f"Files listed by a publisher but not recorded in the registry (not a change; listed per file in the CSV): "
             f"{len(new)}.", "",
             "## Changes and failures", ""]
    lines += [f"- {r[0]}: {r[1]} `{r[2]}`: {r[3]} ({r[4]})" for r in failures] or ["None."]
    lines += ["", "## Files the publisher lists that the registry does not record", ""]
    lines += [f"- {p}: {n}" for p, n in sorted(new_by.items())] or ["None."]
    lines += ["", "## Per release", "", "| Release | Results |", "|---|---|"]
    lines += [f"| {p} | {', '.join(f'{k} {v}' for k, v in sorted(c.items()))} |" for p, c in sorted(by_package.items())]
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(failures)} failures, {len(new)} unrecorded files; wrote {OUT_MD.relative_to(ROOT)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
