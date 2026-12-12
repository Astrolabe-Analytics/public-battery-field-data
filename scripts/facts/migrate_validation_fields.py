"""Add release_value, paper_value and structured claims to every validation YAML item.

Reads validation YAMLs, the private PAPER_MAP.md and numbers.csv (sibling battery-field-analysis
repository) and the literal DS mapping in its make_tables_data.py. Reads no released data.
Edits each YAML as text, so comments and the value, status and source lines stay byte-identical.

Value split. All of the value goes to release_value with paper_value "" when the value names no
paper, article, authors, section, table, figure or supplement, and attributes any statement it reports
to release documentation (README, schema, codebook, publisher or metadata). It is split by sentence only when every
sentence either opens with "The paper" (and names nothing from the release or a comparison) or names
none of those paper words, no attribution or comparison, and does not open with a pronoun that could
point back. Anything else keeps the full prose in release_value and gets paper_value: unsplit.
No text is reworded.

Claims. Prose starting with "None" becomes an empty list. Other prose is split at top-level
semicolons. A clause maps to stable IDs ("Table N" or "Figure N" as PAPER_MAP uses them, or a
numbers.csv id) only for fault-paper releases and only when it names nothing that could point to
another document or a negated dependency. Every other clause becomes "unresolved: <clause>".

Stage 1 (default) renames the old prose claims key to claims_text and appends the new keys.
Stage 2 (--drop-text) removes claims_text after the migration has been checked.
Run: python scripts/facts/migrate_validation_fields.py [--drop-text] [--report <csv>]
"""
from __future__ import annotations

import argparse
import ast
import csv
import re
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
VALIDATION = ROOT / "fielddata" / "loaders" / "validation"
FINAL = ROOT.parent / "battery-field-analysis" / "reviews" / "newdata" / "final"
NEW_KEYS = ("release_value", "paper_value", "claims")
UNSPLIT = "unsplit"

PAPER_WORDS = re.compile(r"\b(paper|papers|paper's|article|authors?|authors'|publication|preprint|et al)\b|\bSec\.|"
                         r"\bSections?\b|\bTables?\b|\bFig\.|\bFigures?\b|\bSI\b|Supplementary", re.I)
PAPER_START = re.compile(r"^(The paper\b|The paper's\b)")
RELEASE_WORDS = re.compile(r"\b(release|released|releases|file|files|column|columns|loader|cache|measured|archive|"
                           r"archives|hold|holds|data|item|codebook|readme|schema|than|so|but|while|whereas|however)\b",
                           re.I)
ATTRIBUTION = re.compile(r"\b(stated|states|state|says|said|reported|reports|agree|agrees|consistent|contradicts?|"
                         r"matches|unlike)\b", re.I)
BACK_POINTER = re.compile(r"^(It|Its|They|Their|Them|He|She|This|These|That|Those|Both|Neither|Also|Here|There)\b")
ABBREVIATIONS = {"sec.", "fig.", "figs.", "e.g.", "i.e.", "no.", "eq.", "vs.", "approx.", "al.", "ref.", "p.", "pp.",
                 "tab.", "cf.", "etc.", "ca.", "nos.", "vol.", "st."}
CLAIM_BLOCKERS = re.compile(r"(?<!fault )(?<!fault-)\bpaper|\barticle|\bSupplementary|\bSI\b|descriptor|\.md\b|\.csv\b|"
                            r"\.py\b|"
                            r"\bSections?\b|\bSec\.|data_card_|package_facts|\bFig\.|\b(Table|Figure)s?\s+[IVX]+\b|"
                            r"\b(not|no|never|cannot|none|zero|nor|0)\b", re.I)


def sentences(text: str) -> list[str]:
    """Split at sentence ends outside parentheses and quotes; return exact substrings."""
    parts, start, depth, quoted = [], 0, 0, False
    i = 0
    while i < len(text):
        ch = text[i]
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(depth - 1, 0)
        elif ch == '"':
            quoted = not quoted
        elif ch in ".!?" and depth == 0 and not quoted:
            j = i + 1
            if j < len(text) and text[j].isspace():
                k = j
                while k < len(text) and text[k].isspace():
                    k += 1
                word = text[start:i + 1].split()[-1].lower() if text[start:i + 1].split() else ""
                initial = re.fullmatch(r"[a-z]\.", word) is not None
                if k < len(text) and (text[k].isupper() or text[k] in "`\"") and word not in ABBREVIATIONS and not initial:
                    parts.append(text[start:i + 1])
                    start = k
                    i = k
                    continue
        i += 1
    if text[start:].strip():
        parts.append(text[start:])
    return parts


def split_value(value: str) -> tuple[str, str]:
    """Return (release_value, paper_value); paper_value is "unsplit" when the split would be a guess."""
    if not PAPER_WORDS.search(value):
        if re.search(r"\b(stated|states|state|says|said|reported)\b", value, re.I) and not re.search(
                r"readme|schema|codebook|documentation|publisher|metadata|data descriptor", value, re.I):
            return value, UNSPLIT
        return value, ""
    if value.count('"') % 2:
        return value, UNSPLIT
    release, paper = [], []
    for sentence in sentences(value):
        if PAPER_START.match(sentence):
            if RELEASE_WORDS.search(sentence):
                return value, UNSPLIT
            paper.append(sentence)
        elif PAPER_WORDS.search(sentence) or BACK_POINTER.match(sentence) or ATTRIBUTION.search(sentence):
            return value, UNSPLIT
        else:
            release.append(sentence)
    if not paper or not release:
        return value, UNSPLIT
    return " ".join(release), " ".join(paper)


def numbered(text: str, kind: str) -> list[int]:
    found = []
    for match in re.finditer(rf"\b{kind}s?\s+(\d+(?:\s*(?:,|and|to|-)\s*\d+)*)", text):
        numbers = [int(n) for n in re.findall(r"\d+", match[1])]
        if re.search(r"\bto\b|-", match[1]) and len(numbers) == 2:
            numbers = list(range(numbers[0], numbers[1] + 1))
        found += [n for n in numbers if n not in found]
    return found


def clauses(text: str) -> list[str]:
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(text):
        depth += ch in "(["
        depth -= ch in ")]" and depth > 0
        if ch == ";" and depth == 0:
            parts.append(text[start:i])
            start = i + 1
    parts.append(text[start:])
    return [" ".join(p.split()) for p in parts if p.strip()]


def map_claims(text: str, in_scope: bool, labels: set[str], ids: set[str]) -> list[str]:
    text = " ".join(text.split())
    if re.match(r"None\b", text):
        return []
    result = []
    for clause in clauses(text):
        refs = []
        if in_scope:
            refs = [f"{kind} {n}" for kind in ("Table", "Figure") for n in numbered(clause, kind)]
        refs += [i for i in sorted(ids) if re.search(rf"(?<![\w]){re.escape(i)}(?![\w])", clause)]
        mentions = re.search(r"\b(Table|Figure)s?\b", clause) is not None
        if refs and all(r in labels or r in ids for r in refs) and not CLAIM_BLOCKERS.search(clause) \
                and (in_scope or not mentions):
            result += [r for r in refs if r not in result]
        else:
            entry = f"unresolved: {clause}"
            if entry not in result:
                result.append(entry)
    return result


def dump(key: str, value) -> list[str]:
    if isinstance(value, list) and not value:
        return [f"    {key}: []\n"]
    if isinstance(value, list):
        text = yaml.safe_dump(value, allow_unicode=True, width=104, default_flow_style=False)
        return [f"    {key}:\n"] + ["      " + line + "\n" for line in text.splitlines()]
    text = yaml.safe_dump({key: value}, allow_unicode=True, width=110, sort_keys=False, default_flow_style=False)
    return ["    " + line + "\n" for line in text.splitlines()]


def key_block(lines: list[str], start: int, end: int) -> int:
    """End index of the key whose line is lines[start], within the item ending at end."""
    last = start
    for j in range(start + 1, end):
        stripped = lines[j].strip()
        indent = len(lines[j]) - len(lines[j].lstrip(" "))
        if stripped and indent > 4:
            last = j
        elif stripped:
            break
    return last + 1


def item_spans(lines: list[str]) -> list[tuple[int, int]]:
    starts = [i for i, line in enumerate(lines) if line.startswith("  - item:")]
    spans = []
    for n, s in enumerate(starts):
        end = starts[n + 1] if n + 1 < len(starts) else len(lines)
        for j in range(s + 1, end):
            if lines[j].strip() and not lines[j].startswith(" "):
                end = j
                break
        spans.append((s, end))
    return spans


def find_key(lines: list[str], start: int, end: int, key: str) -> int | None:
    for j in range(start, end):
        if re.match(rf"^    {key}:(\s|$)", lines[j]):
            return j
    return None


def migrate_text(text: str, card: dict, in_scope: bool, labels: set[str], ids: set[str]) -> tuple[str, list[dict]]:
    lines = text.splitlines(keepends=True)
    newline = "\r\n" if text.count("\r\n") else "\n"
    records = []
    for (start, end), item in reversed(list(zip(item_spans(lines), card["items"]))):
        if "release_value" in item:
            continue
        at = find_key(lines, start, end, "claims")
        if at is None or not isinstance(item.get("claims"), str):
            raise ValueError(f"{card['dataset']}: {item['item']} has no prose claims")
        stop = key_block(lines, at, end)
        lines[at] = lines[at].replace("    claims:", "    claims_text:", 1)
        release_value, paper_value = split_value(item["value"])
        claims = map_claims(item["claims"], in_scope, labels, ids)
        new = dump("release_value", release_value) + dump("paper_value", paper_value) + dump("claims", claims)
        lines[stop:stop] = [line.replace("\n", newline) for line in new]
        records.append({"dataset": card["dataset"], "subset": card.get("subset") or "", "item": item["item"],
                        "status": item["status"], "paper_value": "unsplit" if paper_value == UNSPLIT
                        else ("split" if paper_value else "none"),
                        "unresolved": sum(c.startswith("unresolved: ") for c in claims),
                        "claims": " | ".join(claims), "claims_text": " ".join(item["claims"].split())})
    return "".join(lines), list(reversed(records))


def drop_text(text: str) -> str:
    lines = text.splitlines(keepends=True)
    for start, end in reversed(item_spans(lines)):
        at = find_key(lines, start, end, "claims_text")
        if at is not None:
            del lines[at:key_block(lines, at, end)]
    return "".join(lines)


def stable_lines(text: str, drop: tuple[str, ...]) -> list[str]:
    """Lines outside the named keys, for the byte-identity check."""
    lines = text.splitlines(keepends=True)
    keep = [True] * len(lines)
    for start, end in item_spans(lines):
        for key in drop:
            at = find_key(lines, start, end, key)
            if at is not None:
                for j in range(at, key_block(lines, at, end)):
                    keep[j] = False
    return [line for line, k in zip(lines, keep) if k]


def check(before: str, after: str) -> None:
    old, new = yaml.safe_load(before), yaml.safe_load(after)
    for key in ("dataset", "subset", "read"):
        if old.get(key) != new.get(key):
            raise ValueError(f"{key} changed")
    for a, b in zip(old["items"], new["items"], strict=True):
        for key in ("item", "value", "status", "source"):
            if a[key] != b[key]:
                raise ValueError(f"{a['item']}: {key} changed")
        if not all(k in b for k in NEW_KEYS) or not isinstance(b["claims"], list):
            raise ValueError(f"{a['item']}: new fields missing")
        if b["paper_value"] not in ("", UNSPLIT):
            if sorted(sentences(b["release_value"]) + sentences(b["paper_value"])) != sorted(sentences(a["value"])):
                raise ValueError(f"{a['item']}: split does not partition the value")
        elif b["release_value"] != a["value"]:
            raise ValueError(f"{a['item']}: release_value differs from value")
    gone = ("claims", "claims_text", "release_value", "paper_value")
    if stable_lines(before, gone) != stable_lines(after, gone):
        raise ValueError("lines outside the claims and new fields changed")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validation", type=Path, default=VALIDATION)
    parser.add_argument("--final", type=Path, default=FINAL, help="battery-field-analysis reviews/newdata/final")
    parser.add_argument("--drop-text", action="store_true", help="stage 2: remove claims_text after checking")
    parser.add_argument("--report", type=Path, help="CSV of every migrated item for review")
    args = parser.parse_args()
    files = sorted(p for p in args.validation.glob("*.yaml") if not p.name.startswith("_"))
    if args.drop_text:
        for path in files:
            before = path.read_bytes().decode("utf-8")
            after = drop_text(before)
            if after != before:
                old, new = yaml.safe_load(before), yaml.safe_load(after)
                if [{k: v for k, v in i.items() if k != "claims_text"} for i in old["items"]] != new["items"]:
                    raise ValueError(f"{path.name}: dropping claims_text changed other fields")
                path.write_bytes(after.encode("utf-8"))
        print(f"Dropped claims_text from {len(files)} files.")
        return
    sys.path.insert(0, str(HERE))
    from validation_inputs import markdown_rows
    labels = {r["Item"] for r in markdown_rows(args.final / "PAPER_MAP.md")
              if re.fullmatch(r"(Table|Figure) \d+", r["Item"])}
    with (args.final / "numbers.csv").open(encoding="utf-8-sig", newline="") as handle:
        ids = {r["id"] for r in csv.DictReader(handle) if re.fullmatch(r"[a-z][a-z0-9_]*", r["id"] or "")}
    tree = ast.parse((args.final / "make_tables_data.py").read_text(encoding="utf-8-sig"))
    scope = next({p for _, p in ast.literal_eval(n.value)} for n in tree.body if isinstance(n, ast.Assign)
                 and any(isinstance(t, ast.Name) and t.id == "DS" for t in n.targets))
    records = []
    for path in files:
        before = path.read_bytes().decode("utf-8")
        card = yaml.safe_load(before)
        after, rows = migrate_text(before, card, card["dataset"] in scope, labels, ids)
        check(before, after)
        for row in rows:
            row["yaml"] = path.name
        records += rows
        if after != before:
            path.write_bytes(after.encode("utf-8"))
    if args.report:
        with args.report.open("w", encoding="utf-8", newline="") as handle:
            fields = ["yaml", "dataset", "subset", "item", "status", "paper_value", "unresolved", "claims", "claims_text"]
            writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(records)
    count = lambda kind: sum(r["paper_value"] == kind for r in records)
    print(f"Migrated {len(records)} items in {len(files)} files: {count('split')} split, {count('none')} with no paper "
          f"statement, {count('unsplit')} unsplit, {sum(r['unresolved'] > 0 for r in records)} items with unresolved "
          f"claims ({sum(r['unresolved'] for r in records)} clauses), "
          f"{sum(r['claims'] == '' for r in records)} with no claims.")


if __name__ == "__main__":
    main()
