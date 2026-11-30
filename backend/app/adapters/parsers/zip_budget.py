"""Size budgets for zip-based Office files (.docx, .xlsx), checked before any part is read.

A zip bomb is small on disk and huge once inflated: one deflated part can shrink a
thousand-fold, and a parser that loads every part whole can be sent past the container's
memory by an upload of a few hundred KiB. The sizes checked here are the central
directory's declared ``file_size``. ``zipfile`` stops reading a part at its declared size,
so a header that understates a part cannot be used to slip past the check; it only
truncates the part and fails its CRC.

Nothing is read or inflated by these checks.
"""

from __future__ import annotations

import zipfile
from collections.abc import Callable

MAX_ARCHIVE_ENTRIES = 5_000


class ArchiveTooLarge(ValueError):
    """The archive would inflate past the budget, so it is refused unread."""


def check_budget(
    archive: zipfile.ZipFile,
    *,
    max_part_bytes: int,
    max_total_bytes: int,
    counted: Callable[[str], bool],
    max_parts: int | None = None,
) -> None:
    """Refuse the archive when too many entries exist, a counted part is over ``max_part_bytes``,
    the counted parts together are over ``max_total_bytes`` or (with ``max_parts``) more than
    that many parts are counted. ``counted`` says which parts the reader will inflate."""

    infos = archive.infolist()
    if len(infos) > MAX_ARCHIVE_ENTRIES:
        raise ArchiveTooLarge("The file holds too many parts to read.")
    total = 0
    parts = 0
    for info in infos:
        if not counted(info.filename):
            continue
        parts += 1
        if info.file_size > max_part_bytes:
            raise ArchiveTooLarge("A part of the file is too large to read.")
        total += info.file_size
        if total > max_total_bytes:
            raise ArchiveTooLarge("The file is too large to read once unpacked.")
    if max_parts is not None and parts > max_parts:
        raise ArchiveTooLarge("The file holds too many parts to read.")


def read_bounded(archive: zipfile.ZipFile, info: zipfile.ZipInfo, limit: int) -> bytes:
    """One part's bytes, never more than ``limit`` of them (a second line of defence)."""

    with archive.open(info) as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise ArchiveTooLarge("A part of the file is too large to read.")
    return data
