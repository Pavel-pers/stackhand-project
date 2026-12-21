"""Live runtime file-boundary primitives for installation isolation and history reading.

Provides pre-start file boundary snapshots (POSIX ``dev/inode``, byte size, SHA-256 content
digest), observed source files, first-record evidence records, and strict post-boundary byte
extraction shared by ``_context``, ``observations``, ``history``, ``lifecycle``, and ``probe``.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any, Literal

EvidenceRecordKind = Literal["periodic", "event", "coverage_open"]


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class FileBoundary:
    """Pre-start or observed metadata boundary for one JSONL file or rotated archive."""

    path: str
    exists: bool
    size_bytes: int = 0
    inode: int | None = None
    dev: int | None = None
    mtime_epoch: float | None = None
    content_sha256: str | None = None
    is_archive: bool = False

    def __post_init__(self) -> None:
        if not self.exists:
            if self.size_bytes != 0:
                raise ValueError("Для отсутствующего файла граница size_bytes должна быть равна 0.")
        elif self.size_bytes < 0:
            raise ValueError("Размер файла size_bytes не может быть отрицательным.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "exists": self.exists,
            "size_bytes": self.size_bytes,
            "inode": self.inode,
            "dev": self.dev,
            "mtime_epoch": self.mtime_epoch,
            "content_sha256": self.content_sha256,
            "is_archive": self.is_archive,
        }


@dataclass(frozen=True)
class SourceFileBoundaries:
    """Pre-start boundary snapshot for one logical ``src`` (active file + existing archives)."""

    src: str
    active_path: str
    active: FileBoundary
    archives: tuple[FileBoundary, ...] = ()

    def all_existing(self) -> tuple[FileBoundary, ...]:
        items: list[FileBoundary] = []
        if self.active.exists:
            items.append(self.active)
        items.extend(arch for arch in self.archives if arch.exists)
        return tuple(items)

    def to_dict(self) -> dict[str, Any]:
        return {
            "src": self.src,
            "active_path": self.active_path,
            "active": self.active.to_dict(),
            "archives": [arch.to_dict() for arch in self.archives],
        }


@dataclass(frozen=True)
class ObservedSourceFile:
    """Observed state and raw bytes of one active or archived JSONL file after ``apply``."""

    boundary: FileBoundary
    content: bytes


@dataclass(frozen=True)
class FirstRecordEvidence:
    """Verified first valid record of the current installation beyond the pre-start file boundary."""

    requirement_id: str
    profile: str
    src: str
    kind: str
    v: str
    observed: str
    new_write: bool
    record_kind: EvidenceRecordKind
    confirmed_mono_s: float
    file_path: str
    byte_offset: int
    raw_record: dict[str, Any]
    site: str | None = None
    target: str | None = None
    input: str | None = None

    def to_receipt_record(self) -> dict[str, Any]:
        """Serialize strictly to the toolkit-lifecycle receipt ``records`` entry format."""
        entry: dict[str, Any] = {
            "profile": self.profile,
            "src": self.src,
            "kind": self.kind,
            "v": self.v,
            "observed": self.observed,
            "new_write": self.new_write,
        }
        if self.site is not None:
            entry["site"] = self.site
        if self.target is not None:
            entry["target"] = self.target
        if self.input is not None:
            entry["input"] = self.input
        return entry

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.to_receipt_record(),
            "requirement_id": self.requirement_id,
            "record_kind": self.record_kind,
            "confirmed_mono_s": round(self.confirmed_mono_s, 6),
            "file_path": self.file_path,
            "byte_offset": self.byte_offset,
            "raw_record": self.raw_record,
        }


def extract_new_bytes_beyond_boundary(
    current: ObservedSourceFile,
    pre_source: SourceFileBoundaries | None,
) -> tuple[bytes, int]:
    """Return ``(new_bytes, base_byte_offset)`` written strictly after ``pre_source`` boundaries.

    Rejects:
    - Old bytes at or before a pre-existing file's ``size_bytes``;
    - Renamed/rotated old archives matching any pre-existing file/archive by POSIX ``(dev, inode)``
      or exact pre-start ``content_sha256`` (SFTP-only fallback).
    """
    raw = current.content
    if not current.boundary.exists or not raw:
        return b"", 0

    if pre_source is None:
        return raw, 0

    known_pre = pre_source.all_existing()
    if not known_pre:
        return raw, 0

    cur_dev = current.boundary.dev
    cur_ino = current.boundary.inode

    # 1. Exact POSIX (dev, inode) match against any pre-existing active file or archive
    if cur_dev is not None and cur_ino is not None:
        for pre in known_pre:
            if pre.dev == cur_dev and pre.inode == cur_ino:
                if len(raw) <= pre.size_bytes:
                    return b"", pre.size_bytes
                if pre.content_sha256 is not None:
                    if _sha256_bytes(raw[: pre.size_bytes]) == pre.content_sha256:
                        return raw[pre.size_bytes :], pre.size_bytes
                    # File was rewritten in place on the same inode: still reject if identical to any pre file
                    cur_sha = _sha256_bytes(raw)
                    if any(p.content_sha256 == cur_sha and p.size_bytes == len(raw) for p in known_pre):
                        return b"", 0
                    if current.boundary.is_archive:
                        return b"", 0
                    return raw, 0
                return raw[pre.size_bytes :], pre.size_bytes

    # 2. Content/prefix identity check (catches renamed/copied old archives even without inodes)
    cur_sha = _sha256_bytes(raw)
    for pre in known_pre:
        if pre.content_sha256 is None or pre.size_bytes <= 0:
            continue
        if len(raw) == pre.size_bytes and cur_sha == pre.content_sha256:
            # Exact unchanged pre-existing file or renamed old archive -> 0 new bytes
            return b"", pre.size_bytes
        if len(raw) > pre.size_bytes and _sha256_bytes(raw[: pre.size_bytes]) == pre.content_sha256:
            # Same prefix as a pre-existing file (appended in SFTP-only mode or copied+appended)
            return raw[pre.size_bytes :], pre.size_bytes

    # 3. Same path in SFTP-only mode (no inode and no sha256)
    if cur_ino is None:
        for pre in known_pre:
            if pre.path == current.boundary.path and pre.content_sha256 is None:
                if len(raw) <= pre.size_bytes:
                    return b"", pre.size_bytes
                return raw[pre.size_bytes :], pre.size_bytes

    # Brand-new file created by the new logger instance
    return raw, 0


__all__ = [
    "EvidenceRecordKind",
    "FileBoundary",
    "FirstRecordEvidence",
    "ObservedSourceFile",
    "SourceFileBoundaries",
    "extract_new_bytes_beyond_boundary",
]
