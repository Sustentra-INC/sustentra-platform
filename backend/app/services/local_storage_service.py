from __future__ import annotations

import hashlib
import re
import unicodedata
from pathlib import Path

from backend.app.services import page_cache

_SAFE_COMPONENT_RE = re.compile(r"[^A-Za-z0-9._-]+")
_DISK_NAME_BYTES = 255  # what a file system takes for one name
# A file name keeps letters, digits and marks of every script, and ``.``, ``_``, ``-``; all else is ``_``.
_REPLACED = "\0"


def name_characters(name: str) -> str:
    """``name`` in the characters a file is stored and shown under. Invisible formatting characters (those that turn
    the reading direction among them) are dropped; a run of anything else not kept is one ``_``."""

    text = unicodedata.normalize("NFC", name)
    kept = "".join(
        ch if ch in "._-" or unicodedata.category(ch)[0] in "LMN" else _REPLACED
        for ch in text if unicodedata.category(ch) != "Cf"
    )
    return re.sub(_REPLACED + "+", "_", kept)


def disk_name(name: str, limit: int = _DISK_NAME_BYTES) -> str:
    """The name a file is kept under on disk: its own while it fits ``limit`` bytes, else its start, a digest of the
    whole name and its extension. The name shown and the storage URI keep the whole of it."""

    raw = name.encode("utf-8", "surrogatepass")
    if len(raw) <= limit:
        return name
    suffix = Path(name).suffix
    tail = "-" + hashlib.sha256(raw).hexdigest()[:12] + (suffix if len(suffix.encode("utf-8")) <= 16 else "")
    return raw[: limit - len(tail.encode("utf-8"))].decode("utf-8", "ignore") + tail


class LocalStorageService:
    """Stores uploaded files under local runtime storage (PR10)."""

    def __init__(self, storage_root: str | Path = "local-data/uploads"):
        root_input = Path(storage_root)
        self._storage_root = root_input.resolve()
        if root_input.is_absolute():
            self._storage_uri_prefix = Path(root_input.name)
        else:
            self._storage_uri_prefix = root_input

    @property
    def storage_root(self) -> Path:
        return self._storage_root

    @property
    def storage_uri_prefix(self) -> Path:
        return self._storage_uri_prefix

    def save_upload(
        self,
        *,
        file_name: str,
        content: bytes,
        engagement_id: str,
        evidence_id: str,
        document_id: str,
        owner: str | None = None,
        kind: str = "document",
    ) -> dict:
        """Store an upload at ``[<owner>/]<engagement>/<evidence>/<document>/<file>``.

        ``owner`` (the org id, SEC-001) keeps each organization's files in its own
        folder, so engagement ids chosen by different orgs never share a path.
        """
        if not isinstance(content, (bytes, bytearray)):
            raise ValueError("content must be bytes.")
        raw_bytes = bytes(content)
        if not raw_bytes:
            raise ValueError("Upload content cannot be empty.")

        safe_file_name = self._sanitize_file_name(file_name)
        safe_engagement_id = self._sanitize_component(engagement_id, "engagement_id")
        safe_evidence_id = self._sanitize_component(evidence_id, "evidence_id")
        safe_document_id = self._sanitize_component(document_id, "document_id")
        owner_dir = Path(self._sanitize_component(owner, "owner")) if owner else Path()

        relative_suffix = (
            owner_dir
            / safe_engagement_id
            / safe_evidence_id
            / safe_document_id
            / safe_file_name
        )

        target_path = self._safe_target_path(relative_suffix)
        final_file_name = safe_file_name

        if target_path.exists():
            stem = Path(safe_file_name).stem
            suffix = Path(safe_file_name).suffix
            counter = 1
            while target_path.exists():
                final_file_name = f"{stem}_{counter}{suffix}"
                relative_suffix = (
                    owner_dir
                    / safe_engagement_id
                    / safe_evidence_id
                    / safe_document_id
                    / final_file_name
                )
                target_path = self._safe_target_path(relative_suffix)
                counter += 1

        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_bytes(raw_bytes)

        storage_uri = (self._storage_uri_prefix / relative_suffix).as_posix()
        return {
            "storage_uri": storage_uri,
            "stored_file_name": final_file_name,
            "size_bytes": len(raw_bytes),
        }

    def delete_upload(self, storage_uri: str) -> None:
        """Remove a stored file (cleanup of bytes whose record was never written); a missing file is fine."""

        path = self.resolve_storage_uri(storage_uri)
        page_cache.forget_file(path)  # the pages drawn from it for the source pane go with it
        path.unlink(missing_ok=True)

    def resolve_storage_uri(self, storage_uri: str) -> Path:
        if not isinstance(storage_uri, str) or not storage_uri.strip():
            raise ValueError("storage_uri must be a non-empty string.")

        uri_path = Path(storage_uri)
        if uri_path.is_absolute():
            raise ValueError("storage_uri must be a relative path.")

        uri_parts = uri_path.parts
        prefix_parts = self._storage_uri_prefix.parts
        if len(uri_parts) >= len(prefix_parts) and tuple(uri_parts[: len(prefix_parts)]) == prefix_parts:
            suffix_parts = uri_parts[len(prefix_parts) :]
        else:
            suffix_parts = uri_parts

        if suffix_parts:
            suffix_parts = (*suffix_parts[:-1], disk_name(suffix_parts[-1]))
        candidate = self._storage_root.joinpath(*suffix_parts).resolve()
        if not self._is_within_root(candidate):
            raise ValueError("storage_uri resolves outside of storage root.")
        return candidate

    def is_owned_by(self, storage_uri: str, owner: str) -> bool:
        """True when ``storage_uri`` resolves inside ``owner``'s folder (SEC-001)."""

        try:
            path = self.resolve_storage_uri(storage_uri)
            owner_root = self._storage_root.joinpath(self._sanitize_component(owner, "owner")).resolve()
            path.relative_to(owner_root)
        except ValueError:
            return False
        return True

    def is_in_engagement(self, storage_uri: str, owner: str, engagement_id: str) -> bool:
        """True when ``storage_uri`` resolves inside ``owner``'s folder for this engagement: the
        ``<owner>/<engagement>/`` part of the path every upload is stored under."""

        try:
            path = self.resolve_storage_uri(storage_uri)
            folder = self._storage_root.joinpath(
                self._sanitize_component(owner, "owner"), self._sanitize_component(engagement_id, "engagement_id")
            ).resolve()
            path.relative_to(folder)
        except ValueError:
            return False
        return True

    def exists(self, storage_uri: str) -> bool:
        try:
            path = self.resolve_storage_uri(storage_uri)
        except ValueError:
            return False
        return path.exists() and path.is_file()

    def _safe_target_path(self, relative_suffix: Path) -> Path:
        target = self._storage_root.joinpath(relative_suffix.with_name(disk_name(relative_suffix.name))).resolve()
        if not self._is_within_root(target):
            raise ValueError("Resolved upload path escapes storage root.")
        return target

    def _is_within_root(self, path: Path) -> bool:
        try:
            path.relative_to(self._storage_root)
            return True
        except ValueError:
            return False

    @staticmethod
    def _sanitize_component(value: str, field_name: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field_name} is required.")
        sanitized = _SAFE_COMPONENT_RE.sub("_", value.strip())
        sanitized = sanitized.strip("._")
        if not sanitized:
            raise ValueError(f"{field_name} contains no safe characters.")
        return sanitized

    @staticmethod
    def _sanitize_file_name(file_name: str) -> str:
        if not isinstance(file_name, str) or not file_name.strip():
            raise ValueError("file_name is required.")

        basename = name_characters(file_name.strip().replace("\\", "/").split("/")[-1])
        if not basename or basename in {".", ".."}:
            raise ValueError("file_name is invalid after sanitization.")
        return basename
