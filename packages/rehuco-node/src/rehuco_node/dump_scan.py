"""Print what a scan stored of a resource's images, as JSON, for reading by eye ([[reference-images#scan-sidecar]],
#323).

::

    uv run rehuco-dump-scan RESOURCE.rehu
    uv run rehuco-dump-scan RESOURCE.rehuimg

The header, then a row per image: its key, its size, its XXH3 or why it could not be read, its working image as its size
only, and the steps that ran on it, by version. Last the listing: the images in browse order, each with the archive that
holds it. The file is only read.

Exit status: 0 printed, 1 there is no scan or it could not be read, 2 a bad command line.
"""

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Final

from rehuco_core import REHU_SUFFIX, SCAN_SIDECAR_SUFFIX, ScanSidecarError, scan_dump, scan_sidecar_path

EXIT_OK: Final = 0
EXIT_FAILED: Final = 1


def main(argv: list[str] | None = None) -> int:
    """Print the scan the command line names.

    :param argv: command-line arguments; ``None`` reads them from ``sys.argv``.
    :returns: the exit status, see the module's docstring.
    """
    parser = argparse.ArgumentParser(
        prog="rehuco-dump-scan", description="Print what a scan stored of a resource's images, as JSON."
    )
    parser.add_argument("path", metavar="PATH", type=Path, help="a .rehu record, or the .rehuimg beside it")
    path: Path = parser.parse_args(argv).path
    if path.suffix.lower() == REHU_SUFFIX:
        path = scan_sidecar_path(path)
    elif path.suffix.lower() != SCAN_SIDECAR_SUFFIX:
        parser.error(f"{path}: neither a {REHU_SUFFIX} record nor a {SCAN_SIDECAR_SUFFIX} file")
    try:
        text = json.dumps(scan_dump(path), indent=2, ensure_ascii=False)
    except (ScanSidecarError, sqlite3.Error, OSError) as error:
        print(f"{path} could not be read: {error}", file=sys.stderr, flush=True)
        return EXIT_FAILED
    # bytes, so an image's name survives a piped stream's code page on Windows
    sys.stdout.buffer.write(f"{text}\n".encode())
    sys.stdout.buffer.flush()
    return EXIT_OK


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
