# §18. Reference Images: Scanning, Regions, Search, and Practice

[[[reference-images]]]

## Overview

[[[reference-images#overview]]]

- [#221: feat: browse a reference-images resource's content images (read-only viewer)](https://github.com/borco/rehuco/issues/221)
- [#323: feat(core): scan sidecar skeleton — .rehuimg with application_id and migration chain; tier 0 and working images via a resumable task-queue job](https://github.com/borco/rehuco/issues/323)
- [#326: feat(core): reference_images block — a redaction mode, a skip flag and three outline layers per image, regions with tags, per-user favorites (block-version bump + migration)](https://github.com/borco/rehuco/issues/326)
- [#581: feat(core): the cross-pack index — tag bitmaps, ANN over embeddings, text over tags, built from sidecars](https://github.com/borco/rehuco/issues/581)
- [#801: feat(core): .rehuimg version 2 and the shared scan store — the source's hash as a plain value, the pack's listing, step stamps; ArchiveCache in core](https://github.com/borco/rehuco/issues/801)

This document is the full treatment of what [[plugins#refimages-plugin]] lists in four bullets: tagging the
images inside a reference-images resource's archives, using those tags to browse and search them, the
non-destructive blur of intimate regions, and a timed practice mode. **Four parts of it are built**: the Content
Images dock ([[reference-images#modes]], #221), the scan sidecar with the stages that need no model
([[reference-images#scan-sidecar]], #323), the detector of the regions to blur
([[reference-images#inference-package]], #324), and the redaction drawn over them
([[reference-images#modes]], #325). The rest is an overview and wish-list, written so that the parts already
decided by other specs are named as such, and the parts still open are marked open rather than quietly designed. Each
section opens with its status:

- **built** — runs today, as the section says.
- **decided** — follows from an existing spec, or was settled here; a later change is a change to this document.
- **proposed** — a recommended shape with its reasoning, expected to hold but not yet exercised by code.
- **wish-list** — what is wanted, in the user's terms, with no design attached.
- **open** — deliberately not designed yet; listed in [[reference-images#open-questions]].

The scale governs everything: packs hold hundreds to ~20 000 images, the whole collection is in the order of
**10 million images and 3 TB** (with duplicates), and full inference over it is measured in GPU-weeks, not
minutes. A design that is fine at 500 000 images is not automatically fine here.

## §18.1 Purpose and scale

[[[reference-images#purpose-and-scale]]]

**Status: decided.**

The catalog exists to serve **drawing practice and reference**, not general retrieval. The user does not
mainly want a search-result list; they want a sequence of images they did not choose, on a timer, matching an
aim — "male heads from different angles", "fat woman reclined", "male with sword and shield", "female
standing", "draped woman", "fists", "ankles". Search is the substrate; the practice session
([[reference-images#practice-sessions]], [[reference-images#modes]]) is the product, and the Pinterest-like
browse is how a starting point or a similar image is found.

Most packs are pose references, but not all: animals, flora, cityscapes, ruins, military vehicles and the like
are in the collection too. Those must be **tagged** like everything else, and must **not** acquire body regions
or blur regions — which falls out of the pipeline's shape rather than needing a rule
([[reference-images#scan-sidecar]]).

Two surfaces, matching the two resource families: tutorials get an Udemy-like follow interface
([[plugins#tutorial-plugin]]); reference images get a Pinterest-like one. Both are served on the desktop by
the agent and, later, in the browser by a node ([[architecture-design#components]]).

## §18.2 Three data layers, each with an existing home

[[[reference-images#layers]]]

**Status: decided in outline.**

[[data-model#image-meanings]] already fixes *where* per-image metadata lives: app-managed, beside the `.rehu`,
never inside the immutable checksummed zip. What this section adds is its *shape*: there are three kinds of
per-image data, and each already has a home in the data model.

| Layer | Holds | Home | Ownership and sync class |
| --- | --- | --- | --- |
| **Machine-derived** | per-image tags with confidences, an image embedding, detected person / head / hand / foot boxes, detected blur boxes, keypoints and the posture and head-angle tags derived from them, face boxes with their landmarks and face embeddings, the continuous head pose ([[reference-images#construction-overlays]]), 360° sequence membership, a ~512 px working image, and the model that produced each | the **scan sidecar** beside the `.rehu` ([[reference-images#scan-sidecar]]) | resource metadata: written only by the resource's primary node ([[mounts-and-storage#folder-add]]); travels with the folder; a bookkeeping suffix like `.checksum`, so it never counts as content ([[data-model#checksums]]). **Rebuildable in principle, at GPU-weeks cost — so retained and copied like screenshots, never treated as `.rehudb`-disposable** |
| **Shared authored — the admin default** | per image its **regions**, each a rectangle with tags, an enabled flag and an id, and the image's own tags, the *Whole image* row ([[reference-images#region-editor]]); per image its **redaction mode, skip flag and hand-drawn layers** ([[reference-images#region-editor]]); manual 360° groupings; actor verdicts on a face — *this is X*, *this is not X* ([[reference-images#actors]]) | the `reference_images` block of the `.rehu`, inline, **sparse** (only images someone touched) | resource metadata: single writer, online-only edit in v1 ([[sync#overview]]); the layer every user sees by default |
| **Per-user** | favorites (image keys), a construction overlay's fit per image ([[reference-images#construction-overlays]]) | the block's `users.<name>` map ([[field-schema#per-user-shared]]), sparse | per-user state: mergeable, offline-editable, writable through any node |

**Nothing authored is merged with what a model found, and nothing per-user with what is shared.** A region drawn by
hand sits beside the boxes a scan stage files, as a hand-drawn redaction layer sits beside the scanner's finds:
neither changes the other, a search reads both ([[reference-images#modes]]), and a re-run of a stage leaves the
authored ones alone. The per-user layer holds only what is one user's by nature, a favorite and an overlay's fit.
Another user's entries are never merged into anyone's rendering, though the file is readable by anyone who has it
([[field-schema#per-user-shared]]: private is not secret), and an edit is written to the **current user's** entry.

**Redaction has no per-user layer: every user sees the same.** What is made by hand for an image, its mode, its skip
flag and its layers ([[reference-images#region-editor]]), is kept once for the record, in the shared authored layer,
and so is a document's redaction override ([[reference-images#redaction-scope]]). Whether images are redacted, which
parts and with what effect are settings of the app, the same for whoever is its current user.

**Redaction is not merged either: the two layers are kept apart, and an image's mode says which is drawn.** The
scanner's finds stay in the sidecar, untouched by an edit, and what is drawn by hand stays in the block, untouched by
a scan. An image on *Auto* is drawn from the first, one on *Manual* from the second, and a skipped one from neither.
That is what lets an image be reset to what the scanner found, and what keeps a later scan from changing an image
someone corrected.

Why the machine layer is not `.rehudb`-class, restated: the design's rule that a derived cache is disposable
([[data-model#local-file-trio]]) assumes rebuilding is cheap. Here it is the most expensive thing the system
ever does. Data that costs weeks to recompute must travel with the resource, so that copying a pack to
another machine delivers it already scanned — a cache-only design cannot do that. And why it is not *inside*
the `.rehu`: at a few kilobytes per image a 5 000-image pack becomes a 17 MB document, which the whole-document
load, preserve-unknown and atomic-save rules ([[data-model#rehu-format]]) would rewrite on every rating edit and
which every folder browse would parse to collect a title. That is a read-granularity problem, solved by a
second file — not by moving the data off the resource.

**The two authored layers' storage, as built (#326).** Nothing on screen writes it yet. A `reference_images` block, from
its version 5, has an `images` map with an entry per image someone touched. A user's own map under `users`, saved in
their `.rehuser` with the rest of it ([[data-model#single-file]]), has the same name and keys:

```json
"reference_images": {
  "format_version": 5,
  "images": {
    "poses/a.jpg:1234567:0a1b2c3d:0": {
      "xxh3": "0123456789abcdef",
      "hidden": true,
      "skip": true,
      "mode": "manual",
      "layers": {
        "female_genitals": {"shown": false, "outlines": []},
        "female_nipples": {"shown": true, "outlines": ["0.1,0.2 0.3,0.2 0.3,0.4 0.1,0.4"]},
        "male_genitals": {"shown": false, "outlines": []}
      },
      "tags": ["male"],
      "regions": [{"id": "5f0c…", "rect": [0.1, 0.1, 0.5, 0.5], "tags": ["hand"], "enabled": true}]
    }
  },
  "users": {"admin": {"images": {"poses/a.jpg:1234567:0a1b2c3d:0": {"favorite": true}}}}
}
```

- **An entry's key is the sidecar's own for the image** ([[reference-images#image-identity]]): its name, size, hash
  value and date, joined by `:` and split from the right, since a name may hold one. The XXH3 is beside it when known.
- **Only what differs from an untouched image is stored**, and an entry left with nothing goes. No `layers` means the
  image was never set to Manual. No `tags` means it has its pack's tags, while an empty list means every one was taken
  off.
- **It is a map, so that two saves of one record are compared image by image** ([[data-model#write-integrity]]). Lists
  of equal length are compared item by item, which could mix one image's layers with another's.
- **An outline is one line of text**, its coordinates to five decimals. As JSON lists it would take one line for each
  number: 21.7 KB against 3.8 KB for three layers of 40 points.
- **An outline's direction says what it is** (the non-zero winding rule): an area runs clockwise as seen on screen, a
  hole counterclockwise. By the even-odd rule, the overlap of two finds of one part would be left bare.
- **A map that cannot be read in full makes the record read-only**, the current user's own included: nothing rebuilds
  what was made by hand, so it is never saved over. A key an entry has that this build does not know is kept.
- **A large pack fits**: a skipped image takes about 125 bytes, one redacted by hand 0.8 to 4 KB, and a record may have
  8 MiB. One with 20 000 skipped images is 2.5 MiB, and takes about 0.2 s to open and as long to save.

## §18.3 Image identity and staleness

[[[reference-images#image-identity]]]

**Status: decided.**

All three layers key an image the same way, and there are **two keys, for two costs**:

- **Tier-0 key: the member name, its uncompressed size, and whatever per-member fingerprint the container's
  own directory already records — tagged with the container kind that supplied it.** This is not a choice of
  hash algorithm; it is a refusal to read the bytes. A zip's central directory holds a CRC32 per member, so
  keying a whole archive costs one directory read and **inflates nothing** — the whole 3 TB is keyed in
  minutes. XXH3 ([[data-model#checksums]]) here would mean inflating every member first, which is the full read
  the tier-0 pass exists to avoid. `ContentImageScanner` (`rehuco_core.rehu_content_images`) already enumerates
  a zip's central directory without decoding; today's archive set is `.zip`/`.cbz` (`ARCHIVE_EXTENSIONS`). It keys
  a pack's loose images too (#392), under the `file` kind with the degraded key below.

  The key is therefore **`(container kind, name, size, container fingerprint)`**, and each part is there for a
  reason the others cannot cover. The **name** is the address — it gives the zip-order browse and is what a
  person recognizes — but alone it cannot say whether the image at that address is still the same one: a pack
  refreshed with a re-exported `012.jpg` keeps the path and changes the picture, and a hand-placed blur box
  would then sit on the wrong body. The **fingerprint and size** answer "did the thing at this address change?"
  without reading a byte; size alone cannot (a re-encode can land on the same size) and the member's mtime
  cannot either (a zip stores it at two-second DOS granularity and re-packs routinely reset it). The reverse
  case — the same bytes under a **new** path after a renumbering re-pack — is what the durable key below is
  for. A new container format adds a row to a small table rather than a new identity scheme: 7z headers carry
  a CRC32 per member; RAR headers carry a CRC32 (RAR5 optionally BLAKE2); a tar, or images loose in a folder,
  carry **nothing**, and
  their tier-0 key degrades to `(kind, name, size, mtime)` — weaker, and honest about it. Two rules keep this
  sound: the fingerprint is compared **like with like only** (a zip CRC32 is never compared to a 7z CRC32, even
  though the algorithm is the same — the kind is part of the key), and **a container-kind change is a key
  change**: re-packing a zip as a 7z invalidates every tier-0 key, which is exactly the case the durable key
  below exists to repair. A format is added only under the licensing policy
  ([[packaging-deployment#licensing-policy]]) — `zipfile` is the standard library; 7z and RAR readers bring
  their own license and, for RAR, a decompressor dependency that must be checked before it is promised.

  This key drives the zip-order browse, change detection on a re-pack, and the stale-overlay warning
  [[data-model#image-meanings]] asks for: when a member's tier-0 key changes, every authored-layer entry keyed
  to it is flagged, not silently rendered over the wrong picture.
- **Durable key: XXH3 of the member's bytes, recorded during tier 1** ([[reference-images#scan-sidecar]]) —
  the scanner inflates every member then anyway (decode once, fan the pixels out to every stage), so the app's
  own default algorithm is folded in at no extra I/O. This is the identity for **cross-pack deduplication** (the
  duplicates in the 3 TB, feeding [[instances-and-dedup#deduplication]]) and for re-attaching authored layers
  when a member is renamed, re-packed byte-identically, or **moved to a different container format** — the
  bytes of a JPEG are the same whether a zip, a 7z or a folder held them, so XXH3 is the one key that survives
  every re-pack. A container fingerprint's 32 bits are far too collision-prone at ten million images to carry
  that role: they only ever say "probably unchanged", and XXH3 confirms.

Both keys are recorded by the image scan (#323). The tier-0 key does not say which archive holds an image, so two
images alike in all four parts share one row, and with it one working image. A loose image is known by its date, so a
copy to a disk that rounds dates makes the scan read it again.

**The source's own hash is kept as a value and nothing more (#801).** The sidecar's row has a **hash value** in place
of the container kind and its fingerprint: whatever the container's directory records for the
member, as text, with no word on which algorithm made it. It answers one question, *has the image at this name
changed?*, by being compared with what the container says now; it is never computed here and never identifies an image,
which is XXH3's part. A loose image has none and is told apart by its size and date. One record can so mix archive
formats and loose images in one sidecar. This **replaces "like with like only" above**: two formats that record the
same value for the same bytes are rightly taken for one image, a value of another algorithm does not match and costs
one more read, and a chance match between two algorithms is no likelier than the collision a 32-bit value already
allows, which XXH3 settles as before.

Sort order for the zip-order browse is **natural** (`image9` before `image11`), not lexical; the zip's own
member order is otherwise preserved.

## §18.4 Practice sessions are per-user documents

[[[reference-images#practice-sessions]]]

**Status: proposed; deferred.** Practice mode is deliberately the last thing in the RefImages family
([[implementation-plan]]) — the browser, blur and Pinterest browsing come first. The shape below is recorded
so the earlier slices leave room for it, not because it is next.

A practice run spans packs, so its record has no single `.rehu` to live in. The precedent is the **learning
path** ([[plugins#grouping-entities]], [[field-schema#learning-path-ownership]]): a per-user, metadata-only
document in the learning paths' home ([[mounts-and-storage#rehuco-scope]]). A **practice
session** document holds the prompt or filter it was generated from, its schedule (for instance ten 30-second
poses, five 2-minute, two 10-minute), and the ordered list of `(resource UUID, image key)` pairs shown, with
timestamps and whether each was skipped. The last N sessions are kept; older ones are pruned, which is the
retention setting the user asked for ("the last couple of practice runs").

**Favoriting from a past session writes into the *resource's* block** — a per-image favorite in
`users.<name>`, the same per-image mechanism used everywhere else ([[plugins#refimages-plugin]] already says
this) — so favorites outlive the session document that surfaced them. "Find similar" from a past session is a
query, and stores nothing.

This also answers where practice history lives when a pack is borrowed ([[borrowing]]): it is per-user state,
so it syncs like notes and progress do ([[sync#overview]]), and a session whose images are on a pack that is
now unreachable shows them as offline rather than losing the entry ([[instances-and-dedup#failure-model]]).

The timer, next/skip, and full-screen presentation are the **shared timed-presentation capability**
[[plugins#shared-capability]] already asks for; this is its second consumer after "follow tutorial".

## §18.5 The scan sidecar

[[[reference-images#scan-sidecar]]]

**Status: built for the stages that need no model (#323) and for blur boxes (#324); the others proposed.** What runs
today is under *As built*
at the end of this section. A viewer may also ask for tagging and redaction as an image is shown
([[reference-images#analysis-on-read]], #805).

- **Name:** `<stem>.rehuimg` — `info.rehu` → `info.rehuimg`, the same stem rule as `info.checksum`. It joins
  the `.rehu*` family ([[architecture-design#overview]]) because it is a rehuco-owned format; `.checksum`
  stayed generic because its *concept* is. It is a **bookkeeping suffix**: never content, never checksummed,
  never counted in a size ([[data-model#checksums]]).
- **Container: SQLite, one file.** Chosen over a JSON or NDJSON-plus-blobs directory because re-running one
  stage is an `UPDATE` rather than a rewrite, a transaction leaves an interrupted scan valid, one file is what
  copies and syncs cleanly, `mode=ro` works on a read-only mount, and a stored image is read by
  offset without materializing rows — `Connection.blobopen()` locates the row by id and streams only that
  blob's pages, so a grid costs one short open and a few page reads per cell. Stored images live in **their
  own table**, so reading tags never drags image pages through the cache. The costs are accepted and named: it is opaque binary,
  so a `dump` command must exist; and it carries its **own schema version and migration chain** as
  `.rehudb` does (`rehuco_core.migrations`), stamped with an `application_id` so that a foreign file at that
  path is recognized and never written into or deleted — the `.rehu`'s own claim rule, applied to a sibling.
- **Stages are tiered so a pack is useful long before it is fully scanned**, and each stage is independently
  re-runnable, its model recorded per row ([[reference-images#model-contracts]]):

  | Tier | Produces | Cost | Needs |
  | --- | --- | --- | --- |
  | **0** | member list from the central directory, image dimensions from headers | seconds per pack | nothing beyond the zip |
  | **1** | XXH3, the working image, image embedding, tags with confidences, blur boxes, person boxes, 360° grouping; where a person box exists, face boxes with landmarks and a face embedding ([[reference-images#actors]]) | milliseconds per image | one decode per image; the tagger, detector, embedder and face stage |
  | **2** | whole-body pose on the **working image**: keypoints → person / head / hand / foot boxes with their size in frame, posture tags (standing, sitting, kneeling, crouching, reclined, jumping, climbing, running, turning, leaning, arms raised, …), head yaw/pitch classes; the continuous head pose — yaw, pitch, roll, scale — for a face tier 1 found ([[reference-images#construction-overlays]]) | tens of milliseconds per image | the pose model and the face landmarker; run only where tier 1 found a person; **no crop** (below) |
  | optional | captions, prop boxes | up to hundreds of milliseconds | on demand, prioritized by the packs the user opens; may never complete |

  **Non-people images stop after tier 1 by construction**: no person detected means no region rows and no
  blur rows, which is the requested rule with nothing to configure.

- **Decode once.** JPEG decode, not inference, is the first bottleneck at this scale; every model wants an
  input around 400 px, so the decoder's DCT-scaled draft mode is used and the resulting array is shared by
  every stage. This is an implementation note recorded here because it decides the pipeline's shape (a decode
  pool feeding a batch queue), not a tuning detail.
- **Probabilities are stored, never booleans.** Whether a box is blurred or an attribute is shown is a
  threshold applied at render time, so changing a threshold is a preference, not a rescan.
- **One stored image per member — a working image, not a thumbnail.** Tier 1 keeps the decoded image it ran
  on, at about **512 px on the long edge** (WebP; a few tens of KB), as a blob in the sidecar. It does three
  jobs for one blob, which is what justifies costing three to four times what a 256 px thumbnail would:
  - **Browse placeholder** — every grid, wall and history view renders from it, downsampled
    ([[reference-images#modes]]).
  - **Re-run input** — every *image-level* stage (tags, embedding, blur boxes, person boxes, similarity) takes
    an input of 224–448 px, so a model swap re-runs those stages from the stored images in days, without
    re-inflating the archives. This is the "swap the tagger in two years" case of
    [[reference-images#model-contracts]], made cheap.
  - **Offline fallback** — a pack whose archive sits on an offline mount stays browsable from its sidecar
    ([[mounts-and-storage#offline-mounts]]); only "open full size" reports offline. Today only for images already
    listed: the dock lists them from the archives, never from the sidecar. And the sidecar is on the pack's own share,
    which goes offline with the archive: this fallback needs the sidecar's listing, which is there since #801 and which
    nothing reads yet, and its retained copy on this machine ([[mounts-and-storage#durable-retention]], #450, #452).

  Tier 2 runs on the working image too, not on a crop. For posture and head angle the full frame at 512 px is
  enough; a hand's or foot's **box** comes from the wrist and elbow, or ankle and knee, keypoints, and the head
  box from nose, eyes and ears — which is all ranking needs ([[reference-images#modes]]). Finger-level
  keypoints, and the person crop from the original they would require, were considered and dropped as a lot
  of work for little gain: the catalog's questions are "find me" questions. The sidecar still records each
  member's local offset (the lightbox and export read the original), but no inference reads it. Posture tags
  are **rules over keypoints** — documented, testable on synthetic skeletons — stored as tags with confidences
  in the same vocabulary the tagger fills; where both sources emit a term, the row keeps the higher confidence
  and both stamps.

  The size is a plugin setting, **stamped per row like a model**, so changing it is detected and the images
  regenerate lazily rather than invalidating the scan; regeneration is decode-only but still the full read of
  the collection, so the default is chosen once with care. There is no hard minimum; below roughly 128 px
  nothing on screen can use it, above roughly 512 px the store stops being a store of working images. Blobs
  sync as one sequential read per pack rather than thousands of stat calls over SMB; the storage budget and
  any eviction remain open ([[reference-images#open-questions]]).

**As built (#323, #801, #802, #803, #804, #324)** — tier 0, and of tier 1 the XXH3, the working image and the blur
boxes:

- **Five tables**, version 3 of the file: `images`, a row per image with its tier-0 key, its size, its XXH3 or why it
  could not be read; `working_images`, one WebP per row with the size setting it was made at; `members`, the listing;
  `image_stages`, the steps' stamps, each naming its model; and `blur_boxes`, the regions a stamped step found
  ([[reference-images#analysis-on-read]]; [[reference-images#extraction]] has the columns). A
  stage to come adds its own tables through the migration chain, as #324 did.
- **Upright.** Sizes and working images are turned as the app shows the image: a photo's EXIF orientation is applied, a
  PNG's or a WebP's is not, because Qt, which shows them, passes it over.
- **A rollback journal, never WAL**, which does not work over a share. A crash in the middle of a write leaves
  `<stem>.rehuimg-journal` beside the file. The next write rolls it back; until then a reader takes the record as not
  scanned.
- **Every open is short** — one batch of results, one read of the rows, one working image — and inside the rename barrier
  ([[appendices.task-queue#job-responsibility]]), so the file never keeps its folder from being renamed. Measured on a
  share: about 0.35 s to write a batch of 64 images, under 1 ms to open the file and read one working image.
- **A file that is not a scan is left as it is**: another program's, a damaged one, a newer version's. The scan fails
  with the reason, and the dock shows the originals.
- **The scan is a task** (`ScanImagesJob`), one per record over all its archives and loose images, on the disks' chain.
  It reads the sizes first, then each image once. **The sidecar is its cursor**: results are written every 64 images or
  5 seconds, and what is finished is passed over, so a run that was paused, canceled or cut off goes on. A changed
  setting makes only the working images again that were made at another size, and only in a scan the user asks for:
  viewing, and the scan queued as a record is closed, take a working image of any size as done.
- **The scan runs on the one extractor** ([[reference-images#extraction]]): it asks for two images per thread at a time
  and has several decoded at once, while a share still gets one read. It takes the queue's 10
  ([[appendices.task-queue#priority]]). A stop withdraws what waits, keeps what is being read, and leaves nothing
  reading or writing once the run is over, so a move next in the chain meets no write of it. A scan may run while a
  copying move of its record is paused: the move compares the sidecar with its copy, and copies it again if it changed
  ([[mounts-and-storage#staged-move]]).
- **A broken image is a result**, kept with its reason and not read again until the file changes. **A row goes only when
  its image is known to be gone**: while an archive or a folder of the resource cannot be read, none is dropped. **A scan
  takes every image extension the app knows**, whichever of them this machine's settings show, those the settings add,
  and the images its exclusions leave out (#804): the settings say what is shown here, and the sidecar is everyone's.
  **It leaves out what is trash on every machine**, loose or in an archive: a file the systems leave behind
  (`Thumbs.db`, `.DS_Store`, `._*` and the like, whatever the setting has become), and everything under a folder named
  `__MACOSX`, `.Trash`, `.Trashes`, `.Trash-*`, `$RECYCLE.BIN`, `RECYCLER`, `@Recycle`, `#recycle`, `.@__thumb` or
  `@eaDir`. The dock goes by the settings alone, so it can show such an image; its row is then kept. The listing is stored with
  the first results, and again when a complete one differs. **A size read off a header takes nothing away**: written for
  an image a scan has been through, it leaves the image's XXH3 and working image as they are.
- **Scan Images**, on the Content Images dock's toolbar and an image's context menu, starts it, and closing a record
  with images left queues one ([[reference-images#extraction]]).
  *Settings* > *Images* > *Content Extensions* has the **Working image size**, 512 px by default, 128 to 1024.
- **The dock** takes every stored size as it lists the images, so it is laid out at once, and again when a scan of its
  record stops. A thumbnail is drawn from the working image where that is tall enough, or as large as the image itself,
  and where the image cannot be read; the full view always reads the original.
- **`rehuco-dump-scan PATH`**, shipped with `rehuco-node`, prints the file as JSON: its header, its rows with their
  stamps, models and blur boxes, a working image as its size only, and the listing.
- **HEIC** is read through `pi-heif`, never `pillow-heif`, whose wheels bundle a GPL encoder
  ([[packaging-deployment#licensing-policy]]).

The web-session handover that seeded this document carried a fuller schema sketch and model table; they are
deliberately not reproduced. What survives of them is above; the rest is implementation.

### §18.5.1 One extractor, for the viewer and the scan

[[[reference-images#extraction]]]

- [#801: feat(core): .rehuimg version 2 and the shared scan store — the source's hash as a plain value, the pack's listing, step stamps; ArchiveCache in core](https://github.com/borco/rehuco/issues/801)
- [#802: feat(core): the server gate and the one image extractor — one reader per server, viewers before jobs; Scan Images runs on them](https://github.com/borco/rehuco/issues/802)
- [#804: feat(agent): viewing a pack fills its .rehuimg — Content Images extracts through the store, the active document first](https://github.com/borco/rehuco/issues/804)

**Status: built for the scan (#801, #802) and the Content Images dock (#804).** The Roots view's images are still read
beside the gate (#810), as are, in the dock, an image copied or dragged out and a size the pointer asks for that the
store does not have.

**Viewing a pack fills its sidecar.** There is one extractor of working images. The Content Images dock asks it for
what is on screen, newest first, and *Scan Images* asks it for the rest; both put their results into the same sidecar.
So an image seen once comes from the sidecar the next time, a scan does only what is left, and a pack scrolled through
to its end is a pack scanned. The sidecar is created on the first view. A pack that cannot be written, on a read-only
share or under a lock held elsewhere, is shown from its originals with nothing said; so is a record nothing may be kept
beside: one never saved or gone, a `.tc`, a move's staged copy.

- **The sidecar is at version 3** (#801, #324), five tables:

  ```text
  images(id, name, size, hash_value, modified, width, height, xxh3, error)
  working_images(image_id, made_for, width, height, webp)
  members(position, archive, image_id)
  image_stages(image_id, stage, version, model, model_sha256)
  blur_boxes(image_id, stage, position, class, exposed, probability, left_edge, top_edge, right_edge, bottom_edge)
  ```

  `exposed` is always 1: a covered part was a region when the table was made (#324). A row with 0 is skipped when
  read, and is gone when its image's step runs again.

  `hash_value` is the source's own hash, kept only to tell a changed image ([[reference-images#image-identity]]),
  and `modified` a loose image's date. `members`
  is **the pack's listing**, in browse order, each image with the archive that holds it, relative to the record and
  empty for a loose image: with it a pack is listed and drawn from the sidecar alone, which is what browsing a retained
  copy needs ([[mounts-and-storage#durable-retention]]). `image_stages` and `blur_boxes` are for
  [[reference-images#analysis-on-read]]. **A version 1 file is rewritten empty**, the one step of the chain that
  carries nothing over, since no release wrote one; from version 2 to 3 every row is kept. The upgrade comes with the
  first write, and until then a viewer takes an older file as not scanned.
- **One store per record**, shared by every viewer of the record and by its scan. It holds the rows and the results
  not yet written, so nothing is extracted twice, and writes them in batches under the record's lock: every 64 images,
  5 seconds after the first unwritten one, and when a dock is hidden, or its document closed or left for another.
  **Nothing is written while a move of the record is unfinished**, since a copying move compares the original's files by
  size and date ([[mounts-and-storage#staged-move]]); the results are written where the record ends up. What is on screen
  is still extracted meanwhile, and the rest of the pack waits, since its working images would pile up in memory. **A
  lock held elsewhere, or a share that is away, keeps a batch for the next write**; a file or a folder that may not be
  written ends the writing for the session. A scan is told instead, and its row says it.
- **An open pack is extracted to its end** (#804), with no scrolling and no task: what is on screen first, then the
  rest of the pack, its sizes and then its images in browse order, stepping aside whenever a viewer asks for something
  else, and stopping when nothing is left. It goes on while its dock is hidden or another document is in front.
  **Closing a record with images left queues its scan**, unless one is queued already, at 20, behind every other task
  ([[appendices.task-queue#priority]]), so the rest is extracted when the app has nothing else to do; a preview moving
  on to another record closes the one before, and quitting closes none. A scan the user asks for keeps its 10. The scan
  at 20 keeps its archives open while it steps aside for a viewer, so going on opens none again; the folder can then not
  be renamed from outside the app until the run ends, where any other reader lets go of it within seconds.
- **A server gate** (#802): one per server, all its shares together, or per local volume. It allows one read at a time
  on a server, two on a local disk, and gives a free turn to an image opened at full size first, then to the active
  document's viewer, to other viewers, to the rest of an open pack, and last to jobs. A viewer's newest request goes
  first; the rest's and a job's go in the order asked, since these always have a few waiting and their first would
  otherwise never get its turn. The read is what takes a turn; decoding and making the WebP run beside it, so one
  reader feeds several decoders. The gate starts and stops nothing: a job's state stays the task queue's
  ([[appendices.task-queue#jobs]]). Every other kind of disk work goes through it later, by a spec of its own (#806).
- **The extractor** (#802) has as many threads as half the logical processors, from 2 to 8, started when there is
  something to read and gone when there is not. An image asked for twice while in work is extracted once and told to
  both, at the more urgent one's turn. The pixels are handed out before the WebP is made, for a viewer that can show
  them. An archive that cannot be read says nothing about its images; an image that cannot be decoded, or whose bytes
  do not match the archive's own checksum, is stored as broken. Measured with 24-megapixel, 6.5 MB JPEGs on 12 logical
  processors: from a share, one reader and six decoders gave 11.7 images per second, against 7.2 one after another and
  11 to 13 with four threads each reading, which kept the first image waiting twice as long; on a local SSD, about 39
  against 8, more read slots making no difference.
- **A viewer's images go before a scan's.** A running scan steps aside while a viewer has images left to extract on
  the same server or disk, and goes on by itself when they are done, passing over what the viewer extracted. Hiding a
  dock, or moving to another document, withdraws what still waited; an image being read is finished and kept.
- **A thumbnail taller than the working image** is drawn from the original, which is read for it each time; the working
  image is kept all the same. A full view always reads the original.
- **A row goes only when its image is known to be gone**, as today, and never because this machine's extension or
  exclusion settings leave the image out.

### §18.5.2 Tagging and redaction on read

[[[reference-images#analysis-on-read]]]

- [#803: feat(core): the analysis stage — tag and redact as versioned steps on a pool of their own, with nothing to run yet](https://github.com/borco/rehuco/issues/803)
- [#805: feat(agent): an analysis mark while an image is tagged and redacted; the three settings behind it](https://github.com/borco/rehuco/issues/805)
- [#324: feat(vision): rehuco-vision skeleton — InferenceBackend protocol, blur-region detector stage, boxes with probabilities and a model stamp](https://github.com/borco/rehuco/issues/324)
- [#325: feat(agent): blur, render-only — effects drawn over enabled boxes in the Content Images grid and lightbox; Redaction settings page with the Safe checkboxes, effect type and threshold](https://github.com/borco/rehuco/issues/325)
- [#812: feat(agent): redaction everywhere an image is shown or taken out — every lightbox and thumbnail row; a setting for copy and drag](https://github.com/borco/rehuco/issues/812)
- [#813: feat(agent): markers on a thumbnail for what the detector found in it — a red square for genitals, a yellow one for female nipples, a gray one for nothing found; a setting on the Redaction page](https://github.com/borco/rehuco/issues/813)

**Status: built (#803, #805), with a detector for `redact` to run (#324) and its boxes drawn over (#325)**; `tag` has
nothing to run until the tagger (#334). *Scan Images* asks for the steps, and so does the Content Images dock as it
shows an image. These three settings are on *Settings* > *Images* > *Redaction*, with the detector; what is drawn over a
box is in [[reference-images#modes]].

**Analysis is a second stage, and lazy like the first.** Once an image has its working image, the steps that look at
it run on a pool of their own, so the picture is ready as early as it can be and its analysis follows. A viewer asks
for the steps on read; a scan asks for them over the whole pack. Nothing has to be scanned in advance.

- **A step has a name and a version**, and stamps each image it ran on (`image_stages`). `tag` and `redact` are the
  first two. **Version 0 means the step has nothing to run**: it stamps nothing and nothing waits for it, so an image
  never counts as analyzed by a step that did nothing. `redact` is at version 0 while no detector is chosen, and at the
  version of its contract with one ([[reference-images#model-contracts]]).
- **A stamp names the model too** (#324): its name, and the SHA-256 of its file. An image stamped with another model than
  the one chosen is outdated, as one stamped by an older version is; a model is told by its hash, so a renamed file is
  the same one, and by its name where it has none, as a server's has. **The boxes are written with the stamp, or not at
  all**, and replace the image's earlier ones. A stamp with no box says the image was looked at and nothing was found.
- **A model that cannot be used now is nobody's failure** (#324): its file is gone or changed, or the server is off. It is
  logged once, not for every image, and nothing is remembered against the images: each is shown, and tried again the
  next time it is shown or scanned. A step is asked whether it can run before the working image is read and decoded,
  so a scan with a missing model reads none.
- **A step runs once per image.** Viewing, reopening or scanning a finished pack runs nothing, here or on another
  machine, and turning redaction off and on again runs nothing for an image that has it. Each step is judged alone: a
  tagged image that lacks its redaction gets that only. An image made again at another working image size keeps its
  stamps, and one stamped by a newer version of a step than this app has is left as it is.
- **A step that failed on an image** is remembered while the record is in use and not in the sidecar: no viewer waits
  for it again until the record is reopened. *Scan Images* tries it again, and says how many images were not analyzed.
  **A working image that cannot be read is not remembered** (#805), a share being away for a moment: the image is shown
  that once, and its steps are tried again the next time it is shown, the dock reopened or the document switched back.
- **Three settings, all off by default**:
  - **Redaction**: whether the `redact` step is wanted at all, and whether anything is drawn over a box. This replaces
    "detection always runs" in [[reference-images#modes]].
  - **Tag and redact on read**: an image that has no stamp for a wanted step is analyzed when it is shown.
  - **Redo outdated results on read**: an image stamped by an older version, or with another model, is analyzed again when
    it is shown. Without it, such an image is shown with what it has.
- **On read, the image waits.** With *Tag and redact on read* on, an image is held back until its wanted steps are
  done, and carries the analysis mark meanwhile (Phosphor's U+EBB6, centered), in the grid, in the full view and in its
  thumbnail row. A step that failed never keeps an image hidden. With the setting off, the image is shown at once,
  redacted by whatever boxes it already has.
  - Only what is shown is analyzed; the rest of an open pack is extracted and left as it is (#805).
  - *Copy* and a drag out take the original, held back or not, unless they are redacted too (#812,
    [[reference-images#modes]]): then an image still held back, or not analyzed yet, is not handed over.
  - A record nothing may be kept of holds nothing back: there is nowhere to stamp what ran.
- **A scan always brings a pack up to date**: *Scan Images* runs every wanted step on every image that lacks it or has
  it outdated, whatever the two *on read* settings say. It redacts only while redaction is on, as it was when the scan
  was asked for. An image that lacks its steps alone is analyzed from its working image, and no archive is read.
- **The analyzer** (#803) has two threads, and the extractor's order: the active viewer's images, other viewers', then a
  scan's. It goes through no gate, since it reads no archive. Measured on 12 logical processors (#324): NudeNet 320n
  takes 13 ms an image on one thread and 7 ms on two, 640m 184 ms on either, since ONNX Runtime spreads it over every
  processor itself.

## §18.6 The cross-pack index

[[[reference-images#cross-pack-index]]]

- [#581: feat(core): the cross-pack index — tag bitmaps, ANN over embeddings, text over tags, built from sidecars](https://github.com/borco/rehuco/issues/581)

**Status: proposed.**

Nothing sidecar-shaped can answer a query across packs. The cross-pack index — one roaring bitmap per tag
over dense image ids for filtering, a binary-quantized approximate-nearest-neighbor index over embeddings
for similarity and text queries, full-text search over tags — is **`.rehudb`-class** ([[data-model#local-file-trio]]):
a node-local derived cache, disposable, and **built by reading sidecars, never by running models**. That is
what makes "rebuildable cache" true here: delete it and it is back in an hour, because the expensive part
lives in the sidecars. Whether it is tables inside `.rehudb` or a sibling file is left to the CacheDB-era
implementation ([[implementation-plan]]).

A query such as "jumping female with sword" is a bitmap intersection as a cheap prefilter, a join to person
regions with the right attributes, a rerank by embedding similarity against the encoded query text, fused
with a pure-embedding lane so a mis-tagged image still surfaces. Pure embedding search is bad at exact
filters; pure keyword search is bad at "woman leaning backward over something"; the fusion is the design.

## §18.7 The inference package

[[[reference-images#inference-package]]]

- [#324: feat(vision): rehuco-vision skeleton — InferenceBackend protocol, blur-region detector stage, boxes with probabilities and a model stamp](https://github.com/borco/rehuco/issues/324)

**Status: built for one stage, the blur-region detector (#324)**; the other stages are proposed.

The models' runners are an **optional package**, `rehuco-vision`, for the same structural reason
[[packaging-deployment#three-packages]] rejected extras: an extra cannot subtract a dependency, and what a model needs
to run must never be reachable from a default install. It is non-GUI and runs a model on `onnxruntime`, on the
processor only: the GPU and DirectML variants have not been tried. **No model is bundled**, in a wheel or an installer;
one is downloaded into the cache folder's `models` when the user asks.

`rehuco-core` defines the `InferenceBackend` protocol, with a method and a model per stage, and never imports the
package; the agent has one module that does (`redaction_detector`), and hands the chosen detector over as the `redact`
step. When the package is absent every derived field is null and everything else — tier 0, the zip-order browse, the
authored layers, favorites — keeps working. This is [[plugins#core-vs-plugin]]'s "a missing plugin degrades to the
common fields" applied one layer down. The model is loaded with the first image, not as the app starts, and **one model
is kept loaded**: choosing another detector loads and unloads nothing, and the first image that needs another model has
it loaded in place of the one kept. What a model finds is learned once per file, so the settings load none twice, and
never in place of the one kept. **A scan goes on
to its end with the detector it began with**, also over images a viewer has done meanwhile with one chosen since; the
next scan brings the pack up to date. A viewer changes over at once.

Inference is **always local**. Hosted vision APIs refuse or sanitize nude figure reference, and the packs are
not to be uploaded regardless.

## §18.8 Model contracts: user-configurable per stage

[[[reference-images#model-contracts]]]

- [#324: feat(vision): rehuco-vision skeleton — InferenceBackend protocol, blur-region detector stage, boxes with probabilities and a model stamp](https://github.com/borco/rehuco/issues/324)

**Status: built for the blur-region detector (#324)**, as said at the end of this section; proposed for the other
stages.

Each scan stage — tagger, blur-region detector, pose and regions, embedding, inpainting (cover, optional,
gated per-class like blur), and the optional caption and prop stages — is a **named contract**: an input
shape, an output schema, and for taggers a vocabulary map.
For the blur detector the output schema fixes the **class vocabulary**: male genitals, female genitals,
female nipples, where they are bare ([[reference-images#modes]]); a model that emits a
different class list is mapped onto it, never the other way round, so the per-class switches mean the same
thing whichever model produced the boxes.
The plugin's settings page (the "Plugins" settings group, [[appendices.settings-pages#overview]]) lists, per
stage, *which model fills it*. Three kinds of entry are foreseen:

1. **Models offered for download** — ONNX models declared as download descriptors (URL, hash, size, license) and
   fetched when the user asks. The candidates the handover named are of the WD14 tagger, NudeNet
   detector, RTMPose/DWPose whole-body pose — run on the working image, its posture-rule set part of the stage's
   contract so a model with another skeleton is mapped onto it ([[reference-images#scan-sidecar]]) — and
   SigLIP/OpenCLIP embedding families; every one is a candidate,
   not a commitment, but NudeNet, which is in (#324). Each one's license is checked before it is added, and shown.
2. **A user-supplied ONNX file** for the same contract — a different tagger, a newer detector, a fine-tune.
   The stage adapter validates the input/output shape and, for a tagger, requires a vocabulary map.
3. **A local out-of-process endpoint** — HTTP on localhost, or a subprocess the user runs. The handover proposed
   this for captions (an Ollama- or LM Studio-style server); it generalizes to every stage.

**Licensing, restated as a design rule rather than a prohibition** ([[packaging-deployment#licensing-policy]]).
The author's freedom to license the application is compromised only by what rehuco *ships or imports*. So rehuco never
depends on or imports an AGPL package (Ultralytics YOLO is the concrete case), copies none of its code, and bundles no
AGPL-licensed weights. **It may offer such weights for download** (the owner's word, 2026-12-30, #324; until then it was
not to fetch them either): nothing is fetched until the user asks, with the license in front of them. That, like an ONNX
file they exported or an endpoint they run, is the user's choice about their own machine; rehuco's side is a contract
and a configuration entry. This is the project's position, not legal advice.

**Every row records the model that produced it** — name, hash, contract version — and this is what makes
user-chosen models workable rather than merely permitted: a pack scanned by tagger A and another by tagger B
are distinguishable, one stage is re-run with a new model without touching the others (a tagger swap two
years from now must not cost another six-week rescan of embeddings and working images), and the cross-pack index
can tell what it may merge. Two consequences are open ([[reference-images#open-questions]]): how an arbitrary
tagger's vocabulary maps onto the search vocabulary, and the fact that embeddings from two different models
are not comparable at all.

**The blur-region detector, as built (#324).** It is chosen on *Settings* > *Images* > *Redaction*: none, a
model to download, an ONNX file, or a server on this computer. The line below the choice says what the model finds, or
what is wrong with it.

- **The models offered are NudeNet 320n (12 MB) and 640m (104 MB)**, both AGPL-3.0. They come from copies on Hugging
  Face, since GitHub asks for a login on NudeNet's own releases; each is pinned to one commit and checked against the
  SHA-256 of the original, and anything else is refused and removed.
- **An ONNX file** must be a YOLOv8-like export: a square RGB input, and an answer of boxes with a score per class, the
  classes' names in its metadata. One that knows none of the three classes is refused. Its SHA-256 is taken as it is
  chosen, and a file changed since is refused until it is chosen again.
- **A server** is asked in the format of NudeNet's own. Only an address on this computer is taken, no proxy is used and
  no redirect followed, so an image never leaves the machine. It has 3 seconds to take a connection and 60 to answer,
  and one that does not is not asked again for 10 seconds. It says nothing of its model, so its address is the stamp's.
- **Class names** are mapped onto the three classes, and any other class is dropped: a face, a belly, and **a covered
  part**, NudeNet's `FEMALE_BREAST_COVERED` say. **NudeNet marks the breast, not the nipple**: with it, a box of female
  nipples is the whole breast.
- **An ONNX model's boxes are kept from a probability of 0.1 up**, a low bar, since how sure is sure enough is a setting
  of the drawing (#325). Two boxes of one class that overlap by half are one region, and the surer one is kept. A
  server decides both itself, and its boxes are taken as they come. Edges are fractions of the upright image, so one box
  fits the working image and the original.

## §18.9 What a node needs

[[[reference-images#node-requirements]]]

**Status: proposed.**

| Operation | Needs the image bytes? | Needs inference? | Needs the cross-pack index? | Writes |
| --- | --- | --- | --- | --- |
| **Catalog (scan)** | yes — every image, decoded once | **yes**, every stage | no | the scan sidecar — resource metadata, so **the primary node writes it** |
| **Pinterest front** — browse, fuzzy text, similar | working images from sidecars; the original on click | **only the text encoder** (query string → vector, a small model); without it, the tag/fuzzy fallback [[plugins#refimages-plugin]] already names | yes | per-user favorites — per-user state, **any node** |
| **Practice front** | full-resolution images, streamed the way a tutorial's video is | no | yes, for the filter | the practice session document and favorites — per-user, **any node** |

So scanning is the only operation that needs heavy compute, and the only one that writes resource metadata.
The two fronts are ordinary serving over the cache plus per-user writes, and **any node that serves a catalog
can run them** — exactly as it serves tutorial browse and watch — provided it can reach the sidecars (own disk,
a mount, or a retained copy, [[mounts-and-storage#durable-retention]]) and, for full images, the archives
themselves or a node that has them.

## §18.10 Scan dispatch to a node

[[[reference-images#dispatch]]]

**Status: proposed.** Revised with the 2026-10-16 redesign ([[nodes#node-status]]): there is no owning node and no
grading; a scan runs in the agent, or on a node whose machine holds the archive on local disk, and whoever runs it
writes the sidecar under the record's lock like any save ([[sync#overview]]). **Built so far (#323)**: the agent's own
scan of one record ([[reference-images#scan-sidecar]]), which needs no inference and so takes its turn on the disks'
chain; the lane below comes with the inference (#324).

- **The node's machine says whether it may scan** (it has the inference package; optionally a GPU) — machine-local
  configuration, never set from elsewhere ([[discovery-trust-access#remote-admin]]): "this box has a GPU" is a fact
  about a box.
- **A scan is a claimable, resumable work unit** keyed on the resource UUID and the archive's tier-0 identity, run as
  a persistable task-queue job ([[appendices.task-queue#home]]) on a **chain of its own** — the inference lane, beside
  the disks' chain, since it is another resource its jobs would hammer ([[appendices.task-queue#serial]]). Claimable
  units are designed in from the first single-worker version, because farming a backfill across two or three machines is
  a use case worth keeping open, and retrofitting claimability is far worse than building it.
- **Dispatch order for a resource:**
  1. **The agent's own machine**, if scan-capable and the archive is on a local disk or a fast mount.
  2. **A node that advertises local-disk access to that root** ([[nodes#node-status]]): it reads the archive locally,
     computes, and writes the sidecar beside the resource over its own mount; the agent learns of it through the
     notifier ([[mounts-and-storage#out-of-band]]).
  3. **A scan-capable node with no local access** reads the archive over the share like anyone else — at LAN speeds
     3 TB is a matter of hours against GPU-weeks of compute, so the mount is a legitimate route rather than a hack.
- **The write is a save.** Whoever writes the sidecar takes the record's lock and compares as any writer does; two
  scanners never write one sidecar at once.
- **Sequence collapsing is the largest cost lever.** A 72-frame turnaround needs the expensive tiers on a
  handful of keyframes; the rest inherit sequence-level fields, and only blur boxes are genuinely per-frame.
  360° detection therefore runs **early in tier 1**, before anything expensive, so the collapse is schedulable.

## §18.11 Modes and viewers

[[[reference-images#modes]]]

**Status: wish-list; the browser is first.** What is wanted, in the user's terms; the interaction design is not
started. The order of building is the browser, then blur, then Pinterest browsing ([[implementation-plan]]);
practice mode is deferred ([[reference-images#practice-sessions]]).

- [#395: feat: drag or copy a content image out to other apps — a staged copy named by its origin, plus the pixels](https://github.com/borco/rehuco/issues/395)
- [#814: feat(agent): a Manual or skipped image as drawn — its layers' outlines under the effect](https://github.com/borco/rehuco/issues/814)

- **Browse a pack as it is** — the archive's members in zip order with natural sort
  ([[reference-images#image-identity]]). This is #221's surface, and needs only tier 0. Its tracer needs
  **no sidecar and no model**: `ContentImageScanner` already enumerates the members, the lightbox already shows
  one image with prev/next, and what is missing is a grid over the entries with asynchronous decode (image in
  a worker, pixmap on the GUI thread, newest request first so a fast scroll never decodes rows already gone)
  and an image-source seam in place of the lightbox's `list[Path]`, since an archive member has no path. A scanned
  pack's grid is laid out and drawn from its sidecar (#323), because a first grid over a 20 000-image pack otherwise
  decodes for the better part of an hour.
- **Where pixels come from, by surface** — the rule tutorials already follow for video. Grids, Pinterest
  walls, similar-image views, practice history and every thumbnail render the sidecar's
  **working image** ([[reference-images#scan-sidecar]]), so the whole browse front works from sidecars alone,
  archive reachable or not. Full view, the practice display on a large screen, region editing at zoom, and
  export read the **original from the archive** — a 512 px image upscaled to a 3440 px monitor is
  unacceptable, and a blur box must be drawn over the pixels the user will actually see. The working image is
  shown **first, as a placeholder, and swapped for the original when it arrives** — progressive, never
  blocking on the archive; an unreachable archive leaves the placeholder and says so.
- **Taking an image out** (#395) — a drag from almost anywhere an image is shown — the Content Images grid, the
  picture and the thumbnail row of any lightbox, the Description's image strip, the images editor's list and its
  preview, and a Roots row or the picture in its details pane — or **Copy** (Ctrl+C, a toolbar button, the context menu)
  on the grid and in a lightbox, hands another app two things at once: a **copy** staged in the app's cache
  folder (`staged/`), byte-identical unless it is redacted (#812, below), and the decoded pixels. File-aware apps
  (Explorer, Finder, PureRef, GIMP, Krita, Blender) take the file; bitmap-only ones take the pixels.
  - **The name says where the image came from.** An archive member has no file of its own and a loose image's name says
    nothing of its resource, so the copy is named `rehu-<origin>__<path segments joined by __>` — the image's path
    relative to its record, an archive a segment of its own: `foo.zip/bar/a.jpg` becomes
    `rehu-<uuid>__foo.zip__bar__a.jpg`. The origin is the record's id; a record with none (a `.tc`, an old `.rehu`) is
    named by its location folder, or a file-scoped record by its stem. `parse_staged_name` reads the origin and the path
    back, and tells an id from a location by its shape. Names are capped at 200 UTF-8 bytes, shortening the folders
    between the origin and the basename first, then a location origin, and only last the basename's stem (its extension
    kept); an id is never shortened.
  - **In the Roots view, with no document open,** an image is named by the record that manages it — the id the catalog
    cache holds for that record, else its location as above — with its path relative to that record's folder, so a
    pack's image exported from the Roots lightbox and from the document carries the same name. An image no record
    manages is named by its folder. The lightbox's info box reads relative to the same folder.
  - **The bytes are never changed** — no EXIF, XMP or PNG text — so a copy found later in a board or a downloads folder
    stays identifiable by its content hash even once renamed. A redacted copy is the one exception. The drag
    is a copy and nothing else, so a file manager never moves the staged file away; staged files outlive the drop and a
    paste hours later, a re-export of the same image reuses its file, and files unused for seven days are pruned when
    the app starts.
  - **In a lightbox the drag starts on the picture**, not the backdrop beside it, so a double-click still closes the
    viewer. That holds while the whole image is in view: once the viewer can zoom, a zoomed-in image **pans** under the
    same gesture instead, and is dragged out from its thumbnail or by Copy (`ImageLightbox.drag_enabled` is where that
    answer goes).
  - **Redacted copies** (#812) are a setting of their own, *Redact images copied or dragged out*, off by default
    and counting only while redaction is on. An image with something to redact goes out as a **new file**, in its
    own format where it can be written and else as PNG, turned upright and with none of its metadata; the pixels
    are the same. Its name marks it, `rehu-<origin>__foo.zip__bar__a__redacted.jpg`, so it never replaces a staged
    original, and `parse_staged_name` reads the mark back. An image still held back is not handed over at all,
    nor is one in which nobody has looked yet, which *Scan Images* settles (the owner's decision, 2027-01-01). One
    looked at with nothing to redact goes out unchanged, as does an image of no record. It covers *Copy* and a drag
    from the Content Images grid, its lightbox and thumbnail row, and the Roots view's lightbox; a drag of a Roots
    row or of the picture in its details pane takes the original.
  - **Several at once** (#817). The Content Images grid selects several images, and *Copy* and a drag take the whole
    selection out as a list of staged files, in browse order, so an app that accepts several dropped files gets them
    all. One file alone also carries its pixels, as above; several carry files only, a clipboard having room for one
    picture.
    - **On an image**, a click selects it alone, Ctrl with a click adds it or takes it out, and Shift with a click takes
      the range from where the selection started. Shift with the arrows takes a range too, Ctrl+A the whole pack, and
      Esc nothing; they are keys of the grid alone. **With redaction on, Ctrl+A leaves out the images in which nobody
      has looked** for what is to be redacted, and the status line says how many. One of the selected images is the current one: the last one added
      or the far end of the range, named by the status line and where the arrows go on from.
    - **On a banner**, a click folds or unfolds the group and clears the selection. Ctrl with a click adds all the
      group's images, or takes them out when all were in, and Shift with a click extends the range over the group;
      neither changes the fold. **A folded group is one item**: a range that reaches or crosses it takes all its
      images, and its banner has the selection's ring while they are selected.
    - An image still to be redacted is left out while what goes out is redacted, as is one that cannot be read, and one
      whose staged name another of the selection already has. The status line says how many, and why.
    - **A copy is staged in the background**, and the clipboard keeps what it had until every file is there. One that
      takes longer than half a second has a banner in the document, with how far it is and a *Cancel*. Whatever
      is copied later in the app, closing the document and listing the pack again each end it too. One during which
      what is redacted changes starts over, so that no original leaves after redacted exports are turned on. A drag
      needs its files at once, so it waits for them behind the wait cursor. There is no limit on their number.
  - **A record's own screenshots are not taken back in.** The Images dock declines a drop whose image *is* one of that
    record's screenshots — the original of a drag out of this app (carried beside the staged copy), or the dropped file
    itself from a file manager — and acquires anything else: an image out of the pack (the way to make screenshots
    when the originals are gone), another record's screenshot even from the same folder (`info01.jpg` dropped on
    `foo.rehu` makes `foo01.jpg`), a file from anywhere. In a multi-file drop only the record's own are left out.
  - **Limitations, accepted.** Two records with **no id** that share a location name — `Pack/info.tc` under two roots —
    stage the same file name, so exporting one image of each with the same path makes the later replace the earlier's
    staged file, and a paste of the first then delivers the second's bytes. A root's id would not fix it for a record
    opened from outside every root; converting the `.tc` gives it an id, which ends it. And the drop guard compares
    paths after `normcase` and `abspath` only: a screenshot dropped from a file manager under another spelling of the
    same file — through a symlink, a mapped drive versus its UNC path, an 8.3 short name, or a macOS name in another
    Unicode normalization — is not recognized, and is acquired as a duplicate. A drag out of this app is never
    affected, since it carries the scanner's own path.
- **Pinterest-like search** — a fuzzy text box; empty text picks a random starting image. Clicking an image
  shows it large together with similar images, so browsing is a walk through neighborhoods rather than a
  result list. "Similar" needs no model at query time (the embeddings are stored); text needs the encoder or
  the tag fallback ([[reference-images#node-requirements]]).
- **Practice mode** — a prompt selects a pool; random images from it are shown quickly, like a drawing class
  ([[reference-images#practice-sessions]]). The last few runs are remembered per user so an image can be
  favorited or used as a "similar" seed afterward. Display transforms that cost nothing and help — random
  horizontal flip, grayscale, value posterization — belong here.
- **Favorites** — per image, per user ([[reference-images#layers]]).
- **Blur** — off by default, an app-wide toggle with a keyboard shortcut, the same for every user. Detection
  always runs regardless of the toggle: boxes cost nothing to store and cannot be added retroactively without
  a rescan. Exposure attributes remain useful for *filtering* ("clothed only" is a legitimate practice
  filter), which is selection rather than occlusion. Blur is the **first stage the inference package
  ships**: the detector finds body parts on the whole image directly, so it needs no person stage, a
  non-people image simply yields no boxes, and the render-only half (boxes, toggle, shortcut, threshold)
  lands before any authored layer or editor. **Decided since (#803, #805)**: detection runs only while redaction is
  enabled in the settings, off by default, as an image is read or by a scan
  ([[reference-images#analysis-on-read]]); a pack viewed with it off gets its boxes the first time it is viewed, or
  scanned, with it on.
- **As built (#325)**: *View* > *Redact Images* (`Ctrl+Shift+B`) and *Settings* > *Images* > *Redaction* are two places
  for the one toggle. The page also has a checkbox and a threshold for each of the three classes, all ticked and at 25%
  to start with, and the effect: a blur, a mosaic or a solid color.
  - **It is drawn as an image is shown**, over the boxes the sidecar keeps, in the Content Images grid, the maximized
    view and its thumbnail row. One detection finds all the classes, so a change of a class, a threshold or the effect
    is seen at once, with nothing scanned or decoded again.
  - An image in which nobody has looked for anything, or whose detector cannot run, is shown as it is.
  - Blur and mosaic leave a fixed number of colors along a box's longer side, so a thumbnail hides as much as the
    original does.
  - **The Roots view's lightbox** (#812) holds back and redacts the content images of the `.rehu` that manages
    what it shows, in the same way, extracting and analyzing only what is shown. An image no record manages, a
    screenshot, and an image of a legacy `.tc` have nothing stored and are shown as they are. The details pane's
    picture is not redacted.
  - *Copy* and a drag out take the original unless the setting above redacts them.
- **As built (#813)**: *Show detection markers*, on the same page, off to start with and counted only while redaction
  is on, puts markers, 8 px squares, at the top left of a thumbnail, one under the other, in the Content Images grid
  and the maximized view's thumbnail row. **Red** is a region of male or female genitals, **yellow** one of female
  nipples, **gray** an image looked at with nothing found. An image nobody has looked at yet has no marker.
  - A marker says what was **found**, not what is drawn over: every stored region counts, one under its threshold
    and one of a part that is not redacted too.
  - A square is laid out in the screen's own pixels, so its outline is as wide on every side at any display scale.
  - The maximized image has none, and nothing is filtered by them.
- **As built (#814)**: what is drawn over an image follows what its record says of it ([[reference-images#layers]]),
  on every surface above and in a redacted copy.
  - **Auto** draws as above. **Manual** draws each ticked layer whose part is switched on, whatever the thresholds and
    the stored finds, and **a skipped image** draws nothing and is never held back.
  - The effect is made for the box around a layer's outlines and clipped to them, so two parts of one class far apart
    share one, its cells counted over both. A detected box is a four-point outline, drawn by the same code.
  - The markers of a Manual image follow its ticked layers, and a skipped one has the gray one.
  - A Manual or skipped image counts as looked at, so a redacted copy of it is handed over with no scan.
  - An open view takes the record's word as the record is read; nothing on screen changes it yet (#327).
- **Blur is per class, and the classes are distinct.** There are three: **male genitals**, **female
  genitals**, **female nipples**. The master toggle above switches blurring on and off; *what* is blurred
  while it is on is a setting of three independent switches, one per class, with no control that
  sets several at once (#325). So a user can blur all genitals, only male, only female, and/or female
  nipples, in any combination. The class vocabulary is part of the detector's contract
  ([[reference-images#model-contracts]]): a user-supplied detector maps its own classes onto these three, and
  a class it cannot supply leaves that switch inert for images it scanned.
- **An area has one class, found or drawn.** A detector emits one class per box and the scan
  stores them exactly so — one box, one class, one probability — because that is the precise form and the
  one that keeps per-class thresholds meaningful; the scan never merges. Overlapping boxes need no merging
  to *render*: every box whose class is enabled is drawn, and overlapping enabled boxes coalesce on screen by
  themselves. What is drawn by hand is **three layers, one per class**, each whatever area its outlines enclose
  ([[reference-images#region-editor]]): there is no area of several classes, and nothing to merge. Whether the scan
  should ever auto-merge near-duplicate detections of one class is open ([[reference-images#open-questions]]).
- **Only what is visible is ever blurred.** A blur box exists where the detector *saw* the part; a back or
  profile view in which the genitals or nipples are not visible yields no box, so nothing is blurred — there
  is no rule to write, since a detector cannot box what is not in the picture. Detectors of the candidate
  family also report **covered** variants; those are **not regions at all**: a covered part is dropped as the
  detector's answer is read, so it is never stored, blurred, marked or shown (the owner's decision, 2026-12-31). A
  search for clothed figures is the tagger's to answer ([[reference-images#model-contracts]]). A part the detector
  missed is what an image's *Manual* mode is for ([[reference-images#region-editor]]).
- **Cover is a second render mode over the same boxes, not a second class system.** The detector, the class
  vocabulary and the per-class switches are all shared with blur unchanged — cover only changes *what
  happens* to an enabled box: instead of occluding the pixels, it draws a generated fill over them.
- **The original is never touched, by construction, same as every other effect type here.** The generated
  fill is composited **at render time**, exactly like blur/mosaic/solid already are ([[plugins#refimages-plugin]]:
  "the original image inside the zip stays byte-identical"). Cover differs only in *what* gets composited: a
  precomputed patch instead of a computed-on-the-fly blur/mosaic/color. Nothing about cover writes into the
  archive or replaces the working image; it is purely additive, an overlay asset plus a paste-at-coordinates
  operation done every render, same as today's other three effects.
- **One default behavior, one opt-in flag — not two named sub-modes.** The default, for every class, is
  **plain removal**: fill aims to look like the region was never there, a continuation of surrounding skin or
  background, not a flat color. A separate **reconstruct** flag (off by default, both in settings and at
  generation time) asks the model to instead synthesize a *specific* plausible shape rather than merely
  continue the surroundings. Today reconstruct only has a defined target for **male genitals** — a neutral,
  featureless bulge as on a display mannequin — and is expected to be materially less reliable than plain
  removal (pose/angle-dependent, harder on non-uniform backgrounds), which is exactly why it is opt-in rather
  than the default. For the other two classes reconstruct has no defined target yet and the flag is simply
  inert there until one is designed.
- **Because cover is precomputed at scan time (below), the reconstruct flag is a scan-time parameter, not a
  render-time toggle.** It is stamped per row like the model that produced it
  ([[reference-images#scan-sidecar]]'s "the size is a plugin setting, stamped per row... regeneration is
  detected"), with its default coming from settings and an override available wherever a scan or rescan is
  triggered (a directory-scan wizard, or a single-pack rescan). Changing the flag after the fact means the
  affected boxes are regenerated, not re-rendered.
- **Cover is precomputed at scan time, not rendered on demand — but stored as a small patch, not a whole
  image.** Unlike blur/mosaic/solid (a cheap render-time draw needing no stored asset), inpainting is
  expensive per image and must be precomputed — incompatible with the "10 million images, GPU-weeks" scale
  note in this document's overview if done at view time. What is stored, though, is **only the generated
  fill for the box's own bounds (plus a small blend margin)**, not a copy of the whole frame: at this scale a
  full alternate image per redacted picture would roughly double the sidecar's working-image storage budget
  (already an open question at ~300–500 GB, [[reference-images#scan-sidecar]]), whereas a patch scales with
  total *box area* across the collection, a small fraction of total pixel area. This is produced as an
  **optional tier-1 sub-stage**, gated on the same per-class enablement that governs blur, with each patch
  stored **in its own blob table in the scan sidecar** ([[reference-images#scan-sidecar]]) alongside the box
  row it belongs to, keyed by box id. Rendering composites the patch over the original/working image at the
  box's coordinates, same mechanics as any other effect type — the visual result is identical to a
  full-image variant; only the storage shape differs.
- **Seam handling, since most source images are lossy JPEG.** Composition happens on decoded pixel arrays,
  so JPEG's block structure is not itself a seam risk. Inpainting models of the candidate families are
  **context-conditioned** — they take real surrounding pixels as part of their input, not just the mask — so
  a patch is already generated to match local color, tone and lighting, which is most of what makes a seam
  invisible. The residual risk is a **noise/grain mismatch**: a cleanly generated patch can look subtly
  smoother than the compression noise baked into the surrounding JPEG pixels. Two mitigations, both cheap
  relative to generation cost itself: the patch's blend margin (above) is composited with a **feathered
  alpha edge** (a few pixels of linear falloff), not a hard cut, specifically to hide this; injecting matched
  synthetic grain into the patch to match the surrounding noise floor is a further refinement, left **open**
  rather than required for a first cut ([[reference-images#open-questions]]). The patch itself is stored
  **losslessly** (e.g. PNG) — unlike the working image's intentionally lossy WebP, a patch is small enough
  that lossless costs little, and it sits right at a visible boundary where a second layer of compression
  artifacts is only downside.
- **Cover needs its own model contract** ([[reference-images#model-contracts]]): an inpainting stage, input =
  image + one box's mask (plus a small context margin around it, not the whole frame) + the reconstruct
  flag, output = a small filled patch. Plain removal (LaMa-class, small/fast, CPU-friendly) and reconstruct
  (conditioned/prompted inpainting, e.g. an SD-inpaint-class model) are materially different in size and
  cost — one contract with a mode parameter, but implementers should not assume one model serves both modes
  well.
- **Recompute is a user-triggered action, not a one-shot scan artifact.** Because engines/models for this
  stage are expected to change ([[reference-images#model-contracts]]'s "swap the tagger in two years" case
  applies here too, plus the explicit expectation that cover quality will need tuning), the redaction
  panel ([[reference-images#region-editor]]) gets a **"Recompute cover" action per box** (and a
  whole-image variant), letting the user re-run just that box's patch with a different registered engine or
  a different reconstruct setting without rescanning the pack. This reuses the existing "every row records
  the model that produced it" rule ([[reference-images#model-contracts]]) unchanged — a recomputed patch
  simply gets a new model stamp — and is cheap precisely because it operates on one small patch, not the
  whole image.
- **Effect type is a single setting, not per-class.** Consistent with [[plugins#refimages-plugin]]'s
  existing singular "an effect type" (mosaic/blur/solid/cover, one active choice), not a per-class effect
  matrix — the per-class axis stays "which classes are redacted"; the effect-type axis stays "how a redacted
  class is rendered". Both are independent overrides at whatever scope applies
  ([[reference-images#redaction-scope]]).
- **Status: open** — which specific model families become the built-in defaults for plain removal and for
  the reconstruct flag's target, and whether reconstruct ships as a built-in default at all. No licensing
  problem is known for any specific candidate today — this is just naming that whichever model is eventually
  chosen has to clear the same **existing, project-wide** rule every other stage's built-in already answers
  to ([[reference-images#model-contracts]]: no built-in default may be AGPL-licensed or depend on
  AGPL-licensed weights; a model that isn't permissively licensed is still usable, just only as a
  user-supplied ONNX file or an external endpoint the user runs themselves, never a built-in). Recorded in
  [[reference-images#open-questions]].

- **Part-aware and subject-first ranking, view diversity** *(proposed)*. A query naming a body part
  resolves to that part's box or tag; results order by the part's **size in frame, descending** — closeups,
  then portraits, then figures that merely contain it — with ties by tag confidence. The vocabulary map
  declares a small **part hierarchy** (head ⊃ face ⊃ eyes / nose / ears / mouth; hand ⊃ fingers; foot ⊃
  toes) with one rule: a sub-part alone never satisfies the whole ("head" excludes an ear-only shot), and a
  query for a sub-part ranks its closeups first (framing tags such as `close-up` and `eye focus`). A query
  naming an **object** alone ("sword") is **subject-first**: images where the object is the subject (no
  person — `no humans` — or object-focus / still-life framing) rank before images where it is held or used,
  then the rest by confidence. "From different angles" **diversifies** the order across view tags
  (round-robin over front / three-quarter / profile / back / from below / from above) so a walk is not forty
  frontal portraits. Posture, action, perspective ("extreme perspective" → foreshortening, from below or
  above, fisheye, dutch angle) and props are ordinary tags in the conjunction: "man jumping with a gun" =
  `male` ∧ `jumping` ∧ `gun`, "woman reclined" = `female` ∧ `reclined`. Posture terms come from two sources
  — the tagger and rules over the pose stage's keypoints ([[reference-images#scan-sidecar]]) — merged into
  one vocabulary at the higher confidence, both stamped.

- **Regions in the results.** A region made by hand ([[reference-images#region-editor]]) that is enabled is an
  **extra result** of the image search, beside the images, and the search has a flag that leaves regions out or in,
  in by default.
  *Proposed:* a region is matched by its own tags and shown as a crop of its image. One whose tags
  name a part counts as that part's box, its size in frame the rectangle's, so a hand-marked head ranks among the
  detected ones. The cross-pack index ([[reference-images#cross-pack-index]]) reads regions and an image's own tags
  from the record's block, its one source that is not a sidecar.

## §18.11a Redaction scope: app, document, image

[[[reference-images#redaction-scope]]]

**Status: the app-wide scope is built (#325), and so are the storage of the image's own say (#326) and the drawing by
it (#814); changing that say on screen and the document scope are decided, not built (#327 to #329, #815, #818).**

- The master toggle above ([[reference-images#modes]]) is **app-wide, the same for every user**, and applies
  uniformly across every dock. Beneath it a **document** (a whole pack/zip) can **override** the app-wide default:
  it is either **Inherit** (follow the app) or **Override** (show its own control group, below). There is no
  existing override-cascade pattern elsewhere in the codebase; this is the first of its kind, so it is built as a
  small reusable helper.
- **An image has no override of that kind. Its own say is a mode and a skip flag**
  ([[reference-images#region-editor]]): on *Auto* it follows the scope above it, on *Manual* it shows its own
  hand-drawn layers, and skipped it shows nothing. So the cascade is app → document, two scopes, and the image
  decides only whether it takes part in it.
- **The control group at both scopes is the same three checkboxes**, one per class, under *Redact these parts*:

  ```text
  [ ] Male genitals
  [ ] Female genitals
  [ ] Female nipples
  ```

  Checked means that class **is being redacted** (the effect type applies), unchecked that it is shown as it
  is. The names are plain, and there is no fourth box that sets all three: an earlier *Safe* one said nothing
  the three do not (#325). At the app-wide scope all three start checked, below the master toggle, which starts
  off, and each has its threshold beside it. The same group is reused at the document scope, in the Content Images
  toolbar (#329) — only what it writes to differs.
- **A part switched off is off for a *Manual* image too**: its layer of that class is not drawn. A threshold plays
  no part there, a layer having no confidence.
- Storage is the shared authored layer ([[reference-images#layers]]), so **an override is the record's and every
  user sees it**: the document-scope override lives in the `.rehu`'s `reference_images` block at the document
  level (a new sparse field, not per-image, and not under `users.<name>`). It needs no new file or sync class.
- **The effect-type choice (blur/mosaic/solid/cover) cascades the same way**, independently of the
  three-checkbox state — a document can inherit the app's checkboxes but override to "cover" instead
  of the app's default "blur", for instance.
- **Skip Redaction for several images at once** (#818) is an entry of the Content Images grid's context menu, over
  its selection (#817): a checkbox with three states, checked when every selected image is skipped, unchecked when
  none is, partly checked when some are. A click from unchecked or partly checked skips them all; from checked, none
  is skipped any more, and each is Auto or Manual again as it was. It is how the three images of a tank in a pack of
  figures are told to be left alone.
- **The analysis stage leaves a *Manual* or skipped image alone** (#815): its `redact` step is not asked for, by a
  scan or on read, and such an image is never held back for it ([[reference-images#analysis-on-read]]). The other
  steps still run. Its stored finds stay as they are, whatever detector made them.
- **Open, but framed for where it would actually bind**: a hard floor a viewer's own preference cannot undo
  only means something on a surface that controls the bytes it hands out — the **node-served web front**
  ([[reference-images#node-requirements]]), which can decline to honor a session's own override before it
  ever sends pixels. It means little on the **desktop agent**, which already has the raw archive on disk
  regardless of any in-app toggle, so a client-side "lock" there is closer to theater than enforcement.
  Nothing in this shape needs to change to leave room for this later: the override already lives in the
  record that whichever node serves the image reads
  ([[reference-images#node-requirements]]'s table), so a future access-control check is an additional gate
  the **serving node** applies before honoring the requester's preference — not a redesign of where the
  preference is stored. Natural home for that gate is [[discovery-trust-access#access-control]], and it is
  explicitly nothing to design until grants exist there, consistent with the existing "whether per-image tags
  feed dynamic access grants" bullet ([[reference-images#open-questions]]). Recorded there as a
  forward-compatible note, not a commitment.

## §18.12 The image panel: Redaction, Regions, Guides

[[[reference-images#region-editor]]]

**Status: decided, not built**, tab by tab as each says below.

One panel holds what is made by hand for one image. It is in the maximized view of a record's content images, shown
and hidden with **N**, at the right of the picture, as **T** shows and hides the thumbnail row. The Roots lightbox
has none. It has a tab for each kind of work, and is remembered, its current tab with it, as the thumbnail row is.

```text
 [Redaction] [Regions]
```

- **With the panel shown a plain drag is the current tab's tool.** On Redaction it adds to the layer, and Ctrl+drag
  removes from it. On Regions Alt+drag draws a region, inside a drawn one too; over a region the pointer is the move
  pointer and a plain drag moves it, as in Illustrator, and a plain drag that starts over no region does nothing.
  On Guides a drag works only on a control point, which it moves,
  and elsewhere does nothing. **The image is taken out by Ctrl+Alt+drag** (#395), on every tab; with the panel
  hidden, by a plain drag as before.
- **A region's handles and a guide's control points are shown only with their own tab current**, and only then can
  one be selected or changed. With another tab current a region or a guide is at most drawn, if it is ticked above
  the tabs, and no click or drag reaches it.
- **A tab that is not built is not there**, and the tab bar is hidden while there is one tab.
- **Above the tabs** is what is the image's and the picture's, not a tab's:
  - **Hidden** (#821), in a *Current Image* group: such an image is not shown in the grid and not searched, unless
    *Show hidden images* is ticked, in the *All Images* group above it and on
    the Content Images toolbar. The image just ticked stays until another is shown, and a hidden image is
    scanned as any other unless it is skipped.
  - **Redactions, Regions, Guides** (#822), in the same group: what is shown, one value each for the app, also in the
    settings. **A dragged or copied image is the picture as on screen** when the drag starts: what is switched off
    is not in it.
- **Each tab has its own history** (#820): **Ctrl+Z** undoes the last step made on the current tab, for the image
  shown, and never what another tab made; **Ctrl+Y** and **Ctrl+Shift+Z** redo it. The keys act only while the panel
  is shown. The history is the session's,
  lost when the app closes, and a setting says how many images keep theirs, 50 by default: past it, the image edited
  longest ago loses its history and none of its changes. An image changed other than by a step of the panel loses
  its history too. The setting is on a top-level *Undo* page of the settings.

### The Redaction tab

**Status: decided; its storage** ([[reference-images#layers]], #326) **and the drawing** (#814) **are built**, the panel
(#327) and the lasso (#816) are not (the owner's design of 2026-12-31). An earlier wish-list had a sub-dock with two previews,
boxes that were moved and scaled, areas of several classes and a per-user toggle: none of it is kept for redaction.
Rectangles that are moved and scaled are back in the Regions tab below, which is not redaction.

A detector is wrong in two ways: it redacts what is not there, and it misses or misplaces what is. The fix for
both is the same: the image is taken out of the detector's hands.

- **Per image, a mode**: *Auto*, the default, or *Manual*.
  - **Auto**: the app decides. The scanner's stored finds are drawn, by the app's part switches and thresholds
    ([[reference-images#redaction-scope]]).
  - **Manual**: the image is edited by hand. Its own layers are drawn, and **no scan changes it until it is reset**:
    manual always beats automatic, even when a newer detector would find something else.
- **Per image, a skip flag** beside the mode: nothing is drawn and nothing is scanned. It is a flag and not a third
  mode, so an image no longer skipped is what it was before, Auto or Manual with its layers.
- **Three layers and no more**: female nipples, female genitals, male genitals. A layer is shown or hidden, and
  holds a set of closed **outlines**: polygons in fractions of the image, upright as the app shows it. There may be
  several (two nipples), any shape (long, curved), and one inside another is a hole. No curves are stored and no
  point is ever shown or dragged.
- **Both are kept** ([[reference-images#layers]]): the scanner's finds in the sidecar, the mode, the flag and the
  layers in the `.rehu`'s `reference_images` block, shared.
  - Setting an image to Manual for the first time fills its layers with what the scanner found of each class, each
    box a four-point outline, at any confidence.
  - Setting it back to Auto keeps the layers; they are not drawn until it is Manual again.
- **The tab** is the panel's first: the mode and *Skip* on one line, the three rows, and under them the opacity
  slider and *Reset*.

  ```text
  (o) Auto   ( ) Manual          [ ] Skip
  +--------------------------------------+
  | [x] Female Nipples               25% |
  | [ ] Female Genitals              35% |
  | [ ] Male Genitals                 0% |
  +--------------------------------------+
  ------------O-----               Reset
  ```

  - **Three rows**, drawn as the app's lists are, the current one highlighted. A row's **checkbox** shows or hides
    its layer, on Manual. A click on a row, or **1**, **2**, **3**, makes it current.
  - **The percentage** is the highest confidence the scanner found for that class, 0% for none. It says how low a
    threshold would have to be for Auto to draw it; on Manual it plays no part.
  - **While the panel is shown, everything is on the picture, whatever the settings say**: every layer, and every
    find of the scanner at any confidence as a read-only outline with its confidence beside it. The current layer
    is in one color, the others in another.
  - **The opacity slider** sets how see-through the areas are while the panel is shown, so that the picture under an
    area can be judged, and one that is too big cut back with the lasso. It runs **from 0 to 1**: at 0 an area is
    transparent and only its outline is shown, at 1 it is opaque, drawn as in normal operation. There is **one
    value for the whole application**: where several images show the slider, all follow the one that is moved, and
    each picture is redrawn. The value is remembered across restarts, the outline is always at full strength, and
    the slider is disabled while *Skip* is ticked. *Proposed*: on Auto it applies to the finds, on Manual to the
    layers.
- **The lasso is the only tool** (#816). On Manual, a freehand stroke on the picture is closed and **added to the
  current layer**; with **Ctrl** it is **removed** from it. There is no button to add an area and none to delete
  one. A stroke over an outline merges with it, one elsewhere is a second outline, one removed from the middle
  leaves a hole, one removed across leaves two. A layer is always the plain result, thinned to a few dozen points
  an outline, never many small pieces. A misplaced area is removed and drawn again.
- **Reset**, a label that acts as a link, sets the image's layers back to what the scanner found, at once, in
  whichever mode it is.
  - With a detector installed that is newer than the one whose finds are stored, the image is run again first.
  - With no detector installed, it resets to the stored finds.
  - With neither a detector nor stored finds it is disabled, the same text, its tooltip saying why.
- **Outside the panel a Manual image is drawn from its layers** (#814): each layer that is ticked and whose part is
  switched on, the effect clipped to its outlines, on every surface and in a redacted copy
  ([[reference-images#modes]]). A detected box is a four-point outline, so one code path draws both.
- **The detection markers** ([[reference-images#modes]]) of a Manual image follow its layers' checkboxes: yellow for
  nipples ticked, red for either genitals layer ticked, gray for none. A skipped image has the gray one.
- **Proposed, not yet the owner's**: the panel at the right and not the left; the digits only while the panel is
  shown, and on this tab; the opacity slider's details, as marked with it; the radios, the slider, the
  rows and Reset disabled while Skip is ticked; and a drag on the picture being the lasso, not a drag out (#395),
  while the lasso can be used.

### The Regions tab

**Status: decided in outline; its storage is built** ([[reference-images#layers]], #326), the tab (#819) is not (the
owner's design of 2027-01-01).

A region is a rectangle on an image with tags of its own: a head at three quarters, a pair of hands, a face worth
coming back to. It is an annotation and a bookmark, and to a search it is an image in its own right
([[reference-images#modes]]). It answers what the dropped sub-dock left open, how body regions are corrected: the
boxes a scan stage files ([[reference-images#scan-sidecar]]) are never edited, and a region made by hand sits beside
them ([[reference-images#layers]]). So regions need no model installed.

- **Per image, its own tags and a list of regions**, the record's, in the shared layer of the `reference_images`
  block: every user sees and searches the same.
  - A region is **a rectangle** in fractions of the image, upright as the app shows it, **a list of tags**, **an
    enabled flag** and **an id**, so that a search result, and later a bookmark, can name it.
  - A tag is a name, on the region or not. **What is ticked is what is stored, and what finds the region**: one list
    of names, its own and the inherited ones ticked, and nothing stored as "not this one".
  - Regions may overlap, and there may be any number. **The list's order is their order on the picture**, the first
    row on top, and a row is dragged by its grab area, or moved by a shortcut, to another place in it, so that one
    covered by
    another can be reached.
- **The rows are an accordion**: the current one is expanded, the others are one line each.

  ```text
   [Redaction] [Regions]
  +----------------------------------------+
  |                         Add new region |
  |     | Whole image: male              | |
  | [ ] | head, 3/4                    X | |
  | [x] | feet                         X | |
  | [x] | hand, male                   X | |
  |     |--------------------------------| |
  |     | [ hand              ] X        | |
  |     | [                   ]          | |
  |     |--------------------------------| |
  |     | [x] male   [ ] fighter         | |
  |     | [ ] swords                     | |
  +----------------------------------------+
  ```

  - **The first row is the whole image**: a region the size of the image, which cannot be moved, resized or
    deleted, under every rule a region is under, with no checkbox and no X. On the picture it is nothing: it cannot
    be selected, a drag inside it moves nothing, and the pointer over it is never the move pointer. Its tags are the
    image's own, and tags chain from the pack to the image to the region.
  - **A row's checkbox enables the region.** One that is not enabled is kept and is not searched.
  - **A row's X deletes the region**, at once, and so does **Delete** for the current one.
  - **A row's top line is its tags**, comma-joined, the same text expanded or not.
  - **Add new region**, a label that acts as a link, adds one and makes it current: a rectangle at the center of
    the picture, half its width and half its height. **Alt+drag draws one** too, anywhere, and **a click on a
    rectangle makes its row current**. Undo (#820) is what makes a key and a drag this quick safe.
- **The expanded row edits the tags.**
  - **An own tag is an edit input with an X.** Renaming it is typing in it. The last input is always empty: typing
    in it makes it a tag, with a new empty one under it. An input emptied is a tag removed.
  - **An inherited tag is a checkbox**: the image's tags first, then the pack's (`advertised_tags`, `extra_tags`,
    [[field-schema#field-mapping]]). A new region starts with all of them ticked, and so does an image; unticking
    one takes that name off. They are plain checkboxes that wrap, as a
    multiple-choice field's do, so a pack with many tags does not make the row a screen tall.
  - The whole image's row expands the same way, its inherited tags being the pack's.
- **Every change is a step that can be undone** (#820), making a region current included, as a selection is a step
  in Blender.
- **The inherited tags follow the record**: a tag added to the record's tags is in the list at once, and is ticked on
  every region and image the record has; one removed from the record is lost by all that had it.
- **Nothing removes a region but its X.** When the image itself changes, its regions are kept for review
  ([[reference-images#image-identity]]): deleting one that is no longer right is less work than drawing them all
  again.
- **With this tab current every region is outlined** on the picture.
- **Shift held while a region is moved or resized makes the drag fine**: one pixel on screen for several of the
  mouse, four to one, so that an edge can be placed exactly; a guide's control point the same. The shortcuts that
  change a row's place are Ctrl+Up, Ctrl+Down, Ctrl+Home and Ctrl+End.
- **The current region is edited on the picture**: dragged by a corner or a side to resize it, by its inside to move
  it.
- **Proposed, not yet the owner's**:
  - a drag that moves a region makes it current; of several regions under the pointer the one moved is the current
    one if it is among them, else the one highest in the list;
  - the corners and sides that resize are the current region's only;
  - a cyan square as the mark of a hidden image that *Show Hidden* shows (#821);
  - beside a region's outline, which is decided: its tags next to it, handles on the current one, a dashed outline on
    one not enabled; redaction is drawn as the settings say, the see-through areas being the Redaction tab's;
  - to a search a region is a crop of its image: shown as one, opened as the whole image with the region outlined,
    and redacted as the image is;
  - a region whose tags name a part counts as that part's box, its size in frame the rectangle's
    ([[reference-images#modes]]);
  - a library-wide rename of a tag (#559) covers an image's and a region's tags.
- **An intention, not planned**: the part boxes of the pose stage listed on this tab as suggestions to adopt.

### The Guides tab

**Status: its place is decided, its layout is tentative.** The third tab is for drawing guides over the image, one
or more at a time: Loomis's head, body guides. They are the construction overlays of
[[reference-images#construction-overlays]], and the tab is added with them (#590): until then the panel has none.

- **A guide is added by hand**, on the spot, and **edited live on the image**, by control points on the picture.
  Controls under a guide, in its expanded row, are the fallback, added only where editing on the picture turns out
  too complicated.
- **The kinds, for a start**: Loomis and a grid; maybe 1-point and 2-point perspective; maybe another head cage.
- **The rows are an accordion**, as the Regions tab's are: the current guide is expanded, where its kind is chosen
  by radio buttons; the others are one line each, naming the kind and what sets it apart. A row has a checkbox and
  an X that deletes the guide, and *Add new guides* adds one.

  ```text
   [Redaction] [Regions] [Guides]
  +----------------------------------------+
  |                         Add new guides |
  | [ ] | Loomis                       X | |
  | [x] | Grid, 10 px                  X | |
  | [x] | ( ) Loomis                   X | |
  |     | ( ) Grid                       | |
  |     | (o) 1-point perspective        | |
  |     | ( ) 2-point perspective        | |
  +----------------------------------------+
  ```

- **A row's checkbox shows and hides its guide.** The grid and the perspective guides are plain 2D geometry of #590;
  Loomis and any other head cage come from the models of #588. *Proposed*: what a kind can be set to, a grid's
  spacing, is tried on the picture first, a control point dragged, before it gets a control in the row.

## §18.13 360° sequences

[[[reference-images#sequences]]]

**Status: detection proposed; use open; deferred.** Nothing in the earlier slices depends on sequences
([[implementation-plan]]); the one thing they must not do is store anything that would make a later sequence
field awkward to add, which the per-image keying of [[reference-images#image-identity]] already guarantees.

Many pose packs are turnarounds — 12, 24, 36 or 72 frames of one figure. Identifying them is mostly not
machine learning: natural-sort the members, segment by the regular filename patterns these packs use, then
confirm with the smoothness of consecutive embedding similarity, background constancy, and above all **loop
closure** (a full turnaround's last frame is near-identical to its first, which is what separates it from a
partial arc or a burst of similar poses). Manual groupings and corrections are an authored-layer field
([[reference-images#layers]]). **Identity is a sequence-level field**: the frames whose face is visible name the
actor of the whole sequence, so a back view is browsed and tagged with its front view
([[reference-images#actors]]). A detected sequence is what makes [[reference-images#dispatch]]'s collapsing
possible.

How sequences are *used* is not decided. Two ideas are recorded without commitment: surfacing a matching
sequence as a first-class result ahead of loose images for "head from different angles"-type queries; and a
practice drill that shows one frame, lets the user draw, then reveals a frame some degrees around to check
the mental rotation.

## §18.14 Actors

[[[reference-images#actors]]]

- [#582: feat(vision): face stage — detector, alignment and face embedding per person box; license-gated built-ins](https://github.com/borco/rehuco/issues/582)
- [#583: feat(core): the actor entity — exemplar-derived assignment, verdicts, the merge log and split, portrait provenance](https://github.com/borco/rehuco/issues/583)
- [#584: feat(core): the face lane of the cross-pack index — per-pack clustering, merge proposals, identity for faceless images](https://github.com/borco/rehuco/issues/584)
- [#585: feat(agent): Actors in the Tag Browser and face click in the lightbox — confirm, merge, split, portrait and representatives](https://github.com/borco/rehuco/issues/585)
- [#581: feat(core): the cross-pack index — tag bitmaps, ANN over embeddings, text over tags, built from sidecars](https://github.com/borco/rehuco/issues/581)

**Status: proposed.** The data shape follows from sections already decided — the sidecar, the cross-pack
index, the grouping-entity template and the duplicate-review verdict flow; what this section settles is how
identity is seeded, how it spreads to images with no face in them, and how a mistake is undone. Nothing is
built. The user's framing: search "man with bow", get a wall of images, click a face the way Pinterest lets
you, and see every image of that person across the collection.

An **actor** is a person who appears in the collection — the model of a pose pack, the sitter of a portrait
set. Most packs are one model photographed in one shoot, which is the fact the whole design leans on:
identity *within* a pack is nearly free and reliable, identity *across* packs is where the work and the
human are.

### The face stage

- A tier-1 stage of [[reference-images#scan-sidecar]]: for each person box, a face detector, an alignment,
  and a **face embedding**, all over the working image, stamped per row like every other model
  ([[reference-images#model-contracts]]). The sidecar stores the face box, its landmarks, the embedding and
  the stamp. Nothing else is written at scan time — the stage knows faces, not people.
- **Licensing is the first gate**, not an afterthought: the best-known face-recognition weights (InsightFace's
  `buffalo` family) are non-commercial, so they cannot be a built-in ([[packaging-deployment#licensing-policy]]).
  Candidates to license-check are the MIT-licensed AdaFace, FaceNet ONNX exports and GhostFaceNets; a user may
  point the stage at any ONNX file or endpoint, as for every stage.

### Discovered and genuine actors

The template is [[plugins#grouping-entities]], applied with one twist — an actor is identified by an
embedding, not by a name:

- A **discovered actor** is a face cluster the cross-pack index ([[reference-images#cross-pack-index]]) holds:
  browsable, weightless, disposable with the index, and without a UUID. Clustering runs **per pack first**
  (one model, one shoot: near-trivial), then proposes merges across packs by centroid similarity.
- A **genuine actor** is an `actor` document — a metadata-only `.rehu` of its own type in the actors' home
  ([[mounts-and-storage#rehuco-scope]]) — whose materialization **mints the UUID**. Its block holds the
  **exemplar face keys** `(resource UUID, image key, face box)` and the centroid(s) derived from them. Its
  name, description, URLs and portrait follow the template.
- **Assignment is derived, never written per image.** A face belongs to the genuine actor whose centroid is
  nearest above a threshold; the index recomputes this, so confirming an actor on a two-thousand-image
  cluster writes one document, not two thousand rows. Only an explicit verdict — *this face is X*, *this
  face is not X* — is an authored-layer row ([[reference-images#layers]]), and like every verdict it is
  never re-asked ([[instances-and-dedup#duplicate-review]]).
- A cross-pack **merge proposal** is the duplicate-review flow: propose, human verdict, never re-ask.

### Identity where there is no face

A face only *seeds* identity. Every person box receives an actor candidate as `(actor, confidence, source)`
rows — probabilities, thresholded at render time like everything else — through a chain of context lanes,
computed by the index build over sidecar rows rather than by the scan, in order of reliability:

1. **Sequence inheritance** — a detected 360° sequence ([[reference-images#sequences]]) is named by the frames
   whose face is visible; its back views inherit the name.
2. **Pack purity** — count the distinct face clusters per pack and per folder inside it. One cluster means
   every person box in that scope is that actor, at a confidence set by how many faces confirmed it; two or
   three means the lanes below choose among them; many means no prior. This lane alone covers most back
   views in the collection.
3. **Shoot neighborhood** — natural-order neighbors with high image-embedding similarity and a constant
   background are one shoot, and identity flows along the run without the loop-closure test a sequence needs.
4. **Body appearance** — a person re-identification embedding over the person box (clothing, build, skin,
   hair from behind; OSNet/TransReID-class candidates, license-checked), or more cheaply the general image
   embedding over the box. Reliable within a pack; across packs only ever a proposal.
5. **Transitive expansion** — confirmed actors seed, unknown boxes are matched through the lanes above, each
   new match widens the pool (more exemplars, more sequences named), until nothing changes. Each hop lowers
   confidence; a verdict resets it to one.

The actor's image wall shows face-confirmed images first and marks inferred ones with their source, so a
wrong inheritance is visible and corrected in one click.

### Splitting: the way back from a merge

Because assignment is derived from exemplars, an actor *is* its exemplar set, and a split is a partition of
that set — never a rewrite of per-image rows.

- **Undo a merge.** Every merge is a logged event on the surviving document that keeps the absorbed actor's
  UUID and exemplars. *Split merged actor* recreates it under its **old** UUID, so favorites, practice
  sessions and verdicts that referenced it stay valid.
- **Split by selection.** In the actor's wall the user selects faces — or whole sub-clusters, which the
  index keeps so a wrongly merged person is usually one selectable group — and chooses *Split into new
  actor*. The survivor keeps its UUID, the new one is minted, and the pair is recorded as *never merge*.

### Portrait and representatives

An actor is an ordinary document, so [[plugins#grouping-entities]]'s rule holds as-is: the portrait is the
screenshot `<stem>01.jpg`, further representatives `02…`, and every surface that shows an actor renders them
with no new mechanism. What is new is how they are chosen:

- **Auto-pick on materialization** — the best frontal face: head yaw and pitch nearest zero, the largest face
  box, the highest detector confidence, eyes open by the landmarks, no blur-class box overlapping; cropped
  from the **original** with a margin and written as `01.jpg`. Then one representative per view class the
  actor has — three-quarter, profile, back, full body — as `02…`.
- **User override** — from any image of the actor, *Use as portrait* takes the whole image or a rubber-band
  region of the lightbox takes a crop; *Add as representative* appends. The images editor manages the rest.
- **Provenance** — each generated screenshot records `(resource UUID, image key, box)` in the actor block, so it
  can be regenerated at another size, links back to its source on click, and is never mistaken for an
  authored screenshot: auto-pick only ever fills an empty slot, and a user's choice stays.

### Surfaces

- An **Actors** branch in the Tag Browser ([[plugins#tag-browser]]), by letter, with portraits and counts;
  selecting one filters the image browser to that actor's images.
- **Face click**: in the lightbox and the grid a face box is a link, and clicking it filters to that actor —
  the Pinterest gesture the user asked for.
- Confirm, merge, split, portrait and representative actions from the pane and the lightbox's context menu.
- Across packs, "man with bow" is [[reference-images#cross-pack-index]]'s tag-and-text query; the actor
  filter is one more clause in it.

## §18.15 Construction overlays

[[[reference-images#construction-overlays]]]

- [#586: spike: automatic head fit — MediaPipe face pose to a Loomis sphere over this collection's photos](https://github.com/borco/rehuco/issues/586)
- [#587: feat(vision): face-landmark and continuous head-pose stage — yaw, pitch, roll and scale per face on the working image](https://github.com/borco/rehuco/issues/587)
- [#588: feat(core): construction models, head family — Loomis, Reilly, Bridgman, cartoon, an original planar head; OBJ loading](https://github.com/borco/rehuco/issues/588)
- [#589: feat(core): construction models, figure family — mannequin from keypoints, line of action, force-curve candidates](https://github.com/borco/rehuco/issues/589)
- [#590: feat(agent): the Construction Overlay dock — a top-level view over the current image, head layers, handles, per-user fit](https://github.com/borco/rehuco/issues/590)
- [#591: feat(agent): mannequin and gesture layers in the Construction Overlay dock, with joint handles](https://github.com/borco/rehuco/issues/591)

**Status: proposed for the data, wish-list for the interaction.** A view for realist drawing practice: one
image, and a drawing-construction method drawn over the head or the body, scaled, rotated and inclined to
match the photo — fitted automatically from what the scan already knows, corrected by hand with handles.
The handover that seeded it (a PySide6-over-Godot decision, MediaPipe for landmarks, numpy geometry
projected and drawn with `QPainter`) is reproduced here only in what it decided.

- **Methods.** Head: Loomis (sphere, side planes, brow / nose / chin lines), Reilly (rhythms and the
  abstraction of planes), Bridgman (blocks and wedges), a planar head, a simple cartoon construction.
  Figure: a wooden-style mannequin (ellipsoid head, block ribcage and pelvis, capsule limbs, joint spheres,
  parametric proportions), the line of action, and force curves in the sense of Mattesi's *Force*; Burne
  Hogarth's *Dynamic Figure Drawing* (wrapping, cylindrical forms) is a figure method, not a head method.
  The "dynamic poses" method the handover left open is by name likelier Hogarth and by concept Mattesi;
  both are listed. Every method is a **layer**, toggled on its own.
- **Where the fit comes from.** The head needs a *continuous* head pose — yaw, pitch, roll, scale — which the
  coarse view classes of tier 2 ([[reference-images#scan-sidecar]]) do not give, so a face-landmark stage adds
  it, stamped per row like every stage ([[reference-images#model-contracts]]). Landmarks cover the face, not
  the skull, so the Loomis sphere's size and position are estimated from proportions; the fit is reliable to
  about 60° of yaw and weaker on profiles, heavy tilt, hair and occlusion. The body's mannequin is placed
  from tier 2's keypoints, each part by its two joints, so no skinned rig is needed. **Depth is the weak
  point** — a foreshortened limb can flip — and the fixes in order of effort are joint handles, a 3D lifter
  model, SMPL fitting; only the first is in scope. Gesture and force curves are splines through head, spine,
  pelvis and the weight-bearing leg, offered as **several candidates**, since there is no single right answer.
- **The geometry is pure.** Each construction is 3D points and curves in numpy, projected with the fitted
  pose and drawn as paths — a non-GUI module, testable without Qt and reusable by a web front later. Qt
  Quick 3D only if shaded planes are ever wanted. A user-adjusted **fit** — pose, proportions, which layers
  are visible — is **per-user state** per image, in the `users.<name>` layer like a favorite
  ([[reference-images#layers]]), so a corrected overlay survives reopening.
- **The surface.** A **Guides** tab of the image panel ([[reference-images#region-editor]]), after Redaction and
  Regions, added with #590 and not before. It draws over the image the maximized view shows, the **original**, never
  the working image. Handles: translate, rotate, scale and incline for a head; joints for the mannequin. An earlier
  design had a top-level dock beside the browsers, fed by an image browser; the tab takes its place and needs none.
  **A guide is added by hand**, on the spot, and used there: having guides at all comes before finding them, which
  an image browser makes easier later. For a start a guide may last for the session only, the saved per-user fit
  above being a later step, as is the automatic first fit. The tab's layout is tentative
  ([[reference-images#open-questions]]).
- **Drawing comparison** ([[plugins#refimages-plugin]]'s exploratory critique — landmarks on the reference and
  on the user's drawing, deltas narrated) consumes the same landmark rows and belongs with this view when it
  is ever built.

**Legal notes, not legal advice.** Methods — Loomis, Reilly, Bridgman, Hogarth, Mattesi — are not
copyrightable, and implementing them with original geometry is fine. The **Asaro head** is a copyrighted
sculpture by John Asaro, and a wireframe of its geometry is still a copy of the form, so rehuco ships an
**original planar head** derived from an open mesh (the MediaPipe canonical face mesh under Apache 2.0, or a
MakeHuman / Blender base mesh) simplified to planes by hand, and lets the user load their own OBJ. The UE5
mannequin's license restricts it to Unreal Engine, so the mannequin is rehuco's own. Face-recognition and
landmark weights are license-checked like every built-in ([[reference-images#model-contracts]]).

**The spike first.** Before any of the above is sized for real, one throwaway script answers one question:
on *this* collection's photos — hair, three-quarter views, studio lighting — does the automatic head fit land
close enough that handles are a correction rather than the whole job? Its verdict is written here; its code
stays until #588 takes over the geometry.

**Verdict so far (#586, 2026-10-30, `spikes/head-fit/`).** On four public-domain portraits — a frontal, two
three-quarter views (one a painting), one near-frontal under a beret — the yaw, pitch and roll from MediaPipe's
transformation matrix read right by eye, and the center line and brow line followed the face every time: the
pose is a starting point, not the job. The textbook proportion (brow line through the sphere's center, nose
base on its bottom) drew the sphere too small and too low on every skull; adult averages — the brow 0.2 r
below the center, face thirds of 0.7 r — fixed it in one pass, and what remains is exactly what a scale or
incline handle corrects. **Over the collection's own packs** (every 7th–11th image of one archive each, 33–40 per pack): an
expressions pack found 24 of 33 faces with yaw to 43° and pitch to 38° and fitted every one of them well; a
from-above pack, 6 of 40. Two full-figure packs — a male turnaround and a sword pack of 4000–8400 px images —
found **nothing at full frame**, however many pixels the face had, because the detector downsizes the whole
frame to a tiny input; cropping to the head box the whole-body pose gives (MediaPipe Pose in the spike, #336's
rows in the design) and detecting on that crop rescued 14 of 40 in each, with the landmarks mapped back to the
original correctly, to 63° of yaw. Every remaining miss was a true profile or a back view. So the stage (#587)
takes the **face region cut from the original**, an exception to tier 2's no-crop rule; beyond about 60° of
yaw and from behind, the overlay must start from the pose stage's coarse head angle (ears and nose) or by
hand — which is what the handles are for. MediaPipe's wheels stop at Python 3.12 while the workspace is on
3.14, which argues for an ONNX landmarker on `onnxruntime`. The spike's code stays in `spikes/head-fit/` as a
working reference until #588 lands, which deletes it.

## §18.16 Open questions

[[[reference-images#open-questions]]]

Local to this document; the global list is [[appendices.open-questions#still-open]].

- **The Guides tab's rows and controls** ([[reference-images#region-editor]]). Where the overlays land, a third tab
  of the image panel, is decided; the tab's own layout is tentative. How body regions (person, head,
  hands, feet) are corrected is no longer open: the detected boxes are not edited, a region made by hand sits beside
  them, and it is the record's.
- **Redaction on an image with no person in it**: a detector finds parts in a mountain, a tank, an insect. *Skip*
  fixes one image, or a selection, by hand ([[reference-images#region-editor]]). Undecided: a person gate before the
  detector or before the drawing, which waits for the tagger or the part boxes
  ([[reference-images#model-contracts]]); and a switch per pack for detection, opt-in or opt-out.
- Tag-vocabulary mapping for a user-supplied tagger ([[reference-images#model-contracts]]) — a mapping file
  per model with the built-ins' shipped, unmapped tags kept raw and searchable, is the likely floor.
- Mixed-model embeddings: the index either refuses to merge them or keeps one index per embedding model.
- Whether the scan should auto-merge near-duplicate blur detections of one class (the same part boxed twice
  at slightly different extents), and at what overlap; detections of *different* classes are never merged
  by the scan ([[reference-images#modes]]).
- Whether the Pinterest front needs the text encoder on every serving node or delegates encoding to a
  scan-capable node (a string in, a vector out — tiny).
- The working-image storage budget (~300–500 GB at 512 px over ten million images) and whether any eviction
  is wanted.
- The posture-rule set (keypoints → posture terms) and its confidence calibration; the part hierarchy's exact
  vocabulary; the view-tag set used for diversification ([[reference-images#modes]]).
- Practice-session retention (how many runs), and what a session records beyond what was shown.
- What 360° sequences are for ([[reference-images#sequences]]); the keyframe count for collapsing.
- Whether per-image tags feed dynamic access grants ([[discovery-trust-access#access-control]]) — nothing to
  design until grants exist.
- Which model families back plain removal versus the reconstruct flag's male-genitals target
  ([[reference-images#modes]]), and whether reconstruct ships as a built-in default at all.
- Whether cover patches should get matched synthetic grain injected to blend with a lossy-JPEG original's
  compression noise, beyond the feathered alpha edge already proposed ([[reference-images#modes]]).
- Whether a document-scope visibility override ([[reference-images#redaction-scope]]) could ever be
  locked past a viewer's own preference — framed as a future **serving-node** gate (the desktop agent has
  the raw archive regardless, so a client-side lock there enforces nothing), nothing to design until access
  grants exist (same bullet above).
- The batch-scan trigger's exact surface (wizard vs. context menu vs. both) — proposed in
  [[implementation-plan]]'s RefImages3b, not yet decided in spec terms.
- Sampled rather than exhaustive human review: at ten million images one percent uncertainty is a hundred
  thousand images, so thresholds tune for recall, user deletions are the review signal, and no queue is
  ever worked through — recorded as a stance, not yet a design.
- Actors ([[reference-images#actors]]): the assignment threshold and its calibration; which face and
  re-identification weights pass the license check; whether the actor candidate rows live in `.rehudb` with
  the rest of the cross-pack index or in a sibling file.
- Construction overlays ([[reference-images#construction-overlays]]): MediaPipe's own runtime versus an ONNX
  landmarker on `onnxruntime`; whether a per-document overlay surface is wanted beside the top-level dock;
  how a fit is keyed when the same image appears in two packs.
