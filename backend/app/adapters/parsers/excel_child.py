"""Child process for ``excel_parser.run_isolated``: reads one workbook under a hard memory limit.

``python -m backend.app.adapters.parsers.excel_child <path> <document_id> <run_id> <memory_bytes>`` prints the
parser output as JSON on stdout. The limit is set before openpyxl is imported. A ``MemoryError`` (or a kill by
the OS, or the parent's timeout) means no output and a non-zero exit, which the parent reports as too large.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def _limit_memory(limit: int) -> None:
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    except (ImportError, ValueError, OSError):
        pass  # not enforced on this platform (macOS): the parent's timeout still applies


def main(argv: list[str]) -> int:
    path, document_id, run_id, limit = argv[1], argv[2], argv[3], int(argv[4])
    _limit_memory(limit)
    from backend.app.adapters.parsers.excel_parser import ExcelParser

    try:
        output = ExcelParser().parse_in_process(Path(path), document_id, run_id, checked=True)
    except MemoryError:
        return 3
    except Exception as exc:  # noqa: BLE001 - what the in-process reader would have raised: a failed read
        output = ExcelParser()._failed(document_id, run_id, "workbook_load_failed",
                                       f"Could not open workbook: {type(exc).__name__}.")
    sys.stdout.write(json.dumps(output))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv))
