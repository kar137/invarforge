#!/usr/bin/env python3
"""Check that the sync scenarios use only cases task/prompt.md settles, and the cases each needs.

usage: check_scenarios.py [--spec SPEC] [--scenarios DIR]   (defaults: next to this file)

Every scenario body is merged by task/tests/oracle.py, which refuses an input the prompt does
not settle. On top of that, every value must be one the scenarios are allowed to send:
  - ids are positive integers named by `recipe_id`; no item has an `id` key;
  - no value is null or a boolean, and no catalog value is a list or an object;
  - an integer column gets an integer, one of the tested conversions `'25'`, `25.0` and
    `'twenty'` (non-numeric, so the item fails), or one of the fractions `49.5` and `12.5`,
    and a fraction only where the column holds an empty cell once the sync has applied;
  - a float column gets a number, `'0.97'`, or `'high'` (non-numeric, so the item fails); every
    recipe a sync appends carries a numeric popularity_score;
  - text values, catalog or not, are non-empty strings that read_csv reads back as written
    (no missing-value spellings, commas, quotes or line breaks);
  - every merged catalog has distinct popularity values.
Then each scenario must contain the cases its blocker compares (`REQUIRED`) and none that would
blur them (`FORBIDDEN`). Prints one line per scenario and `scenarios ok`, or the problems found
and exits 1.

Standard library only.
"""
import argparse
import csv
import io
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE.parent))
import battery  # noqa: E402
import oracle  # noqa: E402

INT_TEXT = ("25", "twenty")
INT_FLOAT = (25.0,)
INT_FRACTIONS = (49.5, 12.5)
FLOAT_TEXT = ("0.97", "high")


class Case:
    """Classifies the items of one scenario, applying them in order to the merged catalog."""

    def __init__(self, spec, problems, name):
        self.kinds = spec["kinds"]
        self.mapped_absent = range(spec["mapped_absent"][0], spec["mapped_absent"][1] + 1)
        self.problems, self.name = problems, name
        self.seen = set()

    def problem(self, where, what):
        self.problems.append(f"{self.name} {where}: {what}")

    def values(self, where, item):
        for key, value in item.items():
            kind = self.kinds.get(key)
            if isinstance(value, (bool, list, dict)):
                bad = f"is a {type(value).__name__}"
            elif key == oracle.ID_ALIAS:
                bad = "names the recipe by `id`, which the prompt does not settle"
            elif key == oracle.ID_COLUMN:
                bad = None if type(value) is int and value > 0 else "is not a positive integer"
            elif value is None:
                bad = "is null"
            elif kind == "int":
                tested = (value in INT_TEXT if isinstance(value, str) else type(value) is int or value in INT_FLOAT)
                bad = None if tested or value in INT_FRACTIONS else "is not an integer, a tested conversion or fraction"
            elif kind == "float":
                tested = value in FLOAT_TEXT if isinstance(value, str) else type(value) in (int, float)
                bad = None if tested else "is not a number or a tested conversion"
            elif isinstance(value, str):
                unread = value in oracle.MISSING_TEXT or oracle.QUOTED_CHARS & set(value)
                bad = "does not read back as written" if unread else None
            else:
                bad = "is not text" if kind == "text" else None
            if bad:
                self.problem(where, f"{key} {value!r} {bad}")

    def apply(self, catalog, sync_no, items):
        """Apply one sync's items to `catalog`, recording each case they exercise; return the
        sync's (items_processed, items_failed)."""
        before = set(catalog.row_of)
        appended, edited = set(), {}
        processed = failed = 0
        for n, item in enumerate(items):
            where = f"sync {sync_no} item {n + 1}"
            self.values(where, item)
            try:
                rid = oracle.item_id(item)
                new = rid is not None and not catalog.has(rid)
                applied = oracle.apply_item(catalog, item)
            except oracle.UnsettledCase as e:
                self.problem(where, f"not settled by the prompt: {e}")
                continue
            processed += applied
            failed += not applied
            fields = {k for k in item if k != oracle.ID_COLUMN}
            unknown = {k for k in fields if k not in self.kinds}
            if rid is None:
                self.seen.add("id-less")
            if not applied:
                if "twenty" in item.values() and fields - {"cook_time"} - unknown:
                    self.seen.add("twenty")
                if item.get("popularity_score") == "high" and new:
                    self.seen.add("high")
                continue
            if new:
                if not isinstance(item.get("popularity_score"), (int, float)):
                    self.problem(where, "an appended recipe has no numeric popularity_score")
                self.seen.add("append-mapped" if rid in self.mapped_absent else "append-unmapped")
                if not {"cook_time", "difficulty"} & set(item):
                    self.seen.add("append-omitting")
                if any(kind == "int" and key not in item for key, kind in self.kinds.items()):
                    self.seen.add("append-omitting-int")
                if "calories_per_serving" in unknown:
                    self.seen.add("unknown-new")
                appended.add(rid)
                continue
            if rid in appended:
                self.seen.add("append-then-edit")
            if "calories_per_serving" in unknown and rid in before:
                self.seen.add("unknown-existing")
            for key in fields - unknown:
                value = item[key]
                if self.kinds[key] == "int" and value in INT_FRACTIONS:
                    cells = [r[catalog.col[key]] for r in catalog.rows]
                    self.seen.add("fraction-after-empty" if "" in cells else "fraction-before-empty")
                elif value in ("25", "0.97") or (value in INT_FLOAT and type(value) is float):
                    self.seen.add(f"convert {value!r}")
                elif rid in before:
                    self.seen.add(f"typed {key}")
                if (rid, key) in edited:
                    self.seen.add("duplicate")
                edited[rid, key] = value
        unsettled = oracle.fractional_int_columns(catalog)
        if unsettled:
            self.problem(f"sync {sync_no}", f"a fraction in integer columns that hold no empty cell: {unsettled}")
        return processed, failed

    def distinct_popularity(self, catalog, sync_no):
        values = [r[catalog.col["popularity_score"]] for r in catalog.rows]
        if len(set(values)) != len(values):
            self.problem(f"after sync {sync_no}", "two recipes share a popularity_score")


FRACTIONS = {"fraction-before-empty", "fraction-after-empty"}
REQUIRED = {
    "B1": {"typed popularity_score", "typed cook_time", "typed cuisine", "typed difficulty"},
    "B3": {"append-unmapped", "append-mapped", "append-omitting"},
    "B4": {"append-then-edit", "duplicate", "convert '25'", "convert 25.0", "convert '0.97'", "unknown-new",
           "unknown-existing"},
    "B5": {"id-less", "twenty", "high"},
    "B6": {"typed popularity_score", "typed cook_time", "typed cuisine", "typed difficulty", "append-unmapped",
           "append-mapped", "append-omitting", "append-then-edit", "duplicate", "convert '25'", "convert 25.0",
           "convert '0.97'", "unknown-new", "unknown-existing", "id-less", "twenty", "high"},
    "B7": {"append-omitting-int", "fraction-before-empty", "fraction-after-empty"},
}
# Cases a scenario must not contain, so its blocker isolates what it compares. Only B7 sends
# fractions to an integer column.
FORBIDDEN = {
    "B1": {"append-unmapped", "append-mapped", "id-less", "twenty", "high", "unknown-new", "unknown-existing",
           "convert '25'", "convert 25.0", "convert '0.97'"} | FRACTIONS,
    "B2": FRACTIONS,
    "B3": {"typed popularity_score", "typed cook_time", "typed cuisine", "typed difficulty", "id-less"} | FRACTIONS,
    "B4": FRACTIONS,
    "B5": FRACTIONS,
    "B6": FRACTIONS,
    "B7": {"id-less", "twenty", "high", "unknown-new", "unknown-existing", "convert '25'", "convert 25.0",
           "convert '0.97'", "append-mapped"},
}


def check_scenario(name, sc, spec, start_text, problems):
    case = Case(spec, problems, name)
    catalog = oracle.Catalog.parse(start_text, spec["kinds"])
    counts = []
    for n, body in enumerate(sc["syncs"], 1):
        if set(body) != {"recipes"} or not body["recipes"] or not all(isinstance(i, dict) for i in body["recipes"]):
            case.problem(f"sync {n}", "is not {\"recipes\": [item, ...]} with at least one item")
            continue
        counts.append(case.apply(catalog, n, body["recipes"]))
        case.distinct_popularity(catalog, n)
    if sc["checkpoints"] != sorted(set(sc["checkpoints"])) or sc["checkpoints"][-1] != len(sc["syncs"]):
        case.problem("checkpoints", f"{sc['checkpoints']} must rise to the last sync ({len(sc['syncs'])})")
    missing = REQUIRED.get(name, set()) - case.seen
    if missing:
        case.problem("cases", f"missing {sorted(missing)}")
    extra = FORBIDDEN.get(name, set()) & case.seen
    if extra:
        case.problem("cases", f"must not contain {sorted(extra)}")
    return counts, case.seen


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", default=str(HERE / "world_spec.json"))
    ap.add_argument("--scenarios", default=str(HERE / "scenarios"))
    args = ap.parse_args()
    spec = json.loads(Path(args.spec).read_text())
    scenarios = {p.stem: json.loads(p.read_text()) for p in sorted(Path(args.scenarios).glob("B*.json"))}
    start_text = startup_catalog(spec)
    problems = []
    if sorted(scenarios) != sorted(f"B{i}" for i in range(1, 8)):
        problems.append(f"expected B1-B7, found {sorted(scenarios)}")
    report = {}
    for name, sc in scenarios.items():
        report[name] = check_scenario(name, sc, spec, start_text, problems)
    b1, b2, b4, b5, b6 = (scenarios.get(n, {}) for n in ("B1", "B2", "B4", "B5", "B6"))
    if b2.get("syncs") != b1.get("syncs") or b2.get("checkpoints") != [1]:
        problems.append("B2 must replay B1's syncs with one checkpoint")
    for name in ("B1", "B3", "B4", "B5", "B7"):
        if len(scenarios.get(name, {}).get("syncs", [])) != 1:
            problems.append(f"{name} must be one sync")
    if report.get("B4") and report["B4"][0] != [(len(b4["syncs"][0]["recipes"]), 0)]:
        problems.append(f"every B4 item must apply: expected counts {report['B4'][0]}")
    if report.get("B7") and report["B7"][0] != [(len(scenarios["B7"]["syncs"][0]["recipes"]), 0)]:
        problems.append(f"every B7 item must apply: expected counts {report['B7'][0]}")
    if report.get("B5") and report["B5"][0] != [(1, 3)]:
        problems.append(f"B5 must process 1 item and fail 3, not {report['B5'][0]}")
    b6_shape = (len(b6.get("syncs", [])), b6.get("checkpoints"), b6.get("seed"))
    if b6_shape != (25, [5, 10, 15, 20, 25], spec["seeds"]["b6"]):
        problems.append("B6 must be 25 syncs from the spec's B6 seed, compared after syncs 5, 10, 15, 20 and 25")
    untouched = {battery.EXCLUDE[-1], battery.SIMILAR_TO["neighbour"]}
    for name, sc in scenarios.items():
        touched = {i.get(oracle.ID_COLUMN) for body in sc["syncs"] for i in body["recipes"]}
        if touched & untouched:
            problems.append(f"{name} edits {sorted(touched & untouched)}, which the battery needs untouched")
    if problems:
        print("\n".join(problems))
        print(f"{len(problems)} problems")
        return 1
    for name, (counts, seen) in report.items():
        print(f"{name}: {len(scenarios[name]['syncs'])} syncs, counts {counts[:3]}{' ...' if len(counts) > 3 else ''}, "
              f"{len(seen)} cases")
    print("scenarios ok")
    return 0


def startup_catalog(spec):
    """The startup catalog's ids and popularity values, as a catalog text, from the spec alone.

    The checks need which ids exist and which popularity values are taken. Integer columns hold
    0, so the startup catalog has no empty integer cell (as the world's has none); the other
    cells are left empty, which the oracle treats like any other text.
    """
    lo, hi = spec["catalog"]
    columns = spec["columns"]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(columns)
    p = spec["values"]["popularity"]
    for k, rid in enumerate(range(lo, hi + 1)):
        row = {c: "0" if spec["kinds"][c] == "int" else "" for c in columns}
        row["recipe_id"] = str(rid)
        row["popularity_score"] = repr(round(p["start"] + p["step"] * k, 4))
        w.writerow([row[c] for c in columns])
    return buf.getvalue()


if __name__ == "__main__":
    sys.exit(main())
