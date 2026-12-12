"""Data cards: what each release logs, measured from the data through the package loaders.

What it does: for every registered release (and per sub-release for Cao DTI/QAS/GIS, EVBattery dataset1 to 3, Zhang brand1
to 3 and the Bilfinger 2025 vehicle models) it loads units through the standard view (fielddata.standard, fielddata.iter_standard) and measures, on raw values:
  - voltage level (every series element / highest and lowest only / pack only) and the number of cell-voltage channels
  - pack current: present, share of rows filled, share nonzero, and a sign check against SOC (or voltage) change
  - SOC, pack voltage and temperature (number of probes): present and share of rows filled
  - timestamps (absolute / relative / none) and whether units carry identifiers
  - sampling interval (median, p10 and p90 of the time steps, as the median over units of each unit's value)
  - record length per unit (rows and hours: median, min, max)
  - share of time at rest, charging and discharging, and the SOC range covered per unit (median of unit minima and maxima)
li2026_evfault has no supported standard mapping, so it is read with its raw loader
(fielddata.load) and only renamed (no value changes) into the same columns.

What it reads: released files, only through the package loaders. Nothing is downloaded.
What it writes:
  reports/facts/_cache/data_cards_units.csv   one row per measured unit (incremental: units already there are skipped)
  data/data_cards.csv                         one wide row per release or sub-release
  docs/DATA_CARDS.md                          one short plain-language card per release, plus a "### Validation" table
                                              where fielddata/loaders/validation/<package>[_<sub_release>].yaml exists
  fielddata/package_facts.csv                 data_card_* rows (basis measured, source this script); other rows unchanged

Sampling of units: every unit is measured for the five streaming releases and the eight fault-paper releases, except EVBattery and Zhang, where the first
SNIPPETS_PER_ARCHIVE snippets of each archive (archive order) are read. Other releases: up to MAX_UNITS units per (sub-)release,
evenly spaced over the unit list, within TIME_BUDGET_S seconds. The card states how many units were measured.
Thresholds: rest is |current| at most max(0.5 A, 1% of the frame's 99th percentile |current|). Time steps longer than
5 times the unit's median step count as gaps (their time is not given to a state). SOC values outside 0 to 100 % are not
used for the SOC range or the sign check (their count is reported). All values are raw (no cleaning).

Run (Windows needs a libarchive DLL for the RAR releases, as for the xie loader):
    set LIBARCHIVE=<path to archive.dll>
    python scripts/facts/data_cards.py [package ...]        # default every release; prints "done N of M datasets"
    python scripts/facts/data_cards.py --cards-only          # render docs from saved card rows without reading data
    python scripts/facts/data_cards.py --reuse               # same as --cards-only
    python scripts/facts/data_cards.py --signs-only          # update signs on the committed cards without remeasurement
    python scripts/facts/data_cards.py --remeasure [package ...]  # replace only selected cached measurements
    python scripts/facts/data_cards.py --verified-only [package ...]  # record missing copies without a slow raw fallback
    python scripts/facts/data_cards.py --remeasure-unit=PKG:UNIT PKG   # replace one unit's cached measurement only
    python scripts/facts/data_cards.py --allow-original=PKG[,PKG] [package ...]  # logged escape hatch: read originals of
        large releases that have no verified copy while local strict mode is on (fielddata.processed.preferred_frames)
"""
from __future__ import annotations

import csv
import re
import sys
import time
import sqlite3
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import fielddata  # noqa: E402
from fielddata import counting  # noqa: E402
from fielddata import processed  # noqa: E402
from fielddata.registry import PACKAGES  # noqa: E402

CACHE = ROOT / "reports" / "facts" / "_cache" / "data_cards_units.csv"
CARDS = ROOT / "data" / "data_cards.csv"
DOC = ROOT / "docs" / "DATA_CARDS.md"
FACTS = ROOT / "fielddata" / "package_facts.csv"
SOURCE = "scripts/facts/data_cards.py"
PAPER = ["li2026_evfault", "cao", "evbattery", "zhang2023", "bilfinger2025", "xie", "giu_ebike", "schaeffer"]
ORDER = PAPER + [p for p in PACKAGES if p not in PAPER]
SUBKEY = {"cao": "brand", "evbattery": "archive", "zhang2023": "archive", "bilfinger2025": "vehicle model"}


def sub_series(package, S):
    """Sub-release of each unit row: Cao brand, EVBattery and Zhang archive, Bilfinger 2025 vehicle model (from the unit name)."""
    if package == "bilfinger2025":
        return S.unit.astype(str).str.extract(r"^(VW_ID3|Cupra_Born|Porsche_Taycan|Tesla_Model_3|Tesla_Model_Y)")[0].fillna("other")
    key = SUBKEY.get(package)
    return S[key].astype(str).str.removesuffix(".tar.gz") if key else pd.Series("", index=S.index)
FIVE_RELEASES = {"stanford_ev", "m5bat-pbacid", "zhou2026", "changan", "rwth-home"}
ALL_UNITS = {"li2026_evfault", "cao", "bilfinger2025", "xie", "giu_ebike", "schaeffer"} | FIVE_RELEASES
MAX_UNITS, TIME_BUDGET_S, SNIPPETS_PER_ARCHIVE = 25, 240, 20000
# stated, not measured: what one cell-voltage channel is, where the loader schema says (fielddata/loaders/*_SCHEMA.md)
SERIES_ELEMENT = {"giu_ebike": "parallel group of 4 cells (giu_ebike_SCHEMA.md, 13S4P)",
                  "bilfinger2025": "parallel pair in the VW ID.3 and Cupra files (bilfinger2025_SCHEMA.md, 108s2p)",
                  "cao": "series position, which may be several cells in parallel (cao_SCHEMA.md, Supplementary Note S1)"}
UNIT_FIELDS = ["package", "sub_release", "unit", "status", "reader", "rows", "cell_channels", "has_max_min", "has_mean_cell", "pack_voltage_rows",
               "current_col", "current_rows", "current_nonzero", "sign_agree", "sign_pairs", "sign_basis", "soc_col", "soc_rows", "soc_out_of_range",
               "pack_voltage_col", "temp_probes", "temp_max_min", "temp_rows", "time_kind", "dt_median_s", "dt_p10_s", "dt_p90_s", "hours",
               "rest_s", "charge_s", "discharge_s", "state_basis", "soc_min", "soc_max", "segments", "note"]
FACT_FIELDS = ["data_card_voltage_level", "data_card_cell_voltage_channels", "data_card_pack_current", "data_card_soc",
               "data_card_pack_voltage", "data_card_temperature", "data_card_timestamps", "data_card_sampling_interval_s",
               "data_card_record_length"]

# Validation tables: one yaml per card, with these items in order.
VALIDATION = ROOT / "fielddata" / "loaders" / "validation"
VALIDATION_ITEMS = ["Current sign", "Current units", "Voltage units", "Sampling interval", "Timestamps and time zone",
                    "Channel order and indexing", "Temperature channels and units", "SOC source", "Pack-voltage meaning",
                    "Missing-value placeholders", "Chemistry", "Pack configuration (series x parallel)",
                    "Nominal pack voltage", "Capacity",
                    "Unit identity and overlaps with other releases", "Window and snippet structure",
                    "Label definitions and provenance", "Labels", "Vehicle type", "Publisher alterations"]
VALIDATION_STATUS = {"Stated": "the authors say it", "Measured": "our script finds it", "Agree": "both, and they match",
                     "Conflict": "both, and they differ", "Inferred": "reasoned, not stated or measured", "Not logged": "the release has no such channel at all",
                     "Unknown": "neither", "Computed": "calculated from cited specifications, not measured",
                     "Not yet checked": "this item has not had a source review"}


def validation_lines(package, sub):
    """Markdown "### Validation" table for a card, or [] when the card has no validation file."""
    import yaml
    path = VALIDATION / ((f"{package}_{sub}" if sub else package) + ".yaml")
    if path.name.startswith("_"):
        return []
    if not path.exists():
        return []
    items = yaml.safe_load(path.read_text(encoding="utf-8"))["items"]
    names = [i["item"] for i in items]
    if names != VALIDATION_ITEMS:
        raise ValueError(f"{path.name}: items must be the {len(VALIDATION_ITEMS)} required items in order, got {names}")
    cell = lambda s: " ".join(str(s).split()).replace("|", "/")
    L = ["### Validation", "", "| Item | Value | Status | Source | Paper claims affected |", "|---|---|---|---|---|"]
    for i in items:
        if i["status"] not in VALIDATION_STATUS or not str(i.get("source", "")).strip():
            raise ValueError(f"{path.name}: {i['item']} needs a valid status and a specific source")
        if not isinstance(i.get("claims"), list) or "release_value" not in i or "paper_value" not in i:
            raise ValueError(f"{path.name}: {i['item']} needs release_value, paper_value and a claims list")
        claims = "; ".join(i["claims"]) if i["claims"] else "None"
        L.append("| " + " | ".join(cell(v) for v in (i["item"], i["value"], i["status"], i["source"], claims)) + " |")
    return L + [""]


# Native release signs, with the evidence recorded in the corresponding loader schema.
# A standard view can reverse the native sign or leave the source field unmapped.
SIGN_INFO = {
    "li2026_evfault": "Current not logged in the released snapshots.",
    "cao": "Native discharge positive, inferred from the authors' solver and SOC changes. The standard view reverses it for DTI and QAS.",
    "evbattery": "Native charge negative, inferred from released charging snippets. The standard view reverses it.",
    "zhang2023": "Native charge negative, inferred from released charging snippets. The standard view reverses it.",
    "bilfinger2025": "Native charge positive, inferred from vehicle charging records. One balancing file has both signs.",
    "giu_ebike": "Native discharge positive, stated in the recording README. The pre-repair file is consistent with its charge counter. The standard view reverses it.",
    "cornejo_stabl": "Native module current discharge positive, stated in the authors' model code. The standard view reverses it.",
    "schaeffer": "Native charge positive, stated by the article's discharge-current selection and checked against SOC.",
    "bilfinger2024": "Native charge positive in the vehicle charging files, inferred from their operating mode.",
    "bilfinger2026": "Native charge positive, inferred from the charging and discharge files. One balancing file has both signs.",
    "changan": "Native discharge positive, stated in Supplementary Table 2 and checked against charging status. The standard view reverses it.",
    "cloverleaf": "Native charge positive, inferred from the next-row SOC change.",
    "deng": "Native discharge positive, stated in the paper's charging-current equation. The standard view reverses it.",
    "fei_bus": "Current not logged in the released summary tables.",
    "flashbattery-agv": "Current not logged in the released cycle summaries.",
    "ku_leuven_bev": "Native discharge positive, inferred from charging sessions and driving. The standard view reverses it.",
    "li2026": "Native discharge positive, stated in the paper and checked against cell-voltage trends. The standard view reverses it.",
    "m5bat-2023-04": "Native discharge positive, inferred by comparing current with the publisher's discharge-positive power. The standard view reverses it.",
    "m5bat-pbacid": "Native discharge positive, stated in the publisher's description and codebook. The standard view reverses it.",
    "ppl": "Native DC current is charge positive, inferred from SOC changes and AC power. Earlier years have no DC current.",
    "rwth-android": "Mixed native signs: the paper states charge positive, but status checks show discharge positive for OnePlus and Xiaomi. The standard view retains native current.",
    "rwth-home": "Native charge positive, stated in Supplementary Note 4 and checked against day and night operation.",
    "tsukuba": "Native discharge positive, inferred from SOC changes and operating time. The standard view reverses it.",
    "tumftm": "Pack current not logged in the released telemetry rows.",
    "zhou2026": "Native discharge positive, stated in Supplementary Figures 23 and 24. The standard view reverses it.",
    "aitio": "Native discharge positive, stated as negative charging current in the publisher README. The standard view reverses it.",
    "pnnl_epri": "Native discharge positive, stated in the authors' processing code and checked against SOC and power. Some systems lack current, and one inverter meter loses its discharge sign. The standard view reverses current in C-rate units.",
    "beijing_ev": "Native discharge positive, inferred from current during driving. The standard view reverses it.",
    "brazil_star": "Current logged, but its native sign is not established. Some values may use unsigned encoding.",
    "birds_cubesat": "Battery current logged, but its sign is not stated or established.",
    "ved": "High-voltage battery current logged, but its sign is not established.",
    "shenzhen_charging": "Charger current logged, but its sign is not established in the release documentation.",
    "tongji_rest": "Native charge negative, inferred from charging data. The standard view reverses it, and its raw-data SOC-step check agrees with charge positive on 98% of 132,200 steps.",
    "rise_conbat": "String DC current logged, but its sign is not established.",
    "tum_id3_2022": "Pack current logged, but its sign is not established.",
    "cell_to_pack": "Current logged, but its sign is not established.",
    "stanford_ev": "Pack current logged, but its sign is not established.",
}
SOURCE_ONLY_CURRENT = {"pnnl_epri", "brazil_star", "birds_cubesat", "ved", "shenzhen_charging", "tum_id3_2022"}


def sign_convention(package, sub, units_in_loader=""):
    schema = package.replace("-", "_") + "_SCHEMA.md"
    if package == "xie":
        path = ROOT / "reports" / "checks" / "xie_current_sign.md"
        report = path.read_text(encoding="utf-8")
        result = re.search(
            r"Raw results: (\d+) of (\d+) devices \([\d.]+%\) are consistent with charge positive, "
            r"(\d+) \([\d.]+%\) with discharge positive, and (\d+) \([\d.]+%\) are indeterminate\.",
            report,
        )
        negatives = re.search(r"Negative current occurs in (\d+) of (\d+) devices", report)
        if not result or not negatives:
            raise ValueError("Xie sign report does not contain the expected results.")
        plus, total, minus, unknown = map(int, result.groups())
        negative, negative_total = map(int, negatives.groups())
        if units_in_loader and total != int(float(units_in_loader)):
            raise ValueError("Xie sign results do not cover every device in the data card.")
        if not total or plus + minus + unknown != total or negative_total != total or negative > total:
            raise ValueError("Xie sign report has inconsistent device counts.")
        text = (f"Native charge positive is supported by inference only in assessable devices, not established for the whole release. On raw values, "
                f"{negative} of {total} devices have negative current. Rest-to-load transitions support charge positive "
                f"for {plus} of {total} ({100 * plus / total:.1f}%), discharge positive for {minus} of {total} "
                f"({100 * minus / total:.1f}%), and leave {unknown} ({100 * unknown / total:.1f}%) indeterminate. "
                "Per-device negative shares and method: reports/checks/xie_current_sign.csv and xie_current_sign.md.")
    elif package == "cao" and sub == "GIS":
        text = "Current channel and sign are not established for GIS."
    elif package == "bilfinger2025" and sub == "other":
        text = "Laboratory reference recordings were not measured in this card. Their current sign is not established by the vehicle-file check."
    else:
        text = SIGN_INFO[package]
    return f"{text} Source: fielddata/loaders/{schema}."


# ------------------------------------------------------------------ per-unit accumulator
class Unit:
    def __init__(self):
        self.rows = self.cur_rows = self.cur_nz = self.soc_rows = self.soc_out = self.pv_rows = self.temp_rows = self.seg = 0
        self.cells, self.temps = set(), set()
        self.maxmin = self.mean = self.tmaxmin = False
        self.cur_col = self.soc_col = self.pv_col = False
        self.agree = self.pairs = 0
        self.sign_basis = ""
        self.time_kind = "none"
        self.dts = []
        self.dur = self.rest = self.chg = self.dis = 0.0
        self.state_basis = "time"
        self.smin, self.smax = np.inf, -np.inf

    def add(self, f: pd.DataFrame, time_kind: str, *, channels_only=False):
        n = len(f)
        if not n:
            return
        self.rows += n
        self.seg += 1
        self.time_kind = time_kind
        for c in f.columns:
            if re.fullmatch(r"cell_v_\d+", c) and f[c].notna().any():
                self.cells.add(c)
            if (re.fullmatch(r"temp_\d+", c) or c == "temperature" or (c.startswith("source__") and "temp" in c.lower()
                                                                          and "amb" not in c.lower() and "count" not in c.lower())) and f[c].notna().any():
                self.temps.add(c)   # source__ columns: battery temperatures the standard view leaves under source names (not ambient)
        self.maxmin |= bool("cell_v_max" in f and "cell_v_min" in f and f.cell_v_max.notna().any() and f.cell_v_min.notna().any())
        self.mean |= bool("cell_v_mean" in f and f.cell_v_mean.notna().any())
        self.tmaxmin |= bool("temp_max" in f and f.temp_max.notna().any())
        tcols = [c for c in f.columns if re.fullmatch(r"temp_\d+|temperature|temp_max|temp_min", c) or c in self.temps]
        if tcols:
            self.temp_rows += int(f[tcols].notna().any(axis=1).sum())
        I = pd.to_numeric(f["pack_current"], errors="coerce") if "pack_current" in f else None
        soc = pd.to_numeric(f["soc"], errors="coerce") if "soc" in f else None
        pv = pd.to_numeric(f["pack_voltage"], errors="coerce") if "pack_voltage" in f else None
        if I is not None:
            self.cur_col = True
            self.cur_rows += int(I.notna().sum())
            self.cur_nz += int((I.notna() & I.ne(0)).sum())
        if soc is not None:
            self.soc_col = True
            self.soc_rows += int(soc.notna().sum())
            bad = soc.notna() & ((soc < 0) | (soc > 100))
            self.soc_out += int(bad.sum())
            soc = soc.where(~bad)
            if soc.notna().any():
                self.smin, self.smax = min(self.smin, float(soc.min())), max(self.smax, float(soc.max()))
        if pv is not None:
            self.pv_col = True
            self.pv_rows += int(pv.notna().sum())
        if channels_only:
            return
        # time in seconds
        if time_kind == "absolute":
            tt = pd.to_datetime(f["time"])
            if getattr(tt.dt, "tz", None) is not None:
                tt = tt.dt.tz_convert(None)
            t = (tt - pd.Timestamp("2000-01-01")).dt.total_seconds().to_numpy()
        elif time_kind == "relative":
            t = pd.to_numeric(f["elapsed_time_s"], errors="coerce").to_numpy(dtype=float)
        else:
            t = None
        w = np.ones(n)
        if t is not None and n > 1:
            d = np.diff(t)
            ok = np.isfinite(d) & (d > 0)
            if ok.any():
                self.dts.append(d[ok])
                med = float(np.median(d[ok]))
                fw = np.where(ok & (d <= 5 * med), d, 0.0)
                w = np.append(fw, med)
                good = t[np.isfinite(t)]
                self.dur += float(good.max() - good.min()) if len(good) else 0.0
        elif t is None:
            self.state_basis = "rows (no time)"
        if I is not None and I.notna().any():
            a = I.abs()
            thr = max(0.5, 0.01 * float(np.nanpercentile(a.dropna(), 99)))
            self.rest += float(w[(a <= thr).to_numpy()].sum())
            self.chg += float(w[(I > thr).to_numpy()].sum())
            self.dis += float(w[(I < -thr).to_numpy()].sum())
            # sign check: current against the change in SOC (else pack voltage, else mean cell voltage)
            ref, basis = None, ""
            if soc is not None and soc.notna().sum() > 2:
                ref, basis = soc, "SOC"
            elif pv is not None and pv.notna().sum() > 2:
                ref, basis = pv, "pack voltage"
            elif self.cells:
                ref, basis = f[sorted(c for c in self.cells if c in f)].apply(pd.to_numeric, errors="coerce").mean(axis=1), "mean cell voltage"
            if ref is not None:
                dr = ref.ffill().diff().shift(-1)
                m = (a > thr) & dr.notna() & dr.ne(0)
                self.pairs += int(m.sum())
                self.agree += int((np.sign(I[m]) == np.sign(dr[m])).sum())
                self.sign_basis = basis

    def row(self):
        dt = np.concatenate(self.dts) if self.dts else np.array([])
        q = (lambda p: round(float(np.percentile(dt, p)), 3) if len(dt) else "")
        tot = self.rest + self.chg + self.dis
        return {"rows": self.rows, "cell_channels": len(self.cells), "has_max_min": self.maxmin, "has_mean_cell": self.mean,
                "pack_voltage_rows": self.pv_rows, "current_col": self.cur_col, "current_rows": self.cur_rows, "current_nonzero": self.cur_nz,
                "sign_agree": self.agree, "sign_pairs": self.pairs, "sign_basis": self.sign_basis, "soc_col": self.soc_col, "soc_rows": self.soc_rows,
                "soc_out_of_range": self.soc_out, "pack_voltage_col": self.pv_col, "temp_probes": len(self.temps), "temp_max_min": self.tmaxmin,
                "temp_rows": self.temp_rows, "time_kind": self.time_kind, "dt_median_s": q(50), "dt_p10_s": q(10), "dt_p90_s": q(90),
                "hours": round(self.dur / 3600, 3) if self.dts else "", "rest_s": round(self.rest, 1), "charge_s": round(self.chg, 1),
                "discharge_s": round(self.dis, 1), "state_basis": self.state_basis if tot else "",
                "soc_min": round(self.smin, 2) if np.isfinite(self.smin) else "", "soc_max": round(self.smax, 2) if np.isfinite(self.smax) else "",
                "segments": self.seg}


def time_kind(f: pd.DataFrame, package: str) -> str:
    if package == "cao":
        return "frame index"   # no released timestamps; elapsed_time_s is frame index times an assumed 30 s (STANDARD.md)
    if "time" in f and pd.api.types.is_datetime64_any_dtype(f["time"]):
        return "absolute"
    if "elapsed_time_s" in f and pd.to_numeric(f["elapsed_time_s"], errors="coerce").notna().any():
        return "relative"
    return "none"


# ------------------------------------------------------------------ readers
ALLOW_ORIGINAL: set[str] = set()   # releases named with --allow-original (logged by preferred_frames)


def frames_standard(package, unit):
    """Yield (segment frame) for one unit of the standard view; snippet / session / recording columns split segments."""
    yield from processed.preferred_frames(package, unit, fallback=lambda: frames_raw(package, unit),
                                          allow_original=package in ALLOW_ORIGINAL)


def frames_raw(package, unit):
    if package in FIVE_RELEASES:
        yield from processed.raw_frames(package, unit)
        return
    if package == "schaeffer":
        yield from fielddata.iter_standard(package, unit, chunksize=500_000)
        return
    f = fielddata.standard(package, unit)
    if not isinstance(f, pd.DataFrame):
        yield from f
        return
    seg = next((c for c in ("snippet", "session", "source__recording", "record_type") if c in f), None)
    if seg:
        for _, g in f.groupby(seg, sort=False):
            yield g
    else:
        yield f


class _Distribution:
    """Exact weighted quantiles with bounded SQLite cache on the data disk."""

    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA cache_size=-8192")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute("CREATE TABLE bins (segment TEXT, kind TEXT, value REAL, n INTEGER, "
                        "PRIMARY KEY(segment, kind, value)) WITHOUT ROWID")

    def add(self, segment, kind, values):
        values = values[~np.isnan(values) if kind == "current" else np.isfinite(values)]
        if not len(values):
            return
        v, n = np.unique(values, return_counts=True)
        segments = [segment, "\0all"] if kind == "dt" else [segment]
        for key in segments:
            self.db.executemany("INSERT INTO bins VALUES (?, ?, ?, ?) ON CONFLICT(segment, kind, value) "
                                "DO UPDATE SET n=n+excluded.n",
                                ((key, kind, float(x), int(count)) for x, count in zip(v, n)))
        self.db.commit()

    def quantile(self, kind, p, segment=None):
        where = "kind=? AND segment=?"
        args = (kind, "\0all" if segment is None else segment)
        total = self.db.execute(f"SELECT SUM(n) FROM bins WHERE {where}", args).fetchone()[0]
        if not total:
            return None
        position = (total - 1) * (p / 100)
        low, high = int(np.floor(position)), int(np.ceil(position))
        rows = self.db.execute(f"SELECT value,n FROM bins WHERE {where} ORDER BY value", args)
        count, a = 0, None
        for value, n in rows:
            if a is None and count + n > low:
                a = value
            if count + n > high:
                return float(np.quantile([a, value], position - low))
            count += n
        raise AssertionError("Quantile histogram count mismatch")


def _segments(frame):
    column = next((c for c in ("snippet", "session", "source__recording", "record_type") if c in frame), None)
    if column is None:
        yield "", frame
    else:
        for value, group in frame.groupby(column, sort=False, dropna=False):
            yield str(value), group


def _seconds(frame, kind):
    if kind == "absolute":
        tt = pd.to_datetime(frame["time"])
        if getattr(tt.dt, "tz", None) is not None:
            tt = tt.dt.tz_convert(None)
        return (tt - pd.Timestamp("2000-01-01")).dt.total_seconds().to_numpy()
    if kind == "relative":
        return pd.to_numeric(frame["elapsed_time_s"], errors="coerce").to_numpy(dtype=float)
    return None


def measure_frames(factory, package):
    """Two bounded passes reproduce whole-segment thresholds and include batch-boundary steps."""
    scratch = processed.cache_root() / ".cards-tmp"
    scratch.mkdir(parents=True, exist_ok=True)
    u, profiles = Unit(), {}
    with tempfile.TemporaryDirectory(dir=scratch) as temporary:
        hist = _Distribution(Path(temporary) / "quantiles.sqlite")
        try:
            for frame in factory():
                for segment, f in _segments(frame):
                    kind = time_kind(f, package)
                    u.add(f, kind, channels_only=True)
                    profile = profiles.setdefault(segment, {"kind": kind, "n": 0, "last": None,
                                                            "min": np.inf, "max": -np.inf,
                                                            "soc": 0, "pv": 0, "cells": set()})
                    profile["n"] += len(f)
                    if "pack_current" in f:
                        hist.add(segment, "current", pd.to_numeric(f.pack_current, errors="coerce").abs().to_numpy(float))
                    if "soc" in f:
                        profile["soc"] += int(pd.to_numeric(f.soc, errors="coerce").between(0, 100).sum())
                    if "pack_voltage" in f:
                        profile["pv"] += int(pd.to_numeric(f.pack_voltage, errors="coerce").notna().sum())
                    profile["cells"].update(c for c in f if re.fullmatch(r"cell_v_\d+", c) and f[c].notna().any())
                    t = _seconds(f, kind)
                    if t is not None and len(t):
                        d = np.diff(t if profile["last"] is None else np.r_[profile["last"], t])
                        hist.add(segment, "dt", d[d > 0])
                        good = t[np.isfinite(t)]
                        if len(good):
                            profile["min"] = min(profile["min"], float(good.min()))
                            profile["max"] = max(profile["max"], float(good.max()))
                        profile["last"] = t[-1]
            for segment, p in profiles.items():
                p["med"] = hist.quantile("dt", 50, segment)
                p["thr"] = max(0.5, 0.01 * (hist.quantile("current", 99, segment) or 0))
                p["carry"] = None
                p["basis"] = "SOC" if p["soc"] > 2 else "pack voltage" if p["pv"] > 2 else "mean cell voltage" if p["cells"] else ""
            u.rest = u.chg = u.dis = u.dur = 0.0
            u.agree = u.pairs = 0
            for frame in factory() if u.cur_col else ():
                for segment, f in _segments(frame):
                    p = profiles[segment]
                    if "pack_current" not in f:
                        continue
                    I = pd.to_numeric(f.pack_current, errors="coerce").to_numpy(float)
                    t = _seconds(f, p["kind"])
                    if t is None:
                        t = np.full(len(f), np.nan)
                    basis = p["basis"]
                    if basis == "SOC":
                        ref = pd.to_numeric(f.get("soc", pd.Series(np.nan, index=f.index)), errors="coerce").where(lambda s: s.between(0, 100)).to_numpy(float)
                    elif basis == "pack voltage":
                        ref = pd.to_numeric(f.get("pack_voltage", pd.Series(np.nan, index=f.index)), errors="coerce").to_numpy(float)
                    elif basis:
                        ref = f[[c for c in sorted(p["cells"]) if c in f]].apply(pd.to_numeric, errors="coerce").mean(axis=1).to_numpy(float)
                    else:
                        ref = np.full(len(f), np.nan)
                    if p["carry"] is not None:
                        last_t, last_i, last_ref = p["carry"]
                        t, I, ref = np.r_[last_t, t], np.r_[last_i, I], np.r_[last_ref, ref]
                    ref = pd.Series(ref).ffill().to_numpy(float)
                    d = np.diff(t)
                    if p["kind"] in ("absolute", "relative") and p["med"] is not None:
                        w = np.where(np.isfinite(d) & (d > 0) & (d <= 5 * p["med"]), d, 0.0)
                    else:
                        w = np.ones(len(d))
                    a, cur = np.abs(I[:-1]), I[:-1]
                    u.rest += float(w[a <= p["thr"]].sum())
                    u.chg += float(w[cur > p["thr"]].sum())
                    u.dis += float(w[cur < -p["thr"]].sum())
                    dr = np.diff(ref)
                    m = (a > p["thr"]) & ~np.isnan(dr) & (dr != 0)
                    u.pairs += int(m.sum())
                    u.agree += int((np.sign(cur[m]) == np.sign(dr[m])).sum())
                    if basis:
                        u.sign_basis = basis
                    p["carry"] = t[-1], I[-1], ref[-1]
            has_steps = False
            for p in profiles.values():
                if p["med"] is not None:
                    has_steps = True
                    u.dur += p["max"] - p["min"]
                if p["carry"] is not None:
                    current = p["carry"][1]
                    w = p["med"] if p["med"] is not None else 1.0
                    u.rest += w if abs(current) <= p["thr"] else 0
                    u.chg += w if current > p["thr"] else 0
                    u.dis += w if current < -p["thr"] else 0
                if p["kind"] not in ("absolute", "relative"):
                    u.state_basis = "rows (no time)"
            result = u.row()
            result["segments"] = len(profiles)
            result["hours"] = round(u.dur / 3600, 3) if has_steps else ""
            for name, q in (("dt_median_s", 50), ("dt_p10_s", 10), ("dt_p90_s", 90)):
                value = hist.quantile("dt", q)
                result[name] = round(value, 3) if value is not None else ""
            return result
        finally:
            hist.db.close()


def li_frames():
    """li2026_evfault: raw loader; voltage columns 'V 1'..'V 14' renamed cell_v_001.. (values unchanged). One unit per window."""
    L = fielddata.load("li2026_evfault")
    ren = {c: f"cell_v_{int(c.split()[1]):03d}" for c in L.columns if re.fullmatch(r"V \d+", c)}
    L = L.rename(columns=ren)
    for w, g in L.groupby("window", sort=True):
        yield str(w), g


def measure(package, done, writer, handle, *, verified_only=False):
    """Measure the units of one release not yet in the cache; returns the number newly measured."""
    new = 0
    if package == "li2026_evfault":
        for w, g in li_frames():
            if (package, "", w) in done:
                continue
            u = Unit()
            u.add(g, "none")
            writer.writerow({"package": package, "sub_release": "", "unit": w, "status": "measured", "reader": "raw loader (renamed)", **u.row(),
                             "note": "window of 50 voltage snapshots"})
            new += 1
        handle.flush()
        return new
    S = fielddata.standard_systems(package)
    S["sub"] = sub_series(package, S)
    for sub, Ssub in S.groupby("sub", sort=True):
        sup = Ssub[Ssub.standard_status.eq("supported")]
        if not len(sup):
            reason = "; ".join(sorted(set(Ssub.standard_reason.astype(str)) - {""}))[:300]
            if (package, sub, "*") not in done:
                writer.writerow({"package": package, "sub_release": sub, "unit": "*", "status": "not measured", "note": f"standard view blocked: {reason}"})
            continue
        if package in ("evbattery", "zhang2023"):
            manifests = {}
            for unit in sup.unit.astype(str):
                try:
                    manifests[unit] = processed.ready_manifest(package, unit)
                except (processed.StaleProcessed, OSError, ValueError, KeyError) as error:
                    processed.LOG.warning("%s %s: falling back to raw archive: %s", package, unit, error)
                    break
            if len(manifests) == len(sup):
                for unit, manifest in manifests.items():
                    if (package, sub, unit) in done:
                        continue
                    result = measure_frames(
                        lambda: processed.iter_load(package, unit, manifest=manifest), package)
                    writer.writerow({"package": package, "sub_release": sub, "unit": unit, "status": "measured",
                                     "reader": "verified Parquet", **result, "note": ""})
                    new += 1
                    handle.flush()
                continue
            if any(k[:2] == (package, sub) for k in done):
                continue
            acc, n = {}, 0
            for f in fielddata.iter_standard(package, archive=f"{sub}.tar.gz"):
                acc.setdefault(str(f["unit"].iloc[0]), Unit()).add(f, time_kind(f, package))
                n += 1
                if n >= SNIPPETS_PER_ARCHIVE:
                    break
            for unit, u in acc.items():
                writer.writerow({"package": package, "sub_release": sub, "unit": unit, "status": "measured", "reader": "iter_standard",
                                 **u.row(), "note": f"first {n} snippets of the archive"})
                new += 1
            handle.flush()
            continue
        units = list(sup.unit.astype(str))
        if package not in ALL_UNITS and len(units) > MAX_UNITS:
            idx = np.unique(np.linspace(0, len(units) - 1, MAX_UNITS).round().astype(int))
            units = [units[i] for i in idx]
        t0 = time.time()
        for unit in units:
            if (package, sub, unit) in done:
                continue
            if package not in ALL_UNITS and time.time() - t0 > TIME_BUDGET_S:
                break
            try:
                if verified_only:
                    manifest = processed.ready_manifest(package, unit)
                    frames = lambda: processed.iter_load(package, unit, manifest=manifest)
                else:
                    frames = lambda: frames_standard(package, unit)
                result = measure_frames(frames, package)
                writer.writerow({"package": package, "sub_release": sub, "unit": unit, "status": "measured",
                                 "reader": "verified Parquet" if verified_only else
                                 "verified Parquet or raw standard fallback", **result, "note": ""})
                new += 1
            except Exception as err:  # noqa: BLE001  (recorded, not hidden)
                writer.writerow({"package": package, "sub_release": sub, "unit": unit, "status": "error", "note": f"{type(err).__name__}: {err}"})
            handle.flush()
    return new


# ------------------------------------------------------------------ cards
def pct(a, b):
    return round(100 * a / b, 1) if b else ""


def card(package, sub, U):
    m = U[U.status.eq("measured")].copy()
    base = {"package": package, "sub_release": sub, "paper_dataset": package in PAPER}
    try:
        S = fielddata.standard_systems(package)
        nsub = int((sub_series(package, S) == sub).sum())
        reason = " ".join(S.get("standard_reason", pd.Series(dtype=str)).astype(str))
    except Exception as err:  # noqa: BLE001
        nsub, reason = "", f"{type(err).__name__}"
        S = pd.DataFrame()
        prev = pd.read_csv(ROOT / "data" / "data_cards.csv", keep_default_na=False)
        prev = prev[prev.package.eq(package) & prev.sub_release.astype(str).eq(sub or "")]
        if len(prev):   # loader unavailable (for example no archive library): reuse the previous build's values
            nsub = prev.units_in_loader.iloc[0]
            reason = "identifiers" if str(prev.unit_ids.iloc[0]).startswith("no") else ""
    base["units_in_loader"] = nsub
    try:
        base["units_released_counted"] = counting.units(package)   # the whole release, on every sub-release row
    except Exception:  # noqa: BLE001  (archive reader unavailable: reuse the count from the previous build)
        prev = pd.read_csv(ROOT / "data" / "data_cards.csv")
        prev = prev[prev.package.eq(package)]["units_released_counted"].dropna()
        if prev.empty:
            raise
        base["units_released_counted"] = int(prev.iloc[0])
    base["unit_ids"] = "no (windows without vehicle identifiers)" if "identifiers" in reason else "yes"
    base["units_measured"] = len(m)
    if "standard_status" in S and package != "li2026_evfault":
        sb = S[sub_series(package, S) == sub]
        base["units_blocked_in_standard_view"] = int(sb.standard_status.ne("supported").sum())
    if not len(m):
        notes = "; ".join(sorted(set(U.note.astype(str)) - {"", "nan"}))
        return {**base, "voltage_level": "not measured", "note": notes[:300]}
    for c in ["rows", "cell_channels", "pack_voltage_rows", "current_rows", "current_nonzero", "sign_agree", "sign_pairs", "soc_rows",
              "soc_out_of_range", "temp_probes", "temp_rows", "rest_s", "charge_s", "discharge_s", "segments"]:
        m[c] = pd.to_numeric(m[c], errors="coerce").fillna(0)
    tb = lambda c: m[c].astype(str).eq("True")
    lvl = np.where(m.cell_channels >= 2, "every series element", np.where(tb("has_max_min"), "highest and lowest only",
                   np.where(tb("has_mean_cell") | (m.pack_voltage_rows > 0), "pack only", "none")))
    rows = m.rows.sum()
    sp = m.sign_pairs.sum()
    share = m.sign_agree.sum() / sp if sp else np.nan
    sign = ("no current" if not tb("current_col").any() else "not checkable (no SOC or voltage change)" if not sp else
            f"{'charge positive' if share >= 0.7 else 'charge negative' if share <= 0.3 else 'unclear'} ({100 * share:.0f}% of {int(sp)} "
            f"steps agree with charge positive, against {m.sign_basis[m.sign_basis.astype(str).ne('')].mode().iloc[0] if (m.sign_basis.astype(str) != '').any() else ''})")
    tot = m.rest_s.sum() + m.charge_s.sum() + m.discharge_s.sum()
    num = lambda c: pd.to_numeric(m[c], errors="coerce")
    tprobe = int(m.temp_probes.mode().iloc[0]) if len(m) else 0
    temp = (f"{tprobe} probe{'s' if tprobe != 1 else ''}" if tprobe else "highest and lowest" if tb("temp_max_min").any() else "none")
    if tprobe and tb("temp_max_min").any():
        temp += " plus highest and lowest"
    h = num("hours")
    return {**base,
            "voltage_level": pd.Series(lvl).mode().iloc[0],
            "cell_voltage_channels": int(m.cell_channels.median()),
            "cell_voltage_channels_min_max": f"{int(m.cell_channels.min())} to {int(m.cell_channels.max())}",
            "series_element_stated": SERIES_ELEMENT.get(package, ""),
            "pack_current": "yes" if tb("current_col").any() and m.current_rows.sum() else "no",
            "pack_current_filled_pct": pct(m.current_rows.sum(), rows) if tb("current_col").any() else "",
            "pack_current_nonzero_pct": pct(m.current_nonzero.sum(), rows) if tb("current_col").any() else "",
            "current_sign_as_loaded": sign,
            "soc": "yes" if m.soc_rows.sum() else "no", "soc_filled_pct": pct(m.soc_rows.sum(), rows) if tb("soc_col").any() else "",
            "soc_rows_outside_0_100": int(m.soc_out_of_range.sum()),
            "pack_voltage": "yes" if m.pack_voltage_rows.sum() else "no",
            "pack_voltage_filled_pct": pct(m.pack_voltage_rows.sum(), rows) if tb("pack_voltage_col").any() else "",
            "temperature": temp, "temperature_filled_pct": pct(m.temp_rows.sum(), rows) if (m.temp_rows.sum() or tprobe) else "",
            "timestamps": m.time_kind.mode().iloc[0],
            "sampling_median_s": round(float(num("dt_median_s").median()), 3) if num("dt_median_s").notna().any() else "",
            "sampling_p10_s": round(float(num("dt_p10_s").median()), 3) if num("dt_p10_s").notna().any() else "",
            "sampling_p90_s": round(float(num("dt_p90_s").median()), 3) if num("dt_p90_s").notna().any() else "",
            "rows_per_unit_median": int(m.rows.median()), "rows_per_unit_min": int(m.rows.min()), "rows_per_unit_max": int(m.rows.max()),
            "hours_per_unit_median": round(float(h.median()), 2) if h.notna().any() else "",
            "hours_per_unit_min": round(float(h.min()), 2) if h.notna().any() else "",
            "hours_per_unit_max": round(float(h.max()), 2) if h.notna().any() else "",
            "rest_pct": pct(m.rest_s.sum(), tot), "charging_pct": pct(m.charge_s.sum(), tot), "discharging_pct": pct(m.discharge_s.sum(), tot),
            "state_basis": "rows (no time)" if (m.state_basis.astype(str) == "rows (no time)").any() else ("time" if tot else ""),
            "soc_min_median": round(float(num("soc_min").median()), 1) if num("soc_min").notna().any() else "",
            "soc_max_median": round(float(num("soc_max").median()), 1) if num("soc_max").notna().any() else "",
            "readers": "; ".join(sorted(set(m.reader.astype(str)))),
            "note": "; ".join(sorted(set(m.note.astype(str)) - {"", "nan"}))[:300] + (f"; {int((U.status == 'error').sum())} units failed to load"
                                                                                       if (U.status == "error").any() else ""),
            "values": "raw (no cleaning)"}


def plain(c):
    if c.get("voltage_level") == "not measured":
        return f"Not measured: {c.get('note', '')}."
    s = [f"Cell voltage: {c['voltage_level']}" + (f", {c['cell_voltage_channels']} channels" if c["voltage_level"] == "every series element" else "") + "."]
    if c.get("series_element_stated"):
        s.append(f"A channel is a {c['series_element_stated']}.")
    s.append("Pack current: " + (f"logged in the measured view, {c['pack_current_filled_pct']}% of rows filled and "
                                 f"{c['pack_current_nonzero_pct']}% nonzero." if c["pack_current"] == "yes" else
                                 "not mapped in the measured view." if c["package"] in SOURCE_ONLY_CURRENT else "not logged."))
    s.append(f"SOC {'logged' if c['soc'] == 'yes' else 'not logged'}, pack voltage {'logged' if c['pack_voltage'] == 'yes' else 'not logged'}, "
             f"temperature {c['temperature']}.")
    s.append(f"Timestamps: {c['timestamps']}." + (f" Sampling interval median {c['sampling_median_s']} s (p10 {c['sampling_p10_s']}, p90 "
                                                   f"{c['sampling_p90_s']})." if c["sampling_median_s"] != "" else ""))
    s.append(f"Rows per unit {c['rows_per_unit_median']} median ({c['rows_per_unit_min']} to {c['rows_per_unit_max']})" +
             (f", {c['hours_per_unit_median']} h median ({c['hours_per_unit_min']} to {c['hours_per_unit_max']} h)." if c["hours_per_unit_median"] != "" else "."))
    if c["rest_pct"] != "":
        s.append(f"Time at rest {c['rest_pct']}%, positive current {c['charging_pct']}%, negative current {c['discharging_pct']}% ({c['state_basis']}).")
    if c["soc_min_median"] != "":
        s.append(f"SOC covered per unit: median minimum {c['soc_min_median']}%, median maximum {c['soc_max_median']}%.")
    return " ".join(s)


def write_cards_doc(cards):
    L = ["# Data cards", "", "Generated by `scripts/facts/data_cards.py` from the released files through the package loaders; do not edit by hand. "
         "Numerical values are measured on raw data (no cleaning). Current-sign evidence is cited in each release's loader schema. "
         "The eight fault-paper releases come first. A card says how many units were measured "
         "(`data/data_cards.csv` has every number). A Validation table, where present, comes from `fielddata/loaders/validation/` and gives each "
         "item a status: " + "; ".join(f"{k} ({v})" for k, v in VALIDATION_STATUS.items()) + ".", ""]
    for c in cards:
        c = {k: ("" if (isinstance(v, float) and np.isnan(v)) else int(v) if (isinstance(v, float) and v.is_integer() and k not in
             ("sampling_median_s", "sampling_p10_s", "sampling_p90_s")) else
             v[:-2] if isinstance(v, str) and re.fullmatch(r"-?\d+\.0", v) and k not in
             ("sampling_median_s", "sampling_p10_s", "sampling_p90_s") else v) for k, v in c.items()}
        title = c["package"] + (f" ({c['sub_release']})" if c["sub_release"] else "")
        L += [f"## {title}", "", f"Units measured: {c.get('units_measured', 0)} of {c.get('units_in_loader', '')} in the loader. "
              f"Unit identifiers: {c.get('unit_ids', '')}.", "", plain(c), "",
              f"Current sign convention: {c['current_sign_convention']}", ""]
        L += validation_lines(c["package"], c["sub_release"])
    DOC.write_text("\n".join(L), encoding="utf-8", newline="\n")


def build_outputs(packages=None):
    U = pd.read_csv(CACHE, dtype=str, keep_default_na=False).drop_duplicates(["package", "sub_release", "unit"], keep="last")
    cards = []
    for package in ORDER:
        if packages is not None and package not in packages:
            continue
        P = U[U.package.eq(package)]
        if not len(P):
            cards.append({"package": package, "sub_release": "", "paper_dataset": package in PAPER, "voltage_level": "not measured",
                          "note": "no unit could be read (release not held or loader error)"})
            continue
        for sub in sorted(set(P.sub_release)):
            cards.append(card(package, sub, P[P.sub_release.eq(sub)]))
    for c in cards:
        c["current_sign_convention"] = sign_convention(c["package"], c["sub_release"], c.get("units_in_loader", ""))
    C = pd.DataFrame(cards)
    if packages is not None:
        old = pd.read_csv(CARDS, dtype=str, keep_default_na=False)
        C = pd.concat([old[~old.package.isin(packages)], C], ignore_index=True)
        C["_order"] = C.package.map({p: i for i, p in enumerate(ORDER)})
        C = C.sort_values("_order", kind="stable").drop(columns="_order")
    C.to_csv(CARDS, index=False, lineterminator="\n")
    write_cards_doc(C.to_dict("records"))
    # package facts: data_card_* rows (one per package, sub-releases joined)
    with FACTS.open(encoding="utf-8", newline="") as h:
        rows = [r for r in csv.DictReader(h) if not r["field"].startswith("data_card_")
                or (packages is not None and r["package"] not in packages)]
    for package in PACKAGES:
        if packages is not None and package not in packages:
            continue
        cs = [c for c in C.to_dict("records") if c["package"] == package]
        ok = [c for c in cs if c.get("voltage_level") not in (None, "not measured")]
        join = lambda f: "; ".join((f"{c['sub_release']}: " if len(cs) > 1 and c["sub_release"] else "") + str(f(c)) for c in ok)
        vals = {"data_card_voltage_level": join(lambda c: c["voltage_level"]),
                "data_card_cell_voltage_channels": join(lambda c: c["cell_voltage_channels"]),
                "data_card_pack_current": join(lambda c: c["pack_current"] + (f", {c['pack_current_filled_pct']}% filled, {c['pack_current_nonzero_pct']}% nonzero"
                                                                               if c["pack_current"] == "yes" else "")),
                "data_card_soc": join(lambda c: c["soc"]), "data_card_pack_voltage": join(lambda c: c["pack_voltage"]),
                "data_card_temperature": join(lambda c: c["temperature"]), "data_card_timestamps": join(lambda c: c["timestamps"]),
                "data_card_sampling_interval_s": join(lambda c: c["sampling_median_s"] if c["sampling_median_s"] == c["sampling_median_s"] and c["sampling_median_s"] != "" else "not measurable"),
                "data_card_record_length": join(lambda c: f"{c['rows_per_unit_median']} rows median")}
        nmeas = sum(int(c.get("units_measured") or 0) for c in ok)
        for f in FACT_FIELDS:
            if ok:
                rows.append({"package": package, "field": f, "value": vals[f], "basis": "measured", "source": SOURCE,
                             "note": f"Raw values, {nmeas} units measured; data/data_cards.csv and docs/DATA_CARDS.md."})
            else:
                why = "; ".join(str(c.get("note", "")) for c in cs)[:200]
                rows.append({"package": package, "field": f, "value": "", "basis": "open", "source": "", "note": f"Not measured: {why}"})
    with FACTS.open("w", encoding="utf-8", newline="") as h:
        w = csv.DictWriter(h, fieldnames=["package", "field", "value", "basis", "source", "note"], lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {CARDS.relative_to(ROOT)} ({len(C)} cards), {DOC.relative_to(ROOT)}, data_card rows in {FACTS.relative_to(ROOT)}")


def main(argv):
    for a in argv:
        if a.startswith("--allow-original="):
            ALLOW_ORIGINAL.update(a.split("=", 1)[1].split(","))
    if "--cards-only" in argv or "--reuse" in argv:
        with CARDS.open(encoding="utf-8", newline="") as handle:
            cards = list(csv.DictReader(handle))
        write_cards_doc(cards)
        print(f"rendered {len(cards)} saved cards in {DOC.relative_to(ROOT)}; measurements unchanged")
        return
    if "--signs-only" in argv:
        with CARDS.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            fields = list(reader.fieldnames)
            cards = list(reader)
        if "current_sign_convention" not in fields:
            fields.append("current_sign_convention")
        for c in cards:
            c["current_sign_convention"] = sign_convention(c["package"], c["sub_release"], c.get("units_in_loader", ""))
        with CARDS.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(cards)
        write_cards_doc(cards)
        print(f"updated signs in {CARDS.relative_to(ROOT)} and {DOC.relative_to(ROOT)}")
        return
    if "--cards-only" not in argv and "--reuse" not in argv:
        todo = [a for a in argv if not a.startswith("--")] or ORDER
        unknown = set(todo) - set(ORDER)
        if unknown:
            raise ValueError(f"Unknown releases: {sorted(unknown)}")
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        first = not CACHE.exists()
        done = set()
        if not first:
            D = pd.read_csv(CACHE, dtype=str, keep_default_na=False)
            # --resume (added by run_long.py on a restart) keeps what the interrupted run already measured
            units = [] if "--resume" in argv else [a.split("=", 1)[1].split(":", 1) for a in argv
                                                   if a.startswith("--remeasure-unit=")]
            if units:   # replace only the named units' cached measurements (for example a unit whose mapping changed)
                drop = pd.Series(False, index=D.index)
                for package, unit in units:
                    drop |= D.package.eq(package) & D.unit.eq(unit)
                D = D[~drop]
                D.to_csv(CACHE, index=False, lineterminator="\n")
            if "--remeasure" in argv and "--resume" not in argv:
                if "--verified-only" in argv:
                    eligible = set()
                    for package in todo:
                        for unit in fielddata.standard_systems(package).unit.astype(str):
                            try:
                                processed.ready_manifest(package, unit)
                            except (processed.StaleProcessed, OSError, ValueError, KeyError):
                                continue
                            eligible.add((package, unit))
                    replace = pd.Series([(p, u) in eligible for p, u in zip(D.package, D.unit)], index=D.index)
                    D = D[~replace]
                else:   # a release named in --remeasure-unit keeps its other units
                    D = D[~D.package.isin(set(todo) - {package for package, _ in units})]
                D.to_csv(CACHE, index=False, lineterminator="\n")
            D = D[D.status.ne("error")]   # failed units are tried again
            done = set(zip(D.package, D.sub_release, D.unit))
        with CACHE.open("a", encoding="utf-8", newline="") as h:
            w = csv.DictWriter(h, fieldnames=UNIT_FIELDS, lineterminator="\n")
            if first:
                w.writeheader()
            for i, package in enumerate(todo, 1):
                t0 = time.time()
                try:
                    n = measure(package, done, w, h, verified_only="--verified-only" in argv)
                    msg = f"{n} units measured"
                except Exception as err:  # noqa: BLE001
                    w.writerow({"package": package, "sub_release": "", "unit": "*", "status": "error", "note": f"{type(err).__name__}: {str(err)[:200]}"})
                    h.flush()
                    msg = f"error {type(err).__name__}: {str(err)[:120]}"
                print(f"done {i} of {len(todo)} datasets: {package} ({msg}, {time.time() - t0:.0f} s)", flush=True)
    selected = [a for a in argv if not a.startswith("--")]
    build_outputs(selected or None)


if __name__ == "__main__":
    main(sys.argv[1:])
