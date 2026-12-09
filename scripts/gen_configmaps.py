"""Regenerate k8s ConfigMaps from config/*.yaml so the cluster uses the same rules as the tests.

Usage: python scripts/gen_configmaps.py          (writes k8s/verdict-configmap.yaml)
       python scripts/gen_configmaps.py --check  (exit 1 if the file is out of date; used in CI)
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGETS = {
    "verdict-config": ("config/verdict.yaml", "verdict.yaml", "k8s/config/verdict-configmap.yaml"),
    "budgets-config": ("config/budgets.yaml", "budgets.yaml", "k8s/config/budgets-configmap.yaml"),
    "tools-config": ("config/tools.yaml", "tools.yaml", "k8s/config/tools-configmap.yaml"),
}


def render(name: str, src: str, key: str) -> str:
    body = (ROOT / src).read_text(encoding="utf-8")
    indented = "".join(f"    {line}\n" if line.strip() else "\n" for line in body.splitlines())
    return (
        f"# Generated from {src} by scripts/gen_configmaps.py. Do not edit by hand.\n"
        "apiVersion: v1\nkind: ConfigMap\nmetadata:\n"
        f"  name: {name}\n  namespace: idea-validator\n"
        f"data:\n  {key}: |\n{indented}"
    )


def main() -> int:
    check = "--check" in sys.argv
    stale = []
    for name, (src, key, out) in TARGETS.items():
        text = render(name, src, key)
        path = ROOT / out
        if check:
            if not path.exists() or path.read_text(encoding="utf-8") != text:
                stale.append(out)
        else:
            path.write_text(text, encoding="utf-8")
    if stale:
        print("Out of date, run scripts/gen_configmaps.py:", ", ".join(stale))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
