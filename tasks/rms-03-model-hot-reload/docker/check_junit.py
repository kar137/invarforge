#!/usr/bin/env python3
"""Summarise a pytest JUnit XML file and fail on any failure or error (and, with --no-skips, any skip).

usage: check_junit.py FILE [--no-skips]
Exit 0 when the file holds at least one test and none failed or errored (or was skipped, with
--no-skips); exit 1 otherwise, including when the file is missing or unreadable.
"""
import argparse
import sys
import xml.etree.ElementTree as ET


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--no-skips", action="store_true")
    args = ap.parse_args()

    try:
        root = ET.parse(args.file).getroot()
    except (OSError, ET.ParseError) as e:
        print(f"junit: cannot read {args.file}: {type(e).__name__}", file=sys.stderr)
        return 1

    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    for s in suites:
        for k in totals:
            totals[k] += int(s.get(k, 0))
    print("junit: " + " ".join(f"{k}={v}" for k, v in totals.items()) + f" ({args.file})")

    bad = []
    if totals["tests"] == 0:
        bad.append("no tests ran")
    if totals["failures"] or totals["errors"]:
        bad.append("failures or errors")
    if args.no_skips and totals["skipped"]:
        bad.append("skipped tests")
        for case in root.iter("testcase"):
            sk = case.find("skipped")
            if sk is not None:
                print(f"  skipped: {case.get('classname')}::{case.get('name')}: {sk.get('message', '')}")
    if bad:
        print("junit: FAIL (" + ", ".join(bad) + ")", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
