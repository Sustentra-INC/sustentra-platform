"""Merge the per-shard `.test_durations` files (CI artifacts) into one JSON on stdout.

Usage: python scripts/merge_test_durations.py <folder-with-downloaded-artifacts> > .test_durations
"""

import json
import sys
from pathlib import Path

merged: dict[str, float] = {}
for path in sorted(Path(sys.argv[1]).rglob(".test_durations")):
    merged.update(json.loads(path.read_text()))
print(json.dumps(dict(sorted(merged.items())), indent=2))
