# Changelog

All notable changes to `rehuco-node` are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the package follows
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Changelogs are per package in this monorepo, matching the per-package release tags: this file covers
`rehuco-node` only, and its releases are tagged `rehuco-node-X.Y.Z`.

## [Unreleased]

### Added

- **`rehuco-dump-scan PATH`** prints as JSON what an image scan stored of a resource, its images and their listing, for
  a `.rehu` or the `.rehuimg` beside it (#323, #801), the regions found to redact and their model included (#324).

## [0.5.3] - 2026-12-28

### Added

- **A tutorial's videos play in its page**, from where the user left them, in the agent or on another device. The
  position is written to their `.rehuser` while a video plays, at `/progress/ROOT_ID/RECORD`, and marks videos and the
  tutorial viewed by the agent's own settings. The player has previous, next and continuous play, a seek bar, speeds
  and full screen. When another device moved the video, it offers to jump there. A video the browser cannot play says so
  (#441).
- **A tutorial's page**: its authors, URL, level, duration, how much was watched, where it is and its description, with
  the tree of its files dropped down from a bar at the top, subtitles left out. An image or a Markdown file opens in the
  page; any other file is a link. The videos are listed with their progress, a check mark for one watched whole and for
  a folder of them. A description or a Markdown file is sanitized, and a picture in it from the
  internet is shown as a link. New dependencies: `markdown`, `beautifulsoup4` and `nh3` (#797).
- **The screenshots on a tutorial's page**: a large picture with arrows, from the last to the first too, over a
  row of thumbnails; a click fills the window with it (#797).
- **A text size button** in every page's header, its choice kept by the browser. The text no longer grows with the
  window (#797).
- **A login page and a home page**: a one-time password can be typed in the browser, and a logged-in user sees the ten
  tutorials they viewed last, with how much of each was watched, and their bookmarks as a tree. A tutorial whose root is
  offline is listed and marked so. The colors are the device's own, light or dark. New dependencies: `jinja2` and
  `python-multipart` (#440).
- **The node serves the open catalog's files** at `/media/ROOT_ID/PATH`, with HTTP Range, to a logged-in browser or the
  agent: videos, images, PDFs, archives and the rest, never a `.rehu`, a sidecar, a lock or another file of the app's
  own. An HTML, SVG or XML file opens with its scripts off (#433).
- **A browser can log in to the node** with a one-time password: `rehuco-node otp --user NAME [--admin] --minutes N`
  prints one, good once as `https://ADDRESS:8348/login?otp=…`. `rehuco-node sessions` lists the browsers logged in and
  `rehuco-node logout` ends their sessions (#422).
- **The agent can issue such a password** for the QR code it shows, good for up to 10 minutes or until it is used or
  withdrawn, and never an admin's (#422, #796).
- Each login is logged with the user, the session's number and the password it used up (#796).
- A node the agent started sends its log records to the agent too (#796).
- A browser that logs in again ends the session it had, so it is counted and listed once (#796).
- **The node serves HTTPS**, on port 8348 and on this computer only unless told otherwise: `--listen`, `--port` and
  `--no-web`. It makes a self-signed certificate of its own, answers `/status` to anyone and everything else only to the
  token in `REHUCO_NODE_TOKEN`, and writes where it listens into its heartbeat (#515).

## [0.5.2] - 2026-12-25

No changes: every package is released under the monorepo's one number.

## [0.5.1] - 2026-12-21

### Added

- **`rehuco-scrape`** scrapes web pages from a terminal into resource folders, each holding `info.rehu` and its
  screenshots, with the scrapers, browser and settings of the agent's profile; `--json`, `--scrapers-folder` and
  `--schema` test a scraper script. A list of URLs pasted in quotes, one per line, is read as that many. It replaces
  the agent's `--scrape` flags: `uvx --from rehuco-node rehuco-scrape URL` (#762).

## [0.5.0] - 2026-12-08

### Added

- **`rehuco-verify-checksums`** (`rvc` for short) checks `.checksum` records from a terminal and writes nothing, so it
  runs on a read-only disk or beside the NAS's disks: `uvx --from rehuco-node rehuco-verify-checksums PATH` (#715,
  #732).

### Changed

- **Breaking: the heartbeat and log move with the agent's files** to a `rehuco` folder without `borco` above it
  (#670).

## [0.4.0] - 2026-11-12

The first release with code: the 0.0.x versions on PyPI only held the name.

### Added

- **The local node**, the process the agent runs beside itself, keeping a heartbeat file and a log (#506).
- `rehuco-node [--settings-dir DIR]` writes `node/node.json` and `node/rehuco-node.log` under the agent's folder,
  and stops on SIGINT/SIGTERM or when its stdin closes, so it goes with the agent that started it (#506).

## [0.0.1] - 2026-06-30

Second name-reservation stub on PyPI, published a day after `0.0.0` and still carrying no service code.

## [0.0.0] - 2026-06-29

Name-reservation stub, published to PyPI so the name could not be taken by anyone else. Neither this
release nor `0.0.1` was built from this repository — when both were uploaded the repository contained no
Python packages at all, so there is no source in the history that corresponds to them.
