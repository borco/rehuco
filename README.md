# rehuco

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](https://github.com/borco/rehuco/blob/master/LICENSE)
[![QA](https://github.com/borco/rehuco/actions/workflows/qa.yml/badge.svg)](https://github.com/borco/rehuco/actions/workflows/qa.yml)
[![Coverage](https://img.shields.io/badge/Coverage-blue)](https://codecov.io/gh/borco/rehuco)
[![Windows](https://img.shields.io/codecov/c/github/borco/rehuco?flag=windows&label=Windows)](https://app.codecov.io/gh/borco/rehuco?flags%5B0%5D=windows)
[![macOS](https://img.shields.io/codecov/c/github/borco/rehuco?flag=macos&label=macOS)](https://app.codecov.io/gh/borco/rehuco?flags%5B0%5D=macos)
[![Linux](https://img.shields.io/codecov/c/github/borco/rehuco?flag=linux&label=Linux)](https://app.codecov.io/gh/borco/rehuco?flags%5B0%5D=linux)

**Alpha.** The app is in daily use on a real library, but the file formats and the packages' APIs still change
between releases, sometimes with no migration, so keep backups of anything you point it at.

**Developed with the help of AI.**

## Install

The desktop app is `rehuco-agent`. Either:

- **Download an installer** from the [latest release](https://github.com/borco/rehuco/releases/latest): a
  Windows `.msi`, a macOS `.dmg` or a Linux `.AppImage`. They are not code-signed yet, so Windows SmartScreen and
  macOS Gatekeeper will ask you to confirm the first launch.
- **Or install from PyPI** (Python 3.14+): `pip install rehuco-agent`, or `uv tool install rehuco-agent`, then run
  `rehuco-agent`.

## What it is

A personal media catalog for the things you collect to learn from and work with — video tutorials,
online courses, archives of reference images, 3D assets. Today it is a desktop editor
for a resource's **details**, a browser over the folders that hold them, and a player for a tutorial's videos.

Those details live in a small JSON file — a `.rehu` — sitting in the folder next to the resource it
describes, one per resource. That's the whole storage model, and the name is its stem.

**[How it works](docs/specs/how-it-works.md)** is one page on the whole system as it stands: the file,
the rules that keep it trustworthy, the app's panels, and what isn't built.

![The rehuco-agent editor with a reference-images resource open: edit fields and a read-only viewer alongside description, checksums, content images, files, and an app-wide log dock](docs/assets/images/rehuco-agent--documents.png)

![The Root Catalog panel's column view of a root's folders with a details pane for the selected item, above a Browsers panel listing the catalog's records in a filterable table](docs/assets/images/rehuco-agent--browser-and-root-catalog.png)

## What it does

### Catalogs what you collect

- **Keeps each resource's details beside it.** Title, authors, publisher, release date, sources, sizes, rating, tags,
  flags and a Markdown description, plus each type's own fields: a tutorial's durations and level, a reference pack's
  image count, a 3D asset's kind, formats and licenses. Open a `.rehu` from the file manager or from the app.
- **Fills them from a dropped page.** Drop a URL — ArtStation, Udemy, CG Boost, Coloso, Cubebrush, Domestika,
  Fab, GameDev.tv, Gumroad, The Gnomon Workshop, Learn Squared, LinkedIn Learning, Pluralsight, Wingfox, or a user's
  own scraper script — on the editor, and review the result as an ordinary edit before saving. `rehuco-scrape`
  scrapes a list of URLs from a terminal into new resource folders.
- **Catalogs your folders.** A `.rehuco` file names the folders to catalog; a scan records every `.rehu` under them in
  a rebuildable cache, and filterable tables list the result. A column view of the folders shows each record's
  details and checksum state, and selecting anything previews it beside the table.
- **Bookmarks records.** Each user has a tree of bookmarks, folders and separators for each catalog, as a web
  browser's: in a menu, on a toolbar and in a dock, arranged by dragging, searched, and exported to a file or imported
  from one.
- **Follows the disk.** Each cataloged folder is watched while its catalog is open: a record saved, renamed or deleted
  anywhere — in the app, on another machine, in a text editor — reaches its row and an open document a moment later,
  with no Scan.
- **Files records where they belong.** A cataloged folder's layouts say where a type of record lives, built from its details;
  a record is moved there by a rename on the same disk, or by a copy checked against its checksums before the original
  goes. A crowded folder can spread over folders named by the start of its names.

### Tutorials: watch them and track your progress

- **Plays a tutorial's videos.** Double-click a video in the Files panel and it plays in a dock of its own, or
  maximized over the window: a seek bar that previews frames, a speed choice, the keyboard, and continuous play through
  the whole tutorial. It says when a video will not show well — AV1 with nothing to decode it, or interlaced footage —
  and with VLC installed, a Settings choice has the same dock decode with VLC's library, which plays both and
  picks subtitles.
- **Tracks where you are.** Your place in each video is saved as you watch, with no Save asked for, and the player
  opens there next time. The Files panel shows how much of each video and folder you have watched, and the video tree
  each folder's length and the time watched and remaining.
- **Takes notes.** Markdown notes per video with timestamps that seek the player, and favorite videos.
- **Plays in a web browser too, in a basic form.** Scan the QR code the app shows with a tablet or a phone on your
  network: it lists your bookmarks and the tutorials you viewed last, and each tutorial's page shows its details,
  screenshots and files and plays its videos from where you left them. It works while the app runs.

### Reference images

- **Views them.** A resource's screenshots as a thumbnail strip beside its details, and a reference pack's own images
  — inside its archives and loose in its folders — in a grid grouped by folder. Double-click one to fill the window,
  then arrow keys or the wheel move through the set.
- **Hands them to other apps.** Drag an image out, or press Ctrl+C on it, and Explorer, Finder, PureRef, GIMP, Krita,
  Blender, a browser or a chat app takes it, the copy named after the resource it came from.

### 3D assets

- **Files your Fab library.** *Tools* > *Scan Library…* files each item your Fab account owns as an asset record: its
  kind, formats, engine versions and size, the licenses you own and their texts. A scan run again adds only what you
  acquired since.
- **Keeps each license's text** beside the record and checks it against the store's: a changed text is flagged,
  compared line by line, and replaced only when you say so.

### Keeps your files safe

- **Checks its files.** Generates and verifies checksums for one resource or a whole folder, remembering when each
  file was last checked so a re-run skips what is still fresh. `rehuco-verify-checksums` checks them from a terminal,
  writing nothing, so it can run on the NAS beside its disks.
- **Doesn't damage what it doesn't understand.** Unrecognized fields survive a save untouched, and a file written by a
  newer version of the format opens read-only. Saves are atomic, and one that finds the record changed on disk merges
  the two, listing any clashing details to pick from.
- **Works in the background.** Saves, scans, checksums, moves and scrapes run on a task queue you can pause, reorder
  and cancel, with a log beside it. A check you ask for runs ahead of the scans the app queues itself, a save or a move
  whose share goes away waits for it to come back, and a quit can wait for the running tasks to finish.

It also remembers your workspace — each file's panel layout and the documents open when you quit — and every keyboard
shortcut can be rebound in Settings.

Self-describing by design: because the details sit next to the content, reading a resource needs
nothing but the folder it's in — no index to build first, no server, no account.

Developed and used daily on Windows; CI runs the tests on Windows, macOS and Linux.

## Where it's going

- **Planned work:** the [implementation plan](docs/specs/implementation-plan.md), by feature family, and the
  [release milestones](https://github.com/borco/rehuco/milestones).
- **Not built yet:** [what does not exist yet](docs/specs/how-it-works.md#what-does-not-exist-yet), kept current
  with the build.
- **The design:** the [design specs](docs/specs/README.md) describe the system the architecture is shaped to allow —
  as intent, not as a description of the current build.

## Monorepo layout

```text
rehuco/                       # uv virtual-workspace root (no [project] table)
├── packages/
│   ├── borco-core/           # generic non-GUI utilities — temporary guest, moving out
│   ├── borco-pyside/         # generic PySide widgets/utilities — temporary guest, moving out
│   ├── rehuco-core/          # shared models, .rehu I/O, .rehuco and .rehudb cache
│   ├── rehuco-agent/         # PySide6 desktop GUI — the viewer/editor and catalog browser
│   ├── rehuco-node/          # the local node: a process the agent runs beside itself
│   └── rehuco-vision/        # the image models: finds the regions of a picture that can be blurred
├── docs/specs/               # design specs (see the document map)
└── tools/                    # repo tooling (mkdocs hooks, slug checker)
```

`rehuco-agent` is the desktop GUI; `rehuco-core` is the library it reads and writes files with. `rehuco-node`
is the local node: a process the agent starts a few seconds after its window is up, as the same user, and
stops when it quits — today it keeps a heartbeat file and a log in the folder the two share, answers a status
request over HTTPS, on this computer only unless a network is chosen, logs a browser in with a one-time
password, from a QR code the agent shows, typed on the login page or from its command line, shows that browser
its user's bookmarks, the tutorials they viewed last and each tutorial's details and files, plays its videos
there from where they left them, and serves it a file of the open catalog by its address, and the agent's Local
Node settings page turns it on or off, says where it listens and shows whether it runs. It also ships
`rehuco-verify-checksums` (`rvc`), a command that checks `.checksum` records without the app and writes nothing,
so it can run on the box that holds the disks, and `rehuco-scrape`, which scrapes a list of
web pages from a terminal into resource folders with the agent's scrapers and settings. `rehuco-vision` finds the
regions of a reference image that can be blurred, for the agent's image scan; it comes with no model, only with
what fetches one when asked, and is on PyPI from 0.5.4 on.

| Package | Version | Downloads | Python | Changelog |
| --- | --- | --- | --- | --- |
| [rehuco-core](https://pypi.org/project/rehuco-core/) | [![PyPI](https://img.shields.io/pypi/v/rehuco-core)](https://pypi.org/project/rehuco-core/) | [![Downloads](https://static.pepy.tech/badge/rehuco-core)](https://pepy.tech/project/rehuco-core) | [![Python](https://img.shields.io/pypi/pyversions/rehuco-core)](https://pypi.org/project/rehuco-core/) | [changelog](packages/rehuco-core/CHANGELOG.md) |
| [rehuco-node](https://pypi.org/project/rehuco-node/) | [![PyPI](https://img.shields.io/pypi/v/rehuco-node)](https://pypi.org/project/rehuco-node/) | [![Downloads](https://static.pepy.tech/badge/rehuco-node)](https://pepy.tech/project/rehuco-node) | [![Python](https://img.shields.io/pypi/pyversions/rehuco-node)](https://pypi.org/project/rehuco-node/) | [changelog](packages/rehuco-node/CHANGELOG.md) |
| [rehuco-vision](https://pypi.org/project/rehuco-vision/) | [![PyPI](https://img.shields.io/pypi/v/rehuco-vision)](https://pypi.org/project/rehuco-vision/) | [![Downloads](https://static.pepy.tech/badge/rehuco-vision)](https://pepy.tech/project/rehuco-vision) | [![Python](https://img.shields.io/pypi/pyversions/rehuco-vision)](https://pypi.org/project/rehuco-vision/) | [changelog](packages/rehuco-vision/CHANGELOG.md) |
| [rehuco-agent](https://pypi.org/project/rehuco-agent/) | [![PyPI](https://img.shields.io/pypi/v/rehuco-agent)](https://pypi.org/project/rehuco-agent/) | [![Downloads](https://static.pepy.tech/badge/rehuco-agent)](https://pepy.tech/project/rehuco-agent) | [![Python](https://img.shields.io/pypi/pyversions/rehuco-agent)](https://pypi.org/project/rehuco-agent/) | [changelog](packages/rehuco-agent/CHANGELOG.md) |
| [borco-core](https://pypi.org/project/borco-core/) | [![PyPI](https://img.shields.io/pypi/v/borco-core)](https://pypi.org/project/borco-core/) | [![Downloads](https://static.pepy.tech/badge/borco-core)](https://pepy.tech/project/borco-core) | [![Python](https://img.shields.io/pypi/pyversions/borco-core)](https://pypi.org/project/borco-core/) | [changelog](packages/borco-core/CHANGELOG.md) |
| [borco-pyside](https://pypi.org/project/borco-pyside/) | [![PyPI](https://img.shields.io/pypi/v/borco-pyside)](https://pypi.org/project/borco-pyside/) | [![Downloads](https://static.pepy.tech/badge/borco-pyside)](https://pepy.tech/project/borco-pyside) | [![Python](https://img.shields.io/pypi/pyversions/borco-pyside)](https://pypi.org/project/borco-pyside/) | [changelog](packages/borco-pyside/CHANGELOG.md) |

## File formats

| Extension | Purpose | Status |
| --- | --- | --- |
| `.rehu` | Per-resource sidecar (JSON). Source of truth. | implemented |
| `.rehuser` | One user's state for one resource, beside its `.rehu` (JSON): ratings, flags, learning paths, watch progress. | implemented |
| `.rehuterms` | An asset's license texts, one per license, beside its `.rehu` (JSON). | implemented |
| `.checksum` | When each of a resource's files was last checked, and the answer, beside its `.rehu` (JSON). | implemented |
| `.rehuco` | A catalog: the roots it covers, in order. | implemented |
| `.rehuroot` | One root: its location, label and layouts, shareable between catalogs. | implemented |
| `.rehudb` | SQLite catalog cache. Derived; rebuildable. | implemented |

`.tc`, the format of the [tutcatalog](#history) predecessors, is read for conversion only — rehuco
never writes it.

## History

| Project | Host | First Commit | Last Commit | Commits | Duration | Language | Qt |
| --- | --- | --- | --- | --- | --- | --- | --- |
| [ibocator](https://sourceforge.net/projects/ibocator/) | SourceForge | 2010/01/26 | 2010/07/19 | 427 | 3 months | C++ | Qt4 |
| [tutcatalog](https://gitlab.com/iborco-software/tutcatalog/tutcatalog) | GitLab | 2016/08/09 | 2020/09/30 | 743 | 4 years | C++ | Qt5 |
| [tutcatalog (v3)](https://gitlab.com/iborco-software/tutcatalog/tutcatalog3) | GitLab | 2017/05/02 | 2017/05/29 | 81 | 1 month | C++/Python | Qt5 |
| [tutcatalogpy](https://gitlab.com/iborco-software/tutcatalog/tutcatalogpy) | GitLab | 2020/08/19 | 2021/01/28 | 407 | 6 months | Python | Qt5 |
| [TutCatalogPy2](https://gitlab.com/iborco-software/tutcatalog/tutcatalogpy2) | GitLab | 2021/06/01 | 2022/01/04 | 392 | 7 months | Python | Qt5 |
| [daz3d-personal-database](https://gitlab.com/iborco-software/daz3d/daz3d-personal-database) | GitLab | 2022/01/01 | 2023/11/11 | 754 | 1 year 10 months | Python | Qt6 |
| [tutcatalogpy3](https://gitlab.com/iborco-software/tutcatalog/tutcatalogpy3) | GitLab | 2022/02/07 | 2022/07/28 | 205 | 6 months | Python | Qt6 |
| [tutcatalog4](https://gitlab.com/iborco-software/tutcatalog/tutcatalog4) | GitLab | 2022/09/19 | 2024/12/22 | 519 | 2 years 3 months | C++/Python | Qt6 |
| [daz3d-personal-database-2](https://gitlab.com/iborco-software/daz3d/daz3d-personal-database-2) | GitLab | 2023/05/10 | 2023/09/16 | 1053 | 4 months | Python | Qt6 |
| [tutcatalog5](https://gitlab.com/iborco-software/tutcatalog/tutcatalog5) | GitLab | 2024/12/22 | 2025/04/15 | 408 | 4 months | Python | Qt6 |
| [resource-hub](https://gitlab.com/iborco-software/tutcatalog/resource-hub) | GitLab | 2026/04/27 | 2026/06 | 449 | 2 months | Python | Qt6 |
| **rehuco** | GitHub | 2026/06/29 | present | 1770 | 5 months | Python | Qt6 |

GitHub mirrors:
[tutcatalog (v3)](https://github.com/borco/tutcatalog) ·
[TutCatalogPy2](https://github.com/borco/TutCatalogPy2)

## License

[MIT](LICENSE)
