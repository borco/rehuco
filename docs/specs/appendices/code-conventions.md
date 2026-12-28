# Code Conventions

[[[appendices.code-conventions]]]

## Overview

[[[appendices.code-conventions#overview]]]

Conventions for writing code and docs in this repo, for any contributor — not just Claude Code sessions.
`CLAUDE.md` at the repo root covers how to work with the AI assistant; this page covers how the codebase
itself is written.

## 1. Python

[[[appendices.code-conventions#python]]]

- **Imports:** **relative within a package's library code** (`from .field import Field`); **absolute** only in
  tests and the app's entry file (`from rehuco_agent.fields.field import Field`). Relative keeps intra-package
  imports stable when a package is published or moved between depths. The codebase is mid-migration to this rule;
  the `rehuco-core` sweep is a follow-up.
- **Module filenames:** match their main class (`rehu_document.py` → `RehuDocument`, `field_registry.py` →
  `FieldRegistry`), unless the file deliberately groups several related classes (`properties.py` →
  `TypedProperty`+`SimpleProperty`, `fields/field.py` → `Field`+`FieldBinding`+`FieldModel`).
- **Visibility:** public or private (`__`); no protected (`_`) unless the class is designed for inheritance.
  This holds at module level too — no `_`-prefixed module globals or classes. A helper used by only one
  class belongs inside that class (a `__`-private member, or a public classmethod if it's API — even the
  sentinel-in-signature case works, verified against 3.14's lazy annotations); anything that must stay at
  module level is a plain public name, kept out of the package API by what the package `__init__` exports
  (name mangling doesn't exist outside a class body, so a module-level `_` would be convention-only anyway).
- **Constants:** `Final` without an explicit type when it can be inferred.
- **Naming:** don't bake development-methodology/process labels into identifiers (e.g. a bare `TRACER_`
  prefix naming a constant after "this was built during the tracer-bullet slice") — that context rots once
  the slice ends; put it in a docstring, not the name.
- **Overrides:** `@override` on every method that overrides a base-class method.
- **Docstrings:** Sphinx-style on all functions, including private ones — one-line summary +
  `:param:`/`:returns:`/`:raises:` as needed; no multi-paragraph docstrings for routine code. Closing `"""` on
  its own line for multi-line docstrings, on the same line for single-line ones. Constructor `:param:` entries
  go on the **class** docstring (IDE hover shows them); `__init__` gets no docstring.
- **Comments:** only when the *why* is non-obvious (hidden constraint, subtle invariant, bug workaround). No
  narration of what the code does.
- **Line length:** 120 (ruff enforced).
- **Size caps:** a source module past a pylint cap splits along a cohesive seam (`RootsChecksumVerbs`,
  `RootsRowActions`), never by inlining or a pragma; a pragma is right only for a module that is one cohesive thing
  (`CatalogCache`), and says why. `too-many-locals` is cured by a helper. A test module past 1000 lines is split,
  importing helpers from its sibling (#457, #458, #469, #395).

## 2. PySide6 UI

[[[appendices.code-conventions#pyside-ui]]]

- Window/widget layouts live in `.ui` files, not built up in Python. For a custom widget,
  prefer a `.ui` too, unless it's trivial (simple layout, or the class only overrides/adds
  behavior on an existing widget rather than composing a new layout).
- Collocate a `.ui` with its controller class: `foo_widget.ui`, `foo_widget.py` next to each
  other; the generated `foo_widget_ui.py` is gitignored and rebuilt via `make uis` — never
  hand-edit it.
- A custom widget used inside a `.ui` is placed as a base/`QWidget` placeholder and *promoted*
  to the real class, not embedded as literal custom XML.
- Assets go through `.qrc`. Icons are authored in an Affinity Designer master file and
  exported as `.svg`; `make qrcs` regenerates the gitignored `_rc.py`. A `.ui` referencing a
  qrc-managed resource (e.g. `windowIcon`) must declare
  `<resources><include location="....qrc"/></resources>` so `make uis` emits the matching
  resource import — verify the generated file after adding one.
- Ask before adding a new asset-conversion pipeline (e.g. deriving `.ico` from the `.svg`
  master) rather than improvising one inline.
- Every property/attribute in a `.ui` file must be one Qt Designer's own Property Editor can
  display and edit. Don't hand-add XML that's schema-valid and works at runtime but isn't
  something Designer surfaces — a developer opening the file in Designer needs to be able to
  find and change it there. Anything Designer can't set belongs in the controller class's
  Python code after `setupUi()`, not in the `.ui`.
- Name widgets in `.ui` files `snake_case`, not Qt Designer's default `camelCase` — this is a
  recommendation, not a hard rule; use `camelCase` where justified (e.g. overriding a name Qt
  itself expects). A widget name that's already a single dictionary word a spell checker
  recognizes (`checkbox`, `toolbar`) doesn't need splitting; a compound default that isn't a
  real single word (`centralwidget`, `statusbar`, `menubar`) becomes `central_widget`,
  `status_bar`, `menu_bar`.
- **A new list or tree looks like the others** (#572): `RowBandDelegate`, `BandTreeView`, `allColumnsShowFocus` off, a
  header when it has columns, `QtAdsTitleBarActionVisibility` where title-bar actions hide. Seed its tests with every
  record shape: a standalone `.rehu`'s content key is the extension alone (`.mp4`), its name the file's stem.

### Command surfaces

[[[appendices.code-conventions#command-surfaces]]]

A command can be reached from several places; each has one job.

- **The menu bar is the complete index.** Every command is in a menu, whatever else shows it, so a command is
  findable without knowing which widget owns it.
- **A button goes at the narrowest widget containing everything it affects.** *Scan* affects every browser of a
  catalog, so it is on the catalog shell's toolbar; *Add Roots* and *Remove Root* affect only the Roots view, so
  they are on its sub-dock's title bar (`CDockWidget.setTitleBarActions`). A command on one item — a root, a row —
  goes on that item's context menu.
- **A sub-dock earns a toolbar only past about three frequent actions.** Up to that, its title-bar actions are
  enough.
- **One `QAction` serves every surface**, so enabled state, text and shortcut are decided once, by the widget
  that owns it.

### Worker threads

[[[appendices.code-conventions#worker-threads]]]

Two kinds of background work, two kinds of thread. The reasoning, and the measurements behind it, are in the module
docstring of `borco_core.path_presence` — read it there, where the code is.

- **Bounded work whose answer goes back to a widget runs on a `QThreadPool`** (`QThreadPool.globalInstance()`, a
  `QRunnable` posting its answer, judged on the GUI thread so a stale one is dropped — [[appendices.task-queue#serial]]
  explains why the task queue is not one). This is the default, and nearly all of the agent's background work.
- **Work that can block on storage or a network the app does not control, and so must never hold up quitting, runs on
  a Python `threading.Thread(daemon=True)`** with a `threading.Event` to stop it. Qt joins its pools at exit, so a
  worker stuck in a call to a switched-off server keeps the process alive for as long as the call takes (21 s measured
  for an SMB host); a daemon thread is simply left behind. Nothing is killed: `QThread.terminate()` is unsafe, and a
  `QThread` destroyed while running aborts the process.
- **A pool job never lets a reader's exception escape** (#480): the pool swallows it and no answer ever arrives.
  Catch broadly with a reasoned pragma, log it, and answer *unreadable*.
- **A worker answers through `PoolRelay`, never by emitting on its owner** — a pool job, a daemon thread and a
  scraper's pool alike (#733). The GUI thread can delete the owner (a document closed mid-listing, a check torn down
  while a share is slow) while the worker is inside the emit, which crashes the process; a `try`/`except RuntimeError`
  around the emit catches only an owner deleted *before* it, and a stop event set from `destroyed` leaves the same gap
  between its test and the emit. `PoolRelay.instance()` is taken on the GUI thread, handed to the worker, and the
  worker calls `relay.post(owner, self.__deliver, ...)`: the relay is the application's child, and it makes the call
  on the GUI thread only while the owner is still valid. Hand it a plain bound method, not `self.signal.emit`, which
  touches the owner on the worker's thread. An answer that must not be lost with its owner — a failure only the owner
  would have shown — passes `orphaned=`, called on the GUI thread instead. A daemon thread still runs while the
  interpreter exits and the application is destroyed (a post then raised, or crashed the exit: measured), so the relay
  closes itself from an exit handler, under the lock every post takes, and drops what is posted after.
- **A worker holds the GIL inside every Qt call PySide does not release it for, so it never makes one that can take a
  signal-slot mutex** (#529). A `QImageReader` left to find its format asks every plugin to look at the bytes, and
  the SVG plugin's look connects a signal, so a reader on a pool thread is a `format_reader`, told its format up front
  with detection off. **So no `QMediaPlayer` on a worker** (#522): PySide holds the GIL across its constructor, which
  connects the backend's signals (#653, PYSIDE-3513); a player has to live on the GUI thread, which is what made a Qt
  Multimedia duration probe not worth its keep
  ([[appendices.post-mortem#ui-and-deployment]]).
- **Qt's own threads can wait for the GIL under a signal-slot mutex too** (#573, #654, PYSIDE-3514): Qt Multimedia's FFmpeg
  backend destroys, on a thread of its own, objects it had connected to the Python-built `QAudioOutput`, and the
  output's wrapper asks for the GIL the first time that happens to it (PySide caches the answer per object). The
  GUI thread deadlocks against it in any call that takes a signal-slot mutex with the GIL held: a connection, the
  `QMediaPlayer` constructor, `setAudioOutput`. No rule of ours keeps Qt's thread away, so the rules keep the
  moments few. **A player keeps one `QAudioOutput` for its life**, changed with `setDevice` and `setVolume`, never
  replaced, and an engine is not built anew where the one built will do (`PlayerEngine` keeps Qt's while it stands
  in for an unusable VLC). And a `QToolButton` never holds an action that changes: its default action is applied
  again, with a new connection, at every change of icon or text, so the player's buttons are connected once
  (`clicked` → `trigger`) and copy what the action shows.
- **A `QObject` gets a parent, usually `self`, or an explicit delete** (#529). One held only in an attribute, once in
  a reference cycle, is destroyed by the cyclic collector on whichever thread allocates next, and on a pool thread
  `~QObject` takes a signal-slot mutex and then waits for the GIL the GUI thread may hold. With no natural parent,
  the owner deletes it when done (`FieldsForm.delete_later`, `LogBridge.close`, `ScraperExecutor.shutdown`); a test
  hands what it builds bare to the `delete_at_teardown` fixture.
- **Work that runs again and again reports through one `QObject` its caller owns, never one per run** (#529): a
  per-run child stays on its parent until the parent goes — a leak in an app that runs for days, on a node for
  weeks — and deleting each after it relayed proved fragile. `ScrapeJob.Relay` carries every job's outcome with the
  job as its first argument; a page reuses one `PersonaAction`; a measurement's runner is its row's child.
- **A daemon thread holds no Qt object and delivers nothing after `stop()`.** Its answer goes through `PoolRelay`, as
  every worker's does (above, #733), never by emitting on its owner; the owner stops it first thing when the window
  closes.
- **Building many objects on a worker pauses the cyclic collector** (#455, #500) — and only for that build, never
  `gc.freeze()`.
- First users: the task queue's worker ([[appendices.task-queue#teardown]], daemon for the same reason) and
  `borco_core.PresenceScan` (#464).
- **The queue never calls an idle job it cancels or removes**: one that left something behind has `abandon()`
  (`AbandonableTaskJob`, #339). A rename through the barrier runs on whichever thread asks for it, a move's on its
  job's (#635); a before-rename listener that is a widget hands itself to the GUI thread (`GuiThreadBeforeRename`) and
  waits no longer than a rename waits for readers. The barrier tells those listeners with its own lock held, so a
  rename asked on the GUI thread meanwhile waits out that bound, and the move waits in the queue; once a step runs, such
  a rename waits for the step itself. A save's path, read off a document that only hears of renames, is tracked by
  `track_announced`, which carries it across a move the GUI thread has not heard yet (`ResourceEvents.carry_renames`
  says when it has); a path just listed is tracked by `track`, as every other job's still is.
- **A file a job removes is read by the GUI through `shared_read_open`** (#741): on Windows, any other read can refuse
  the removal.
- **Reading a SQLite file another process may hold** (#731): `?mode=ro` over a WAL file leaves `-wal` and `-shm` behind;
  `immutable=1` creates nothing, but skips an uncheckpointed `-wal`. `?mode=rw` with `PRAGMA query_only = ON` reads the
  `-wal`, refuses a write and leaves nothing new; a `-wal` a crashed writer left is folded into the file on close, and
  a share's file needs `file:////server/share/…`, as SQLite refuses a host (#440, `CatalogCache.open_to_read`).

### Qt and PySide behavior

[[[appendices.code-conventions#qt-behavior]]]

Facts about Qt and PySide that cost time to find, beyond the thread rules above. QtAds' own are in
[[appendices.qt-ads]]; driving these in tests, in [[appendices.testing#offscreen-qt]].

- **Never keep the wrapper of an object Qt owns when its parent can hand it back** (#459, #488): read it per use; delete
  a child menu in a `finally` around `exec`; walk a widget's own descendants, not `nextInFocusChain()` (#487).
- **Deletion** (#529, #479): a queued signal to a Python callable posts to PySide's receiver — make the sender its own
  (`LogBridge.Marshaler`); a deleted `QObject`'s signals and methods raise `RuntimeError`; a `QObject` kept alive only
  by its children's closures deletes itself mid-destruction; `destroyed` fires parent first — closures hold a token. A
  form keeping strong references to the widgets its grids own leaves the model's receivers doubled after a teardown
  (`test_a_teardown_lets_go_of_every_model_connection`): hold `weakref.ref` (#568). A host-parented `QAction` a
  document's sub-docks make is deleted in their `teardown`, or a preview leaks one per document switch (#505).
- **A base class's `__` slot outlives its widget** on PySide 6.11 (#574, #659, PYSIDE-3376, fixed in 6.12.0): a
  name-mangled method (`self.__on_tick`) a base class connects for a subclass instance keeps being called on the
  deleted widget ("already deleted"), and `sender()` reads `None` in it. A `@Slot` does not help; a public name,
  or the method on the widget's own class, does. `OverlaySurface` keeps the `QMetaObject.Connection` handles and
  disconnects them on close and on `destroyed`, a no-op the second time; that goes with the move to 6.12 (#525).
- **Mask modifiers through `.value`** on Python 3.14 (#575, #660, PYSIDE-3507): on Windows `~` of a
  `Qt.KeyboardModifier` keeps only the bits below that member, so `modifiers & ~ShiftModifier` drops Ctrl. Write
  `Qt.KeyboardModifier(modifiers.value & ~ShiftModifier.value)` (`player_panel_keys`); that goes with the move to
  Python 3.15 (#525).
- **Qt Multimedia** (#574): `QMediaPlayer.setPosition` reports its target through `positionChanged` before it
  returns, about 110 ms ahead of any frame of it, and a frame from before the seek can still arrive meanwhile. A
  `QVideoWidget` keeps drawing a frame set on its sink after the player that decoded it let the file go, GPU
  (`RhiTextureHandle`) frames included, and after a resize.
- **Signals**: a signal-blocked `setText` hides the clear button, which emits `textEdited` — a debounce connects
  `textChanged` (#406); pressing a `QToolButton` in a QtAds dock moves the focus to the dock's scroll area, so a field's
  `editingFinished` fires before the button's action — a test patching `hasFocus` hides it (#514); trace real
  connection order (#376); state kept by a signal is as reliable as its quietest listener — compute at paint time
  (#304, #457); a `focusChanged` connection outlives its widget (#387).
- **Disabling a focused `QLineEdit` emits `editingFinished`** (#739): a slot that commits checks `isEnabled()` first.
- **Rows**: filtering the current row out of a proxy drops the current index (#344); Qt moves it inside
  `rowsAboutToBeRemoved` — defer with `QTimer.singleShot(0, self, ...)` (#387).
- **Sizing**: never from geometry before the first layout — `sizeHint()` (#377); a pane's minimum width must not follow
  its content (#457); `isHidden()` is the widget's own flag — `isVisibleTo(ancestor)` (#458); a widget made after its
  parent was shown stays hidden until `show()`; an unshown `ElidedLabel` reads `…` (#378).
- **Widgets**: `QColumnView` — `createColumn` for a delegate, `setFixedWidth(0)` for the preview (#378); a `QToolButton`
  mirrors its action but not its font; a `StrEnum` item comes back `str`; `applicationDisplayName()` falls back to
  `applicationName()` (#412); `QStatusBar.addPermanentWidget` appends rightward; the agent's conftest makes
  `NodeHost.start_later` a no-op, so a host test arms the real one, kept at import (#506; #661:
  `QTimer.singleShot(ms, receiver, callable)` fires), and its callable is a method of the receiver, a `partial` or a
  lambda, never a method of a plain object nothing else holds, which is called freed (#671, PYSIDE-3517);
  `CDockManager` works under a plain widget (#498). A row removed from a layout and `deleteLater`-ed is gone by the
  next wait — test `shiboken6.isValid`, not `isVisible` (#505).
- **Menus**: a `QWidgetAction` row owns its columns — raise `maxIconWidth` (#465); an `aboutToShow` tail keeps one
  `QActionGroup` (#402); a card list marks its current card by its buttons alone (#463).
- **Two checkable actions in one `QActionGroup` with `ExclusiveOptional` give *one or none*** (#633): a slot reading
  both actions' states does not depend on the order the group unchecks and checks them in.
- **Drag routing** (#387, #461, #485): a drag belongs to the widget that accepted its enter; a disabled widget gets
  none; an *ignored* enter hands the drag to the nearest accepting ancestor, so a filter that ignores a link passes it
  on and forwarding by hand delivers it twice (#567); a test link carries its `text/plain` too, or a `QLineEdit`
  declines it anyway; browsers end UTF-16 `text/x-moz-url` with a NUL; a `QListView` reorder
  ([[appendices.testing#offscreen-qt]]).
- **A custom delegate on Windows** (#383): editor on `option.rect`; nothing painted under it; `HighlightedText`.
- **`SimpleProperty` keeps `name` as `_Class__name`** (#497): a private method `__name` on the same class silently
  takes its place — the banner read a bound method as its text.
- **Settings blocks** (#508): exact `QFrame` direct children in child order; a platform's blocks are `QObject`
  controllers `setParent`ed before `setupUi`, then `insertWidget`ed first.
- **A settings group row shows its pages' frames, never the pages** (#731): a page that acts when shown watches its
  frame's `Show`.
- **Dialog traps** (#416): `.ui` `QTableWidget` headers fail pyright; `QDialogButtonBox` orders by role; `ScintillaEdit`
  eats Esc and shadows `setFocus`. A floating QtAds container ignores close — quit on an accepted close (#507).
- **`QDialog.open()` makes a dialog modal over its window, whatever was set** (#770): one that must block every window
  sets `ApplicationModal` and calls `show()`.
- **Glyphs**: the Phosphor fonts name their glyphs `uniXXXX` only — render a codepoint to check it (#505: `\ue30c` is
  the magnifier).
- **Layout and sizing**: a `QSplitter` takes its maximum from its children; `heightForWidth` is expanded to the minimum
  (release it before measuring) and is -1 with no text; a framed `QLabel` indents unless `indent` is 0; PySide has no
  `QWIDGETSIZE_MAX`. A hidden widget's grid row drops its spacing, a visible empty wrapper keeps it; a field on two
  viewer tabs returns a row per tab from `make_viewer_rows` (#620). A widget shown or hidden from inside a sibling's
  `resizeEvent`, during the parent layout's own pass, asks for a relayout Qt drops, and the parent keeps the old
  height: queue the change (`MessageBanner`'s *more lines* line, #709).
- **A widget placed by hand beside a row of another grid cell** (#741) is placed by the two cells' own offsets, never by
  global coordinates: the form moves one cell, then the other.
- **Views and editors**: a second view over listed rows gets no reset; two `ScintillaEdit`s share a document by
  `setDocPointer` (#575). A combo item grayed by `ForegroundRole` stays pickable (#618). `ItemListEditor` takes a
  `delegate=`, since a column delegate set later misses its `closeEditor`; a class promoted in a `.ui` needs its own
  module, or the `_ui` import is circular; a settings frame's compound control is a `ValueControl` (#578).
- **Ownership**: a Qt-made object held in an attribute (`addWidget`'s, `addSeparator`'s action) is made in Python
  instead (4ad99fa, #630); one Qt replaces (`QColumnView`'s preview column) is looked up each time (#570). Focus given
  to an off-screen widget crashed Qt once its document closed (#631). A child of a background tab is not hidden, only
  not visible, so "on screen" is `isVisible()`.
- **Painting**: `ElidedLabel` re-sets its tooltip on every resize, so pass `tooltip=` (#639); it never makes the full
  text a tooltip, which for a long value covers half the screen (#709). A `QLabel` pixmap does
  not follow the palette: build it from `recolored_svg_icon`, and redraw on `PaletteChange` and `EnabledChange`
  (#649).
- **`QTextLayout`** (#700): a `QTextLine` is a view of its layout, so a line taken from a temporary one
  (`make_layout().lineAt(0)`) is used freed and crashes the process: hold the layout in a name for as long as its
  lines are read. A layout is one paragraph and does not break at `\n`, which `drawText` does: lay the text out with
  U+2028 in its place, one character for one, so offsets into the text still hold (`LogMessageDelegate`). Its line
  heights are not `QFontMetrics`' (the leading differs by font), so paint, size and hit-testing read the one layout.
- **Qt counts text in UTF-16 units, Python in characters** (#700): an offset into a `str` handed to a `QTextLayout` is
  converted, or an emoji shifts everything after it. PySide's stub types `QTextLine.cursorToX` as `object`; it answers a
  pair.
- **`QAction.menu()` owns what it answers** (#783, PySide 6.11.1): the menu is destroyed with the wrapper, and a
  toolbar's button for its `menuAction()` goes with it. Keep the menu in a reference of your own, or find it with
  `findChildren`; never ask the action.
- **A button's text from `setIconText` is not escaped**: Qt doubles `&` only in the text it makes itself from
  `text()`, which also loses any `...` (#783).
- **The QtAds stub** `typings/PySide6QtAds/__init__.pyi` lists only the methods the code calls: one pyright calls
  unknown is added there (#624).
- **Images beyond Qt** (#650): the PySide wheels read no HEIC or AVIF, so `image_source` routes both to Pillow
  (`pi-heif` for HEIC, never `pillow-heif`, whose x265 is GPL). No HEIC encoder ships, so tests patch `Image.open`;
  AVIF tests use real bytes.

## 3. Markdown

[[[appendices.code-conventions#markdown]]]

Docs under `docs/` are markdownlint-checked (`.markdownlint.json`; MD013 line length 120, tables exempt). Also:

- Blank lines around headings and lists (MD022/MD032); inside a blockquote the separator is an empty `>` line,
  not a truly blank line.
- Spaced table delimiter rows — `| --- | --- |` — and single-space-padded cells.
- No emphasis-as-heading (MD036) — use real `###` headings.
- **By hand**: no wrapped line starts with `#NNN` — markdownlint reads it as a heading (MD018); `awk 'length>120'`
  over-counts lines with em dashes, so measure in characters; compare markdownlint's findings with `git show
  HEAD:file` first, so only new ones are yours.
- Under a spec section heading, list its GitHub issue(s) as plain list items — `- [#N: title](url)` —
  regardless of whether the issue is open or closed. Deliberately **not** a `- [ ]`/`- [x]` task list:
  a checkbox has to be ticked in a commit every time an issue closes, which is churn in the specs for
  state GitHub already tracks authoritatively. The link records *which* issues a section belongs to;
  their status is read on GitHub.
- **Cross-renderer link rendering.** Docs are read both on GitHub (blob view, PRs) and the published
  mkdocs site, which render some references differently:
  - A bare `#123` issue/PR reference autolinks natively on GitHub already; `pymdownx.magiclink`
    (`mkdocs.yml`) gives it the same treatment on the published site. Its issue-shorthand pattern
    requires digits right after `#`, so it never collides with a `[[doc#slug]]` cross-reference
    token (slug segments are never all-digit) — see "Symbolic cross-references" in
    [`docs/specs/README.md`](../README.md).
  - A plain relative link from a doc into a repo file outside `docs/` (e.g. a `.py` source file
    under `packages/`) resolves natively on GitHub, but 404s on the built mkdocs site,
    since only `docs/` is ever published. Write such links as plain relative paths regardless —
    `tools/mkdocs_relative_link_hook.py` rewrites, at build time only, any link whose target falls
      outside `docs_dir` to an absolute `{repo_url}/blob/{branch}/...` link; GitHub needs no change.

## 4. Testing

[[[appendices.code-conventions#testing]]]

Each test's docstring ends with a `**Test steps:**` bullet list spelling out the steps and checks, so intent
is readable without tracing the code — a project convention, not a pytest feature. The test stack and
how to drive it are covered in [[appendices.testing#qa-gate]].

## 5. Design rules

[[[appendices.code-conventions#design-rules]]]

Rules that came out of fixing a bug and hold beyond it, until a spec page takes them.

- **Verifying a record is plan (cache) → check (pool) → apply (cache)** (#487), dropping a finding something
  overtook; a check that must see a rename is asked once `rename_location` returns, never from a `moved` slot (#566).
- **Restored state waits for what it needs, and is saved again unchanged until applied** (#576).
- **A save compares one shape on both sides, judged against the file** (#416).
- **A write inside the rename barrier waits less than a rename waits for holders** (#512; 2 s).
- **A dialog's remembered checkbox saves however it closes** (#542).
- **A scan's flag is replaced by that root's next scan, never only added to** (#498).
- **What crosses from a library's threads carries the epoch of its source** (#319), dropped on arrival behind a
  change.
- **An optimistic overlay is let go by the write that carried it** (#571). **A queue that replaces by key keeps the
  replaced item's place.** **Waiting on a write that may be replaced** listens for the model's signal, never the
  write's own callback (#573).
- **An editor is disabled while what it shows is not safe to edit** (#573).
- **A value that belongs to the file is read once per file** (#574), never re-read on a model signal.
- **A choice that outlives one video is kept by meaning, not by id** (#618).
- **Cached rows go only when the user removes their root** (#577): an offline or unreadable root keeps them, grayed.
- **A click and the row that previews it read one function** (#649: `plan_move`), never two copies of the rule.
- **Read the firewall through its rules** (#418): `Get-NetFirewallRule | Get-NetFirewallPortFilter`.
