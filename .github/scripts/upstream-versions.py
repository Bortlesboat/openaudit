"""Prints a Markdown table of the pinned upstream eval packages that have a newer release on PyPI.

Prints nothing when all are up to date. Seed eval versions pin these packages, so a new release
means a new eval version, made by hand (ADD_AN_EVAL.md).
"""

import json
import re
import tomllib
import urllib.request

PACKAGES = ["inspect-evals", "inspect-petri", "petri-bloom"]

with open("apps/runner/pyproject.toml", "rb") as f:
    deps = tomllib.load(f)["project"]["dependencies"]

rows = []
for name in PACKAGES:
    pins = [m.group(1) for d in deps if (m := re.match(rf"{name}(?:\[[^\]]*\])?==([^;\s]+)", d))]
    if not pins:
        raise SystemExit(f"No exact pin for {name} in apps/runner/pyproject.toml")
    with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/json", timeout=30) as r:
        latest = json.load(r)["info"]["version"]
    if latest != pins[0]:
        rows.append(f"| {name} | {pins[0]} | {latest} | https://pypi.org/project/{name}/{latest}/ |")

if rows:
    print("Newer releases of the eval packages that seed eval versions pin:\n")
    print("| Package | Pinned | Latest | PyPI |\n| --- | --- | --- | --- |")
    print("\n".join(rows))
