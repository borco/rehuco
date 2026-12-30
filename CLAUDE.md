# rehuco — Claude Code guidance

## Key documents

Read before any non-trivial task:

- **How it works:** `docs/specs/how-it-works.md` — one closed page on the system as it exists today.
  Start here when the shape of the thing isn't already in context; it is deliberately short and says
  plainly which parts are unbuilt.
- **Design specs:** `docs/specs/` — one topic file per global section range. `docs/specs/README.md` is the
  document map: resolve any `§N.M` reference there, or use the stable `[[doc#slug]]` cross-reference
  convention it defines. Overview (§1–§3) in `docs/specs/architecture-design.md`. Numbers are global and
  renumber-and-shift on insert (no letter suffixes); the map is authoritative.
- **Implementation plan:** `docs/specs/implementation-plan.md` — milestones, tracer-bullet methodology, gates.
- **Code conventions:** [[appendices.code-conventions]] (`docs/specs/appendices/code-conventions.md`) — code,
  PySide6 UI, and Markdown conventions for any contributor (not just Claude Code sessions).
- **Reporting a Qt or PySide6 bug upstream:** [[appendices.qt]] (`docs/specs/appendices/qt.md`) — the reproducer and
  its Jira draft, written the Qt way so a Qt Company reviewer reads past the code to the bug.

## Public-facing claims

`README.md`, `docs/index.md`, every package's `README.md` and its `description`/`keywords`, and the GH
description and topics describe **only what runs today**. Verify against the code in the same session
before writing a capability in the present tense — the failure mode is writing the intended system as
though it existed, which is how "the system *is* a swarm of peer nodes" survived on the front page while
`rehuco-node` was five lines. Intentions go under a heading that says so, with no dates and no ordering,
and stay in one place rather than seasoning the description. Scope by being **specific** ("edits one
resource's details"), never by listing absences ("no network, no database") — a newcomer has no roadmap
in their head to deny, and denials leak one. `docs/specs/` is the exception: it describes intended design
by nature, so it says so at the top instead. Under-claiming is a defect too: "not yet functional" on a
working editor teaches readers to discount the status line, which is what makes an overclaim dangerous.

## Repository

- GitHub: <https://github.com/borco/rehuco>
- PyPI names reserved (0.0.0 stubs, 2026-06-29): `rehuco-core`, `rehuco-node`, `rehuco-agent`.

### Labels

- `spike` — throwaway exploration answering one sharp question (keep the lesson, delete the code).
- `pending cleanup` — work done; issue open only to track a gated teardown (e.g. deleting retained spike code).
  Not `deferred` (that's for work not started).
- **Size**, one per issue — `XS` (≤30 min agent time), `S` (30–60 min), `M` (1–2 h), `L` (2–4 h), `XL`
  (>4 h — split before starting). `retro-sized` marks a size inferred from the description afterward
  rather than estimated at filing.
- **Model**, one per issue — `sonnet`, `opusplan`, `opus`, `fable`. Work needing two of them is two
  issues, split along the core/agent seam rather than mixed into one. The issue body closes with a
  `## Model` section saying which and why.
- **Category**, one per issue — the feature family it belongs to, which is what the old per-family milestones
  became. All nine are listed with their meanings in [[appendices.project-management#category-labels]], and
  all nine exist on the tracker — `gh label list` stays the live register.
  `deferred` replaces the category on work that is filed but deliberately unplanned, and `audit` (a finding
  from a codebase sweep) is orthogonal to it rather than a substitute.

### Milestones

**A GH milestone is a release**, and only a release — the use they were always meant for. A release is numbered
(`0.5.0`, the bare version) when its order is known, and **named** when it is not: `Drawing Atelier` gathers the
actors and construction-overlay work whose internal order is undecided, beside `Network Support`, `Daz3D` and the
rest. An issue joins one when it is cut into that release, so a milestone answers *what ships next* and nothing else:
which feature family work belongs to is its **category** label above, and the order it is done in is recorded on
neither. A milestone is closed when its release ships; the closed `Release 0.2.0` and `Release 0.3.0` keep their
older titles.

The per-family and per-slice milestones this replaced are gone from GH: `Pre-work`, `LocalEdit`,
`WebScrapping`, `RefImages`, their `LocalEdit1`/`LocalEdit2`/`<Milestone>X` slices, and the `Audit1`/`Audit2`
audit runs (`X1`/`X2` in their earlier form). The naming convention is retired everywhere, not just on
GitHub — `implementation-plan.md` no longer uses it either, organizing remaining work by category label
instead.

### Releases

**All six packages are released together, under one number**, until a package leaves this repository: a release `X.Y.Z`
bumps, tags and publishes every one of them as `X.Y.Z`, changed or not. A package with nothing new gets an empty
release, its changelog section saying so; one that fell behind or got a number of its own is brought to the common one
the same way. Never skip a package or number it separately. The steps are in
[[appendices.release-runbook#cut-the-release]].

## Monorepo layout

```text
packages/borco-core/      # generic non-GUI utilities — temporary guest, moving out ([[packaging-deployment#three-packages]])
packages/borco-pyside/    # generic PySide widgets/utilities — temporary guest, moving out ([[packaging-deployment#three-packages]])
packages/rehuco-agent/    # PySide6 desktop GUI
packages/rehuco-core/     # shared library: models, .rehu I/O, sync primitives, the site scrapers
packages/rehuco-node/     # the local node: a process the agent runs beside itself
packages/rehuco-vision/   # the image models: runs them, ships none; optional, only the agent imports it
```

Root `pyproject.toml` is a **virtual workspace** — no `[project]` table, only `[tool.uv.workspace]`.

## Hardware

The QNAP TS-230 is a **NAS** (SMB share), not a compute host ([[packaging-deployment#ts230-as-nas]]): the node
runs on capable hardware and mounts the share, so the TS-230 imposes no dependency/glibc constraint (a tool
that must run on it runs in a container there). Nodes must tolerate the mount being offline
([[mounts-and-storage#offline-mounts]]).

## Tooling

`uv` (workspace + packages), `ruff` (format + lint; replaces black/isort/flake8/pyupgrade), `pyright`
(standard mode; matches Pylance, preferred over mypy for PySide6 + 3.14), `pylint`, `bandit`, `pytest`
(+ `pytest-mock`, `-qt`, `-cov`, `-benchmark`, `-freezer`, `-explicit`), `mkdocs`. VSCode is configured for
ruff formatting/linting; pylint, mypy, and black are disabled there.

**Check a dependency's license before adding it** ([[packaging-deployment#licensing-policy]]): a runtime dependency of
any package is permissive or LGPL, never GPL/AGPL or unlicensed, so every package can stay MIT; GPL is allowed only for
a dev or build tool that is never shipped. Name the license in the comment above it in `pyproject.toml`. Unidecode
(GPL-2.0+) slipped in unchecked and sat in the agent for four months before #577 caught it.

Makefile targets: `sync`, `tests`, `cov`, `format`, `bandit`, `pyright`, `pylint`, `check-slugs`,
`qa` (format + check-slugs + cov + bandit + pyright + pylint), `docs-icons` (the site's generated
favicon/logo — both docs targets depend on it, so a bare `mkdocs serve` on a fresh checkout lacks
them), `docs-serve`, `docs-build` (strict —
catches broken links and pages missing from the nav; needs the PlantUML server on a cold diagram cache,
which is why it is outside `qa`), `uis`/`qrcs`/`icons`
(regenerate the gitignored `*_ui.py`/`*_rc.py` and brand-icon exports — run `make uis` after a fresh
checkout/sync), `setup-git`, the Briefcase end-user build targets
`agent-dist-build`/`agent-dist-update`/`agent-dist-package`/`agent-dist-clean`
(Windows and macOS; they need the opt-in `packaging` dependency group, which a later plain `uv sync` prunes again),
and the Windows-only dev-launcher targets
`agent-dev-build`/`agent-dev-clean`/`agent-dev-register`/`agent-dev-unregister`.

## Model strategy

Default `opusplan` (Opus plans, Sonnet executes). Manually `/model opus` for the reasoning-dense cores listed in
[[implementation-plan#model-strategy]]: the save path (lock file, compare-and-swap, per-field merge, apply-payload
jobs), the plugin block save invariant, the cross-filesystem verified copy and move.

## Commit and branch policy

- **Never commit or push without explicit user approval** — no auto-commit at task end.
- Feature branches: `issue/NNN/short-slug` (branching from a feature branch is fine); merges always `--no-ff`.
- **Stash unrelated working-tree changes before a `--no-ff` merge**, then pop and commit on top. Committing
  them first buries them beneath the merge commit — and a merge's parents are immutable, so fixing it afterward
  needs reset + re-merge + cherry-pick.
- Message prefixes: type prefixes in use are `repo:`, `config:`, `docs:`, `feat:`, `fix:`, `refactor:`,
  `test:`. On a feature branch, prepend `refs #NNN:` (e.g. `refs #5: docs: record canary result`); commits
  directly on `master` carry no `refs` prefix.

## Development methodology

Agile cadence + tracer-bullet first slices + occasional spikes. **Tracer bullet** — minimal but real,
production-grade, kept; proves the layers connect end-to-end. **Spike** — throwaway; answers one sharp
question; keep the lesson, delete the code. The current phase and next slice are deliberately not recorded
here (they'd go stale) — read them off the category labels (`gh issue list --label 'local edit'`) and the
project board before picking up work.
