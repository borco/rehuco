# rehuco-node

[![PyPI](https://img.shields.io/pypi/v/rehuco-node)](https://pypi.org/project/rehuco-node/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](https://github.com/borco/rehuco/blob/master/LICENSE)
[![Python versions](https://img.shields.io/pypi/pyversions/rehuco-node)](https://pypi.org/project/rehuco-node/)

*The local node of [rehuco](https://borco.github.io/rehuco/): a process the desktop app runs beside itself, as the
same user, for as long as it runs.*

[View on PyPI](https://pypi.org/project/rehuco-node/) · [View on GitHub](https://github.com/borco/rehuco)

## What it does today

`rehuco-node [--settings-dir DIR]` runs until stopped. While it runs it writes a heartbeat file,
`node/node.json` (its pid, version, start time and last beat), every two seconds, and a log,
`node/rehuco-node.log`, both under the folder it shares with [rehuco-agent](https://pypi.org/project/rehuco-agent/)
(`%LOCALAPPDATA%\rehuco` on Windows, `~/Library/Application Support/rehuco` on macOS, the XDG data folder
on Linux). It stops on SIGINT or SIGTERM, and when its standard input reaches end of file: the agent starts it with a
pipe and holds that pipe, so an agent that quits, or crashes, takes the node down with it.

The agent starts the node a few seconds after its window is up and stops it when it quits. *Settings* > *System
Integration* has the switch and shows whether the node runs. `rehuco-agent --node` runs the same program, so the
packaged app needs no second executable.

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

## What it is meant to become

The place where the web pages for a tablet, the long jobs such as checksum runs, and the store for borrowed copies
live. The [design specs](https://borco.github.io/rehuco/specs/nodes/) describe that shape; they are a design, not a
description of released software.

## Installation

```sh
pip install rehuco-node
```

Installing rehuco-agent brings it along.

## License

[MIT](https://github.com/borco/rehuco/blob/master/LICENSE)
