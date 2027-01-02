# Changelog

All notable changes to `rehuco-agent` are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the package follows
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Changelogs are per package in this monorepo, matching the per-package release tags: this file covers
`rehuco-agent` only, and its releases are tagged `rehuco-agent-X.Y.Z`. The section for the version being
released becomes the body of the GitHub Release, so each entry is written to be read there on its own.

## [Unreleased]

### Added

- **Scan Images**, on the *Content Images* toolbar and an image's context menu, reads a reference pack's images once, as
  a task, and keeps their sizes and a small working image of each in a `.rehuimg` file beside the resource. The dock
  then lays out at once and draws its thumbnails from the working images; a maximized image is still the original. A
  stopped scan goes on where it was, and a broken image is kept with its reason. Several images are decoded at once,
  while a share is asked for one at a time, and the scan waits behind the other tasks queued for the disks. *Settings* >
  *Images* > *Content Extensions* has the **Working image size** (#323, #802).
- **Viewing a reference pack does what a scan does**: an image seen once in the *Content Images* dock is drawn from the
  `.rehuimg` file from then on, and an open pack is read to its end in the background, what is on screen first and the
  active document's images before every other's. An image opened to fill the window is read before every thumbnail.
  Closing a document with images left, or a preview moving on from one, queues a scan of it behind every other task.
  Nothing is written while the resource is being moved, or where it may not be (#804).
- A scan takes the images this machine's *Excluded Files* leave out as well, since its file is everyone's. It leaves out
  what is trash on every machine: `Thumbs.db` and the like, and the folders `__MACOSX`, `.Trash`, `$RECYCLE.BIN`,
  `@Recycle`, `@eaDir` and their kind (#804).
- **Redact Images**, in the *View* menu (`Ctrl+Shift+B`), hides genitals and nipples in the *Content Images* dock and in
  its maximized view, under a blur, a mosaic or a solid color. The new *Settings* > *Images* > **Redaction** page chooses
  which parts, how sure a detection has to be, and the effect; a change is seen at once, with nothing scanned again. The
  images themselves are never changed, and *Copy* or a drag takes the original unless it is redacted too (below).
  An image nobody has looked for them in yet is shown as it is: *Scan Images* finds them in a whole pack, and
  **Tag and redact on read** in each image as it is shown, which then waits for it. It is off to start with (#325).
- The **Roots** view's maximized view holds back and redacts the images of a resource the same way the document's does.
  An image that belongs to no `.rehu` resource is shown as it is (#812).
- **Redact images copied or dragged out**, on the same page and off to start with, hands over a redacted copy, named
  `…__redacted`, from the *Content Images* dock and from a maximized view. An image still waiting to be redacted, or not
  scanned yet, is not handed over. A drag of a row in the *Roots* view still takes the original (#812).
- **Show detection markers**, on the same page and off to start with, puts small colored squares on each thumbnail of
  the *Content Images* dock and of a maximized view for what was found in its image: red for genitals, yellow for female
  nipples, gray for nothing. Every find counts, an unsure one too, whatever is redacted. An image the detector
  was not run on yet has none (#813).
- **An image a resource marks as redacted by hand, or as skipped,** is drawn that way everywhere above, in redacted
  copies too: one redacted by hand has the areas drawn for it, of any shape, in place of what was found, and its
  markers follow them; a skipped one is shown as it is, with a gray marker, and never waits. Nothing in the app marks an
  image yet (#814).
- **Several images at once** in the *Content Images* dock: Ctrl+click adds an image or takes it out, Shift+click and
  Shift with the arrows take a range, and Ctrl+A takes the whole pack, or with *Redact Images* on, what of it was
  scanned. On a folder's banner, Ctrl+click adds or takes out all its images and Shift+click extends the range over
  them; a folded folder is one item of a range. *Copy* and a drag then hand over a file for each, and the status line
  says what was left out. A copy of many runs in the background, with a banner to cancel it, and the clipboard keeps
  what it had until all are ready (#817).
- **What finds them** is chosen on the same page: a NudeNet model, downloaded from there with its size and its AGPL-3.0
  license shown, an ONNX file of your own, or a detection server on this computer. Their places are kept in the
  `.rehuimg` file. Images never leave the computer, and nothing is downloaded unasked. The installers include what this
  needs; with pip it is `rehuco-agent[vision]` (#324).

### Changed

- A click on a folder's banner in the *Content Images* dock clears the selection, whichever folder it was in (#817).
- **The macOS app needs macOS 14 or later**, for the library that runs the detectors (#324).

## [0.5.3] - 2026-12-28

### Added

- **Connect a Device…**, on the main toolbar and on *Settings* > *Local Node*, shows a QR code that logs a tablet or a
  phone in to the local node as the current user, one code for each network the node listens on, and the same one-time
  code as text. It closes once it is used. It needs the node on a network, not on localhost alone. **QR expiration**
  sets how long a code is good for, up to 10 minutes or without end, and **Re-authenticate every** after how many days
  a device has to log in again. The device gets the user's bookmarks and last viewed tutorials, and
  each tutorial's page, where its videos play (#796, #440, #797, #441).
- **Open Persona Browser** on the main toolbar: opens the scrapers' browser to log in to a site by hand, without going
  to *Settings* > *Scrapers* (#792).
- **Local node and web server buttons** on the main toolbar turn each on and off, with no trip to *Settings* >
  *Local Node*. The web server can be changed only while the node is on. While the node runs, the status bar and that
  page say how many web clients are using it (#795).
- **The log shows the local node's messages** beside the agent's own, each with the node's name, level and time (#796).
- **The local node serves HTTPS**, on this computer only unless a network is chosen. *Settings* > *Local Node*
  has **Serve web pages**, **Listen on**, the **port**, the certificate with *Inspect*, *Recreate* and *Delete*,
  links to its addresses, and on Windows **Add**, **Remove** and **Verify** for the firewall rule. Choosing a network
  asks to add the rule, which needs permission once, Windows' prompt showing the commands; the uninstaller asks whether
  to remove it (#515).

### Changed

- **Bookmarks are per user**: each username has a tree of its own for each catalog, and changing *Current user* on
  *Settings* > *Identity* shows that user's at once. **The bookmarks are empty after this update**: the tree 0.5.2 kept
  is left as it is, in `catalogs/<catalog id>.bookmarks.json` in the app's config folder. Bring it in with *Bookmarks* >
  *Import Bookmarks…*. A *Bookmarks file* chosen on *Settings* > *Roots* > *Root Catalog* has to be chosen again, for
  each user. The folder the Bookmarks dock opens at is remembered for each user too (#793).
- **The open documents are per user and catalog**: opening another `.rehuco`, or changing *Current user* on *Settings* >
  *Identity*, closes the open documents, asking about the unsaved ones first, and opens those left open there. Documents
  opened with no catalog open stay, and join the next one opened. After this update, the documents 0.5.2 left open come
  back as those of the catalog and the user open then (#798).
- **The tray icon and the local node have their own settings page**, *Settings* > *Local Node*. *System Integration*
  keeps the file association and crash dump blocks, and macOS, which has neither, no longer shows it (#515).
- **The crash dump commands run as administrator can be read**: Windows' permission prompt is given them as text, no
  longer encoded (#515).
- **Usernames are cleaned and checked**: runs of spaces and tabs become one space, none is kept at the ends, and a name
  with no letter or digit, such as `???`, is refused with the reason under the field (#793).

## [0.5.2] - 2026-12-25

### Added

- **Bookmarks**: a tree of records, folders and separators for each catalog, as a web browser's. `Ctrl+D` bookmarks the
  document in front, or edits its bookmark. The **Bookmarks** menu shows the tree, and a click on a bookmark previews
  its record; a record the catalog does not hold is red, and opens from its last known path (#780, #782).
- **The Bookmarks dock**: the folders on the left, the chosen folder's items and their details on the right. It is
  hidden until chosen in *Bookmarks* > *Toggle Bookmarks Dock* or in *View* (#781).
- **The Bookmarks toolbar**: the tree's top level as buttons, a folder's opening its menu (#783).
- **Bookmarks are dragged** in the dock, on the toolbar and in the open menu, and from one to another (#781, #784).
- **A Bookmark column** in the browsers, hidden until chosen in the header's menu (#785).
- **`bookmark:yes` and `bookmark:no`** on a browser's search line, and a search line in the Bookmarks dock that looks
  through the whole tree (#786).
- **A bookmark follows its record** when rehuco moves or renames it, and when a scan finds it in another place (#787).
- **Import and export** of a catalog's bookmarks. The file they are kept in is chosen on *Settings* > *Roots* >
  *Root Catalog*, so machines can share one; a file saved by a newer version, or one that cannot be read, is never
  written over (#780, #782).

### Changed

- **The toolbars go back to their default places once**, as the window has a new one (#783).

## [0.5.1] - 2026-12-21

### Added

- **Task priorities**: a Verify or Generate you ask for and a rename on one disk run first, and a copy that is copying
  stops for them and goes on after; the import wizard's work and the scans the app queues itself run last. Each row's
  tooltip shows its number, and asking for a task already queued adds no second row (#763, #766, #771).
- **Tasks that wait for another**: an import's content check waits for its conversion, and the scan of a root pointed
  at another folder for the clear of its old rows. Clearing a task others wait for lists every one of them first
  (#765, #767).
- **Quitting while a task runs asks**: *Finish and Quit*, *Finish All and Quit*, *Quit* or *Cancel*. A Finish adds a
  *Quit rehuco* row to Tasks, the window stays usable meanwhile, and a countdown shows when the row is due (#770).
- **Removing a root, or pointing it at another folder, asks which of its tasks stay** (#772).
- **A copying move is staged**: its copy is written in the root's temporary folder and moved into place in one step,
  so the record is never in two places at once. Its destination is reserved as soon as it is queued, with a
  `.rehumove` file saying who holds it. The folder's default name is on *Settings* > *Roots* > *Root Catalog*, and a
  root's own name is edited in the Roots view (#735, #737, #739, #744).
- **A move's progress**: the Tasks dock shows its step, how much it copied, its speed and the time left, and Cancel is
  disabled once the original is being removed (#738, #742).
- **One move per record**: another destination replaces the record's move, and one on the same disk as its staged copy
  keeps what it copied. The location field shows where the record is going, with the task's icon beside it: a click
  opens Tasks on it, a right-click its menu (#740, #741, #743).
- **Nine more sites to drop**: Domestika, Coloso, Cubebrush, LinkedIn Learning, Wingfox, Pluralsight, Learn Squared,
  GameDev.tv and CG Boost (#749, #750, #751, #752, #753, #754, #755, #757, #775, #776).
- **Search by any source's title**: a browser's search and `in:title` find a record by the title of any of its
  sources (#756).
- **Copy path** in the Roots view's context menu (#759).
- **`*` as a layout's last level** keeps the record's own name: `{publisher}/*` (#746).

### Changed

- **Breaking: `--scrape`, `--scrapers-folder`, `--output` and `--scrape-schema` are removed** from `rehuco-agent`.
  `rehuco-scrape`, in `rehuco-node`, scrapes from a terminal and tests a scraper script (#762).
- **A layout's last level must be `*` or name `{title}` or `{site_id}`**, and a layout that could put records inside
  a folder another layout spreads over buckets is shown invalid (#746, #747).
- **A copy resumed in the same session passes over the files it already copied**; after a restart it reads them back
  as before (#764).
- **The catalog cache is upgraded in place**, and the next scan reads every record again (#735, #756).

### Fixed

- **A move resumed after a crash carries on** from where it was, instead of refusing its own partial copy (#736).
- **A cancel that lands as a move pauses or resumes** takes its copy back, and Cancel is enabled again after a failed
  step (#769).
- **The Udemy scraper drops a link's query**, so a coupon link is stored as the course's own (#758).
- **The location's menu offers Copy path**, the full path in quotes, in place of Qt's Copy Link Location (#760).
- **Up or Down on a selection of tasks** keeps the rows' order (#773).

## [0.5.0] - 2026-12-08

### Added

- **3D assets**: a new *Asset* record type, with its kind, formats, engine versions, size, triangles, texture size
  and acquisition date in the editor, the browsers' columns and the filter line (`kind:`, `formats:`, `licenses:`)
  (#674, #676, #678).
- **Scan your Fab library**: *Tools* > *Scan Library…* files each item your Fab account owns as an asset record in a
  root, skipping the ones already filed; a full rescan marks the items gone from the library offline (#682, #684,
  #685).
- **Licenses**: an asset lists the licenses your account owns, each with its text, saved beside the record in a
  `.rehuterms` file; the License dock shows them, and adds, removes and reorders them in edit mode (#677, #688, #705).
- **License texts are checked against the store's**: *Refresh License* on a browser's rows and every library scan
  compare them, *Compare with Store* shows the differences line by line, and *License Update* replaces the old texts
  you tick (#722, #724, #725).
- **More pages to drop**: Fab, with the licenses the account owns and their texts, Gumroad, and The Gnomon Workshop
  (#701, #702, #703, #723, #726, #727, #728).
- **Crowded folders spread out**: `{buckets}` in a root's layout splits a level into folders named by the start of
  its names once one holds too many, and *Tools* > *Balance Buckets…* splits and joins them to the limits on
  *Settings* > *Files*. `{site}`, `{site_id}` and `{author_0}` join the placeholders (#680, #681, #707).
- **Player**: a continuous-play button; each video's length in the `T` panel, each folder's total in the tree, and
  the time watched and remaining under it (#693, #694, #696, #704).
- **Open in Explorer** (Finder, file manager) and **Open in Web Browser** on the browsers' selected rows (#679, #720).
- **Tasks that need a look** are counted in the status bar and filtered in the Tasks dock: a task that finished with
  something left over reads *Done, needs a look* and can be retried, and a move's row opens its record, source and
  destination (#633, #712).
- **A move waits** when a share goes away mid-transfer, canceling or clearing it asks whether to keep its partial copy,
  and its log names each step (#634, #713).
- **Banners** show at most *Settings* > *Logs* > *Banner lines*, are written to the log and pinned there, a double-click
  shows that record, and a result banner can be dismissed (#709).
- **Links in the log**: a library scan's lines open their record and its page (#700).
- **The Roots view's edit mode** changes a root's location and saves its root file elsewhere; *Map…* is on the
  Location row (#717).
- **Catalog caches**: *Settings* > *Roots* > *Catalog Caches* lists them, and *Tools* > *Manage Caches…* removes the
  ones you tick (#731).
- **A copied `.rehuco` is offered an id of its own** when opened, instead of sharing its original's cache (#730).

### Changed

- **Breaking: the app's files move to a `rehuco` folder without `borco` above it** (`%LOCALAPPDATA%\rehuco` on
  Windows, `~/Library/Application Support/rehuco` on macOS, `rehuco` in the XDG folders on Linux), and are not moved
  for you: with the app closed, move the old `borco/rehuco` folder up one level (#670).
- **The catalog cache is upgraded in place**, and the next scan reads every record again (#675, #676, #724, #725).
- **A restart keeps the document tabs' order** and the one in front; a document on a share waits, locked, until the
  share answers (#698).
- **The end of a video never closes the player** (#693).
- **Clear is for finished tasks only**: *Clear All Jobs* is now *Clear All Finished Jobs* (#634).
- **Videos settings** are three pages: Duration Probe, Extensions and Player (#692).
- **Copy paths as JSON** gives objects, `path` and, for an asset with license texts, `license` (#688).

### Fixed

- **The player's speed** is kept for every video, docked or maximized, and across restarts (#697).
- **A verified move removes a read-only original**, and the folders it leaves holding only files like `.DS_Store`
  (#711, #714).
- **A move that leaves many files behind** says how many, not each one (#708).
- **The window no longer freezes** when a share dies as a move finishes (#635).
- **Crashes** closing a document whose image viewer was open behind another tab, and when a dialog or catalog closed
  while a background check answered; an error when the Tasks dock switched logs during a scan (#631, #718, #733).
- **The Roots view** no longer shows a folder's row twice (#729).

## [0.4.0] - 2026-11-12

### Added

- **A video player in the app**: a tutorial's Player dock with a transport bar and keys, the whole tutorial as its
  playlist, each video resuming where it was left (#317).
- **Watch progress per user**: the Files dock shows each video's and folder's percentage, with *Viewed* and *Forget*
  on its menu; progress is written as you watch and never asks for a Save (#316, #410).
- **A choice of playback** on *Settings* > *Videos*: Qt's bundled FFmpeg, Qt with your own FFmpeg libraries (AV1 in
  software, Windows), or your own VLC inside the player, all set up on a new **Tools** page (#318, #319, #521, #580,
  #592).
- **Maximize the player** over the document, the window or the screen with a double-click; a click pauses, and `I`,
  `T` and `N` show the video's info, the tree and the notes beside it (#574, #575).
- **Scrub preview and subtitles**: dragging the seek bar shows the frame under the handle; under VLC, `V`, `Alt+V`,
  `Shift+V` and a dropdown pick subtitles, remembered per record (#613, #618).
- **Video notes, favorites and a Tree**: a Notes dock with Markdown and `B` timestamp bookmarks that seek the player,
  and a Tree dock listing the tutorial's videos with progress, favorites and notes (#571, #572, #573).
- **Roots are `.rehuroot` files** a catalog lists and other catalogs can share, each with its path layouts and
  fallbacks; a machine maps them once, through a wizard for what it cannot find itself (#514, #577, #626).
- **Add Roots** stages many folders or `.rehuroot` files at once and scans them (*Scan after adding*); `F2` in the Roots
  view edits a root's layouts, and *Settings* > *Roots* and *Root Layout Templates* hold the presets (#542, #578,
  #625, #637, #638).
- **Move a record to where its root's layout puts it** from the Location row, with a tooltip naming the full path and
  icons for network, copying and verified moves (#579, #636, #638, #639, #643, #649).
- **Move a record to another root**: a rename on one volume, a checksum-verified copy that resumes across volumes
  (#339).
- **The catalog follows the disk**: a record saved, renamed or deleted anywhere updates its row, the Roots view and an
  open document with no scan; a root that cannot be reached is grayed (#511).
- **The local node runs beside the agent**, switched on *Settings* > *System Integration*, with its state in the status
  bar (#506).
- **Unsaved changes can be kept across a quit** (*Settings* > *Session*), and reopen with their documents (#497).
- **Restore everything**: a restart brings back the preview, each browser's selection, the Roots path, maximized docks,
  lightboxes, players and a tutorial's panels (#576).
- **Server and Root columns** in the browsers, and **Copy paths** / **Copy paths as JSON** on selected rows (#627,
  #646).
- **See what holds a file** on Windows: a refused rename opens a list of the programs holding it, with *Show App* and
  *End Task* (#505).
- **The record's URL on the Description View** too, chosen on *Settings* > *Descriptions* (#620).
- **HEIC and AVIF content images** display; the setting is now *Images* > *Content Extensions* (#650).
- **`--settings-dir DIR`** (or `REHUCO_AGENT_SETTINGS_DIR`) keeps a run's settings and cache in a folder of its own
  (#494).

### Changed

- **Breaking: catalogs are `.rehuco` format 4.** An older catalog is refused: make a new one and add its roots again
  with Add Roots (#514, #577).
- **Breaking: per-user values move to a `<stem>.user-<name>.rehuser` file** beside the record on its next save, so an
  earlier version no longer sees them; a broken one locks only its own user's fields (#513, #568).
- **Breaking: the app's files move to one `borco/rehuco` folder**, shared with the node, and are not moved for you:
  copy the old `borco/rehuco-agent` files across or start afresh (#412).
- **Opening, reverting and saving no longer freeze the window**: records are read and saved in the background, and a
  save waiting for its share or a lock retries by itself, even after a restart (#497, #512, #564).
- **Pending saves** show in the status bar and the Tasks dock, where they can be inspected or discarded; closing,
  Save All and quitting wait for them (#497).
- **A save merges what changed on disk** and, when the details clash, lists the differences to pick from instead of
  overwriting; a rating no longer moves the *updated* date (#416, #497).
- **A record deleted under an open document is noticed**, its edits kept until it is back (#497).
- **The browsers no longer freeze while reading the catalog**, and show *Updated* and *Released* in local time
  (#455, #500, #623).
- **Free text in the filter line also matches authors, publishers and tags**; `in:` narrows where it looks (#647).
- **Roots view menus**: *Scan root*, *Scan all roots*, *Add Roots* and *Refresh* on root rows, *Refresh* on every row
  (#543, #644).
- **The location is the link**, with no *(open)* after it, and list editors lose their pencil button (#621, #640).

### Fixed

- **A record is listed once** however its roots and links overlap: nested roots are refused, and a banner names the
  overlap (#498).
- **The catalog stays current**: opening it scans never-scanned roots, Refresh drops deleted records, a rename from the
  Location row updates its row, and an empty catalog has its context menu (#541, #566, #570, #645).
- **Fewer crashes and hangs**: random hangs while thumbnails decode, reloading a tutorial whose videos just appeared,
  closing the preview, and closing a document while its videos were listed (#529, #619, #630).
- **Closing the main window** with a floated dock no longer leaves rehuco running unseen, and no empty floating
  window opens on start (#507, #624).
- **Long and case-folded paths**: Windows opens and scans paths of 260 characters or more, and macOS no longer has
  two root files overwrite each other by case (#628, #629).
- **A Save is no longer refused as a conflict with the app's own writes**: a Measure's lengths, or a save made just
  before (#648).
- **Saves on a share**: a save on a Samba share no longer leaves the record hidden (unhide earlier ones once with
  `attrib -h`), and a Windows save no longer fails while another program reads the record (#526, #546).
- **Text dropped on a source card's Title or Publisher** is inserted instead of refused (#567).
- **Converting a `.tc`** no longer writes an `info.user-unknown.rehuser` (#622).
- **A record at its root's top** can no longer be moved or renamed, which renamed the root's folder (#641).
- **Released in 0.3.0 but missing from its notes**: unpinning a dock could crash the app, and a document's own docks
  could end up pinned to the main window (#491, #492).

## [0.3.0] - 2026-10-12

### Added

- **What changes on disk outside the app shows without a Scan.** Moving to a folder in the Roots view lists it again and
  checks its records, and the `info.rehu` or `info.tc` above that manages it -- not when moving between the files in it,
  and not more than once every few seconds for the same folder (F5 always does); opening or reloading a document checks
  its record. A record added or edited outside the app is read into the catalog on the spot, so a zip's details no
  longer say *Not scanned yet* once its folder is listed. Everything that shows the record follows: the Browsers table,
  the Roots details pane, and an open document -- which reloads itself, or, with unsaved edits, keeps them and says on
  its banner that the file changed (Revert loads it, Save overwrites it). The end of a Scan checks the open documents'
  files the same way. The checking runs in the background, never on the window.
- **Reloading a reference pack reads its Content Images again**, so a zip changed outside the app shows with the
  document's Revert, with no Refresh of the dock as well.
- **An image can be dragged or copied out to other apps.** Drag one from the Content Images grid, from any lightbox
  (the picture or its thumbnails), from the Description's image strip, from the images editor (its list or its
  preview), or from the Roots view (a row or the picture in the details pane), or press **Ctrl+C** on the grid or in a
  lightbox (also the grid's toolbar and the context menus), and another app gets an unchanged copy
  of the file along with its pixels: Explorer, Finder, PureRef, GIMP, Krita and Blender take the file; a browser or a
  chat app takes the picture. The copy is named after where it came from — `rehu-<resource id>__pack.zip__bar__a.jpg`
  for `bar/a.jpg` inside `pack.zip` — so an image found later in a reference board or a downloads folder can be traced
  back to its resource. A record with no id yet (a `.tc`) is named by its folder instead, as is an image in the Roots
  view that no record manages. In a lightbox the drag starts on the picture, so a double-click still closes it. The
  copies are kept in the app's cache folder (`staged`) and deleted when unused for seven days.
- **The Images dock no longer adds a record's own screenshot to itself.** Dropping one of a resource's screenshots on
  its own Images dock — dragged from the app or from a file manager — is declined instead of making a numbered copy. An
  image out of the pack, another resource's screenshot (even one beside it in the same folder) and any other file are
  still taken in, and in a drop of several files only the resource's own are left out.
- The Roots view opens **images and reference packs in the lightbox**. A double-click on an image shows the images
  beside it, in the column's order, starting on it; a double-click on a zip or cbz that the catalog knows as
  reference images — a record of that type manages it, its own `foo.rehu` or its folder's `info.rehu` — shows its
  images in pack order, with no document opened. Shift, Ctrl and Ctrl+Shift choose another surface as they do in a
  document, and **Ctrl+Alt+double-click** hands an image or a zip to the system's application instead; **Open in
  external app** is in its menu and buttons too. A zip under an `info.rehu` offers no associated rehu of its own, being
  that same record, and one whose record has not been scanned yet says so in the pane rather than guess. The details
  pane describes a zip from its central directory without inflating a member: the number of files and images, the
  size unpacked and packed, and the compression method — stored, deflated or mixed — with a warning in orange for a
  method that is slow to read (bzip2, LZMA) and in red for one that cannot be read (deflate64, an encrypted member).
- The Roots view shows **the checksum state of the files a checksum record covers**. A file's row has an icon at
  the right edge of its column -- matching, not matching, no checksum, and an old, faded one when the check has
  expired or was made at another location -- and a file that did not match has its name in red. The details pane
  shows the same icon beside the file's name, and a **Checksum** row with the verdict and a **Last check** row with
  the date, how long ago -- or *expired*, or *at another location*. A file is read from its own record: `foo.checksum`
  for a `foo.rehu`, otherwise the folder's `info.checksum`, whose subfolders are covered too. A picture of an image file
  is now shown below the pane's buttons. A checksum file's default action is now **Verify old checksums**, which leaves
  a valid check alone and records the files that have none; **Verify checksums** checks every file. A screenshot no
  longer offers to create a rehu of its own. `Root Catalog` > **Automatically preview the current rehu**, also a Root
  Catalog settings page, switches off the Roots view driving the Documents preview. A checksum file's verify entries no
  longer go dead after a verify or a Refresh relists its folder (the pane rebuilt its buttons while the listing was
  still being diffed in and found no rehu beside the file). **Verify checksums** from the Roots view reports what it
  found on its row in the Tasks panel, in the document banner's words, and the rows update when it ends.
- The Roots view's details pane shows **what a record says about its resource**: for a `.rehu` or `.tc` row, or a
  folder that has one, its **URL** (a link, elided to fit, opened in the system's browser) and its **description**,
  rendered as the Description dock renders it -- same engine, stylesheet, image-width cap and previews toggle, its
  images read from the record's folder -- under a line below the buttons. The description takes the height left in
  the pane and scrolls inside it, so the details and buttons above it stay put. A field the record lacks is left
  out; a record with neither shows no line. The record is read off the GUI thread each time a row is selected, so
  the pane is as current as the file and needs no scan.
- The Root Catalog's **Roots view** is a column view: the first column lists the `.rehuco`'s roots and each further
  one a folder's contents, listed when you open it and never while it would block a rename. **Add Root** asks what
  the folder lives on before the folder. The selected root's **name** and **storage** are edited in the pane beside the
  columns — a local folder, a network share, a removable drive or a CD or DVD, each with its own icon. A root that
  cannot be listed says so: a deleted local folder is struck through, and a share, drive or disc that is away keeps its
  icon grayed out. Remove Root asks first and says how many cached entries go. A root's right-click menu has the folder
  filter and Open in file explorer, then the moves, then Remove Root, and a root's row shows its folder under its name.
  A checksum file's menu has **Verify checksums**. A folder's has **Show only rehu in this folder**, which filters the
  current browser. `F5` lists the open columns again, a folder deleted outside the app disappears, and the selection
  falls back to the nearest folder that is left. Roots are reordered by dragging the grip at the left of a root's row,
  as well as from its menu; the grip only shows while the catalog can be saved and says *Drag to reorder* when hovered.
  A dragged root behaves as a dragged location does: it leaves its place, and one shadow shows where it will land, the
  other roots closing up around it. A rename the app makes shows in the columns without a reload. A pane beside the
  columns shows the details of the selected row -- a root, a folder or a file, with a thumbnail for an image -- and a
  button for every entry of the row's right-click menu, which now also has **Open in file explorer** on a root or
  folder. Double-clicking runs a row's default action, the bold first entry of its right-click menu: a `.rehu` or `.tc`
  file or a folder with a rehu opens in Documents, any other file opens in its own application. A folder's or file's
  menu says **Open associated rehu** or **Create info.rehu** (or **Create `<name>.rehu`**) by whether it has one, and a
  double-click never creates.
- A **Root Catalog** panel beside Documents, first on the action bar and closed until a `.rehuco` is opened, when
  it and the Browsers panel both show. Each has its own entry in `View`, and closing one leaves the other.
  `Root Catalog` > `New…`, `Open…` and `Open Recent` open one file at a time, as
  does double-clicking a `.rehuco` in a file manager, and the one left open is reopened on start under its own Session
  page toggle, beside the documents'. Its roots can be
  added and removed from the `Root Catalog` menu, whose **Scan** puts one task-queue job per root that records the
  `.rehu` and uncovered `.tc` files
  found into a `.rehudb` cache in the local cache folder, and a table lists what the cache holds. A rescan reads
  only the files that changed since the last one. Double-clicking
  a row opens that resource in Documents. A `.rehuco` written by a newer build opens read-only. Neither panel has a
  toolbar: the Root Catalog's title bar holds Refresh and the Browsers' New Table Browser, and the rest is in the
  menus.
- The menu bar is five short menus, each about one thing: `File` (open and close documents, the open list,
  Settings, Quit), `Root Catalog`, `Browsers`, `View` and `Tools`. `File` and `Browsers` each list what is open, A–Z,
  with the focused one checked, and picking an entry brings it to the front; `View` no longer lists documents. `Sweep checksums…`,
  `Import Legacy Catalog…` and `Conversion Backups…` moved to `Tools`. Remove Root is also on a root's right-click
  menu.
- **Table browsers** in a **Browsers** panel of their own, beside the Root Catalog one and named like its menu:
  add as many as you like with **New Table Browser**, on the panel's title bar and in `Browsers`, each with its
  own name, columns and sort. **Rename** and **Clone** (the copy starts with the same columns) are on the browser's
  title bar and its tab's right-click menu, and `Browsers` > `Rename Browser…` renames the current one; the [x]
  deletes a browser.
  A table browser has a column for every field the cache holds: authors, title, type, path, publisher, URL, tags,
  release date, size, last update, a tutorial's three durations and its level, a reference pack's claimed and
  measured image counts, and **Format**: the file's format version, `tc` for a legacy `.tc`, and `?` for a `.rehu`
  not read since this version (a scan fills it in). The URL and the tutorial and reference-pack columns start
  hidden; the header's right-click menu shows and hides any column, and each browser remembers its choice.
  New Table Browser's menu also starts a browser from a preset: **Tutorial Columns** or **Reference Images Columns**
  shows that type's columns and lists only resources of that type. Sizes,
  durations and counts sort as numbers, and a cell with nothing in it sorts as the smallest value -- first ascending,
  last descending -- so one click on a header brings the rows lacking a value to the top (#466); hovering a size
  shows its exact bytes. Rows can be multi-selected. A rename, save or deletion made in the app changes just the
  rows it touched, keeping the selection and the sort, instead of reloading the table. Each
  catalog remembers its browsers and where they sit between runs, on this machine only. New icons for the
  roots and browser actions.
- A **filter line** over each table browser: free text plus `field:value` or `field:"quoted value"` tokens for
  `folder`, `authors`, `tags`, `publishers` and `type`, all of which must match. The rows narrow as you pause
  typing, or at once on Enter. The status line under the table counts what is shown and adds up its sizes and, for
  reference packs, its image counts, saying how many rows each total leaves out as unmeasured and how many are
  legacy `.tc` files, and after them, for the rows selected, how many there are and their sums by the same rule; the
  line shortens the selection first and holds the whole text as its tooltip; a `folder` token matches the root label
  ignoring ASCII case and the path beneath it as the filesystem does. An unknown field is flagged with a warning icon on
  the line, and the rest of the line still applies. Each browser remembers its line.
- Author names in a document's viewer are links: clicking one brings the Root Catalog forward with
  `authors:"<name>"` set on its current browser, opening a browser if none is open. Right-clicking an **Authors**
  cell in a table browser offers the same for each of the row's authors, and offers to clear the filter by one the
  line already holds; the rest of the line is kept.
- A **Shortcuts** page in Settings: search every command by name, description or key, click a key and
  press its replacement (the numeric keypad and a lone Esc included), give a command several keys, and
  choose where its keys reach. Recording a key another command uses asks whether to reassign it. The table
  sorts by any column, and the search text and sort are remembered.
- **Ctrl+Shift+M** maximizes the focused document's current dock, and restores it, as its tab button does.
- Save, Maximize current dock and the two Refresh commands can be set to **Focused document, app-wide** on the
  Shortcuts page: their key then acts on the focused document from anywhere in the app, the Log dock and
  floating docks included.
- The **Content Images** panel and the measured image count include a reference pack's loose images, not
  only those inside its archives. Folders and archives sort together, ignoring case, the pack's own
  folder first. Both honor the Files page's excluded-files globs, as checksums do.

### Changed

- **Window and dock layouts are saved in a new format, so layouts saved by an older build are ignored once.** The
  first start after updating opens the main window, every document, the Tasks dock and each catalog's browsers in
  their default arrangement. Each catalog opens with one default browser, so its old browsers and their filters are
  lost. To start completely clean, delete `main-window.json`, `document-session.json`, the `layouts` folder and the
  `catalogs` folder in the app's config folder.
- **Searching matches every word, in any order, and ignores accents.** In a table browser's filter line, `blender
  intro` now finds "Intro to Blender", with each word in the title or the path; type `"intro to"` in quotes to find
  the phrase. Case and diacritics are ignored both ways — `jose` finds "José" and `José` finds "Jose" — in the free
  text and in `authors:`, `tags:` and `publishers:` values. The search boxes of Settings, Shortcuts, the log and the
  `.tc` conversion and backups dialogs match the same way.
- **The open documents and the window and dock layouts are kept in files of their own, not the `.ini`.** The
  `.ini` had grown to about 40 KB, most of it layout data. The session is now `document-session.json`, the
  window `main-window.json`, and the default layouts `layouts/default_layout.json` and `layouts/preview_layout.json`,
  all in the app's folder beside it. **The first launch starts from the default layout with no remembered
  documents**: what the `.ini` held is not carried over. Its old `[documents]`, `[main_window]`,
  `[default_layout]` and `[preview_layout]` sections are no longer read and are left in place; delete them by hand
  to shrink the file. An older build started afterward still finds them, and opens with that old session and
  layout. Preferences stay in the `.ini`.
- **Open Recent and the restored session no longer keep files that are gone.** A rehu deleted since the last run
  is forgotten at start instead of coming back as an empty, locked *missing* tab, and drops out of `File` > `Open
  Recent` and `Root Catalog` > `Open Recent`. Only a file the drive *answered* it does not hold is forgotten: one on a
  share whose server is off, an unplugged drive or a disc is kept, shown disabled in the recents, and a document of
  the session on it is not opened but stays remembered as open, so it returns with its storage. A document on a
  network share or a removable drive now opens a moment after the window, as soon as its storage answers, instead of
  the start waiting on it; quitting never waits on it either. The Session page's **Opened documents** check is two:
  **Opened documents on local storage** and **Opened documents on remote or removable storage**, each keeping the
  choice the old one held. A root catalog on a share is reopened the same way.

- **Creating a rehu for a file takes its checksum at once.** When `foo.rehu` is first saved beside a `foo.zip` that
  the folder's `info.checksum` lists, the entry moves into `foo.checksum`, so the Roots view, the Files dock and the
  Checksums tab show the file's checksum straight away instead of *No checksum* until the next verify of the folder.
  The moved checksum reads **Not checked yet** (an old, faded icon; *Not yet verified at this location* on hover)
  until the file's first verify there, which rechecks it. A moved checksum no longer shows as *Not matching* in
  orange.
- A verify that checksums a new file says it **added** it: *Checksums verified: 210 matched, 2 mismatched, 3 added.*
  The resource's log names each one. The *unexpected* checksum icon is gone: an entry an older build left with no
  hash reads as **No checksum** in the Files dock, the Checksums tab and the Roots view.
- The current card of a document's **Locations** field is no longer filled in the selection blue: its add and delete
  buttons, shown for as long as it is current, mark it.
- A root's **Removable** checkbox is gone: what a root lives on is its **storage**, chosen when it is added and
  changed on the card under the Roots view. A `.rehuco` saved by this build is read-only in an earlier one, and a
  catalog no longer remembers the Roots table's column widths.
- The Session page's one restore check is two: **Opened root catalog** and **Opened documents**, under *Restore
  on restart*. Each decides only its own half of what comes back on start; a setting saved with the old single
  check carries over to both.
- Every text box's clear button is the style's plain × instead of the backspace glyph, and a duration's looks
  the same. The Shortcuts page's search box no longer shows two.
- Every keyboard shortcut is now read from the settings file's `shortcuts` group, falling back to its
  default, so a changed key reaches every open window and document. The defaults are unchanged.
- The Save and Refresh buttons' tooltips name their keys.
- Content Images banners name every folder the same way, by its path under the pack with an archive as one
  more folder: `/`, `foo/`, `foo.zip/`, `foo.zip/bar/`. The status line and the viewer's info overlay
  spell an image's path the same way (`foo.zip/bar/a.jpg`). The two banner boxes are now one, **Show
  banners**, and *Hide a top folder named like its zip* follows it; a saved choice carries over, banners
  on if either old box was. Inside an archive, a folder's images come before its subfolders'.
- An image named by a legacy screenshot pattern (`01.jpg`, `cover.jpg`, ...) is content: the Files panel
  lists it as such, and checksums, size on disk and duration include it. Beside the `.rehu` it is still
  offered for conversion in the Images panel. The screenshot name patterns setting no longer affects
  checksums or measurements. The next verify of an existing `.checksum` adds such files.
- What the app does to files shows at once in every place that shows them, without a rescan. When a resource is
  renamed, an open document stored inside it is re-pointed too: a member of a renamed collection folder, or a
  `.rehu` in a renamed folder. The Root Catalog table follows renames, saves and conversions. The Files panel
  follows renames, saves, conversions, screenshot reorders, deletions and drops, and finished checksum runs. It
  keeps the selection and scroll position, and stays in the same subfolder after a rename or a conversion.

### Fixed

- **A floating window holding the Browsers or the Documents dock no longer disappears.** Creating or switching root
  catalogs, closing the last document, the preview moving on to another document, or dragging the only browser,
  document or document dock to an edge of its own area deleted the whole window -- the Root Catalog, Browsers and Log
  docks with it, their toolbar buttons gone until a restart -- whenever those docks floated together. They now stay
  where they were.
- **Clicking the Roots view no longer raises "already deleted"** after a card was deleted from a document's Sources or
  Locations, or a reload rebuilt them: the card list's tab order no longer reaches the rest of the window (borco-pyside).
- **A dock no longer disappears from the saved layout for good.** A dock missing from a saved layout was restored
  as closed with no place, and saved again as missing, so it never came back. The Browsers dock vanished that way.
  Now a dock the saved layout does not mention comes back closed in its usual place, and the rest of the layout is
  kept. This applies to the main window, the documents area, each document's docks, the Tasks dock and each
  catalog's browsers.
- A floating window holding two or more docks — the Browsers and Root Catalog docks together, say —
  comes back with all of them. It used to come back empty.
- A checked, unsaved document in the `File` menu no longer touches its title in the Fusion style: the entry reserves
  two more pixels beside its marks.
- Right-clicking a table browser's header could stop showing the column menu until the app was restarted. The menu
  no longer holds on to the header it was built for, and a menu that cannot open is logged once instead of raised.
- Clearing a table browser's filter line, with its clear button or otherwise, could leave the filtered rows on screen:
  an error showing the line's problem marker stopped the rows from being read again. The rows are read first now, and
  the marker is found again each time instead of being held on to. A line edit sometimes showing two clear buttons
  (the filter line and the Location fields among them) is fixed too.
- The Documents preview no longer carries a measured image count, size or duration from one record into the next.
  Moving the preview to another `.rehu` clears what *Compute* filled, and a measurement still running when it moves
  is dropped rather than written into the record now shown. The values stored in the file are untouched either way.
- Opening a file or folder from the file manager while the window is maximized, or snapped to part of the screen,
  keeps it there. A minimized window comes back to where it was minimized from -- maximized, snapped or tiled --
  rather than to its normal size, on every platform.
- A floating dock window is no longer titled "python". A window holding one dock takes its title, as in
  "Settings - rehuco"; one holding several as tabs takes the current tab's, and one holding them side by side is
  titled "rehuco", as is the main window. The Root Catalog and Browsers docks no longer show their tab when floated
  alone, as no other dock does, and keep their title-bar buttons; the tab comes back as soon as they are docked or
  joined by another dock.

## [0.2.0] - 2026-09-27

### Added

- Each resource type shows only its own fields; a reference pack gains an image count.
- A **Content Images** panel on reference packs: the images inside the pack's archives, in a grid that
  opens any of them in the maximized viewer.
- Size on disk, video duration and image count can be measured from the content and applied on request.
- **Checksums**: generate and verify a resource, sweep a whole folder, a per-resource Checksums panel,
  legacy `.sfv`/`.md5`/`.sha*` manifests adopted, and trust tracked per location.
- A **Tasks** panel running long jobs one at a time — pause, cancel, reorder, kept across restarts — with
  a status-bar indicator and each job's own log.
- A **Log** panel for the app and one per resource.
- **Import Legacy Catalog**: bulk `.tc`→`.rehu` conversion over a folder tree, plus a Conversion Backups
  manager to discard the backups it keeps.
- **Web scraping**: drop a URL on the editor to fill it from ArtStation, Udemy or your own scraper script;
  a dropped HTML selection lands in the description as Markdown; `--scrape` and `--scrape-schema` on the
  command line.
- Screenshots can be moved, deleted (to the Recycle Bin) and converted from the Images panel; the
  screenshot name patterns are a setting.
- A **Files** panel over the resource's folder, and Reveal in the system's file browser.
- Location name templates per resource type, with replacements.
- A tray icon, off by default: closing hides to the tray, and Quit is explicit.
- Panels can be hidden, pinned to a window sidebar, or maximized in their tab; the default layout is
  saved per resource type.
- `Ctrl+W` closes the current document, with Close Missing and Close All beside it; the View menu marks
  the focused and unsaved documents.
- Table editors for authors, collections and learning paths.
- Windows crash dumps can be switched on from System Integration, and every run is recorded in a
  rotating log file.

### Changed

- Settings is a regular panel that reopens if it was open at exit (its "Restore on start" option is
  gone), returns to the last page shown, marks unsaved pages, and has many new pages.
- Screenshots open maximized on a double-click instead of a single click; the viewer's background is
  opaque and its buttons show on hover.
- The Image Previews toggle hides every image, including the Content Images grid and images in a
  description.
- Session restore can be switched off, and a restored document is read only when its tab is first shown.
- Switching document tabs is about twice as fast.
- Toolbar icons recolor at once on a theme switch.

### Fixed

- The unsaved-changes prompt names the document instead of `info.rehu`.
- After a rename, the document tab, the window title and Open Recents show the new name.
- An unconverted `info.tc` gets its folder's name on its tab, like an `info.rehu`.
- Converting a `.tc` keeps each screenshot's number, and swaps its Open Recents entry for the new `.rehu`.
- Relative paths given to a second launch are resolved before being handed to the running instance.
- Oversized or deeply nested `.rehu`/`.tc` files are refused instead of exhausting memory.

### Known limitations

- `.avif` images count as content images but do not display.
- The installers are still neither code-signed nor notarized.

## [0.1.1] - 2026-07-29

The first release to reach PyPI, so `pip install rehuco-agent` and `uv tool install rehuco-agent` now get
the application instead of the `0.0.1` name-reservation stub that had been sitting there. The application
is byte-for-byte what `0.1.0` shipped — no fixes, no new behavior, and the installers attached here are
rebuilt from the same sources. What is new is the publishing path itself.

### Changed

- The PyPI project page now shows a screenshot of the editor, and describes the package's maturity
  without naming a version series that goes stale at the next bump.

## [0.1.0] - 2026-07-29

The first release built from this repository, and the first to ship a working application rather than a
stub — published to exercise the release plumbing end to end rather than because the app is ready to be
depended on. It starts a new minor series because `0.0.0` and `0.0.1` were spent on PyPI name-reservation
stubs that contained no application.

### Added

- Edits a resource's details from a `.rehu` file: title, authors, publisher, release date, URL, durations,
  sizes, rating, level, tags, flags, and a Markdown description.
- Shows a resource's screenshots in a strip beside the fields, with arrow-key and wheel navigation, and
  control over which images the strip shows.
- Converts legacy `.tc` catalogs to `.rehu`, keeping backups it can roll back if a conversion goes wrong.
- Leaves unrecognized fields untouched across a save, and opens a file written by a newer format version
  read-only rather than rewriting it.
- Saves atomically, and remembers each file's panel layout between sessions.
- Registers as the `.rehu` handler on Windows and Linux, from the app or via `--register`/`--unregister`;
  `--version` and `--info` report the version and the current registration.
- Ships installers for Windows (`.msi`), macOS (`.dmg`) and Linux (`.AppImage`).

### Known limitations

- The installers are neither code-signed nor notarized, so Windows SmartScreen and macOS Gatekeeper warn on
  first run and have to be overridden by hand.
- On Windows the packaged executable is a GUI-subsystem binary and prints nothing to a console, so
  `--version` and `--info` report through their exit code there; a source checkout prints normally.

## [0.0.1] - 2026-06-30

Second name-reservation stub on PyPI, published a day after `0.0.0` and still carrying no application.

## [0.0.0] - 2026-06-29

Name-reservation stub, published to PyPI so the name could not be taken by anyone else. Neither this
release nor `0.0.1` was built from this repository — when both were uploaded the repository contained no
Python packages at all, so there is no source in the history that corresponds to them.
