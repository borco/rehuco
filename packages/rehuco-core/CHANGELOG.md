# Changelog

All notable changes to `rehuco-core` are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the package follows
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Changelogs are per package in this monorepo, matching the per-package release tags: this file covers
`rehuco-core` only, and its releases are tagged `rehuco-core-X.Y.Z`.

## [Unreleased]

### Added

- **`ScanImagesJob`** scans a record's content images, in its archives and loose, into a `.rehuimg` SQLite file beside
  it: each image's size, its XXH3 or why it could not be read, and a WebP working image. It goes on where it stopped,
  scans again only what changed, and drops what is known of an image once it is gone. `ScanSidecar`, `read_sidecar` and
  `scan_dump` read the file. New dependency: `pi-heif`, for HEIC images (#323).
- The `.rehuimg` also lists the images in browse order, each with the archive that holds it, and keeps the hash the
  archive records for an image as a plain value, whatever the archive's format. A scan takes every image extension the
  app knows, whichever of them the caller's settings show, and a size written alone keeps an image's XXH3 and working
  image (#801).
- **`PreviewStore`**, one per record: what is known of its images, shared by whoever reads them. Results are written to
  the `.rehuimg` in batches, and none while a move of the record is unfinished (#801).
- **`ImageExtractor`**: reads, decodes and scales content images on a few threads for whoever asks, a viewer or a scan,
  and puts the results into the record's `PreviewStore`. An image asked for twice is extracted once, one that still
  waits can be withdrawn, and a viewer can have the pixels before the working image is encoded. `ScanImagesJob` runs on
  it, so a scan decodes several images at once, and it now has the priority 10 (#802).
- **`ImageAnalyzer`**: runs the steps that look at an image, on its working image and threads of its own, for a viewer
  or a scan. An image a step ran on is stamped with the step's version in the `.rehuimg`, so it is not run again until
  the step has a newer version. Of the two steps there are (`AnalysisSteps`), `tag` has nothing to run yet and stamps
  nothing, and `redact` has once a detector is given to it. `ScanImagesJob` asks for them, `redact` only with its new
  `redaction` parameter, and `PreviewStore.missing_steps` says what an image still lacks (#803). A working image that
  cannot be read fails the request and is not remembered, so asking again tries again (#805).
- **The regions of an image that can be blurred** (`BlurBox`, `BlurClass`): `redact_step` makes the `redact` step of
  whatever finds them (`InferenceBackend`). The `.rehuimg`, at version 3, keeps the boxes, each with its probability,
  and which model found them; an older file is upgraded with every row kept. An image done with another
  model is outdated. A model that cannot be used now (`StepUnavailableError`) is logged once and is not the image's
  failure, and says so before the working image is read (`AnalysisStep.check`, `InferenceBackend.check_blur_regions`).
  `PreviewStore.blur_boxes` tells an image never looked at from one with nothing found (#324).
- **`ServerGate`** and `ServerGates`: one read at a time per server and two per local volume, the active viewer's first,
  then other viewers', then a job's (#802).
- **For a viewer that fills the `.rehuimg`** (#804): the read ranks `FULL_VIEW`, before every other, and `OPEN_PACK`,
  between the viewers' and a job's; `ImageAsker.ask` can hand out the bytes read (`on_read`) and read a known image
  again (`reread`); an asker can take working images of any size and keep its archives open.
- **`PRIORITY_IDLE`**, 20, and an **idle `ScanImagesJob`** (`idle`), for a scan nobody asked for: it keeps working
  images made at another size, and its archives open while it steps aside for a viewer (#804).
- `is_known_trash`: what is nobody's content, whatever a machine's exclusions say. A `ScanImagesJob` leaves it out, and
  takes no exclusion patterns (#804).
- `ArchiveCache`, moved here from `rehuco-agent`: reads images out of archives kept open between reads. Its `fetch`
  tells an archive that could not be read (`ContentUnreadableError`) from an image that is broken (#801).
- `ContentImageScanner.listing`: a resource's content images, and the archives and folders that could not be read
  (#323). `ContentImageScanner.loose_entries` says which of some files are its loose images, opening no archive
  (#812).
- A staged image may be a redacted copy: `staged_name` takes `redacted_suffix`, the extension it is written with,
  and marks the name `…__redacted.<ext>`; `parse_staged_name` reads the mark back (`StagedImageName.redacted`)
  (#812).
- **What is made by hand for an image, kept in the `.rehu`** (#326): whether it is hidden or skipped, its redaction mode
  and hand-drawn layers, its tags and its regions (`ImageMarks`, `read_image_marks`, `set_image_marks`), the same for
  every user, and each user's favorites (`read_image_favorites`, `set_image_favorite`). `ImageMarks.redacted_areas` says
  what is redacted in an image, `match_images` finds the marked images a re-pack renamed or changed, and
  `follow_pack_tags` carries a change of the record's tags into the images' own. A map that cannot be read in full
  makes the record read-only.
- `PartRule` and its thresholds, moved here from `rehuco-agent` (#326).
- `PROGRESS_UNIT_IMAGES`: a job that counts images (#323).

### Changed

- The `reference_images` block is at version 5: an older version of the app opens a record saved with it read-only
  (#326).
- A `.rehu` may be 8 MiB, up from 1, and a list or map in it may have 100 000 entries, up from 10 000 (#326).
- A record's `.rehuimg`, and its journal, is one of the app's own files (`FileKind.OWN_SCAN`): never content, never in a
  checksum record, and renamed with its record (#323).

## [0.5.3] - 2026-12-28

### Added

- **`rehuco_core.bookmarks`**: the bookmarks tree (`BookmarksTree`), the name of a user's file for a catalog
  (`bookmarks_file_name`) and a read-only reader of it (`BookmarksFile`), which says when a file is missing, damaged or
  saved by a newer version (#793).
- `clean_username` and `usable_username`: a username with its white space cleaned, and only if it can name a file
  (#793).
- **`last_watched`**: `record_progress` keeps when a user last watched a tutorial, in their `.rehuser`. Ticking a video
  viewed by hand does not (#794).
- `CatalogCache.last_watched` and `Catalog.last_watched`: the tutorials a user watched last, the most recent first, with
  a limit. The cache is schema v17; its upgrade reads no record again (#794).
- `CatalogCache.open_to_read`: a cache opened to be read alone, never created, upgraded or discarded, and
  `CatalogCache.row_at`: a record by its root and path (#440).
- `read_chosen_bookmarks_files`, `BOOKMARKS_FOLDER_NAME` and `CHOSEN_BOOKMARKS_FILES_KEY`: where the agent keeps users'
  bookmarks files (#440).
- `is_app_file_name`: whether a file is a record, a sidecar, a lock or another of the app's own files, by its name alone
  (#433).
- `shown_content_tree`, `ContentFolder` and `ContentFile`: a resource's files as a tree, folders before files and
  each in natural order, without subtitles (`SUBTITLE_EXTENSIONS`) and folders with nothing to show (#797).
- `clock_text`: a time spelled as `m:ss` or `h:mm:ss`, moved here from the agent (#797).
- `start_position`: where a video opens for a user, moved here from the agent (#441).

### Changed

- **`user_slug` transliterates a name** before folding it, as file names are: `Иван 2` is `ivan_2`. A name wholly in
  Cyrillic or Chinese thus keeps its state in a `.rehuser` sidecar from the next save, not in the record. **A name
  with a letter the old fold dropped gets another slug** (`Søren`: `soren`, once `sren`), and its old sidecar reads as
  another user's until it is renamed by hand. A name with accents only (`Ioan Călin`) folds as before (#793).
- `default_username` cleans the login name's white space, and is `admin` when the login cannot name a file (#793).

### Fixed

- A stored video length or position of more than a billion seconds reads as unknown, instead of failing what sums or
  shows it (#797).

## [0.5.2] - 2026-12-25

### Added

- `CatalogCache.find_by_uuid` and `Catalog.find_by_uuid`: the rows of the records carrying an id, every copy of one
  included (#779).
- `CatalogUidCondition` and `CatalogQuery.uid_conditions`: a query narrowed to the records whose ids are in a set, or
  to those whose ids are not, by the cache and by `CatalogMatcher` alike (#786).

### Changed

- **Breaking: `insert_bookmark` is `insert_timestamp`**: a line of a video's notes that carries a time is a timestamp.
  Nothing in a file changes (#788).

## [0.5.1] - 2026-12-21

### Added

- **The site scrapers live here**, in the modules of `rehuco_core.scraping`: the built-ins, the registry of a user's
  scripts, the fetchers, the scrape attempt and its retries (`scrape_with_refetches`), with no Qt, so a console command
  scrapes without the agent. `ScrapedRecordWriter` writes a scraped page as a resource folder, and
  `rehuco_core.agent_settings_file` and `ProfileSettings` read the agent's profile without Qt (#761, #762).
- **Nine more built-in scrapers**: Domestika, Coloso, Cubebrush, LinkedIn Learning, Wingfox, Pluralsight, Learn
  Squared, GameDev.tv and CG Boost (#749, #750, #751, #752, #753, #754, #755, #757, #775, #776).
- **Task priorities**: a job's `priority` (`PRIORITY_URGENT` 0 to `PRIORITY_BACKGROUND` 15), the lowest running first;
  a queued 0 asks the running job to give way when it can resume where it stopped. `TaskQueue.lower_priority` lowers
  a row and every job it waits for (#763, #771).
- **Parent jobs**: `TaskQueue.enqueue(job, parent=serial)` queues a child that never starts before its parent has
  succeeded; `JobStatus.parent` names it (#765).
- **Jobs that name their roots** (`RootedTaskJob`, `RootChange`, `tasks_of_root`), saying what removing a root or
  changing its folder means for each (#772).
- **A root's temporary folder**: named by the `.rehuroot`'s `temporary_folder` (`DEFAULT_TEMPORARY_FOLDER`, `__TMP`, by
  default), never scanned, swept or used as a destination (#735, #739).
- **Staged moves**: a copy reserves its place when queued (`MoveReservation`, a `.rehumove` file read by
  `read_rehumove`), is written in the temporary folder (`StagedCopy`) and promoted in one step; a staged move can be
  sent elsewhere on the copy's volume (`NewPlace`, `RedirectRequest`) (#737, #743, #744).
- **A job's progress**: `JobStatus` carries `step`, `rate`, `remaining` and `cancelable`, set through
  `JobControl.begin` and `pace`; `JobControl.capture` saves a running job's state from its own run (#736, #738).
- **A catalog search by every source's title**: `CatalogRecord.alternate_titles` (#756).
- **`*` as a layout's last level**, and the checks that a last level names the record (`KEEP_NOT_LAST_PROBLEM`,
  `UNNAMED_LEVEL_PROBLEM` and their kin) and that a layout does not lead into a folder another one buckets
  (`OVERLAP_PROBLEM`, `layout_overlap_problem`) (#746, #747).

### Changed

- **`.rehudb` schema v16**: each root's temporary folder name (v15) and an `alternate_titles` table (v16); upgraded in
  place, with every row read again at the next scan (#735, #756).
- **`TaskJob.cancel` and `TaskQueue.cancel` return whether the cancel was taken**: a move refuses one once its original
  is being removed (#738).
- **`CatalogSearchKey` has `titles` and `title_text`** in place of `title` (breaking) (#756).
- A copy resumed in the same session passes over the files it already copied whole (#764).

### Fixed

- A move resumed after a crash carries on from the state saved at its last phase change (#736).
- A cancel landing as a move pauses or waits takes its copy back (#769).
- The Udemy scraper drops a link's query, so a coupon link is not stored as a second source (#758).

## [0.5.0] - 2026-12-08

### Added

- **The asset type** (`ASSET_PLUGIN`, `ASSET_FIELD_NAMES`, `ASSET_KINDS`): a block of store and measured fields, and
  `licenses`, a list of `AssetLicense` entries (#674, #705).
- **License texts**: `<stem>.rehuterms` beside a record holds one text per license id (`LicenseTermsSet`,
  `read_license_terms`, `write_license_terms`), written by a record's save and kept out of its checksummed content
  (#677, #688, #705, #724).
- **A source's `site_id`**, and `CatalogCache.find_by_site_id` to find a record by its store and id (#675).
- **Prefix buckets**: the `{buckets}` placeholder, the split a move runs (`prefix_buckets`) and `RebalanceBucketsJob`;
  `{site}`, `{site_id}` and `{author_0}` join the placeholders (#680, #681, #707).
- **`inspect_checksums`**, a check of a `.checksum` record that writes nothing (#715).
- **Task queue**: `JobFailed` for a known failure logged in one line, `JobPaused(reason)`, `PartialOutputJob` for a
  job that can keep its partial output, and `JobStatus.clean` for a job done with something left over (#634, #682,
  #712, #719).
- **Moves**: a move waits when an end goes offline and logs each step (`CopyTally`, `LeftoversRemoved`); a folder left
  holding only excluded files is removed (#634, #713, #714).
- **Catalog**: `ClearCatalogRootJob`, `RehucoFile.split_copy` for a copied `.rehuco`, `count_unreachable_roots`
  (#717, #730, #731).
- `ValueRange`, an inclusive range of whole numbers written as text, for the advertised triangles and texture size
  (#701).

### Changed

- **`app_folders()` ends in `rehuco`**, with no `borco` folder above it; `ORGANIZATION_FOLDER_NAME` is removed
  (breaking) (#670).
- **American spelling** (breaking): `JobCancelled` is `JobCanceled`, `JobState.CANCELED` is stored as `"canceled"`
  (#691).
- **`.rehudb` schema v14**: asset columns, sources' site ids, formats and licenses in value tables, license checks;
  upgraded in place, with every row read again at the next scan (#675, #676, #678, #705, #724, #725).
- `UNKNOWN_PLACEHOLDER_PROBLEM` is `UNKNOWN_PLACEHOLDER_PROBLEM_TEMPLATE`, naming the unknown placeholder (#690).
- `MoveMode`, `MovePhase`, `MoveCleanup` and the record move host moved to modules of their own; the package's exports
  are unchanged (#634, #680, #712).

### Fixed

- A verified move removes a read-only original, on POSIX too (#711).
- The last step of a record's move runs off the GUI thread, and a save made meanwhile follows the move (#635).

## [0.4.0] - 2026-11-12

### Added

- **Records** (`rehuco_core.access`): `Records` loads, saves and converts a record by `ResourceKey`, merging a save
  against the `RecordVersion` it read; a metadata edit made on disk meanwhile is a `RecordConflict` (#413, #416, #648).
- **Lock files**: every write to a record, a `.rehuco` or a `.checksum` takes `<file>.lock` (`RecordFileLock`,
  `locked_record`), retrying, then failing with `RecordLockedError`; a stale lock is broken (#512, #545, #546).
- **Per-user sidecars**: each user's fields live in `<stem>.user-<name>.rehuser` (format 1), joined on read and split
  on save; an unreadable one locks only its own scope (`UserSidecarError`) (#513, #568, #622).
- **Saves as jobs**: `SaveRecordJob`, a persistable task-queue save that waits out an offline share or a held lock and
  keeps a conflict for its caller (#497, #564).
- **Task queue**: jobs run one per `chain`, chains in parallel (`ChainRegistry`, `DISK_CHAIN`); a job raising
  `JobWaiting` waits and retries (`JobState.WAITING`); `AbandonableTaskJob` cleans up when canceled (#563, #497, #339).
- **File notifier** (`rehuco_core.notify`): `FileNotifier` watches each root -- `watchdog` locally, its own SMB
  session on a share, polling as the floor -- and publishes what changed on a `ChangeFeed` (#511).
- **Catalog**: `Catalog` reads and maintains a `.rehudb`; `CatalogSnapshot` filters its rows in memory as the cache
  would; free text also matches authors, publishers and tags (`CatalogQuery.scope`) (#417, #455, #500, #645, #647).
- **Roots**: `RehurootFile`, a shareable `.rehuroot` whose `location` reads the same on every machine; `RootMappings`
  keeps where this machine finds it; `RootPlanner` and `RootOverlap` vet new roots (#498, #514, #577, #578, #626, #627).
- **Layouts**: `destination` and `destinations` render a record's place under a root from its path templates (several
  per type, `*` for the root's top), sanitized by `sanitize_name` (#577, #637, #638, #643).
- **Moving records**: `move_rehu_resource` moves a record within a root; `MoveRecordJob` moves it to another volume as a
  checksum-gated, resumable `VerifiedCopy` (#579, #339).
- **Watch progress and notes**: per-user progress (`record_progress`, `watch_totals`), notes and favorites
  (`record_notes`) on a tutorial's videos, kept for a missing file and following a rename (#316, #410, #411, #571-#573).
- **External tools and playback**: `ToolLocator` finds FFmpeg, its libraries and VLC (`VlcLibrary`);
  `read_video_format` and subtitle choice (`SubtitlePreferences`) (#317, #318, #319, #521, #580, #618).
- **App folders and images**: `app_folders()` and `default_username()` without Qt; `.heic` and `.heif` join
  `CONTENT_IMAGE_EXTENSIONS` (#412, #650).
- **Checksum logging**: `log_report_findings` logs one line per file at INFO, WARNING or ERROR;
  `ChecksumReport.unadopted` lists new files a run could not read (#642).

### Changed

- **`.rehuco` format 4** (breaking): roots are references to `.rehuroot` files; a format 1-3 file is refused, not
  migrated -- create a new catalog and add the roots again (#514, #577).
- **`.rehudb` schema v8**: one row per hardlinked file (`file_id`), each root's `.rehuroot` recorded; upgraded in
  place (#498, #577).
- **Per-user fields** move out of the `.rehu` into sidecars on a record's next save (the `.rehu` format version is
  unchanged), and writing `None` removes a key instead of storing `null` (#513).
- **`updated`** moves only when a save changes the record's metadata, not on a per-user change (#416, #648).
- **Task queue**: `JobStatus.error` is `JobStatus.message` (old queue files still read); `shutdown()` leaves every job
  as it stands instead of canceling it (#497, #564).
- **Catalog scans**: `CatalogCache.apply_root_scan` takes `identities` and reports `RootScanEffects` (#498).
- **Dependencies**: adds `watchdog`, `smbprotocol`, `anyascii`, `pathvalidate` and `python-vlc`.

### Removed

- `save_checksum_record`: use `update_checksum_record`, which applies one change under the lock (#512).
- `RehucoFile.set_storage` and `RehucoRoot`'s `path`, `storage` and `removable`: a root has a `location`, and its
  storage is detected per machine (#514).

### Fixed

- A record has one row in the catalog: scans never enter another root, skip junctions and count a hardlink once (#498).
- An atomic save no longer leaves the record hidden on a Samba share (#526).
- A save on Windows no longer fails while another process is reading the record (#546).
- Path case folds on every OS when choosing a name or matching a root (`path_key`) (#629).
- `CatalogCache.rows` reads rows and their names in one snapshot (#528).
- Renaming a file record renames its checksum entries too (#339).

## [0.3.0] - 2026-10-12

### Added

- `CatalogRecordUpdater.verify` is now three steps, so a caller can keep the disk off the thread that owns the cache:
  `plan` reads the rows' signatures, `check_records` (any thread, never the cache) compares them with the files and
  reads what changed, and `apply` writes the findings back, dropping one whose row a save or a scan rewrote, or whose
  record a rename moved, in the meantime. What `check_records` returns, `RecordsChecked`, also gives every record's
  modification time and size as it saw them, changed or not, for whatever shows a record to compare with what it
  read. `CatalogCache.locate` takes the roots when the caller has them, so planning many records asks the database
  once.
- `staged_name` names an image taken out of a resource `rehu-<origin>__<path segments joined by __>`, safe on Windows
  and macOS and capped at 200 UTF-8 bytes without shortening an id or the basename's extension; `parse_staged_name`
  reads the origin and the path back as `StagedImageName`, whose `uuid` tells an id from a location. `staging_origin`
  picks the origin: the record's id, else its location folder or stem. `stage_image` writes the image's bytes
  unchanged into a staging folder (reusing an identical copy), and `prune_staged` deletes the copies unused for an
  age. `CatalogCache.resource_uuid` is an indexed lookup of a record's id by root and relative path.
- `read_archive_facts` describes a zip from its central directory alone — files and images, size unpacked and packed,
  each compression method with its member count, encrypted members — as `ArchiveFacts`, which says whether the
  methods are slow (bzip2, LZMA) or beyond `zipfile` (deflate64, encryption). `list_archive_images` lists one
  archive's content images in pack order, the listing the content-image scanner now shares. `CatalogCache.resource_type`
  is an indexed lookup of a record's type by root and relative path.
- `RootFolderLister` also reads the checksum record that covers a listed file -- a same-stem `foo.checksum`, the
  folder's `info.checksum`, or the one a caller names above it (`covering=`) -- and returns, as
  `DirectoryListing.covered`, what
  each covered file's entry says (`CoveredFile`), under the same hold as the listing. `DirectoryClassifier.reclassify`
  names an already-read listing for another record without a second `scandir`.
- A task-queue job that satisfies `ReportingTaskJob` says what it found in one line: `JobOutcome(summary, clean)`, kept
  on the row as `JobStatus.summary` and saved with a finished job. Checksum runs report their summary this way, and
  `checksum_report_is_clean` is the rule for a clean run.
- `RootFolderLister` lists one folder of one `.rehuco` root, asked by root id and path under the root, never by an
  absolute path: a read is one `scandir` under the rename coordinator's hold, and a folder that is gone or an unknown
  root comes back not reachable rather than raising. `CatalogCache.resource_count` says how many rows a root holds.
- `RehucoFile.move` puts a root at any row, which a drag and drop of one asks for.
- `RootStorage` — what a root's folder lives on: `local`, `network`, `removable` or `compact_disk`. A `.rehuco` stores
  it per root as `storage`, read as `local` when absent, and `RehucoRoot.removable` is true for the last two.
  `RehucoFile.add_root` takes a `storage`, and `set_storage` replaces `set_removable`.
- The `.rehudb` catalog cache (`CatalogCache`): a SQLite file per `.rehuco`, named by its rehuco id inside a
  cache folder the caller names. It holds the roots, keyed by their ids, and one row per record found under
  them: the common core a browser shows, the authors, tags and publishers, and the record's size,
  modification time and content hash. It also holds the type-specific fields: a tutorial's three durations and
  its levels, and a reference pack's claimed and measured image counts. `catalog_type_fields` names the ones a
  type contributes, and a scan fills only those. Each row also records its file's format version: a `.rehu`'s
  own `format_version` (`0` when unstamped), none for a legacy `.tc` or a record that could not be read. The
  schema is versioned through `PRAGMA user_version` and upgraded forward only. A cache newer than the build, or a
  file that is not a database, is discarded and rebuilt.
  Reconciling against a `.rehuco` keeps a relabeled or re-pointed root's rows. Removing a root deletes its
  rows and frees their space. Rows can be read whole or narrowed by free text and `folder`, `authors`,
  `tags`, `publishers` and `type` tokens, each token driven from an index rather than a scan: a value token
  through the value's name index, a `folder` token through the root label (ASCII case ignored) and a `path_key`
  range beneath it, folded as the filesystem folds paths.
- A full scan of one root (`CatalogRootScan`, queued as `ScanCatalogRootJob`), and root removal as
  `RemoveCatalogRootJob`. The scan reads every `.rehu`, and every `.tc` no same-stem `.rehu` sits beside. A
  record that will not read keeps a row naming why. A root that does not list keeps its rows; a scan whose
  root went away before it finished is not applied. Each listing and each record read is held under the
  rename coordinator, so a rename waits for one read rather than the scan.
- The root scan is incremental: given the root's cached rows (`CatalogCache.signatures`), it opens only the
  records whose modification time or size changed, plus any row that could not be read before. Unchanged records
  keep their rows, and what was not found is removed. The scan job reports progress against the previous scan's
  row count. It still lists every folder, so a record nested inside a tutorial is found like any other.
- Single-record cache updates between scans. `CatalogRecordUpdater.upsert` re-reads one record after a save or a
  conversion, and a converted `.rehu` takes over its `.tc`'s row. `CatalogRecordUpdater.verify` re-reads a record
  whose file no longer matches its row. `CatalogCache.remove` drops a deleted record's row.
  `CatalogCache.apply_relocation` applies a rename's executed plan (`RehuRenamer.executed`) without reading anything:
  a renamed folder rebases every row beneath it, a file-scoped rename only its own. A record missing under an offline
  root keeps its row.
  `CatalogCache.resource_ids` names the rows at or beneath some paths, and `CatalogCache.rows(query, ids=...)`
  reads just those rows through a query, so a view can follow a change without reading everything again.
- `CatalogScanner.walk()` yields one listing at a time. Given a coordinator, it lists each directory under
  its hold and follows a folder renamed mid-walk. It can also collect uncovered `.tc` records.
- The `.rehuco` file (`RehucoFile`): a rehuco id and an ordered list of folder roots, each with a stable id, a
  label and a removable flag. Roots are added (a duplicate folder is refused, compared case-insensitively where
  paths are), removed, relabeled and moved to the top, up, down or bottom. A label defaults to the folder's
  name, numbered on a clash (`foo (2)`). Saves are atomic, unknown keys are kept, and a file newer than the
  build opens read-only.
- A reference pack's content images include its loose images as well as its archive members: whatever
  images are among the files the content walk gives the record. A loose image is keyed by size and
  modification time. Archives and folders of loose images sort together, case-insensitively, with the
  pack's own folder first. The enumeration takes the excluded-files globs the checksums take, so the two
  agree on every file.

### Changed

- `CatalogQuery.text` is now `terms`, a tuple: each term must be found in a title or a path, either one, so free text
  matches every word rather than one phrase. Terms and `authors` / `tags` / `publishers` values ignore case and
  diacritics both ways (`borco_core.fold`). The cache is schema v5: the folded title and path of each resource and
  an indexed folded name per author, tag and publisher, filled from the stored rows on upgrade (about 1 s per 100k
  resources), with no rescan. The cache remembers which `fold` wrote them and writes them again, the same way, the
  next time it opens under a different one.
- A verify reports a file it gives its first checksum as `added` rather than `unexpected`. The summary reads
  `210 matched, 2 mismatched, 3 added` (checked verdicts first), `added` counts as clean, and each added file is
  logged by name: *Checksum added for new file foo.zip*. A new file the run cannot read gets no entry and is counted
  unreadable; an older record's hash-less `unexpected` entry is read as no entry, so no record needs migrating.
- `take_enclosing_claims(rehu_path)` moves the checksum entries a new file-scoped record covers out of the enclosing
  directory-scoped record's `.checksum` into its own, as a verify of the enclosing record would. Called right after
  the record is first written, it returns `TakenClaims`, or `None` when nothing moved. `enclosing_directory_record`
  finds that record.
- A `.rehuco` is version 2: a root's `removable` flag became a `storage` (`removable` for a flagged root, otherwise
  `local`), migrated when a file is read and written back on its next save. A build that predates this opens the
  file read-only.
- An image named by a legacy screenshot pattern (`01.jpg`, `cover.jpg`, `sample-01.jpg`, ...) is content
  in every folder: enumerated, checksummed and measured like any other file. Only a `<record>NN` image
  beside its record is a screenshot sidecar. A `.checksum` written before this lacks such files, and the
  next verify adopts them as added.
- Converting a `.tc` measures `current_size` after renaming its screenshots, so the size never counts the
  images the conversion itself claims.
- A rename's executed plan is a `Relocation`, available as `RehuRenamer.relocation`. Its `relocate(path)` gives a
  path's new location, and `touches(folder)` says whether a folder's listing changed. `RenameCoordinator` passes it
  to every rename listener, which used to be called with no arguments.

### Removed

- The `screenshot_name_patterns` parameter of the content walk, the checksum runs, jobs and seeding, the
  directory classifier, size on disk and video duration: the patterns no longer decide what is content.
  Checksum, sweep and manifest jobs no longer save them in their state; an older saved state still loads.

## [0.2.0] - 2026-09-27

### Added

- Checksums — a `.checksum` record beside the `.rehu` with five algorithms, generate/verify that skip
  recently checked files, a resumable folder sweep, adoption of legacy `.sfv`/`.md5`/`.sha*` manifests,
  and per-location trust.
- Content enumeration — which files a resource covers (exclusive between nested records), the images
  inside a reference pack's archives, and measured size on disk and video duration.
- Per-type field schemas declared by each plugin.
- A task-queue engine: one job at a time, pause/cancel/reorder, optional persistence, per-job log scope.
- A rename barrier (`RenameCoordinator`) that makes running jobs and open archives stand aside for a
  rename.
- Bulk `.tc` migration: a dry-run plan over a folder tree, conversion with `.orig` backups, and discarding
  them.
- Screenshot naming patterns as a configurable regex list, and on-disk move/delete/convert of screenshots.
- A `Deleter` protocol for choosing how files are removed (e.g. to the Recycle Bin).
- Record-list editing helpers for authors, collections and learning paths.

### Changed

- Converting a `.tc` keeps each screenshot's own number instead of inferring its slot.

### Fixed

- A malformed `core.type`, or a required string field holding JSON `null`, locks the document instead of
  reading as the text `"None"`.
- A typeless document's empty block key is no longer treated as an active block.
- Switching a document's type normalizes the block being activated.
- `created` is stamped when a `.rehu` is first written.
- `.rehu`/`.tc` parsing enforces size, depth and entry-count limits.
- An unparsable legacy duration no longer imports as `0`.
- `info.tc` is treated as directory-scoped, like `info.rehu`.

## [0.1.0] - 2026-07-29

The first version carrying the library itself: `0.0.0` and `0.0.1` were name-reservation stubs built
outside this repository, so everything below is new rather than changed.

### Added

- `.rehu` documents — a model whose JSON read/write preserves unknown fields across a round-trip, plus
  the format definition, serialization, screenshots, and rename support.
- Lock derivation — why a parsed document is read-only, and the field-value coercion that goes with it.
- A migration runner and the migration chains for tutorials, reference images, and the `.rehu` core
  block, with the steps shared between them factored out.
- A plugin registry — the plugins a build ships, and an immutable index over them.
- Legacy `.tc` support — document and screenshot reading, description handling, and conversion to
  `.rehu`.
- Collection and learning-path entries, a titled index, and the shared constants.

## [0.0.1] - 2026-06-30

Second name-reservation stub on PyPI, published a day after `0.0.0` and still carrying no library code.

## [0.0.0] - 2026-06-29

Name-reservation stub, published to PyPI so the name could not be taken by anyone else. Neither this
release nor `0.0.1` was built from this repository — when both were uploaded the repository contained no
Python packages at all, so there is no source in the history that corresponds to them.
