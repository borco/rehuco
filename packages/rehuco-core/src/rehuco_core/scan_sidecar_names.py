"""What a record's scan sidecar is called, and whose a file so named is ([[reference-images#scan-sidecar]], #323).

Apart from :mod:`rehuco_core.scan_sidecar`, which reads and writes the file, because the content walk asks these too and
the sidecar's own rows are keyed by what that walk finds.
"""

from pathlib import Path

from .constants import SCAN_JOURNAL_SUFFIX, SCAN_SIDECAR_SUFFIX


def scan_sidecar_path(record: Path) -> Path:
    """Where a record's scan sidecar sits.

    :param record: the ``.rehu``.
    :returns: ``<stem>.rehuimg`` beside it.
    """
    return record.with_name(f"{record.stem}{SCAN_SIDECAR_SUFFIX}")


def scan_sidecar_owner(filename: str) -> str | None:
    """Whose scan sidecar a file is, or whose sidecar's journal, by its name alone.

    :param filename: a file name.
    :returns: the record stem it belongs to, or ``None`` when it is neither.
    """
    lowered = filename.lower()
    for suffix in (SCAN_SIDECAR_SUFFIX, SCAN_JOURNAL_SUFFIX):
        if lowered.endswith(suffix):
            return filename[: -len(suffix)] or None
    return None


def is_scan_sidecar_name(filename: str) -> bool:
    """Whether a file is a scan sidecar or its journal -- what scans, checksums and listings never take for content.

    :param filename: a file name.
    :returns: whether it is named as one.
    """
    return scan_sidecar_owner(filename) is not None
