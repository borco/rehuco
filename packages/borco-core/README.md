# borco-core

[![PyPI](https://img.shields.io/pypi/v/borco-core)](https://pypi.org/project/borco-core/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](https://github.com/borco/rehuco/blob/master/LICENSE)
[![Python versions](https://img.shields.io/pypi/pyversions/borco-core)](https://pypi.org/project/borco-core/)

*Generic, reusable Python classes with no GUI dependencies.*

[View on PyPI](https://pypi.org/project/borco-core/) · [View on GitHub](https://github.com/borco/rehuco)

## Status

**Alpha.** In daily use by rehuco, but its API changes as rehuco needs it to. This package is **not
rehuco-specific** — it is a home for generic, reusable code. It is currently developed inside the
[rehuco](https://borco.github.io/rehuco/) monorepo and will later move to its own repository. If you use
`borco-core` from PyPI, this move will be handled automatically.

## What it is

`borco-core` holds small, general-purpose building blocks that carry **no GUI (PySide/Qt) dependency**, so they
are usable on headless servers and low-spec hardware. Qt-dependent counterparts live in `borco-pyside`.

Currently provides:

- **`borco_core.atomic_write`** — crash-safe file writes: a temporary sibling, flushed and `fsync`ed, then
  replaced atomically.
- **`borco_core.read_only_removal`** — `remove_file` and `remove_folder`, removing what is read-only (Windows'
  attribute) or sits in a read-only folder of the caller's own (POSIX), every mode given back when it still refuses.
- **`borco_core.retry_refused`** — trying again, a bounded number of times, a filesystem call Windows refuses while
  another process briefly holds the file.
- **`borco_core.logging`** — `LogScope`, nested scopes carried on log records; `LogLink` and `LogPin`, links and
  pins a record carries for a log view; and `SharedRotatingFileHandler`, a rotating log file several processes can
  append to.
- **`borco_core.shared_read`** — `shared_read_open`, reading a file without blocking its rename on Windows.
- **`borco_core.file_holders`** — which processes hold a file open (Windows Restart Manager).
- **`borco_core.folder_holders`** — which processes hold a folder or anything under it open, a shell standing in
  it among them (Windows, by walking every open handle).
- **`borco_core.process_control`** — bringing a process's window to the front, or ending the process
  (Windows).
- **`borco_core.path_presence`** — whether a remembered path is still there (*present*, *gone* or *offline*)
  without blocking on a switched-off network host.
- **`borco_core.text_search`** — searching text the way a person types it: case- and accent-insensitive,
  every word matched, `"quoted runs"` kept whole.
- **`borco_core.platforms`** — Windows registry, file association and shell context menus; Linux XDG
  desktop entries, MIME packages and icon-theme installation.

## Installation

```bash
pip install borco-core
```
