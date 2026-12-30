# rehuco-agent

[![PyPI](https://img.shields.io/pypi/v/rehuco-agent)](https://pypi.org/project/rehuco-agent/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](https://github.com/borco/rehuco/blob/master/LICENSE)
[![Python versions](https://img.shields.io/pypi/pyversions/rehuco-agent)](https://pypi.org/project/rehuco-agent/)

*PySide6 desktop GUI for [rehuco](https://borco.github.io/rehuco/): edit a resource's `.rehu`, browse the folders
that hold them, and play a tutorial's videos.*

[View on PyPI](https://pypi.org/project/rehuco-agent/) · [View on GitHub](https://github.com/borco/rehuco)

## Status

**Alpha.** In daily use on a real library: the editor, the catalog browser and the video player all work.
The file formats still change between releases, sometimes with no migration, so keep backups of anything you
point it at. The [release milestones](https://github.com/borco/rehuco/milestones) say what ships next.

## What it is

`rehuco-agent` is the desktop app of [rehuco](https://borco.github.io/rehuco/): an editor for the `.rehu`
sidecar that describes one resource, a browser over the folders that hold them, and a player for a tutorial's
videos. Developed and used daily on Windows; CI runs the tests on Windows, macOS and Linux.

![The rehuco-agent editor with a reference-images resource open: edit fields and a read-only viewer alongside description, checksums, content images, files, and an app-wide log dock](https://raw.githubusercontent.com/borco/rehuco/master/docs/assets/images/rehuco-agent--documents.png)

![The Root Catalog panel's column view of a root's folders with a details pane for the selected item, above a Browsers panel listing the catalog's records in a filterable table](https://raw.githubusercontent.com/borco/rehuco/master/docs/assets/images/rehuco-agent--browser-and-root-catalog.png)

- **Viewer and editor** — common fields, a Markdown description, and each type's own fields: a tutorial's, a
  reference pack's, a 3D asset's; filled from a dropped ArtStation, Udemy, CG Boost, Coloso, Cubebrush, Domestika,
  Fab, GameDev.tv, Gumroad, Gnomon Workshop, Learn Squared, LinkedIn Learning, Pluralsight or Wingfox URL, or one a
  user's own scraper script reads, reviewed as an ordinary edit before saving
- **Root catalog and browsers** — open a `.rehuco` naming your folders, scan them into a cache, and browse it in
  filterable tables, with a column view of the folders and a preview of whatever is selected; the catalog follows
  changes on disk without a Scan
- **Bookmarks** — a tree of records and folders per catalog and user, as a web browser's, in a menu, a toolbar and a
  dock, with drag, search, import and export
- **Records filed where they belong** — moved to the place a folder's layout gives them, by a rename or a
  checksum-verified copy, with crowded folders spread over prefix buckets
- **A tutorial player that tracks progress** — double-click a video in the Files panel: seek bar, speed, keyboard,
  continuous play through the whole tutorial, resuming where you stopped; per-video progress, notes with timestamps,
  and the time watched and remaining; with VLC installed, the same dock can decode with VLC's own library
- **An image viewer** — the resource's screenshots as a thumbnail strip with a double-click lightbox, a reference
  pack's own images inside its archives and loose in its folders, and drag or copy any of them into another app
- **A Fab library scan** — files each item a Fab account owns as an asset record, with the licenses owned and their
  texts, which are checked against the store's
- **Checksums** — generate and verify them for one resource or a whole folder, skipping files checked recently
- **Editing that saves atomically** — with unrecognized fields left untouched, a file from a newer format version
  opened read-only rather than rewritten, and a record changed on disk merged rather than overwritten
- **Task queue and log** — saves, scans, checksums, moves and scrapes run in the background, in priority order, in a
  queue dock with per-job progress, state and log, beside an app-wide log and a per-resource one; a quit can wait for
  the running tasks to finish
- **A workspace that persists** — per-file panel layout, session restore, rebindable shortcuts, a docked Settings
  page, an optional tray icon, and a single instance that a double-clicked `.rehu` opens in

## Goals

`rehuco-agent` aims to be:

- **MIT licensed** — usable in open-source or closed-source projects freely
- **PySide6 native** — built on Qt via PySide6 and the pyqtads docking framework
- **Single-instance** — one running app per user; additional launches forward their arguments in

## Installation

```bash
pip install rehuco-agent
```

Requires Python 3.14+; PySide6 6.9+ is installed automatically as a dependency. `rehuco-agent[vision]` adds what finds
the regions to redact in reference images. Windows, macOS (14 or later, Apple silicon) and Linux installers are attached
to each [GitHub release](https://github.com/borco/rehuco/releases) and include it. Both are so from 0.5.4 on.

## License

[MIT](https://github.com/borco/rehuco/blob/master/LICENSE)
