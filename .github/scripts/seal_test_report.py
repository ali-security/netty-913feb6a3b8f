#!/usr/bin/env python3
# Sealed build: summarise the surefire XML reports so the job log ends with the
# number of tests run/passed and every skipped test with its skip reason.
# JUnit assumptions without a message ("assumption is not true") are resolved to
# the assume*(...) condition in the test source that the skip's stack trace
# points at, and wrapped skips ("Not expected") to their "Caused by" message.
# Usage: seal_test_report.py [reports_root] [source_root]   (both default to ".")
import collections
import glob
import os
import re
import sys
import xml.etree.ElementTree as ET

REPORTS_ROOT = sys.argv[1] if len(sys.argv) > 1 else "."
SOURCE_ROOT = sys.argv[2] if len(sys.argv) > 2 else "."
GENERIC = re.compile(r"^(Assumption failed: )?(assumption is not (true|false)|Not expected)?$"
                     r"|assumption was not met due to:\s*$")
FRAME = re.compile(r"^\s*at (io\.netty\.[\w.$]+)\.[\w$<>]+\(([\w$]+\.java):(\d+)\)")
CAUSED = re.compile(r"^Caused by: [\w.$]+(?:: (.*))?$")

_source_cache = {}


def source_lines(fqcn, filename):
    pkg = fqcn.split("$")[0].rsplit(".", 1)[0].replace(".", "/")
    key = (pkg, filename)
    if key not in _source_cache:
        hits = glob.glob(os.path.join(SOURCE_ROOT, "*", "src", "*", "java", pkg, filename))
        lines = None
        if hits:
            with open(hits[0], encoding="utf-8", errors="replace") as fh:
                lines = fh.read().splitlines()
        _source_cache[key] = lines
    return _source_cache[key]


def condition_from_stack(stack):
    """The assume*/abort statement in the netty test source the skip was raised from."""
    for line in stack.splitlines():
        m = FRAME.match(line)
        if not m:
            continue
        fqcn, filename, lineno = m.group(1), m.group(2), int(m.group(3))
        lines = source_lines(fqcn, filename)
        if not lines or lineno > len(lines):
            return "%s:%d" % (filename, lineno)
        stmt = lines[lineno - 1].strip()
        i = lineno
        while stmt.count("(") > stmt.count(")") and i < len(lines) and i < lineno + 4:
            stmt += " " + lines[i].strip()
            i += 1
        return "%s at %s:%d" % (stmt, filename, lineno)
    return None


def skip_reason(elem):
    msg = " ".join((elem.get("message") or "").split())
    stack = elem.text or ""
    if msg.endswith(" is @Disabled"):
        return "@Disabled in upstream source without a reason text"
    assumej = msg.startswith("assumption was not met due to:")
    if msg and not GENERIC.search(msg) and not assumej:
        return msg
    cause = None
    for line in stack.splitlines():
        m = CAUSED.match(line.strip())
        if m and m.group(1):
            cause = m.group(1).strip()
    if cause:
        return "%s -> caused by: %s" % (msg or "aborted", cause)
    cond = condition_from_stack(stack)
    if cond:
        if assumej:
            return "%s -> from %s" % (msg, cond)
        return "unmet assumption: %s" % cond
    return msg or "no reason given"


totals = collections.Counter()
skipped = collections.defaultdict(lambda: collections.defaultdict(list))
modules = collections.Counter()
for path in glob.glob(os.path.join(REPORTS_ROOT, "**/target/surefire-reports/TEST-*.xml"), recursive=True):
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as exc:
        print("WARN cannot parse %s: %s" % (path, exc))
        continue
    module = os.path.relpath(path, REPORTS_ROOT).replace("\\", "/").split("/target/")[0]
    for case in root.iter("testcase"):
        totals["run"] += 1
        modules[module] += 1
        if case.find("failure") is not None:
            totals["failures"] += 1
        elif case.find("error") is not None:
            totals["errors"] += 1
        elif case.find("skipped") is not None:
            totals["skipped"] += 1
            reason = skip_reason(case.find("skipped"))[:260]
            cls = (case.get("classname") or "?").rsplit(".", 1)[-1]
            skipped[reason][cls].append(case.get("name") or "?")
        else:
            totals["passed"] += 1

print("=" * 72)
print("SEAL TEST REPORT (surefire XML)")
for module, n in sorted(modules.items()):
    print("  module %-30s tests: %d" % (module, n))
print("SKIPPED TESTS BY REASON (%d skipped, %d distinct reasons):" % (totals["skipped"], len(skipped)))
for reason, classes in sorted(skipped.items(), key=lambda kv: -sum(len(v) for v in kv[1].values())):
    names = "; ".join("%s(%d)" % (c, len(m)) for c, m in sorted(classes.items()))
    if len(names) > 200:
        names = names[:200] + "..."
    print("  [%d] %s | tests=%s" % (sum(len(m) for m in classes.values()), reason, names))
print("TOTAL: Tests run: %d, Passed: %d, Failures: %d, Errors: %d, Skipped: %d"
      % (totals["run"], totals["passed"], totals["failures"], totals["errors"], totals["skipped"]))
print("=" * 72)
