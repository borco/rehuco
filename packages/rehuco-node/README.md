# rehuco-node

[![PyPI](https://img.shields.io/pypi/v/rehuco-node)](https://pypi.org/project/rehuco-node/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](https://github.com/borco/rehuco/blob/master/LICENSE)
[![Python versions](https://img.shields.io/pypi/pyversions/rehuco-node)](https://pypi.org/project/rehuco-node/)

*The local node of [rehuco](https://borco.github.io/rehuco/): a process the desktop app runs beside itself, as the
same user, for as long as it runs.*

[View on PyPI](https://pypi.org/project/rehuco-node/) · [View on GitHub](https://github.com/borco/rehuco)

## What it does today

`rehuco-node [--settings-dir DIR] [--listen CHOICE] [--port N] [--no-web]` runs until stopped. While it runs it writes a
heartbeat file, `node/node.json` (its pid, version, start time, last beat and where it listens), every two seconds, and
a log,
`node/rehuco-node.log`, both under the folder it shares with [rehuco-agent](https://pypi.org/project/rehuco-agent/)
(`%LOCALAPPDATA%\rehuco` on Windows, `~/Library/Application Support/rehuco` on macOS, the XDG data folder
on Linux). It stops on SIGINT or SIGTERM, and when its standard input reaches end of file: the agent starts it with a
pipe and holds that pipe, so an agent that quits, or crashes, takes the node down with it.

It also serves HTTPS on port 8348, with a self-signed certificate it makes and keeps in the same folder. `--listen`
takes `localhost` (the default), `all`, `network:192.168.1.0/24` or `typed:192.168.1.103, 10.0.0.0/24`; localhost is
always among the addresses, and only IPv4 is supported. `/status` answers anyone who reaches it: the version, how long
the node has run, the open catalog's roots by name and whether each is reachable, and the number of devices using it.
Every other request needs the token in the `REHUCO_NODE_TOKEN` environment variable, or a browser that logged in.

A browser that is not logged in gets a login page, where a one-time password is typed. Logged in, it gets a home page
for its user and the catalog open in the agent: the ten tutorials they viewed last, each with the time and how much of
it was watched, and their bookmarks as a tree. Each opens the tutorial's page: its authors, URL, level, duration, how
much was watched, where it is, its description, its screenshots, one large over a row of thumbnails or filling the
window, and its files as a tree dropped down from the bar at the top. An image or a Markdown file opens in the page, any
other file as the browser sees fit; the videos are listed with their progress. The pages follow the device's light or
dark colors unless told otherwise at their top, where the text's size is chosen too, and load nothing from the internet.

A video the browser can decode plays in the page, from where the user left it, in the app or on another device. Where
they get to is written into their own file beside the tutorial's record, as the app does, and marks videos and the
tutorial viewed by the app's own settings. The player has previous, next and continuous play, speeds from 0.5x to 2x,
and full screen where the browser allows it.

`/media/ROOT_ID/PATH` serves a file of the open catalog, a video, an image or any other, whole or in the ranges a player
asks for; the app's own files, such as `.rehu` records, are not served.

`--no-web` opens no port. The node does not touch the firewall: on Windows, listening beyond localhost without a rule
brings up Windows' own prompt.

`rehuco-node otp --user NAME [--admin] --minutes N` prints a one-time password, such as `K7QF-3M9T`. Typed on
the login page within those minutes, or opened as `https://ADDRESS:8348/login?otp=K7QF-3M9T`, it logs that browser in as
the user, once, for 15 days.
`rehuco-node sessions` lists the browsers logged in, and `rehuco-node logout ID`, `--user NAME` or `--all` ends their
sessions at once. All three work whether the node runs or not, on the folder `--settings-dir` names. Passwords and
sessions are kept, as hashes, in `node/logins.db`.

The agent starts the node a few seconds after its window is up and stops it when it quits. *Settings* > *Local Node*
has the switches, where the node listens, the certificate and, on Windows, the firewall rule, which the
agent asks for before it lets the node onto a network. Once the node is on a network, *Connect a Device…* there and on
the agent's toolbar shows a QR code that logs a tablet or a phone in as the agent's user. `rehuco-agent --node` runs the
same program, so the packaged app needs no second executable.

`rehuco-verify-checksums PATH [PATH ...]` checks `.checksum` records and only reads: no verification date, no lock, no
file written, so it can run beside the disks that hold the data, on a read-only one, or while the app uses the share.
Each `PATH` is a `.checksum` file or a folder holding them at any depth (`--no-recursive` for the folder alone).
It needs no Qt and no other rehuco package but rehuco-core, so
`uvx --from rehuco-node rehuco-verify-checksums /data` runs it on any box with Python 3.14. It leaves out core's
default excluded files (`Thumbs.db`, `.DS_Store`, ...); `--exclude GLOB` adds a pattern for the run. The exit status is
0 when nothing is found, 1 when a file mismatched, is missing or could not be read, 2 when a path or a record could not
be read at all. `--help` lists the rest. `rvc` is a shorthand for the same command.

From a checkout of the repository, `uv run rehuco-verify-checksums PATH [PATH ...]` (or `uv run rvc`) runs the
working tree's own code, with no install.

`rehuco-scrape URL [URL ...]` scrapes web pages into resource folders, with the scrapers, scripts folder, browser,
persona and **Use browser** picks of the agent's profile: `--settings-dir DIR` names it, the agent's own by default, and
it is only read. One argument may hold several URLs, one per line, so a list copied from a browser's tabs is pasted as
it is, in quotes. Each URL becomes one folder under `--out` (the working folder by default), holding `info.rehu` and its
screenshots, written whole or not at all and never over a folder already there. A page with no title, when `--format`
names `{title}`, or else with no `{site_id}`, is not written. `--type` names the record's type (`tutorial` by default)
and `--format` the folder's name, in the agent's Locations grammar (`{authors} - {title}` by default), run through the
profile's Location Replacements. The browser runs headless unless `--no-headless`; `--persona PATH` drives Firefox on
that profile. A URL that fails says why on stderr and the run goes on; it ends with one line per URL, every `OK` above
every `FAILED` (`--no-summary` leaves it out). The exit status is 0 when every URL was written, 1 when one failed. `uvx
--from rehuco-node rehuco-scrape URL` runs it on any box with Python 3.14.

The same command tests a scraper script: `--scrapers-folder DIR` loads scripts from DIR for the run, `--json` prints
one URL's result as JSON instead of writing it, and `--schema` prints the JSON schema every result is checked against
(`rehuco-scrape --schema > schema.json`). `--help` lists the rest.

`rehuco-dump-scan PATH` prints as JSON what the app's *Scan Images* stored of a resource: a row per image with its size,
its XXH3 or why it could not be read, how large its working image is, and the regions found on it that can be blurred,
with the model that found them; then the images in browse order with the archive that holds each. `PATH` is the `.rehu`
record or the `.rehuimg` beside it, which is only read.

## What it is meant to become

The place where the long jobs such as checksum runs, and the store for borrowed copies live, beside the web pages. The [design specs](https://borco.github.io/rehuco/specs/nodes/) describe that shape; they are a design, not a
description of released software.

## Installation

```sh
pip install rehuco-node
```

Installing rehuco-agent brings it along.

## License

[MIT](https://github.com/borco/rehuco/blob/master/LICENSE). The pages' style sheet is
[Pico CSS](https://picocss.com) 2.1.1, MIT too, shipped with its license.
