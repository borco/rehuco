# §4. Data Model

[[[data-model]]]

## §4.1 `.rehu` format

[[[data-model#rehu-format]]]

JSON, replacing the YAML `.tc`. The full schema is being designed separately ([[field-schema#overview]], the concrete
v1 field list derived from the `.tc` format) and isn't detailed here, but its scope is settled:

**A `.rehu` is `format_version` plus a map of keyed blocks** — nothing else lives at the top level:

- **The `core` block**, holding the common fields available to every resource type regardless of plugin. The concrete v1
  list is [[field-schema#resource-types]]: `type`, `id`, `sources` (title/publisher/url per platform), `authors`,
  `released` (partial-precision date), `description` (Markdown, can embed local images), `hidden_images` (screenshot
  basenames curated out of the lightbox, [[data-model#image-meanings]]), the tag lists, the measured
  `original_size`/`current_size` pair ([[field-schema#duration-size]] — empty for a type with no files of its own, e.g.
  Collection), and the `created`/`updated` record timestamps.
- **One block per plugin**, holding that resource type's own fields ([[plugins#plugin-blocks]]), e.g.:
  - *Tutorial*: `duration` (general), `progress` (per user)
  - *Daz3D*: `installed` (per user, per box)
  - *Reference images*: `count` (general), `tag` (general and per-image), `mosaic` (per-image redaction regions)

**Why the common fields are nested rather than top-level** (they were, through format v1): a block has to be
*recognizable*, and while the common fields sat beside the blocks the only way to tell them apart was a **list of every
common field name** — which had to be maintained in lockstep forever, and still could not classify a common field added
by a *newer* build, since an unknown object-valued key is indistinguishable from an uninstalled plugin's block. Nesting
the core replaces that whole list with a single reserved name: **every top-level key except `format_version` and `core`
is a plugin block.** `core` is declared exactly like a plugin ([[plugins#core-vs-plugin]]), which is also what reserves
the name — no plugin may claim it. Unlike a real plugin's block it is never active or inactive
([[plugins#plugin-blocks]]): no document is ever `type: "core"`.

`format_version` stays at the top level because it describes the file's own layout rather than holding fields; a v1 file
is migrated in memory on load and re-stamped the first time it is saved ([[data-model#schema-version]]).

See [[plugins#overview]] for how plugins own their field sets without the core app needing to understand their shape.

A few field-level decisions carried over from the old `.tc` format, worth keeping in mind when the schema is finalized:

- `date` must support partial precision — year only, year+month, or full date — with sensible comparison/sorting across
  mixed precision.
- Fields like publisher/title and learning-path membership must support **multiple values**, not a single scalar — the
  same tutorial can be sold on more than one platform under slightly different names, and can belong to more than one
  learning path.
- A field like the old `online` flag means "is the original source still available," not "is this an online-only
  resource" — worth being careful that the new schema's naming doesn't repeat that ambiguity.
- A field like the old `complete` flag means "are all expected files present," unrelated to viewing/watching status.
- Old single-purpose boolean flags (e.g. `keep`) may eventually fold into general-purpose tags, but that consolidation
  is **deferred** — v1 keeps them as individual booleans, imported 1:1 ([[field-schema#boolean-flags]]).
- Some fields (publisher, title, author, date) are also used to generate candidate folder-name suggestions, which the
  user picks from to rename a resource's directory — a convenience feature carried forward from the old app. With
  multi-valued fields, this needs a notion of a "primary" value per field to build the suggestion from, with others as
  alternates.

## §4.2 Stable identity, independent of location

[[[data-model#stable-identity]]]

Because resources can move between folders, disks, and nodes, **path cannot be the identifier**. Every `.rehu` carries a
UUID minted once at creation time. This UUID identifies the **resource's lineage** — see
[[instances-and-dedup#uuid-is-lineage]] for why this is a
many-to-one relationship (one UUID, potentially many physical instances) rather than "one UUID, one legitimate copy."

## §4.3 One record file, and one sidecar per user

[[[data-model#single-file]]]

The record is **one self-sufficient file**, `info.rehu`: everything the resource *is* — its sources, authors,
description, screenshots, its type's fields — travels with the content in that one file, and nothing about the
resource is anywhere else. An earlier version of this section rejected splitting per-user state out of it, to keep that
property. The split is now made, for one reason that outweighs it: **per-user state is written every few seconds**
(watch progress, [[field-schema#watch-progress]]), by several users from several machines, into a file on a share.
Inside the record that is a conflict machine; beside it, in a file with one writer per user, it conflicts with nothing
but that user's other device.

- **`<stem>.user-<name>.rehuser`** holds one user's state for one record: ratings, favorites, *viewed* flags,
  progress, timestamps, notes, learning-path memberships — what the plugin blocks' `users` maps hold today
  ([[field-schema#per-user-shared]]; notes, video favorites and the notes' timestamps are
  [[field-schema#video-notes]]). `<name>` is the username, lower-cased, ASCII, filesystem-safe; Windows and macOS
  compare names case-insensitively, so the fold is not optional. The fold is `anyascii`'s transliteration, as file names get
  (#793), lower case, every run of characters outside `a-z 0-9 . _ -` one `_`, the ends trimmed of `._-`
  (`Ioan Călin` → `ioan_calin`, `Иван 2` → `ivan_2`); two names that fold alike share one sidecar, and one bookmarks
  file ([[appendices.settings-pages#bookmarks-file]]). Before #793 the fold dropped what NFKD could not take apart: a
  name wholly in Cyrillic or Chinese kept its state in the record, which it leaves at the next save, and one such as
  `Søren` was `sren`, a sidecar now read as another user's. A name with nothing left after the fold (`???`) keeps its
  state in the record, and the settings refuse it ([[field-schema#per-user-shared]]). The reserved scopes are
  sidecars too: `info.user-public.rehuser`, `info.user-unknown.rehuser`. A scope holding nothing has none. The
  extension matches the family: `.rehu`, `.rehuco`, `.rehudb`, `.rehuser`.
- **It has its own `format_version` and migration chain**, like the record and like a plugin block
  ([[data-model#schema-version]]). Its first version is a JSON object of `block key → that user's fields`, the same
  shape the `users` map held per block, beside the file's `format_version`.
- **The split is storage only.** A record is read with every sidecar beside it, joined into its `users` maps, so the
  version a save is checked against, the per-field merge and the conflict rows ([[nodes#access-seam]]) see one record;
  the version hashes the record's text and each sidecar's, so a change to either is a change. A save splits them out
  again, **under the record's own lock** (`info.rehu.lock` guards its sidecars), writes the sidecars first and the
  record last — a save cut short between the two has landed its per-user half, which the retry merges onto — and
  writes each file only when its text changes: a progress write leaves the record untouched, and a details edit every
  sidecar. A user whose state is all removed keeps a sidecar holding only its stamp, so nothing removed reads back.
- **A sidecar changed is its record changed**, for every reader: the notifier reports both, and a record's signature
  covers its sidecars, so an open document follows another device's progress as it follows any outside edit.
- **A sidecar that cannot be read** — unparsable, past a sanity cap, or from a newer build, which a save must never
  write over — locks only its own scope. The record and every other scope open and stay editable; the scope is left
  out of the joined `users` maps and named in a lock-free notice (which file, and why); a save never writes over the
  file, and refuses a write that holds fields for it. When it is the current user's own, their per-user fields (rating,
  flags, learning paths) turn read-only and the details stay editable.
- **The record's own `users` maps migrate out on save**, one time: a save of a record that still carries them writes
  each user's map into that user's sidecar, through the same lock and merge as any sidecar save
  ([[sync#overview]]), and the record without them. A record never saved again keeps its maps and is read as before.
- **The conflict dialog reads both files**: a refused save lists the record's and the sidecar's disagreements in one
  place, the same rows as today ([[nodes#access-seam]]). The agent's Save Preview and On Disk views show the files
  apart, one collapsible section each, the record first and then every user's sidecar.
- **Scans, checksums, renames and the file browser know the sidecar** as they know the screenshots: it belongs to the
  record's stem ([[data-model#resource-scoping]]), moves with a rename, is never checksummed as content, and is listed
  as what it is.
- **Private is not secret.** A sidecar's permissions are the share's; the split isolates writes, not readers.
- **Read-only media** take no sidecar beside the record; that user's state goes on the retained copy
  ([[mounts-and-storage#durable-retention]]).
- **`<stem>.rehuterms` is a record's license texts** ([[assets#licenses]]): JSON, one text per license id, one per record,
  carried by a rename and a move as the sidecars are, and bookkeeping like them, never checksummed. **It is read and
  saved with the record** (#688): a record read for a document joins it into its payload under a reserved key
  (`license_terms`, never in a `.rehu`), a save writes it, and a change to it on disk is a change to the record, so the
  signature a held document is compared by covers it. A reader that does not show or save the text -- a catalog scan --
  never opens it.
- **`<stem>.rehuimg` is what a scan or a view found in a record's images** ([[reference-images#scan-sidecar]], #323,
  #804): a SQLite file, one per record, carried by a rename and a move and never checksummed, like the others. It is
  **not** read with the record, and a change to it is no change to the record: it is written every few seconds while
  images are extracted, and an open document has nothing to read again for that.
- **A `.rehumove` is a move's, never a record's** ([[mounts-and-storage#staged-move]]): it says who holds a reserved
  place or a staged copy. It is never checksummed, never carried by a rename or a move, and never left in a record. A
  bare `.rehumove` makes the folder holding it a folder record's reserved place, not a record or an empty folder; a
  `<stem>.rehumove`, told by its stem, reserves a file record's name in its folder, alone there or not.

## §4.4 Resource scoping: directory-scoped vs. file-scoped

[[[data-model#resource-scoping]]]

- [#197: feat: enumerate a reference-images resource's content images (.zip/.cbz entries, injected extension set)](https://github.com/borco/rehuco/issues/197)
- [#222: feat: Plugin > Reference Images settings page — configurable content-image extension list](https://github.com/borco/rehuco/issues/222)
- [#198: feat: compute the content-image count — advertised_count / current_count with a measure/apply
  row](https://github.com/borco/rehuco/issues/198)
- [#250: fix: info.tc is a directory-scoped resource](https://github.com/borco/rehuco/issues/250)
- [#254: feat: a record counts only what it covers](https://github.com/borco/rehuco/issues/254)

Two patterns for what a `.rehu` describes:

- **Directory-scoped**: `info.rehu` — or the legacy `info.tc` a conversion has not reached yet, which tc4 wrote one
  of per resource directory and which is therefore directory-scoped in exactly the same sense (#250) — alongside
  `infoXX.jpg/png/gif/webp` images and an `info.checksum` record
  ([[data-model#checksums]]). Covers tutorials (flat or nested) and folder-based resources generally. The record covers
  everything in the directory **except** `info.rehu` and the `infoXX.*` images, so description/images stay freely
  editable without invalidating integrity checks.
- **File-scoped**: `foo.rehu` + `foo00.jpg`, `foo01.jpg`, ... + `foo.checksum`, describing a single file like
  `foo.zip`. Whether this must extend to **multiple files** treated as one logical resource via an explicit manifest
  block in the `.rehu` is a Daz3D-milestone question ([[daz3d-personal-database#multi-part]]), and its only remaining
  caller: reference-images resources are decided *not* to need it (#197, below), and DAZ multi-part archives share a
  stem and differ by index — a shape a naming convention may already express, unlike the `foo.zip` + `bar.zip` example
  this block was originally justified by.
- **Coexistence**: a directory may end up containing both a directory-scoped `info.rehu` and one or more file-scoped
  `*.rehu` entries (normally this shouldn't happen — it's meant to be one or the other). Rather than forbid this
  outright, the app caches and displays all such entries and flags the situation with a warning, leaving resolution to
  the user. Such a directory is also where a reader actually *sees* the situation: the files sub-dock
  ([[plugins#files-subdock]]) lists every record in the folder and makes each of the others openable, so resolving it
  starts from the same surface that shows it.
- **The rule is stated once and every layer reads it** (#250). *Which* filenames mean *this record describes its
  directory* is one predicate — `is_directory_scoped` — asked by the content walk, the content-image walk, the rename
  plan, every job label and the agent's tab title. It used to be spelled out at each of those eight places, all of them
  agreeing on `info.rehu` and all of them blind to `info.tc`: a catalog opened before conversion got five tabs titled
  `info.tc` and a `Verify checksums` that hashed the `.tc` file rather than the resource it describes, writing an
  `info.checksum` whose baseline was one small YAML file. A named `foo.tc` behaves as `foo.rehu` does, unchanged —
  the rule is about the one filename, not the extension.
- **A record counts only what it covers** (#254). Coverage is decided by **the records present**, never by what is on
  disk, and it is exclusive: a subdirectory holding an `info.rehu`/`info.tc` is out of every ancestor's content
  **wholesale** — files, subtree and all — because that record covers its own directory; a file-scoped `foo.rehu` takes
  its same-stem siblings out of the enclosing record's content, because those siblings are the whole of what it
  describes; and whatever no record claims belongs to the nearest enclosing directory-scoped record, at any depth.
  This reverses the overlap the rest of this document used to record as accepted, on one argument: **summing every
  record's measured size has to answer a library's**, which is the aggregation the catalog cache exists to do
  ([[data-model#scan-and-staleness]]), and under an overlap it cannot — a nested resource was counted once for itself
  and again for each of its ancestors. Everything downstream of the walk follows: sizes, content-image counts and
  checksums alike, since they are all one enumeration (#226). The stem is compared **whole**, so `foo.part2.zip` is
  not `foo.rehu`'s.
- **A legacy document keeps its checksum actions.** Verifying an unconverted resource against the `.sfv` a predecessor
  left beside it is the case #243 exists for, and the record it seeds is the one the converted resource inherits.
  Refusing the actions while a document is locked would have been the cheaper fix and throws that away.

What a **reference-images** resource's content *images* are is **every recognized image among its content files**
(#392): the members of each `.zip`/`.cbz` it covers — a comic-book zip being the same container under another name —
and every image lying loose in its folders. #197 first settled them as archive members only; packs that ship
unzipped are as real, and the content walk already says which files a record owns, so the images follow it rather
than a second rule. Which files those are is the walk's answer, the one checksums and size read, so a pack never
shows an image its checksum does not cover:

- File-scoped `foo.rehu` → its `foo.*` siblings and **nothing else**: the same-stem archive (`foo.zip`/`foo.cbz`) and
  a loose `foo.jpg`, never its own `foo00.jpg` screenshots. Other siblings belong to other resources or to none, and
  are never opened — a whitelist of one stem, not a directory walk with filters.
- Directory-scoped `info.rehu` of type `reference_images` → every archive and loose image under its directory **that
  no other record covers**, root and subdirectories, recursively, never its own `infoNN` screenshots. A nested
  `info.rehu` **is** a boundary (#254): a subdirectory carrying its own document is another resource, handled per its
  own type, and its images are counted there rather than here — as is a file sitting beside a same-stem `foo.rehu` of
  its own. A record claims only its own directory, so a `bar/foo01.jpg` is the enclosing resource's image. The
  overlap this used to accept is resolved by the coverage rule above, for the reason it gives.
- **Every folder holding images is a group, on disk or inside an archive, named by its path relative to the
  `.rehu`** with a trailing `/`, an archive counting as one more level: `/` for the `.rehu`'s own folder, `foo/`,
  `foo.zip/`, `foo.zip/bar/`, `baz/foo.zip/bar/`. The pack's groups run in one natural, case-insensitive order of
  their paths, folders and archives together, the root first (`/`, `Bar.zip/`, `foo/`, `xxx/xyz.zip/`); inside an
  archive, each folder's images come before its subfolders', so every group is contiguous.
- **Not** a curated list of member archives — a reference-images resource is one file or one directory; the manifest
  block contemplated above is not needed here.
- **Which files count as images is the user's to set** — inside an archive and out of one alike; the enumeration
  takes the recognized extension set as a parameter, and the `Images / Content Extensions` settings page (#222, #294,
  #650) supplies it — one editable list, one format per entry, starting from `jpg, jpeg, png, webp, avif, heic, heif`
  and resolving back to that shipped set whenever it names nothing ([[appendices.settings-pages#category-groups]]). A
  pack in a format the shipped set omits (`.bmp`, `.tif`, `.tga`, `.psd`) is a preference change, not a rebuild.
- **Counting them fills `current_count`, and only when asked** (#198) — the editor shows the measured count beside
  the stored one and stores it on an explicit apply, never on open. The two disagreeing is *information*: the pack
  was refreshed behind the app's back ([[data-model#image-meanings]]), which an automatic fill would erase before
  anyone saw it. What the pack itself claims lives separately, in `advertised_count` ([[field-schema#field-types]]).

## §4.5 Checksums

[[[data-model#checksums]]]

- [#226: feat: excluded-files settings page — one pattern list shared by the size scan and checksums](https://github.com/borco/rehuco/issues/226)
- [#203: feat: the .checksum record — per-file hash, verification date and status, generate and verify](https://github.com/borco/rehuco/issues/203)
- [#241: feat: rename-aware jobs — a rename never waits for a scan, and a job follows the resource it moved](https://github.com/borco/rehuco/issues/241)
- [#204: feat: checksum actions — generate/verify from the app as task-queue jobs](https://github.com/borco/rehuco/issues/204)
- [#245: bug: an unreachable resource reads as an empty one — a clean verify, and a generate that drops entries](https://github.com/borco/rehuco/issues/245)
- [#242: feat: periodic checksum sweep — verify a catalog recursively, skipping what was checked recently](https://github.com/borco/rehuco/issues/242)
- [#243: feat: seed a .checksum from a legacy .sfv/.md5/.sha\* manifest on first verify](https://github.com/borco/rehuco/issues/243)
- [#244: feat: checksum viewer dock — per-file status and date, with verify/generate actions](https://github.com/borco/rehuco/issues/244)
- [#254: feat: a record counts only what it covers](https://github.com/borco/rehuco/issues/254)
- [#257: feat: a pruned claim moves to the record that now covers it](https://github.com/borco/rehuco/issues/257)
- [#256: feat: import options — convert the .sfv, and optionally verify](https://github.com/borco/rehuco/issues/256)
- [#259: fix: a legacy manifest is never retired once its claim is in the record](https://github.com/borco/rehuco/issues/259)
- [#467: feat: creating a foo.rehu moves its entries into foo.checksum at once, and a verify reports new files as added, not unexpected](https://github.com/borco/rehuco/issues/467)

- **The algorithm was measured rather than inherited** (#203). This section used to say the choice was *"subject to
  change pending benchmarking"* and named nobody to run it — the only benchmarking job the specs describe
  ([[mounts-and-storage#node-benchmark]]) grades a *node's* cold-read throughput for dispatch and never compares
  algorithms. `test_checksum_algorithms_benchmark` is that comparison, kept in the repository and re-runnable with
  `make checksum-bench`: it folds one fixed 64 MiB in-memory block through each candidate, because the read loop moves
  the same bytes whichever digest consumes them, so I/O is a constant and only the fold is the variable.

  Median of 15 rounds, AMD Ryzen 5 5600, Python 3.14.6, 2026-08-04:

  | algorithm | ms / 64 MiB | throughput |
  | --- | --- | --- |
  | **XXH3-64** | **2.94** | **22.9 GB/s** |
  | CRC-32 | 7.14 | 9.4 GB/s |
  | BLAKE3 | 14.40 | 4.7 GB/s (measured, not shipped) |
  | SHA-1 | 29.41 | 2.3 GB/s (measured, not shipped) |
  | SHA-256 | 31.48 | 2.1 GB/s |
  | SHA-512 | 68.6 | 0.98 GB/s (SHA-384 measures the same; not shipped) |
  | MD5 | 70.52 | 0.95 GB/s |

  **XXH3 is the default.** Nothing outside this app reads a checksum record, so there is no interop to trade the speed
  against; CRC-32 stays available because that is what the existing catalog's `.sfv` files hold. MD5 losing to SHA-512
  is not a mistake in the table: SHA-2 has hardware acceleration on this CPU and MD5 has none. Every candidate is far
  above any disk this reads from, so a sweep is I/O-bound whichever is chosen — what the choice buys is headroom for
  the day the storage is not the bottleneck.

  **Five ship, and only five**: XXH3 for what is written, and CRC-32, MD5, SHA-256 and SHA-512 because those are the
  spellings a legacy manifest is realistically written in, so an entry seeded from one (#243) stays checkable. SHA-1,
  SHA-224 and SHA-384 were **dropped from the shipped set** — nothing writes them, they are not what the legacy
  catalog's manifests hold, and every offered algorithm is a row in a radio group about a question most users never
  ask. Naming an algorithm
  costs a line; *offering* it costs the reader's attention, and a longer list makes the one that matters harder to
  find. Dropping one is safe because the record already answers for it: an entry whose hash sits under a key this
  build has no algorithm for is **`malformed`** — reported, and carried through byte-for-byte. It is never re-hashed
  under the current algorithm, which would replace a claim that was never checked with one that trivially passes.
  That is the same rule as *a new hash is only ever kept for a matched file*, reached from the other direction.

  **`gxhash` was measured and rejected** (0.7.0, MIT). At **23.3 GB/s (64-bit) / 28.9 GB/s (128-bit)** one-shot it is
  the fastest thing tested, and it is unusable here: upstream states plainly that *"GxHash is not an incremental
  hasher, and all inputs provided to the `update` method will be accumulated internally"*. Through the chunked read
  loop this app actually uses it measures **0.09 GB/s** — 100× slower than CRC-32 — while buffering the whole input,
  which for an 8 GB video means an 8 GB resident buffer. A hash that must see the file in one piece cannot hash the
  files this catalog holds.

- **The read chunk is 1 MiB**, from the same benchmark's 64 KiB–16 MiB sweep: below 256 KiB the per-`update` call is
  visible on the cheapest fold (CRC-32 costs 4% more at 64 KiB), above it nothing changes but the resident buffer.
  It is also the granularity at which a running job releases a file handle, so a rename never waits longer than one
  chunk read (#241).

- **Every algorithm ships; the set is closed.** `xxhash` (BSD-2-Clause) is a dependency, and the SHA-2 family and MD5
  come from `hashlib` — so an algorithm is added by editing one file, never by dropping a package into an install, and
  there is no optional-backend path to reason about. **BLAKE3 was dropped**: it existed to be written in `b3sum`'s
  format for an external checker to verify, that interop is gone, and it folds a third of XXH3's throughput. What a
  record written by some *other* build names, and this one has no entry for, is a question for whoever reads the
  record — it is not answered by keeping an entry that cannot hash anything.

- **A `.checksum` is a record of verification over time, not a manifest** (#203) — per content file: which hash, when
  it was last checked, and what the answer was. That is what lets a sweep skip what was checked recently (#242), and
  it is not expressible in any format an external checker reads, so `cfv` interop is dropped deliberately. The record
  is **read** by one more surface than the runs: the files sub-dock reports it per file
  ([[plugins#files-subdock]]), and its *checked recently* glyph is defined as *what a verify would skip* — which is why
  the staleness rule is one shared predicate rather than arithmetic each caller repeats, since a second copy is how
  that glyph would come to promise something a run does not honor. **Trust is per location and per machine**
  (#357, #358): a folder copied or moved elsewhere carries its record's dates along, but a stamp only counts where
  it was earned, so the copy reads unverified until re-verified where it now sits. That trust is tracked in a local
  cache rather than in the record itself — every machine keeps its own, so two machines seeing one share under
  different mount points never distrust and rewrite each other's anchor. The record itself is JSON,
  sits beside the `.rehu` under the same stem (`info.rehu` → `info.checksum`), and carries its own `version` for the
  migration chain to climb:

  ```json
  {
    "version": 1,
    "files": [
      { "name": "foo1/bar1.zip", "crc32": "42342424",
        "verified": "2026-08-04T23:34:56Z", "status": "matched" },
      { "name": "bar2.zip", "xxh3": "0123456789abcdef" },
      { "name": "foo3/bar3.zip", "xxh3": "42342424",
        "verified": "2026-08-04T23:34:56Z", "status": "mismatched" }
    ]
  }
  ```

  `name` is relative to the `.rehu`, POSIX-separated, never absolute and never escaping the directory. **The hash key
  is the algorithm tag**, at most one per entry and present only once hashed — which is how *record which algorithm was
  used per entry* is satisfied literally, and it is genuinely per entry, so `crc32` and `xxh3` entries sit side by side
  and changing the configured algorithm invalidates nothing. A recorded `status` is `matched` / `mismatched` /
  `missing`; a run also *reports* `added` (a file it gave its first hash, recorded `matched`) and `malformed` (an
  entry the reading build cannot read, which costs itself while its neighbors still verify), and writes neither.
  `bar2.zip` above has a hash and no date or status: a claim moved in from another record and not yet checked by this
  one, which reads as needing a recheck. An entry with **no** hash says nothing about its file and reads as no entry
  at all — the `"status": "unexpected"` older builds wrote for a file they could not read is one (#467).

- **Generate and verify take the same selection**, because they are two halves of one workflow and a selection meaning
  different things in each would be a trap: which files (one, a set, or everything), and a staleness window whose
  *absence* is how force is expressed — no separate force flag to drift out of step. **A targeted generate re-baselines
  exactly the named entries and carries every other byte-for-byte**, which is what makes the real loop work: verify,
  inspect what came back `mismatched`, decide whether the change was genuine (an archive legitimately repacked; or
  corruption with no backup, where keeping a checksum that can only ever fail helps nobody), then re-baseline just
  those files without re-reading the terabyte that was fine.

- **Migration happens in one pass, and never launders corruption** — with *Update checksums on verify* on, an entry
  recorded under a non-default algorithm is read **once** and fed to two digests at the same time, its own and the
  default. The *recorded* algorithm decides the verdict: if it matches, the old key is dropped and the new replaces it;
  if it fails, the entry is `mismatched`, keeps its old key, and the new hash is discarded. Blessing bad bytes under a
  new name would produce a record that then looks clean forever.

- **A sweep adopts** a content file with no recorded hash — hash it, date it, record it `matched` — and reports it
  `added`, naming each one in the resource's log. A file goes from *no checksum* to *verified* in one step, so there
  is no state in between to show; one the run cannot read gets no entry and is counted unreadable (#467).

- **A run's log names each file, at a level that says how bad it is** (#642); the summary, prune and move lines stay
  INFO. The verifier itself does not log: one function in `checksum_jobs` reads its report, for a single verify and
  for each resource of a sweep alike.

  | Level | Case |
  | --- | --- |
  | INFO | a new file whose checksum was added |
  | WARNING | a listed file that is missing |
  | WARNING | a new file that could not be read, so no checksum was added (`ChecksumReport.unadopted`) |
  | WARNING | a listed file that could not be read |
  | WARNING | a malformed entry; one line for those with no name |
  | WARNING | a resource with no checksum record, so nothing was verified |
  | ERROR | a file whose checksum failed |

  A single verify with no record is refused before it starts, and the queue logs that refusal at WARNING too.

- **A resource checksummed before this app existed is verified, not baselined** (#243). The catalog carries `.sfv`
  files written by tutcatalog4 and by external checkers, with `.md5`/`.sha*` here and there. Those suffixes were
  already recognized as bookkeeping so they never count as content, and nothing writes one — but nothing *read* one
  either, so a resource checksummed for years read to this app as a resource with no checksums, and its first verify
  would have recorded today's bytes as `matched` about bytes nobody ever compared. The old file is a **claim, made
  when the files were known good**, and it can still be checked today. A verify that finds no `.checksum` and does
  find a **same-stem** manifest beside it — `info.sfv` next to `info.rehu` — seeds its entries from that file and
  behaves as a verify against them, writing the `.checksum` once at the end. Six decisions carry it:
  - **Seeding produces entries, not a second kind of run.** Each line becomes `{name, <algorithm>: <digest>}` with no
    date and no status, which is a shape verify already knows: present files are hashed and compared under the
    algorithm the *suffix* named, an absent one is `missing` and **keeps its recorded hash** so the claim survives the
    file's return, and content the manifest never listed is adopted exactly as any unlisted file is. `only`, the
    staleness window, the progress denominator and the migration therefore compose for free — a seeded `crc32` entry
    read with *Update checksums on verify* on is checked as `crc32` and re-recorded as XXH3 from the same single read,
    and the corruption rule is unchanged.
  - **Seeding is finding a record, not creating one**, so it happens with *Create missing checksum on verify* off.
    That setting means *start from an empty record when there is nothing at all to start from*, and a resource with a
    `.sfv` has something. A manifest that yields no usable entry yields no record either, and the run refuses as it
    would have before — the setting's meaning is untouched.
  - **A resource with no content still gets its record, an empty one** (#685). A store item filed by a library scan
    is metadata alone until its files arrive, and a run over it has nothing to hash. Generate, and a verify with
    *Create missing checksum on verify* on, write a record that lists no file, which says *checked, and nothing to
    check*: without it the next verify finds no record at all, and a move that verifies its original is refused. The
    record is written once, and a later run that still finds nothing leaves the file alone. A run over a selection
    of names starts no record, so a typo leaves nothing behind, and neither does a resource whose content could not
    be read, which is not one with none.
  - **Only content is seeded, and *not there* is not the same as *excluded*.** A name that resolves to a file today's
    enumeration leaves out — a screenshot, a `Thumbs.db`, another record's bookkeeping — is dropped, because a
    predecessor was free to checksum files this app deliberately does not, and carrying such an entry would make every
    screenshot edit a permanent `mismatched` in a record that can never come clean. A name with nothing there at all
    is the opposite case and is kept: it is the claim about a file that has gone.
  - **One manifest is read, by a fixed suffix precedence** — `sha512`, `sha384`, `sha256`, `sha224`, `sha1`, `md5`,
    `sfv` — and the others beside it are reported ignored. Merging several is not worth the ambiguity about which one
    wins per file, and a silent pick would be worse than a stated one. A suffix naming an algorithm the shipped five
    omit is passed over rather than chosen and then failed, so a readable `.md5` is not shadowed by a `.sha1`.
  - **A line this build cannot read costs itself** — reported, and the rest of the file still seeds — the same rule a
    malformed record entry is under. Names are normalized to POSIX `/` (these files mix separators freely) and must
    land *inside* the resource; an absolute name, a drive letter or an escaping `..` is dropped and never resolved.
    Encoding is UTF-8 falling back to cp1252, since a non-ASCII filename in a file a Windows tool wrote years ago is
    a cp1252 byte sequence rather than invalid UTF-8 to give up on.
  - **A manifest is retired once its claim is absorbed** (#259) — the run that wrote the record renames `info.sfv` to
    `info.sfv.orig`, and every weaker same-stem manifest the precedence passed over with it. The sixth decision, and
    the one this section shipped without: it was made in the seeding module's docstring rather than here, so the design
    went out with the question unasked. Leaving the file is not the harmless no-op it reads as. Nothing consults it
    while the record is there, so it surfaces nowhere and looks inert — and it becomes the authority again the moment
    the record is lost or deleted, at which point a verify re-seeds from it and reports `mismatched` for every file
    legitimately changed since; after *Update checksums on verify* has re-keyed the matched entries the two cannot even
    be reconciled to detect that one supersedes the other. **Renamed, not deleted**: `.orig` is the conversion's own
    backup suffix ([[acquisition-tooling#convert-mechanics]]), so a retired manifest joins the resource's retained
    backup pair for Discard with no new vocabulary, and the content walk already skips it. No marker is needed and none
    is written — the run that absorbed the claim is the one retiring it, which is also the moment *unrepeatable if the
    record is lost* is at its weakest, the record having been written atomically from that very file a moment earlier.
    A manifest naming an algorithm the shipped five omit is **not** retired: nothing read it and nothing considered it,
    and a build that ships that algorithm can still use it.

  It is **one-way and it happens once**: from then on there is a `.checksum`, so the next verify reads that and the
  legacy file is never consulted again — and it is renamed aside, by the decision above, so that stops being a promise
  about what nobody reads and becomes a fact about what is there. **It is never deleted**, only retired: it stays
  out of the content set either way, and deleting it would make the step unrepeatable if the new record were lost —
  which retiring, being one rename away from undone, does not.
  Normalization lives in the conversion, which is the seam that knows the file came from a Windows tool; the record
  reader stays strict and is **not** taught to normalize, since a reader that did would make one `.checksum` mean
  different things to a Windows agent and a Linux node.

- **Seeding is also an operation of its own, and it hashes nothing** (#256). The step above happens *on the way past*
  a verify, which then reads every file — fine for one resource a person is looking at, useless for a catalog-wide
  migration, which would have to read the whole library to carry claims it has not been asked to check. So a
  **seed-only** call writes the record from the manifest and stops. It is what a bulk import runs, once per converted
  resource, and it is **not optional**: there is no version of *converted* that leaves a years-old claim behind as a
  file nothing reads. Two things make it safe to stop there. The entries land **dateless**, and a dateless entry is
  never fresh whatever the staleness window, so the next sweep checks every one of them with no force asked for and
  nobody tracking which resources were done — a converted-but-unread catalog is **self-healing** rather than a state
  to remember. And a resource that already has a `.checksum` is **left alone**, the same one-way rule: the record is
  what supersedes the manifest, and re-seeding over it would replace dated verdicts with an old claim. An unreachable
  resource refuses (#245) rather than seeding a record whose every line would read as a claim about a file that has
  gone. Where a record *is* already there and a manifest is still beside it, the remediation below applies instead.

- **A record can be checked without the app, and the check writes nothing** (#715). `inspect_checksums`
  (`rehuco_core.checksum_inspection`) is the third reader beside a verify and the files sub-dock: it reads the
  record and the files it lists, hashes under each entry's own recorded algorithm through the same `digest_content`,
  and answers in a verify's `ChecksumReport`, so a line in a terminal and a line in the log say the same words. What a
  verify *maintains* it leaves out: no date, no adopted file, no prune or hand-over, no seeding from a legacy manifest,
  no trust registered, no lock -- so a share the app is using sees nothing of the run and a read-only disk can be
  checked. An entry the coverage rule would prune is checked like any other, since deciding whose claim it is belongs
  to a run that edits. **Files without a checksum** are `enumerate_content_files`' answer less the record's hashed
  entries (an entry that cannot be read still covers its file), so the check and the app agree on what is content, and
  **`--no-checksum`** reads nothing: the report's `present` is that answer, never written to a record. The command is
  `rehuco-verify-checksums`, a command of `rehuco-node` (#732: `uvx --from rehuco-node rehuco-verify-checksums`); it
  takes the excluded files from core's defaults and each `--exclude`, never from the app's settings, and never records
  a result.

- **A record written before its manifest was absorbed is remediated, not left** (#259). What retirement leaves is a
  clean rule going forward and a catalog that predates it — resources hand-converted into `.rehu` + `.sfv` +
  `.checksum`, where nothing in the files says whether the record came from that manifest or was baselined
  independently of it. The answer is a re-seed that **merges** rather than overwrites:

  | record entry | named by the manifest, not excluded | outcome |
  | --- | --- | --- |
  | any | **yes** | digest replaced with the legacy claim, `verified` **cleared** |
  | any | no | **untouched** — digest and date kept |

  So a file added after the manifest was written keeps its baseline and its timestamp, and a `missing` entry the
  manifest never mentioned keeps its claim about a file that has gone; only what the manifest is actually
  authoritative about is reset, and it is re-checked, honestly, on the next verify. A name the manifest carries that
  the record has never held becomes an entry, since it is a claim held nowhere else. The exclusion half is
  **inherited, not built** — a line naming something the enumeration leaves out never becomes an entry at all, so it
  can clear nothing — and the manifest is retired afterward, as above. This is remediation and is **allowed to be
  narrow**: the seeding path no longer produces the state, and the door it once recurred through — a revert
  restoring a retired manifest wholesale beside the record it deliberately kept — is gone along with Revert itself
  ([[acquisition-tooling#convert-mechanics]]). The state now only ever originates in a catalog hand-converted before
  retirement existed, never regenerated by anything the app still does. So the merge takes no options and
  generalizes to nothing.
  The bulk import is where it is offered, since that is where a legacy catalog is already being walked
  ([[acquisition-tooling#tc-to-rehu]]).

- **A verify has three modes, not two, and the fourth is refused** (#256). Two independent choices — may this run
  *create* a record, and may it *seed* one — make four combinations, and one of them is incoherent:

  | create | seed | |
  | --- | --- | --- |
  | off | on | the ordinary verify — seed from a manifest, else refuse (#243) |
  | off | **off** | **check what is recorded** — refuse where nothing is |
  | on | on | the sweep with *Create missing checksum on verify* (#242) |
  | on | off | **refused** |

  The middle one is what a run queued *behind* a seed asks for: the claim is already in the record, and seeding again
  would spend the resource's one seed on a file that has been read. It also dissolves an ordering question rather than
  answering it — a check that somehow runs before its record exists costs a `stat`, refuses with a sentence, and Retry
  is the recovery, so nothing has to arrange the two. The last combination would adopt every file on disk as a fresh
  baseline while a perfectly good manifest sat beside it unread, which is precisely the throwing away of an old claim
  seeding exists to prevent; a **generate** says that honestly and is what a caller who means it should ask for.

- Checksums cover only **immutable original content** — the actual tutorial/resource files — never `.rehu` or the
  `infoXX.*` images, which are designed to be freely editable.
- **What a resource's content *is* is computed once and shared** (#226) — `rehuco_core.rehu_content_files` resolves it
  from the `.rehu` path, and both the size-on-disk scan and checksum generate/verify read that one answer. A file
  summed by one and skipped by the other is a bug with no honest resolution: a verify would report an
  *unexpected new file* the size the user was shown already counted.
- **Two tiers of exclusion, and only one is the user's.** **Structural** — **every record** a scan meets, at any
  depth, together with the files that belong to it: its `<record>NN` screenshots (`<record>NN` plus an image
  extension, the same shape [[data-model#image-meanings]] defines, so a numbered *video* stays content) and its
  `<record>.checksum` record -- and the legacy manifest suffixes a predecessor or an external checker may have left
  beside it -- and its `<record>.rehuimg` image scan (#323). Not only the scanning resource's own — a nested
  `bar/info.rehu` and a file-scoped `baz.rehu` in the tree bring their own bookkeeping, and all of it is skipped. **Find the records
  first, drop what each one claims, and count what is left** — with two conditions that fall out of that order.
  A record claims **only its own directory**, since screenshots and a manifest are its siblings: a root
  `info.rehu` does not reach down and claim a `bar/info00.jpg` that has no `bar/info.rehu`, while a
  `baz/info00.jpg` beside `baz/info.rehu` is skipped. And **the record has to exist** — a name is bookkeeping
  because a record claims it, never because of its shape, so `xxx00.jpg` with no `xxx.rehu` and `yyy.sfv` with no
  `yyy.rehu` are ordinary files that merely look like bookkeeping. **A record is a `.rehu` or a legacy `.tc`**
  (#250) — so an unconverted `info.tc` is its directory's bookkeeping and claims the `info.sfv`, `info.checksum` and
  `infoNN` siblings beside it, exactly as the `info.rehu` replacing it will. Otherwise the same directory measures a
  different set the moment it is converted, for a reason that has nothing to do with its content, and a claim seeded
  from the old manifest (#243) would describe a resource that no longer exists. **A pattern-matched image is
  content** (#393, [[acquisition-tooling#screenshot-schemes]]). `01.jpg`, `cover.jpg`, `sample-01.jpg`, `file(2).jpg`
  and `file-01.jpg` carry no record's name, so they are screenshot *candidates* only: the images dock offers to convert
  one in the record's own directory, and until a conversion renames it to `<record>NN` it is content like any other
  file, checksummed and measured. Below the record's directory such a name is never even a candidate. A shape alone
  never makes a sidecar, so a reference pack's own `001.jpg` counts at every depth. A conversion measures
  `current_size` after its renames, when the screenshots it claims have become `<record>NN` sidecars.
  **A retained `.orig` conversion backup is
  structural as well** (#253) — `info.tc.orig` and, where #259 applied, `info.sfv.orig` — and is the one exception to
  that last condition: a backup belongs to the directory it sits in rather than to a stem, so there is no record to
  look it up against, and **any** `.orig` counts. That definition is asked of the backups module rather than restated
  here. A bulk import retains this small backup pair by default, so
  counting it would bake each converted resource's own `info.tc.orig` into its first checksum baseline, and
  discarding it afterward — the encouraged cleanup — would then report a missing file for every resource in
  the catalog. It is deliberately not
  editable, and the reason is mutability rather than ownership: a record, its screenshots and its manifest can
  change at any moment, so a size or a manifest that counted them would need recomputing every time anyone edited a
  description or added a screenshot. Excluding them is what lets a measurement stay valid until the *content*
  changes. A nested record's real content leaves too, but under the coverage rule rather than this one (#254): the
  subdirectory holding it is out wholesale, and a file-scoped record's same-stem siblings are its own
  ([[data-model#resource-scoping]]). **Junk** — `Thumbs.db`,
  `ehthumbs.db`, `desktop.ini`, `.DS_Store`, `._*` by default — is the tier the `Files` settings page
  (#226, #298) edits, as filename globs matched case-insensitively. `Thumbs.db` earns its place because Windows still
  writes per-folder thumbnail caches on network shares ([[packaging-deployment#ts230-as-nas]]), and `._*` is the
  macOS AppleDouble residue that appears for the same reason; neither is content, and both change a size and a
  checksum without anyone touching the resource.
- **The junk list falls back to the shipped defaults when it names nothing** — empty, absent or unreadable. Falling
  back to *no exclusions* instead would silently start counting every share's `Thumbs.db`, which is the churn the
  list exists to prevent.
- **Exclusions govern the directory-scoped case only.** A file-scoped `foo.rehu`'s content is its same-stem siblings
  — a whitelist named by the `.rehu` itself ([[data-model#resource-scoping]]) — so a neighboring `info.rehu`,
  `bar00.jpg` or `bar.zip` is out of scope *before* any pattern is consulted, and emptying the list cannot change
  that.
- **The record does not store the list it was generated under, and it does not need to** (#203, answering this
  section's own open question). Verify checks *what the record lists*: every file with a recorded checksum is hashed
  and compared, so matched / mismatched / missing are decided without consulting the setting at all. The exclusion
  list decides what gets hashed at **generate** time, and at verify time it shapes one thing — the list of content
  files the record does not cover, which is advisory and never makes a resource dirty. So a changed junk list can move
  a file in and out of that advisory list and can never turn a match into a mismatch. Storing it would buy an
  exactness nothing needs, at the cost of a record that disagrees with the setting the user is looking at.
- **An unreachable resource is neither an empty one nor a resource without checksums** (#245). The walk
  reports the directories that would not list rather than answering *nothing found*, because the two
  readings had become one: a verify over an away mount reported a clean run against a record it had
  invented, and a full generate over a partly-offline tree **deleted** the hashes for the branch it could
  not see. Three answers fall out of one enumeration, and they differ because the callers do:
  - **A run over a resource whose own directory will not list refuses**, before it looks for a record —
    *the mount is away* outranks *this resource has no checksums*, and a job (#204) can then say the
    first rather than the second.
  - **A full generate may drop an entry only where the walk was complete.** Dropping what a walk did not
    find is safe exactly when the walk could see, so entries under an unreadable branch are carried
    untouched and reported. A verify was never exposed: it checks what the record lists rather than what
    a walk finds, which is the property that saved it.
  - **A measurement over the whole resource refuses rather than reporting low.** A size or a duration
    summed over the branches that happened to answer is not this resource's, and a number that reads as
    authority is worse than no number — the same rule as *a backend that cannot run reports that rather
    than measuring `0`* ([[field-schema#duration-size]]), one step earlier in the same walk.
- **A verify drops the entries the coverage rule says were never content** (#254), and says how many and why. A verify
  otherwise only ever *adds*, so a record written before *a record counts only what it covers* would carry its
  resource's own `info.tc.orig` backups, a `Thumbs.db` a Windows browse dropped in, and a nested record's bookkeeping
  forever — every one of them adopted, hashed and dated by an earlier run. Four decisions:
  - **What goes is decided by the name, never by absence.** The enumeration is a disk walk, so *deleted* and *excluded*
    look identical to it; an entry is dropped for what it **is**, which is why a file that is merely gone keeps its
    entry and its hash as the `missing` it has always been.
  - **An entry another record now covers is not dropped.** Those bytes are still somebody's content, and dropping the
    entry would destroy a real claim — its digest, its algorithm, and the date saying when the file was last known
    good. It **moves** to the record that now covers it instead, which is the bullet below.
  - **Freshness does not protect an entry from pruning.** The staleness window buys a skipped *read*, and an entry that
    was never content has nothing to read; a 90-day window would otherwise leave a catalog's stale entries in place
    indefinitely.
  - **The selection is respected, and the run reports what it dropped.** *Verify Selection* over three rows may not
    quietly rewrite the two hundred it was not shown. The count joins the run's summary line and each dropped name and
    reason lands on the resource's own log ([[appendices.logging#scopes]]), the same division a legacy seed's dropped
    lines already use — entries vanishing silently is the failure mode this is written against.
- **A pruned claim moves to the record that now covers it** (#257) — the other half of the rule above, and the half
  the pruning had to wait for. An entry for a file another record owns cannot simply be dropped: its digest, its
  algorithm and the date the file was last known good exist nowhere else, and a later baseline on the covering record
  would re-read from disk and record whatever is there **now**, including bytes that rotted before the split. That is
  the argument #243 makes for a legacy manifest, reached from the other side — this is a seed from a `.checksum`
  instead of from an `.sfv`. The entry is written into the covering record under the name *that* record spells it with
  (`sub/movie.mp4` becomes `movie.mp4` under `sub/info.rehu`), and then pruned from the one that no longer covers it.
  Five decisions:
  - **The incoming claim wins**, and any resident entry of that name goes. **Provenance beats recency**: an
    `.sfv`-seeded crc32 was recorded when the files were made, where a locally-baselined XXH3 entry recorded only
    whatever was on disk the first time this app looked — so the arriving claim wins even when it is older and weaker.
  - **The date is cleared, and the verdict with it.** Neither is true of a record that has never checked the file, and
    clearing them is what makes everything downstream work with no special case: a dateless entry is never fresh, so
    the next ordinary verify reads that file whatever the staleness window says — no force, no `stale_after=None` — and
    checks it under its **own** recorded algorithm, with *Update checksums on verify* re-keying it only on a match.
  - **The covering record is written first, and the losing one after.** A failure between the two leaves the claim in
    both records, which the next run resolves; the other order loses it outright. A covering record that cannot be
    written keeps its claims where they are, so one unwritable record never strands another resource's — as does one
    that has no record yet but a legacy manifest beside it: seeding is one-way (#243), so a record created by a
    hand-over would spend that resource's one seed on the arriving names and silence the manifest's claims for
    everything else it covers. The move waits until that resource has seeded, and completes on a later run. Sweep order
    does not matter either: a claim arriving after the covering resource has already been verified is dateless, so the
    next sweep checks it.
  - **A verify therefore writes a record it is not about**, which crosses the one-resource-at-a-time assumption the
    rename barrier is built on (#241). The write happens inside that barrier's hold, so a rename of the covering
    resource waits the milliseconds it takes rather than colliding with it, and the queue is serial
    ([[appendices.task-queue#serial]]), so no second job can be verifying that record at the same moment. What is not
    covered is another process, or this app's own in-place *Delete Missing*, touching it in the same instant — the
    last-writer-wins window every record already has, one resource further away than usual.
  - **The known cost is a false alarm, never a false clean.** An incoming claim that is itself stale — recorded before
    a legitimate edit — makes the covering record's next verify report `mismatched` on a file that is fine, and
    accepting it takes a targeted Generate. It fails in the safe direction: a false alarm rather than a clean-looking
    record over bad bytes.
- **A new file-scoped record takes its claims at once** (#467). Creating `foo.rehu` beside a `foo.zip` that
  `info.checksum` lists runs the same move from the other end, straight after the record's first save, instead of
  waiting for the next verify of `info.checksum` — until then `foo.zip` would read *no checksum*, since a file is read
  from its own record only. Nothing about *what* moves, the cleared date, the write order or the declines is new; only
  *when*. The moved file reads as needing a recheck, never as a mismatch, and its first verify there rechecks it under
  its recorded algorithm. A new directory-scoped `info.rehu` does not do this: its claims move at the enclosing
  record's next verify, as before.
- **Excluded files are never reported as added**, in either tier — that list comes from the same enumeration the
  record was generated over (#226), so a `Thumbs.db` a Windows browse dropped into the directory, and an edited or
  newly added screenshot, all leave a verify clean.
- The Qt app provides UI to generate and verify checksums on demand; each such operation is a task in the task queue
  ([[architecture-design#components]]), and multi-selecting many resources serializes the work rather than running it
  all at once. **Core ships generate and verify as plain callables** (#203) taking a progress callback and a
  checkpoint that is called between chunks and never caught, so a job's pause and cancel travel out untouched and core
  never learns a queue exists ([[appendices.task-queue#job-responsibility]]). **The job class wrapping them is
  `ChecksumJob`** (#204), one subclass per run, each a registered kind so a queued run survives a restart
  ([[appendices.task-queue#lifetime]]); the document's toolbar carries Verify and Generate, a run's summary reports
  through the same inline strip every other finding uses, and the detail lands on the resource's own log
  ([[appendices.logging#scopes]]). Progress counts
  **bytes, not files** — a tutorial is
  three eight-gigabyte videos, and a bar that moves three times in twenty minutes says nothing.

- **The per-file surface is a dock on the document** (#244), hidden by default beside the two inspection docks
  (#111): one row per file, holding the path as the record spells it, the recorded status as a glyph, and when that
  status was recorded — the record's UTC rendered in local time, which is not what anyone wants to read off a table.
  It reads the way the files sub-dock does ([[plugins#files-subdock]], #303): a titleless glyph column drawn from the
  **same** state set and the same icons, columns sized to what they draw with the path taking the rest, and no
  numbered rows. It exists
  because a verify over two hundred videos reports three mismatches into a log line, and deciding which of them is a
  legitimate repack and accepting *just that one* is the loop the targeted generate was built for. Six decisions:
  - **Rows come from the record *and* from the content enumeration.** An entry shows its status and date; a content
    file the record does not cover shows its path with both cells empty, which is what *not checked yet* honestly
    looks like — and is what makes the dock worth opening on a resource that has never been checksummed.
  - **No row numbers.** A summary line under the table — `214 files · 210 matched · 2 mismatched · 1 not
    recorded` — answers *how many of what*, and *how many* with it, without costing a column or a header on every
    row (#303).
  - **The document toolbar only checks; changing the record needs a selection.** *Verify Old* (the staleness
    window, named on the action's own label) and *Verify All* (`stale_after=None`, force) live on the document's
    toolbar, one level up and always visible — the dock carries no toolbar of its own, since repeating those two
    would spend a row of height saying what is already on screen (#303). *Verify Selection*, *Generate Selection*
    and *Delete Missing* live behind a right-click, where the selection is itself the deliberate act — so none of
    them needs a confirmation, and the accept-a-change loop stays unprompted; the checking pair is repeated there
    too, so a reader who has just selected a row need not travel back up.
  - **There is no blanket re-baseline over a record that already exists.** It would record whatever is on disk as
    correct, including bytes a verify has just called `mismatched` — corruption laundered into a record that then
    looks clean forever, which is the outcome the migration rule already forbids from the other direction.
    Generate stays reachable for exactly one case, a resource with **no** record, where there is no recorded hash to
    overwrite and it is the honest name for what a first run does; the toolbar shows it only then. Re-baselining
    anything else is `Ctrl+A` plus *Generate Selection*.
  - **Delete Missing is scoped to `missing` rows**, and means *the missing ones among what you selected*. Dropping
    the entry of a file that is still on disk achieves nothing — the next verify adopts it straight back and reports
    it `added` — so scoping the action removes that trap instead of
    explaining it. It hashes nothing, so it is one atomic write in place rather than a queued run: forgetting
    entries is core's third operation over a record, taking **names** rather than a status, because which entries
    deserve dropping is the view's judgment and the format is core's.
  - **An unreachable resource grays every action**, decided at the enumeration rather than from the rows: the record
    lives beside the files and shares their fate, so *this resource is not reachable right now* is the honest thing
    to draw, where an empty table would look exactly like a resource with no files (#245). The read itself is a
    directory walk and never runs on the GUI thread.

  Two more things it deliberately does not do. **The table shows the record, not the last run's report** — the two
  differ on purpose, and a view of the report would go stale the moment anything else touched the resource; the
  transient summary is the inline strip's and the log's. And **there is no progress bar here**, because the queue
  dock already shows progress per job, in bytes.
- **`Settings > Checksums` is the one place the checksum defaults live** (#242), and they reach every run: the
  **default algorithm** new hashes are recorded under, **Update checksums to {default} on verify** (the label is
  rebuilt when the algorithm changes, so it always names what it would migrate to), **Create missing checksum on
  verify**, and the **staleness window** in days, 0–1000, default 90. Both toggles ship **off**: migration rewrites
  records nobody asked to change — the first sweep over a catalog seeded from legacy manifests (#243) would re-key
  all of it — and adoption is the decision the bullet below keeps deliberate. **A window of 0 days means nothing is
  ever fresh**, so every sweep re-reads everything; the page has to say so out loud, since `0` reads just as naturally
  as *never*. The agent resolves all four when a run is enqueued and captures them into the job — core never reads a
  setting, and a restored job is *the job that was queued*. **The per-location trust cache has no page here**
  (#358): it is a per-machine implementation detail behind the *checked recently* glyph, not a choice to configure.
  Today it is `checksum-trust.json` in the app's own config folder, next to the saved task queue; its eventual home is the
  `.rehudb` cache of [[data-model#local-file-trio]], being derived and disposable in exactly that table's sense.
- **A sweep verifies a folder recursively, skipping what was checked recently** (#242). The user points it at a
  folder, a walk finds every `.rehu` under it, and each resource is verified with the staleness window in force —
  which is what makes a multi-terabyte library checkable more than once. Four things follow:
  - **The records it writes are its cursor.** A sweep keeps nothing between runs: paused, quit or restarted, it walks
    again and every resource the last pass finished is skipped file by file, because their recorded dates are now
    inside the window. That is the resumability [[appendices.task-queue#cursor]] asks for, obtained from the job's own
    output — and it is *better* than a saved list of paths, which would send a resumed sweep at files that have moved.
    The granularity is the resource, since a verify writes its record once at the end of one.
  - **The walk finds every record at any depth, and each one's content is hashed exactly once** (#254). A nested
    record is not a *scan* boundary — the sweep is asked to find it — but it **is** a coverage boundary
    ([[data-model#resource-scoping]]), so the bytes beneath it belong to the inner record alone and no ancestor holds
    an entry for them. This reverses the double-verify this section used to record as accepted; the worry it was
    accepted against, that the outer record's entry for those bytes would go permanently unverified, does not arise
    once the outer record has no such entry. What such an entry becomes for a record written earlier is the pruning
    rule below.
  - **The walk excludes nothing.** The junk list is a rule about *content* files; no `.rehu` can match one, and
    letting the list decide which resources a sweep can see would let an unrelated settings edit hide a resource from
    verification. The list goes to each resource's run, where it means something.
  - **One bad resource costs itself.** A branch that will not list, a refused read or a record this build cannot parse
    is counted and logged and the sweep carries on; a resource with no record is counted as such rather than as a
    failure. The one refusal is the folder itself — a root that will not list means the run has nothing to say (#245).
    Progress counts **resources**, not bytes: a catalog's byte total is not knowable without `stat`-ing every file
    under it first, and the resource count is exact and free once the walk has run.
- **A canceled run reports nothing it did not establish.** A verdict is only produced once a file's whole digest has
  been computed and compared, and a stop leaves through the checkpoint rather than returning a half-filled report, so
  a cancel can never manufacture a mismatch. A generate writes its record **once, at the end**, through the atomic
  writer: a stopped or crashed run leaves the previous record intact rather than a truncated one that a later verify
  would read as authority for half the resource.
- **Asking twice is not asking again** (#204). A resource that already has an unfinished job of the same kind waiting
  is left alone rather than given a second one: the queue is serial, so a duplicate would only make the first take
  longer to matter, and two identical runs over the same terabyte is never what was meant. Matched on the queue's own
  rows rather than on an identity the surface would have to keep, which is what keeps it true for a job restored from
  the last session: a run over a whole record by its kind, verify or generate, and its record, never by its label,
  which two surfaces may spell differently; a run over a selection is never matched, and a verify of every file is
  never matched to one that skips the recently checked, so it is always a full verify. The row already there takes the
  lower of the two priorities (#766, [[appendices.task-queue#priority]]). A document follows the row that took its
  request as it does one it queued: its banner says the run is scheduled, with what holds it, then running, then
  what it found.
- **A verify never creates the record it is checking against, unless it was told it may** (#204, #242). By default a
  resource with no manifest is offered *Generate*, and a verify enqueued against one refuses at validation with a
  sentence naming the record rather than quietly adopting every file it finds. *Create missing checksum on verify*
  is what lifts that, and it ships off: it reaches the document's own Verify as well as the sweep, so turning it on
  makes every Verify a Generate for a resource that has no record — which is a decision, and is why it is a setting
  rather than a default.
- **Execution location is a dispatch decision, not fixed.** A checksum job runs in the agent against the path it has —
  a local disk, a mount, a USB stick — or, as an optimization, on a node whose machine holds the files on local disk,
  which then writes the `.checksum` record beside the resource like any client ([[nodes#node-status]]). The general
  rule: **prefer whichever route gives local-disk-speed access to the actual bytes**.

## §4.6 Two distinct meanings of "image"

[[[data-model#image-meanings]]]

The design uses "image" for two unrelated things; conflating them caused real ambiguity, so they're separated
explicitly:

- **Screenshots (`infoXX.jpg`/`.png`/`.gif`/`.webp` — the basename-matched, two-digit-numbered siblings of the `.rehu`,
  [[data-model#resource-scoping]])** — app-managed presentation metadata that accompanies a `.rehu`. Editable, **not**
  checksummed, part of the editable record (subject to the online-only-editing rule for resource metadata in v1,
  [[sync#overview]]/[[offline-editing#overview]]). These are what "images" refers to in the viewer's image strip and in
  description embeds. **Their order is their numbering** — nothing in the `.rehu` records it — so
  reordering or deleting one is a *rename*, carried out immediately rather than staged until a Save, and
  the canonical set is gap-free from `00`. Deleting therefore renumbers everything after the hole, and a
  set that arrives numbered from `01` is renumbered the first time it is rearranged. The one piece of
  screenshot state that *is* stored, the curated-out list (below), is filenames, so it follows the renames.
  **An image beside the `.rehu` that the screenshot name patterns match but that has not been renamed into this
  set yet** — `cover.jpg`, `image-01.jpg`, a rename collision left under its own name
  ([[acquisition-tooling#tc-to-rehu]]) — is a screenshot **candidate**, by the same permanent classifier
  ([[acquisition-tooling#screenshot-schemes]]): the strip and the lightbox show it after the numbered set, the
  curated-out list governs it like any other, and the images dock lists it separately with **Convert** (take it into
  the numbered set) and **Delete** ([[plugins#tutorial-plugin]]). Until converted it is still **content** (#393) —
  checksummed, measured, and counted in the Files panel like any other file — because a shape alone never makes a
  sidecar ([[data-model#resource-scoping]]); and only the record's own directory holds candidates at all, so a
  `foo/001.jpg` in a reference pack is plain content.
- **Content images inside a reference-image zip** — part of the **monolithic, immutable, checksummed resource**, exactly
  like a tutorial's video files. The app never edits these. Refreshing such a zip is a deliberate, manual, out-of-band
  action that also requires manually refreshing its checksum; it is not done through this app. An image dragged or
  copied out to another app is a copy staged in the app's cache folder (byte-identical unless the user has copies
  redacted), never a change to the zip
  ([[reference-images#modes]]).

The reference-images plugin's per-image tags and redaction overlays ([[plugins#refimages-plugin]]) describe *content
images inside the zip* but are stored as **app-managed mutable metadata alongside `.rehu`/screenshots**, keyed to images
inside the zip by index/filename — they never modify the immutable zip. Consequence worth handling: if a zip is manually
refreshed (new content, new checksum), per-image overlays may now point at the wrong images. The app should detect the
checksum change and warn that per-image overlays may be stale, rather than silently rendering redactions over the wrong
images. That per-image metadata has three layers with three homes — machine-derived output in a sidecar beside the
`.rehu`, an admin-authored default inline in the block, per-user overrides in the block's `users` map — and a
per-image identity that makes the staleness check cheap; both are [[reference-images#layers]] and
[[reference-images#image-identity]]. The cross-pack search index built from those sidecars is `.rehudb`-class
([[data-model#local-file-trio]]): disposable, rebuilt by reading, never by re-running models.

## §4.7 Scanning strategy and staleness detection

[[[data-model#scan-and-staleness]]]

Scanning is load-bearing ([[architecture-design#why-distributed]], [[mounts-and-storage#out-of-band]]) but the
*strategy* was previously undefined. Two principles:

- **Incremental, version-aware reconciliation is the normal mode; full rescan is a recovery tool.** A node/app should
  detect what actually changed (e.g. by file mtime/size, or by comparing a cheap `resource_version`/timestamp marker)
  and re-read only those `.rehu` files, rather than re-parsing the whole catalog on the hot path. The original
  startup-slowness problem was a full-scan problem; the SQLite cache plus incremental scanning — not raw per-file parse
  speed — is the real lever. (JSON-over-YAML is still chosen for tooling, validation, and benchmarked parse speed, but
  parse speed of a single file is not the primary startup-time factor once the cache exists.)
- **Retained copies record the version they were copied at.** Any locally retained copy of another source's metadata
  ([[mounts-and-storage#durable-retention]]) stores the source's `resource_version`/timestamp at copy time, so staleness
  is a cheap version comparison when the source is reachable again — not a full re-read. This bounds "am I looking at
  stale data?" to a fast check, removing the historical motive for nervous full rebuilds.
- **Verify-on-access closes the out-of-band gap lazily.** The cache records, per resource, the `.rehu` file's own stat
  signature (mtime/size) and a content hash captured at last read — distinct from the [[data-model#checksums]] content
  checksums, which deliberately exclude `.rehu`. Opening, browsing to, or serving a resource re-checks the stat
  signature against the cache (hashing only to confirm a suspected change, off the hot path); a mismatch means the file
  changed outside the app ([[mounts-and-storage#out-of-band]]), and it is reintegrated on the spot — re-read, its
  row replaced — instead of waiting for a scan. "Just reopen the file" is thus enough to bring a change the
  notifier missed into the cache; the incremental scan remains the catch-all for files never touched again.
- **A root's temporary folder is never scanned** ([[mounts-and-storage#rehuroot]], #734). A copying move stages its
  copy there, `.rehu` included, before promoting it ([[mounts-and-storage#staged-move]]), so the catalog walk, the
  cache scan, the targeted updates between scans, the file notifier's events and the checksum sweep all pass it over:
  a folder seen by one and skipped by another would be a record listed twice, or a staged copy taken for a moved
  record. A reserved place -- a folder holding a bare `.rehumove`, or a `<stem>.rehumove` -- is no record either.
  The cache keeps each root's name in its `roots` row (#735), so every lookup of a path -- a save, a verify, a
  listing, a notifier's event, a rename's relocation -- finds a path there under no root; a scan reads the name off
  that row as it starts, and a row with no name yet -- a cache just upgraded, before its catalog is opened again --
  passes the default name over; a walk over a folder picked by hand -- a checksum sweep, the legacy import's plan, the
  conversion backups' scan -- is given the open catalog's temporary folders as it starts, a name matched by its
  spelling, folding case, or by its parent being the root's folder. `rehuco-verify-checksums` alone enters it: it is
  handed paths, knows no catalog, and only reads.

**The scan descends everywhere (#373; replaces tc4's stop-at-first-sidecar).** No record's type ends the walk. An
earlier design note had a *tutorial* declare itself a **scan boundary**, so the scanner would skip its nested folders
as its own content, while a *collection* would not. It was dropped before it shipped, because it contradicts the
coverage rule ([[data-model#resource-scoping]], #254): a `foo/bar/info.rehu` or a `foo/<stem>.rehu` deep inside a
tutorial is a resource of its own, which the tutorial's content walk already leaves out. Under a boundary, that resource
would be in neither the catalog nor its tutorial, so a library's summed size would undercount. A save would also write
its row through `upsert`, only for the next scan to sweep it away. The saving it bought, the listings of a tutorial's
folders, is the one cost an incremental scan still pays. It does not justify a catalog that depends on how a record is
typed. A containment-shaped collection's `info.rehu`, sitting in the parent directory of its members
([[plugins#grouping-entities]]), needs nothing special for the same reason. tc4's two-phase collect-then-parse scan
existed only to give its progress bar a denominator. With parse-on-find, progress is reported against the previous
scan's totals (an estimate that is right when little changed, the common case under incremental scanning), and a
first-ever scan shows a running count instead of a percentage.

## §4.8 The catalog files on a machine

[[[data-model#local-file-trio]]]

Each machine keeps, for every `.rehuco` it opens, files with sharply different roles and lifecycles:

| File | Holds | Category | Lifecycle |
| --- | --- | --- | --- |
| `.rehuco` | An ordered list of references to the user's roots, each a `.rehuroot` file (below) named relative to the `.rehuco` ([[mounts-and-storage#rehuco-scope]]); its own `id` (the **rehuco id**); the plugin list ([[plugins#overview]]) | Shared: opened from any machine, holding nothing about one machine | A document; saved under the lock like a record, refusing to overwrite another machine's change ([[sync#overview]]) |
| `.rehuroot` | One root: its id, label, machine-independent location, per-type path layouts and placeholder fallbacks ([[mounts-and-storage#rehuroot]]); beside the `.rehuco` files, never inside the root; shared by every catalog that lists it | Shared, like the `.rehuco` | Saved under the lock like the `.rehuco`, refusing to overwrite another machine's change |
| the root mappings | Where this machine finds each root it has seen, the storage detected there, and the roots the user skipped ([[mounts-and-storage#rehuco-scope]]) — keyed by root id, a root's id being its `.rehuroot`'s; retention opt-ins per mapping ([[mounts-and-storage#durable-retention]]) | Durable, per machine; read by the agent and the node of that machine | Written by one machine, replaced atomically, no lock |
| `.rehudb` | The SQLite catalog cache of one `.rehuco`'s roots as this machine maps them ([[data-model#cache-schema]]) | Derived cache, per machine | Rebuildable within the [[architecture-design#why-distributed]] boundary; disposable |
| the retention store | Retained metadata of cached roots ([[mounts-and-storage#durable-retention]]) | Durable, per machine | Never regenerated: for a removable root it is the only copy there is |

The `.rehusw` registry file of the earlier design — membership, users with salted hashes, access rules, propagated
between nodes — is gone ([[discovery-trust-access#registry-home]]). What a node knows is in its own folder under the
app folder ([[packaging-deployment#app-folders]]) and is nobody else's.

**A `.rehuco` is a file the agent opens, and a machine may keep several** — one per set of roots a user wants to
browse together — with **one open at a time** in the agent's Browsers dock ([[plugins#browsers]]) (#371). The word
*collection* is deliberately not used for it: that is already a resource type ([[plugins#grouping-entities]]).

**`.rehudb` lives in the user's local cache directory**, named by the **rehuco id** rather than by the `.rehuco`'s
path — so moving or renaming a `.rehuco` keeps its cache, and the cache is never on a network share, where SQLite's
locking is unsafe (#372).

**A copied `.rehuco` is given an id of its own** (#730), or two catalogs would share one cache and one set of remembered
browsers, and drop and rescan each other's roots on every switch. Each open remembers, in the agent's per-catalog state
([[appendices.settings-pages#catalog-state]]), the path the id was opened from. A file whose id is remembered at another
path that is still there and still holds it is a copy, and the agent asks, before the cache is opened, whether to give
it an id of its own. Yes saves the new id into the copy as any save of a `.rehuco` goes (under its lock, refusing
another machine's change; if that fails the file is not opened), copies the original's remembered browsers and the
current user's bookmarks ([[appendices.settings-pages#bookmarks-file]], #780, #793) and open documents
([[appendices.settings-pages#session-file]], #798) to the new id, and starts an empty cache, so its roots are scanned
once. No opens it as before, and asks again at the next open. A remembered path that is
gone, or holds another id now, is a move or a rename and is followed without a question.

**A cache outlives the `.rehuco` it was built for** (#731): the file deleted, or given another id, leaves its `.rehudb`
in the cache folder with nothing to say so. `Roots › Catalog Caches` lists every cache with its size, its last use and
the file it was last opened from, and marks it **orphan** when that file is gone, holds another id now, or was never
remembered; a file on a drive or share that does not answer is *can't check*, never an orphan. `Tools ▸ Manage Caches…`
removes the ones the owner ticks -- the `.rehudb` and its `-wal` and `-shm`, by the app's removal policy (the Recycle
Bin while its setting is on and the drive has one, permanently otherwise), and the catalog's view state when ticked too
-- orphans or caches in use alike, since a scan builds a cache again. **The open catalog's cache is never removed**, and
nothing is removed unasked.

**Retention has a store of its own, beside `.rehudb` and never inside it** (#405). The retained metadata of a cached
root is the only copy there is while a removable medium is absent, so it cannot share a file that a rebuild deletes.
Its container and layout are left to its first implementation; what is fixed is that it is durable, lives in the app's
own folder ([[packaging-deployment#app-folders]]), and holds per resource the raw `.rehu`, the user's sidecar, the
screenshots as they are, and the file structure (relative paths, sizes, each video's duration and resolution). A
reference pack's `.rehuimg` is kept as well ([[mounts-and-storage#durable-retention]], [[reference-images#extraction]]).

### §4.8.1 The `.rehudb` cache schema

[[[data-model#cache-schema]]]

The cache is the stdlib `sqlite3` module in rehuco-core, Qt-free, one connection per thread (#372). Its shape:

| Table | Holds |
| --- | --- |
| `roots` | One row per root of the `.rehuco`, keyed by the root's stable id: its label, path, position and whether its storage is removable (a removable drive or a CD or DVD); whether the last scan could list it, and when its rows were last replaced; the `.rehuroot` it was read from (schema v8, #577), so a root whose file can no longer be read keeps its row and its records, as an offline root does, until it is removed from the `.rehuco`; the name of its temporary folder (schema v15, #735: its `.rehuroot`'s, or the default that stood in when it was mapped; `NULL` until the next open writes it, and read as the default meanwhile), so no lookup places a path in it ([[data-model#scan-and-staleness]]) |
| `resources` | One row per record found under a root — FK to its root with `ON DELETE CASCADE`; the root-relative path, both as spelled and **normalized** (`os.path.normcase`) for matching; kind `rehu` or `tc`; UUID; type; the common core fields a browser shows; the type-specific fields, one typed column each (schema v3, #399): a tutorial's three durations in seconds and its levels (a JSON array), a reference pack's claimed count (text, so `500+` survives) and measured count; an asset's scalars, its `kind` as `asset_kind` since `kind` is the record's format, and its `compatibility` as a JSON object (schema v10, #676); an asset's two advertised ranges as the text a record holds, each with a lower and an upper bound column worked out when the row is written and `NULL` where the text is no range (schema v11, #678); the record's **format version** (schema v4, #379): a `.rehu`'s own `format_version` as on disk, `0` for an unstamped one, `NULL` for a legacy `.tc`, which has none — and for a `.rehu` that could not be read, so `kind` and the version are read together, never `NULL` alone; the record's stat signature and a content hash at last read ([[data-model#scan-and-staleness]]); why it could not be read, if it could not; when it was scanned; the title and path **folded** for search (schema v5, #475: `borco_core.fold`, case and diacritics dropped); for a record whose file has more than one name — a hardlink — its **file identity**, `<st_dev>:<st_ino>` (schema v7, #498), `NULL` for every other |
| `resource_sources` | One row per source of a record that names a `site_id` ([[assets#site-id]]), in the record's order: the source's site (its `publisher`, compared case-insensitively, `NOCASE`) and its id, indexed on the pair, so the record for a store listing is one lookup (schema v9, #675) |
| `alternate_titles` | One row per source title of a record but the primary's ([[field-schema#sources]]), in the record's order, each once: the title as spelled and folded, owned by its row with `ON DELETE CASCADE` rather than shared as a value table's names, since a title is seldom repeated. A free-text term kept to titles looks in the primary's folded title and in these (schema v16, #756; the upgrade clears every stat signature, so the next scan fills it) |
| `resource_license_checks` | One row per license entry of an asset ([[assets#licenses]]): its id, its `url`, the hash (null for an edited text or one never checked) and whether the text differs from the store's, indexed on the flag and the license, so the License Update finds every record holding a changed text, and the library scan the records to check, in one query each (schema v13, #724, which mirrored only entries with a hash or a flag; v14, #725, every entry; each upgrade clears every stat signature, so the next scan fills it) |
| `authors`, `tags`, `publishers` | Values plus their join tables to `resources`, so a filter on any of them reaches `resources` through an index. A value is one row per name, unique case-insensitively (ASCII, `NOCASE`); a token matches its indexed **folded** name whole and free text matches part of it (#647), both ignoring case and diacritics (schema v5, #475); the join row keeps the name **as its resource spells it**, which is what a browser shows, so a file that fixes a name's case shows the fix after its next scan (schema v2, #377) |
| `formats` | An asset's file formats, kept as the three above are, with their join table and folded names (schema v10, #676); the `formats` token reads them, a free-text term never ([[assets#block]]) |
| `licenses` | An asset's license ids, kept as `formats` is, with their join table (`resource_licenses`, in the record's order) and folded names (schema v12, #705, which dropped the `license` column); the `licenses` token reads them ([[assets#licenses]]) |
| `collections`, `learning_paths` | *Designed, not built* ([[plugins#tag-browser]]): the same shape for membership titles, so the Tag Browser counts them and a filter or a rename finds their records through an index — a record's `collections[]` titles, and the title of every **owned** learning-path entry with the **scope** it sits in on the join row (an identity, or `public`), since which paths a user sees depends on who they are and the cache does not know |
| `resource_last_watched` | One row per record and user whose sidecar holds a `last_watched` ([[field-schema#watch-progress]]): the user as the sidecar is named and the time in UTC, owned by its record's row with `ON DELETE CASCADE`, kept by the scan and the notifier, indexed on the pair so that the tutorials a user watched last are one query, the most recent first, with a limit (schema v17, #794). `resources` keeps the signature of the sidecars it was read from (`sidecars`: each one's user, modification time and size); the upgrade leaves it empty and every stat signature as it was, so the next scan reads the sidecars there are and no record |
| `cache_meta` | Facts about the cache itself, one `key`/`value` row each (schema v6, #475). Today one: what a fixed probe string folds to under the `fold` that last wrote the folded columns, compared on open so a changed `fold` rewrites them |

- **A `.tc` gets a row only where no `.rehu` covers it** ([[data-model#resource-scoping]]) — a `.rehu` of the same
  stem in the same directory, compared case-folded as the conversion plan compares it; a nested `info.tc` is a
  resource of its own. Converting one replaces its row in place: the `.rehu`'s first write takes over the `.tc`'s
  row, id and all, whether a scan or an `upsert` makes it (#373).
- **Where the file goes is the app's to say.** Core takes a local cache folder and names the file in it by the rehuco
  id; it reads no setting and knows no platform's cache location (#372).
- **Roots are reconciled by id.** Opening a `.rehuco` brings `roots` in line with it: a relabeled, reordered or
  re-pointed root updates its row and keeps its resources, a new id gets an empty row, a missing id is deleted and
  its resources cascade away.
- **A scan replaces a root's rows; an offline root keeps them** ([[mounts-and-storage#offline-mounts]]). A root
  that does not list is recorded as unreachable and nothing under it changes. One that lists is wholly online: what
  the scan did not find is removed — including the contents of a branch that would not list, which the scan names.
  The root is probed again when the walk ends, and a scan whose root went away meanwhile is not applied. A record
  found again keeps its row id; one that could not be read keeps a row naming why. *Designed, not built*: a root has one
  unfinished scan, whoever asks for it ([[appendices.task-queue#priority]]).
- **A record has one row, whatever the disk did** (#498). Adding a root that overlaps another is refused
  ([[multiplicity#instances]]), but nesting can appear after that check — a root moved into another, a share mounted
  inside one, a hand-edited `.rehuco` — so the scan is where it is enforced:
  - **A scan never enters another root of the catalog.** It reads the other roots from the cache when it starts, and
    a directory that is one of them is left to that root's own scan and named, which the agent flags. A directory is
    matched by **identity**, `(st_dev, st_ino)`, so case, a mapped drive against its share or a `subst` drive all
    match; a root whose identity is unusable (it would not stat, or reports a zero inode) is matched by its spelling.
    Only a directory carrying another root's last component as its name — spelled, or as its link resolves — is
    stat'ed, since a `stat` per directory costs a third more walk time on the NAS; every one is, while some other root
    has no name (a drive's top).
  - **No link is entered or taken as a record.** Every walk skips a directory symlink and a Windows junction alike
    (`rehuco_core.directory_entries`), and the catalog walk skips a symlinked `.rehu` or `.tc`: either would reach the
    same record under a second name. The content walk still follows a symlinked content file.
  - **A hardlinked record is cataloged once.** A record whose file has more than one link keeps its file identity on
    its row. A second name of the same file loses: within one scan to the smaller path, and across roots to the name
    under the root earlier in the `.rehuco`, then the smaller path — the same answer whichever root was scanned first.
    The record is flagged, since neither name is more right. A save writes a new file, so it splits the pair, and the
    two names become two records with one UUID. A hardlinked content file is read normally, and its size counts once
    per name.
- **A scan is incremental** (#373). It is handed the root's rows, and a record whose stat signature still matches
  its row is not opened: the row stays as it was, only its spelling following a case-only rename. A row that could not
  be read, or whose signature a schema step cleared, is always read again. Progress counts against the previous
  scan's row total; a first scan, with no rows, shows a running count. A full rescan is no separate mode — it is a
  scan with nothing to compare against, which a discarded cache already is.
- **A record's per-user sidecars are compared apart from it** (#794). A player writes to the user's `.rehuser` every few
  seconds and never to the `.rehu` ([[data-model#single-file]]), so the row holds a signature of the sidecars beside the
  record's own. When only that one differs, a scan or a check of a single record opens the sidecars and not the record,
  and no view is told a row changed. A sidecar that cannot be read is left out of the signature, so it is tried again
  the next time. A root watched by comparing its records at intervals ([[mounts-and-storage#out-of-band]]) compares the
  `.rehu` files only, so there a sidecar's change waits for the next scan, or for the record to be looked at.
- **Between scans, one record at a time** (#373). A save or a conversion re-reads its record into its row (`upsert`); a
  deleted one loses its row (`remove`); opening, browsing to or serving one compares its row's signature with the file
  and re-reads it on a mismatch (verify-on-access, [[data-model#scan-and-staleness]]). A record missing under an online
  root is gone; under an offline one nothing changes. The agent verifies a Roots folder's records — and the
  directory-scoped one above that manages it — whenever the folder is listed, which the selection does when it enters a
  folder (again, at most once every few seconds: a time stamp of the last answer, no timer; F5 always lists), and a
  document's record whenever it is opened or reloaded (#487). **A listing brings the cache in line with the folder**
  (#645): every record the cache holds beneath it that the listing shows no way to any more — its file not listed, or
  its first folder down — is verified too, which finds it gone, whether it went while the app ran or while it was
  closed; and a folder new since the folder's listing before is walked on the pool for records, each verified, which
  adds its row. A folder's first listing, or the first after it could not be read, has no listing before it, so a
  folder made before its column was ever opened is a scan's to find. The rows are read on the cache's thread, the
  `stat` and any read run on the pool, and a finding the cache has moved past meanwhile — a save, a scan or a rename
  — is dropped rather than written. **Each view compares with what it showed, not with the cache**: every check
  reports every record's stat signature, changed or not, so the Roots pane and an open document follow a change the
  cache learned from an earlier look; a clean document reloads, one with unsaved edits says on its banner that the
  file changed.
- **A type's columns are where the cache and its plugin meet** (#399). The cache says which type-specific fields
  it stores; the plugin declares which fields its type has; a type contributes the fields in both, and a scan fills
  only those — so a stray key in another type's block, or a type no plugin here claims, reads empty. Labels are the
  agent's, as every field's are.
- **Versioned, and upgraded forward only.** `PRAGMA user_version` holds the schema version, and upgrades are a
  migration chain of `(version, upgrade)` steps whose head *is* the current version — the shape of the `.rehu`
  chains ([[data-model#schema-version]]). Each step runs in one transaction; a step may simply be *drop and
  rebuild*, which a disposable cache can always afford. There is no downgrade: a cache **newer** than the build is
  never written, but discarded and rebuilt from the `.rehu` files, the reason logged. A step that adds columns
  keeps the rows but clears their stat signature, so they show the new columns empty rather than wrong and the
  next scan of any kind reads them again (v3, v4). A column derived from what the row already holds is not filled by a
  step at all, since a step is a frozen record (v5, the folded spellings, starts empty): see the next point. A column a
  scan fills without reading a record keeps the signature (v7, the file identity, set from the `stat` an unchanged
  record gets anyway). A root column starts empty and is written by the next reconcile (v8, the root file).
- **The folded columns follow `borco_core.fold`** (v5, #475). `cache_meta` (v6) keeps what a fixed probe string folds
  to; opening the cache under a `fold` that gives another answer — an edit to it, or a Python whose Unicode tables
  moved — or finding none (a file just upgraded) writes every folded column again from the real ones, in one
  transaction, with no rescan (about a second per 100k resources). So `fold` may change with no migration.
- **Created with `PRAGMA auto_vacuum = INCREMENTAL`** (it must precede the first table), so removing a root —
  whose resources cascade away — returns its space with a cheap `PRAGMA incremental_vacuum` rather than a full
  `VACUUM` rewrite.
- **A move is applied, not rescanned** (#373). A rename's executed plan — its `(source, destination)` pairs — is
  applied by the one rule the renamer already relocates with: *a path at or beneath a renamed source lands at the
  same offset beneath its destination*. Exact and prefix matches on the normalized path are rewritten in one
  transaction, and no moved record is re-read; a directory-scoped rename rebases every nested record, a file-scoped
  one only its own.
- **A browser follows a change by id, not by re-reading** (#379). Before and after a rename or a write, the agent asks
  which rows are at or beneath the paths it touched (`resource_ids`), then reads just those, once, on a worker
  (`rows(ids=...)`, #455), and each browser picks from them what its query matches — a row that no longer matches,
  or is gone, is one the pick leaves out — and changes, moves, inserts or removes each in place.
- **Scanning never blocks a rename.** Each directory read, and each record read, is one chunk under the rename
  coordinator's hold, closed before the next ([[mounts-and-storage#out-of-band]]). The directories still to visit
  and the records already read are tracked locations, so a folder renamed mid-scan is scanned under its new name.

## §4.9 Write integrity: atomic writes, the lock file, and compare-and-swap

[[[data-model#write-integrity]]]

- [#93: feat: lock reasons — named lock causes; unparsable and missing files open locked, empty](https://github.com/borco/rehuco/issues/93)
- [#94: feat: MessageBanner — inline document notices replace modal error boxes](https://github.com/borco/rehuco/issues/94)

A `.rehu` is the source of truth, and several actors can want to write one at once: two agents on two machines, a web
user's progress through a node, a text editor. Two writers touching one file at once would corrupt it, and one writer
overwriting what another just wrote would lose it silently. Three mechanisms compose to prevent both, and they hold
with no node present, because anyone may mount the share ([[sync#overview]]):

- **Atomic write is universal — every `.rehu` write, by anyone, is temp-then-rename.** Write to a temp file in the same
  directory, fsync, then atomically rename over the original (POSIX same-FS rename; Windows `ReplaceFile`/`MoveFileEx`;
  over SMB the rename is server-side, [[packaging-deployment#ts230-as-nas]]). A reader never sees a half-written file,
  and a crash mid-write leaves either the complete old file or the complete new file — never a torn one. Windows
  refuses the rename while any process has the original open, a reader included and whatever share mode it opened
  with, so a refused rename is retried for about half a second before the save fails (#546) — a reader holds the
  file for milliseconds, and the lock keeps other writers out meanwhile.
- **The lock file serializes writers** ([[sync#lock-file]]): an exclusive-create `<record>.lock` beside the record
  (`info.rehu.lock`), held as a directory entry for the milliseconds of one save, never as an open handle, broken by
  age after a verify.
- **Compare-and-swap keeps an edit from overwriting another** ([[sync#compare-and-swap]]): under the lock the save
  re-reads the file and compares its content hash with the version the edit was based on; a changed per-user field
  merges, a changed detail is a conflict the user resolves. The hash, never the modification time, since the Windows
  SMB client caches that for seconds.

**Every writer is equal.** There is no *managed* file with an owning node and no *unmanaged* one the agent writes
differently: the agent, the node and a `.tc` conversion all take the same lock and make the same compare. A change made
outside the app — a text editor, a file manager, another tool — is an ordinary change the notifier reports
([[mounts-and-storage#out-of-band]]); the next save compares against it like any other. The single-instance design
([[nodes#single-instance]]) keeps two windows of one agent from contending, and the lock keeps everything else apart.

**Saves are jobs, and wait rather than fail** ([[sync#apply-payload]]): a save for a record whose share is offline sits
in the task queue with its payload persisted, lands when the share is back, and is counted in Pending saves meanwhile.

**Import is a plain copy with an upgrade.** A received resource (stripped of this household's sidecars,
[[discovery-trust-access#cross-swarm-sharing]]) is a folder like any other once placed under a root; its first save
upgrades its format if older ([[data-model#schema-version]]). The file is treated as untrusted outside input — validate
it, upgrade it — rather than assumed well-formed because it has a `.rehu` extension. The same defensive posture applies
to *reading* any `.rehu` (a double-clicked file is untrusted input too, [[nodes#local-vs-swarm]]): parsing enforces
sanity caps (`rehu_parse_limits`, #88) — total file size, entry counts and sizes, JSON nesting depth — so a file
exceeding them is refused at load, `RehuDocument.load` raising `RehuFormatError`. The normal open path
(`RehuDocument.open_or_locked`) turns that refusal into a read-only view with a warning rather than a dialog, the same
as any other unparsable file, instead of exhausting memory or wedging the app.

**A malformed value gets one of three responses, and which one is not a matter of severity.** It follows from two
questions: *is this field ours to interpret*, and *does the file still have a coherent reading*.

| Response | When | Examples |
| --- | --- | --- |
| **Carry verbatim** | The content isn't ours. We don't understand it, so we have no standing to change or drop it. | An inactive plugin block; an unknown key inside the active block; a stray top-level scalar ([[plugins#plugin-blocks]], [[plugins#fallback-editor]]). |
| **Coerce to the default** | Ours, malformed, but what it *means* is not in doubt. | `format_version: "v1"` → `0` (unversioned); a `core` that isn't an object → an empty core; `sources: ["junk"]` → the non-object entry is skipped. A getter must never crash on a value's *type*. |
| **Refuse, with a reason** | The file contradicts the format's own grammar, so there is nothing to fall back *to*. | `format_version` holding an object — it is the file's version, not a plugin block; a `type` naming a reserved key — `core` and `format_version` are not resource types. |

The middle row is the older rule and the wide one: nearly every malformed value has an obvious reading, and reading it
is better than refusing a file over one bad field. The last row is narrow on purpose — reserved for the cases where
*guessing would be a lie*, because the key's meaning in the format is what has been violated. Refusing must name the
offending key and why, since the user's next move (fix the file, or stop trusting its source) depends on knowing which.

Carrying and coercing are not in tension: they apply to different content. The first is about payload this file is
merely custodian of; the second about fields this build owns and can rebuild.

**A coerced reading is safe to display, not to silently save over.** Coercion governs *reading*: it keeps a getter from
crashing and a viewer honest about what the file most plausibly means. But when a field this build owns is **present
and fails coercion** — as opposed to merely absent, which reads as a clean default — letting an edit session write the
coerced default back would quietly replace the malformed-but-possibly-recoverable original. So such a document loads
**locked**: the same read-only lock a newer-than-understood file gets ([[data-model#schema-version]]), with the
offending key(s) named in a persistent, non-modal notice in the viewer (never a dismiss-and-it's-gone dialog — the
lock is state, and its explanation must outlive a click). The remedy is the one refusal would have forced anyway — fix
the file in a text editor, then revert/reopen to drop the lock — without making the file unopenable in exactly the
tool best suited to inspecting it. The `format_version` stamp is the one deliberate exception: repairing a missing or
malformed stamp is a specified deduction ([[data-model#schema-version]]'s repair rule), not a default masking data, so
it never locks on its own.

The same presentation extends to the *refuse* row and beyond it — **every open attempt yields a document view, never a
modal error box.** A file that is refused (the grammar row above), one that cannot be parsed at all (or trips the
read-time sanity caps), and one that is simply *gone* each open as an **empty, locked**
view — never dirty, never savable — whose notice names the failure (for a parse error, including the parser's own
line/column). Fixing the file by hand and reverting retries in place, refreshing the notice with any new failure, so
there is no reopen-and-fail loop. "Missing" stays a distinct cause from "unparsable": bulk-closing the docks of
vanished files must never sweep away a dock whose file the user is mid-repair.

"Gone" is an *explicit open* of a path (a dialog, the command line, a file deleted while its dock was open) — **not a
restore or a recent** (#464). A document remembered from the last session, and an entry of `Open Recent`, whose file
was deleted in between is **forgotten**, not reopened as an empty locked dock: until the app can show an absent
record from a retained copy ([[mounts-and-storage#durable-retention]], Release 0.4.0) such a dock can show nothing.
Forgotten means the device answered and does not hold the file; one that did not answer (a share whose server is
off, an unplugged drive) is *offline*, not gone — its entry is kept, disabled, and its session document stays
remembered as open ([[mounts-and-storage#offline-mounts]]).

**A failing save gets the same treatment from the other side — a surface, not a traceback.** Reading is not the only
place file I/O can fail: a save writes bytes, and the write itself can fail transiently — most importantly onto an
**offline SMB mount** ([[mounts-and-storage#offline-mounts]]), an explicitly supported scenario. Rather than letting the
`OSError` escape as a stderr traceback (worst of all at app close, where it would abort the shutdown, #146), every save
call site funnels through **one seam** that offers a **Retry / Cancel** loop naming the failure — the Save and Upgrade
actions, Save All, the per-tab and batch close guards, and the whole-app close all share it, so the failure is surfaced
(and the choice to abort whatever the save was gating) in exactly one place. Only `OSError` is caught: a save-blocking
lock raises instead of doing I/O, but editing is disabled while a document is locked, so a lock never reaches a save
site — only the file I/O can actually fail. Canceling means nothing was written and the caller aborts what the save was
gating (a close is called off, the dock stays open).

### §4.9.1 The lock-reason vocabulary

[[[data-model#lock-vocabulary]]]

A document opens read-only for a **named cause**, never a bare "locked" bool — so a viewer can say *why* and act per
kind, and so `save()` can refuse exactly the kinds that would clobber recoverable data. Each cause pairs a **kind** with
a human-readable **message** naming the specifics (the offending key, the parser's line/column) for the persistent
non-modal notice (#94). The vocabulary is what several layers speak — the core produces it, the agent's view-model
mirrors it, the inline notice renders it — so it lives apart from the document itself. The seven kinds:

| kind | what it means | remedy |
| --- | --- | --- |
| `legacy_tc` | a legacy `.tc` mapped to the current layout, with no `.rehu` on disk yet ([[acquisition-tooling#tc-to-rehu]]) | convert, not a text edit |
| `newer_format` | the file's `format_version` is newer than this build understands ([[data-model#schema-version]]'s fail-safe rule) | upgrade this build; fields are carried verbatim, never downgraded |
| `newer_block_format` | the **active** plugin block's own `format_version` is newer than the installed plugin ([[plugins#plugin-blocks]], the per-block refinement of the fail-safe rule) | upgrade the plugin; the block is carried verbatim, never restamped |
| `invalid_field` | an owned field is **present but fails coercion** — reading coerces it for display, but a save must not write the coerced default over the malformed original | fix the named key in a text editor, then revert/reopen |
| `invalid_file` | the file exists but cannot be parsed at all (`RehuFormatError`, or a non-missing `OSError`); opens as an **empty** view bound to the path | fix the file by hand (the message carries the parser's own line/column) |
| `missing` | the file is gone (`FileNotFoundError`) — deleted between sessions, an unmounted share; same empty locked view as `invalid_file` | restore or remount the file, or close the dock |
| `in_transit` | the file is a move's staged copy, opened from inside a root's temporary folder ([[mounts-and-storage#staged-move]], #734); never the record being moved, which stays editable and whose edits the move copies over | edit the original, or wait for the move and open the record where it lands |

**Which kinds block save is a split, not a severity ranking.** Four — `invalid_field`, `invalid_file`, `missing`,
`in_transit` — make `save()` itself **refuse** (a frozen set the save path consults), because writing would overwrite a
malformed-but-recoverable field or an absent/broken file with coerced defaults or an empty document, or edit a copy
about to be promoted or removed. `in_transit` alone refuses more than the save, since a clean record needs none to be
changed: renaming, moving and converting the record, its checksum verbs, and discarding its conversion backups (#739).
The other three —
`legacy_tc`, `newer_format`, `newer_block_format` — **do not** touch `save()`: a `.tc` saves *through conversion*, and a
newer file or block is *carried verbatim, never downgraded* ([[data-model#schema-version]]). They are gated at the UI
(the edit affordances are disabled) rather than by refusing the write, keeping the two mechanisms — what `save()` refuses
vs. what the editor grays out — from being conflated. `missing` is kept distinct from `invalid_file` precisely so a bulk
"close vanished files" sweep never closes a dock whose file the user is mid-repair on.

## §4.10 Schema format versioning of `.rehu` itself

[[[data-model#schema-version]]]

The `.rehu` schema will gain fields over time (it is still being designed). Because the offline-media design
([[mounts-and-storage#durable-retention]], [[instances-and-dedup#uuid-is-lineage]]) guarantees old files *will*
resurface years later — off a USB stick, a
sealed DVD, a received export — every `.rehu` must carry its own **format-version field**. Rules:

- **A newer agent/node reads an older file and upgrades it** to the current format on write (the upgrade is itself an
  atomic write under the record's lock, [[data-model#write-integrity]]).
- **An older agent/node encountering a newer file must fail safe, not lossy.** It must not silently drop fields it
  doesn't understand and write the file back — that would quietly delete data. It should refuse to write (read-only
  view), or preserve unknown fields verbatim on round-trip. The cheap robust default: **preserve unknown fields
  untouched** so a round-trip through an older version never loses data.
- **Import is a natural upgrade point** ([[data-model#write-integrity]]): a received older-format file is upgraded as
  the node takes ownership.
- This replaces the historical "rebuild the whole DB on every schema change" habit ([[data-model#scan-and-staleness]]),
  which only existed because the old app lacked both DB migrations *and* file-format versioning. With a format-version
  field plus DB migrations, schema evolution no longer requires a destructive full rescan.
- **Plugin fields are versioned per-block, not under the file-wide version** ([[plugins#plugin-blocks]]): each plugin's
  keyed block carries its own independent format version, so a plugin's schema can evolve without bumping the
  common-field version or any other plugin's. The same upgrade/preserve-unknown rules apply at block granularity.
- **Upgrades happen in memory, on load; the *file* changes only on save.** Opening an old file never rewrites it — the
  upgraded layout reaches disk together with the new version stamp, on the first save, as one atomic write. This also
  keeps the readers simple: only the *current* layout is understood past the load boundary.
- **An upgrade sets the version stamp too — layout and stamp move together, never separately.** A payload whose layout
  and stamp disagree is wrong, not merely un-finalized, and stays wrong for anything that serializes it without going
  through the save path (a node reply, an export). So the load-time upgrade leaves the in-memory document *wholly*
  consistent, and saving is then a plain dump rather than the place the stamp gets fixed up. The same step repairs a
  stamp that was missing or malformed, which is what makes "the version this document reports" trustworthy everywhere
  else — notably for the read-only lock on a newer-than-understood file. **Repairing never lowers**: a newer file keeps
  its own version.
- **Migrations dispatch on the version, resolved once at the load boundary.** Each step declares the version it upgrades
  *from*, so a future migration whose change leaves no detectable shape marker (renaming a field *inside* `core`, say)
  dispatches exactly like one that does.
- **Resolving the version is not the same as reading the stamp.** The stamp is authoritative whenever it is present and
  sane. A **missing or malformed** one is v0 — malformed is not trusted, matching the defensive coercion every other
  field gets, since a `.rehu` is untrusted input ([[data-model#write-integrity]]) — and v0 is the *only* case where the
  payload's shape is consulted, because v0 names no layout to dispatch on. Everything a version stamp is used for
  therefore depends on the stamp being **written where it is known**: whatever builds a payload stamps it, rather than
  leaving a later reader to infer what the writer already knew.

**The agent surfaces the load-time upgrade as an explicit action.** Because the upgraded layout reaches disk only on the
first save, a file that is opened, read, and closed untouched stays at its old version on disk indefinitely. The agent
offers an **Upgrade** action (#89) to force that write on demand — but it is **not a separate migrate call**: it is
literally a **save**, since `save()` already writes the in-memory-upgraded layout ([[data-model#write-integrity]]), so it
shares the Save action's failing-save guard. It is offered **only when the on-disk file is stale** — its file-wide *or*
active-block `format_version` is older than this build — **and** the document is clean and unlocked (a dirty document
upgrades on its next ordinary save anyway; a locked one cannot be written at all, which is also why a legacy `.tc` — always
locked — is never "upgradable" and is handled by conversion instead, [[acquisition-tooling#tc-to-rehu]]). The action thus
makes visible, and available without a dummy edit, what would otherwise happen silently on the next save.

**A foreign format is never a migration.** Two things look alike from a distance — "old shape becomes new
shape" — and must not be merged:

| | **Migration** | **Importer** |
| --- | --- | --- |
| Input | a `.rehu` payload | a *different file format* — `.tc` ([[acquisition-tooling#tc-to-rehu]]), `.dpdml` ([[daz3d-personal-database#import-needs]]) |
| Effects | the in-memory payload, nothing else | writes files, renames siblings, deletes originals |
| Identity | never mints any | mints the UUID and record timestamps ([[data-model#stable-identity]]) |
| Trigger | **automatic**, on every load | **deliberate** — a user action, confirmed |

The trigger follows from the rest: a migration may run unasked precisely *because* it is in-memory,
idempotent and lossless. An importer is none of those, so it must never fire merely because a file was
opened — a `.tc` opens **read-only** and offers conversion instead. The line between them is the same one
that decides what an adapter may fill in: the **encoding**'s version is knowable and free to stamp, while
the *resource*'s identity and timestamps are an import's to mint, once
([[acquisition-tooling#tc-to-rehu]]).

Consequently a `.tc` is *not* "format v0" — it never carried a `.rehu` version to upgrade from, and the
adapter that reads one emits the **current** layout, stamp included.

**File-wide versions so far:**

| Version | Layout |
| --- | --- |
| **0** | **No stamp at all** — a gap, not a layout. Nothing rehuco writes lands here (saving stamps, and the `.tc` mapping stamps what it builds, [[acquisition-tooling#tc-to-rehu]]), so an unstamped file came from outside rehuco or from before stamping existed. Its layout is *inferred*: the v1 flat shape, unless it already carries a `core` block. |
| **1** | Common fields at the top level, beside the plugin blocks. |
| **2** | Common fields nested in the reserved `core` block ([[data-model#rehu-format]]), so a plugin block is recognizable without a list of common field names. |
