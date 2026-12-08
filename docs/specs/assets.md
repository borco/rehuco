# §19. Assets: Store Libraries as Records

[[[assets]]]

## Overview

[[[assets#overview]]]

- [#673: docs: the asset type, the library wizard and prefix buckets](https://github.com/borco/rehuco/issues/673)
- [#674: feat(core): declare the asset type and its block](https://github.com/borco/rehuco/issues/674)
- [#675: feat(core): a source's site_id, and finding a record by site and id](https://github.com/borco/rehuco/issues/675)
- [#676: feat(core): asset columns and a formats link table in the cache](https://github.com/borco/rehuco/issues/676)
- [#677: feat(core): the .rehuterms license sidecar](https://github.com/borco/rehuco/issues/677)
- [#678: feat(agent): asset fields in the editor, the browser and the search line](https://github.com/borco/rehuco/issues/678)
- [#679: feat(agent): Open in Web Browser on the browser's selection](https://github.com/borco/rehuco/issues/679)
- [#688: feat(agent): the license subdock, Refresh License, and the sidecar's path in Copy as JSON](https://github.com/borco/rehuco/issues/688)
- [#705: feat: an asset holds a list of licenses, each with its own text](https://github.com/borco/rehuco/issues/705)
- [#722: feat(agent): compare a license's saved text with the store's current one](https://github.com/borco/rehuco/issues/722)
- [#724: feat: a license keeps its original text, and is flagged when the store's changes](https://github.com/borco/rehuco/issues/724)

**The block, the cache, the license sidecar, the editor, the browser and the license's dock are built**
(#674, #676, #677, #678, #679, #688, #722, #724): `asset` is a declared type whose fields are read and checked as
§19.1 says, kept in the catalog cache, one column each and `formats` in a link table of its own, shown and
edited beside a record's other fields, and a column, a preset and a filter token of the browsers, with *Open
in Web Browser* and *Refresh License* on their selection, and the license's text shown, edited and compared
with the store's in a dock of its own, flagged when the store changes it and updated on the user's word. The rest is the
design for this fourth resource type: something acquired from a store to be used in other work, such as a 3D model, a
texture set, an animation pack, an audio pack, a Blender add-on or an Unreal plugin. It answers the *3D objects as a
resource category* question [[appendices.open-questions#still-open]] left open.

- **What it is for.** A store library of a few thousand items, most of them never downloaded, that has to answer three
  questions fast: *what do I own*, *can I use it in this project* (format, engine version, license) and *where is it*.
- **A record is mostly metadata.** One `.rehu` and a few screenshots per item; the files themselves arrive later, for
  the few items actually used ([[assets#online-only]]).
- **Records are created by a scan of the store account**, not by hand: the library wizard
  ([[acquisition-tooling#library-wizard]]) reads what the account owns and writes one record per item.
- **A library is thousands of small files in one root**, so such a root spreads them over prefix buckets
  ([[mounts-and-storage#buckets]]).
- **Daz3D is the same type with more on it** ([[assets#install]]), not a type beside it.

## §19.1 The `asset` block

[[[assets#block]]]

**Every field is optional, and a missing field means *not known*.** A plugin has no triangle count and a scan of a
store page measures nothing; neither is an error, and neither writes a zero. The block follows the rules every plugin
block does ([[plugins#plugin-blocks]]).

| Key | Value type | Filled by | Meaning |
| --- | --- | --- | --- |
| `kind` | one of [[assets#kind]] | scan, or by hand | what the item is; absent when not known |
| `licenses` | list of `{license, url, original_hash, changed_upstream}` | scan | each license the item is held under ([[assets#licenses]]): a short id (`fab-standard`, `cc-by-4.0`, `fab-ue-only`), unique in the list, where the store states its terms, if it does, the hash of the store's text as first read while the text kept is that one, and whether the text kept differs from the store's (written with a hash, and without one only when set) |
| `formats` | string list | scan | file formats delivered: `fbx`, `glb`, `blend`, `uasset` |
| `compatibility` | map, string to string | scan | what it works with and in which versions: `{"blender": ">=4,<5", "unreal": "5.1-5.6"}` |
| `source_updated` | partial-precision date | scan | when the store last changed the item |
| `advertised_version` | string | scan | the version the store offers |
| `current_version` | string | by hand, or an install manager | the version of the local files |
| `advertised_size` | size (bytes) | scan | the download size the store states |
| `advertised_triangles` | range text | scan | the triangle count the store states, per format ([[assets#ranges]]) |
| `advertised_texture_size` | range text | scan | the longest side of the largest texture the store states ([[assets#ranges]]) |
| `triangles` | integer | measured | triangle count of the heaviest mesh at full detail |
| `texture_size` | integer | measured | longest side, in pixels, of its largest texture |
| `acquired` | UTC time, or a partial-precision date | scan | when the account got it, where the store says |

- **Reused from the core, not repeated in the table:** `description`, `released` (the store's publication date),
  `authors`, the tag lists, the screenshots, and the measured size pair ([[field-schema#duration-size]]).
- **Taken from the set tutorials and reference images share:** `rating`, `favorite`, `online` ([[assets#online-only]])
  and `collections` (a store bundle is a collection). `complete`, `keep` and `learning_paths` are left out: they
  describe content being studied, and an asset is not.
- **`source_updated` is not `updated`.** The core's `updated` is when the *record* was last edited
  ([[field-schema#resource-types]]); a store changing its item is a fact about the item.
- **`advertised_size` exists here and nowhere else.** [[field-schema#duration-size]] has none because no site
  publishes a tutorial's size. Stores do publish an asset's, and for a record with no files it is the only size there
  is: it is what a download is planned with.
- **The version pair is the size pair's shape:** what the store offers beside what is on disk. An item whose two
  versions differ has an update waiting.
- **The advertised counts are what the store states, as text** ([[assets#ranges]]); the **measured** ones are
  filled after a download, by hand until something measures them, and the scan never guesses them.
  The measured fields are `triangles` and `texture_size`. `triangles` is the heaviest single mesh because a pack's
  total says nothing about what one object costs to draw.
- **`acquired` is never asked for.** Where the store shows the date the scan records it; where it does not, the field
  stays empty. Fab states it for every owned item (the entitlement's `createdAt`). It sorts the library, and beside
  the date a license was read ([[assets#licenses]]) it says how far the saved terms are from the day the item was got.
- **`acquired` is a time where the store gives one**, unlike `released`, the core's publication date: an ISO 8601 UTC
  time with six fractional digits and a `Z` (Fab's `createdAt` to the microsecond: `2024-05-03T12:34:56.789123Z`),
  a partial-precision date (`2024-05-03`) where the store gives only a day. Never a local offset, so its text sorts
  in time order and the cache compares it as text; the library scan's cursor is the newest one
  ([[acquisition-tooling#library-scan-job]]).
- **`formats` is a field, not tags**, because it is the filter used most and the tag lists are the store's own
  vocabulary. The cache gives it a link table of its own, as tags have.
- **What the store calls its categories goes into `advertised_tags` untouched**, as every scraped tag does
  ([[acquisition-tooling#scraper-protocols]]).
- **What the scan makes from a store's field, rather than copies from its tag list, is a tag too, always prefixed
  by what it is**, because a store's own tags describe what is depicted and a bare word collides with them (a
  *mature* wolf, a *windows* prop). As tags, two spellings of one label merge the way any tag does, where fields
  would each need a merge of their own. The separator is `-`, never `:`, which the search line reads as a field
  token. From Fab:
  - `rating-mature` where the listing is `isMature`;
  - `platform-<name>`, lower-cased, for each of an Unreal format's `targetPlatforms` (`platform-windows`,
    `platform-mac`); none means any;
  - `ai-forbidden` where the listing is `isAiForbidden`, Fab's *NoAI* mark: no generative-AI datasets, development
    or training under a Standard License, as the item was tagged when it was got. It does not bar using AI tools on
    the file ([[appendices.assets#ai-tags]]);
  - `ai-generated` where the listing is `isAiGenerated`, Fab's *CreatedWithAI* mark.

  The licenses an item is owned under are its `licenses`, never tags (#705).
- **A delisted item**, written without its listing, carries only the labels its library entry states: `rating-mature`
  and `platform-<name>`. The AI marks are a listing's alone.
- **A rig and levels of detail are the user's tags** (`extra_tags`). Fab states them per format and mostly leaves
  them empty, so the scan writes nothing for them.
- **What an item needs or supplies is not here.** No Fab listing states it; Daz3D's products do, and its design adds
  `requires` / `provides` when it is made ([[assets#install]]).

### §19.1.1 A count the store states as a range

[[[assets#ranges]]]

A store gives some figures as a band: Fab's triangle count of a format is `[12, 13)`, a texture's longest side
`[1024, 2049)`. `advertised_triangles` and `advertised_texture_size` keep them as **text a person reads at a
glance and types by hand**, inclusive at both ends: a value alone (`12`), a band (`1000-4999`), several values or
bands apart as a comma list, ascending (`1024,2048`, `12,40-60`), written and read only by
`rehuco_core.ValueRange`. A count the store states no range for, or one with nothing inside it, is left out.
A text typed that is no range stays as it was typed: it never locks the document, and a search finds nothing in it.
A value has at most 18 digits (`rehuco_core.value_range.MAX_DIGITS`); a longer one is no value, since the cache's
integers could not hold it.

**A search compares by the bounds** (#678): `advertised_triangles<15` finds a record when **any** value of its range is
below 15, so `14`, `12-13`, `1-14` and `10-20` all match; `>15` finds one whose largest value is above it, and `<=` and
`>=` read the same two ends. The word is the field's full name, an operator and a whole number, with no space, since
the line splits on them; `triangles<15` stays free text, the measured count not being a range. The cache keeps the two
bounds of each field in columns of their own (schema v11), `NULL` where the text is no range, so the comparison is an
integer one and a text that is no range is never found.

### §19.1.2 `kind`

[[[assets#kind]]]

One value from a closed list: `model`, `pack`, `character`, `animation`, `material`, `texture`, `decal`, `brush`,
`hdri`, `audio`, `vfx`, `plugin`, `tool`, `template`, `unknown`.

- A `pack` is many models sold as one item: an environment, a kit, a prop set.
- A `decal` is a texture projected onto a surface: cracks, stains, road markings. A `brush` is a sculpting or painting
  brush, or an alpha. Fab lists both as categories of their own.
- A missing `kind` reads as not known. The kind filter still finds such a record both as `unknown` and as an empty
  kind, so the unsorted items are one filter away whichever way they came to be: `kind:unknown` finds an asset with
  that kind or none, `kind:""` an asset with none, and both only among assets, a tutorial's kind being missing for good.
  The other tokens an asset adds are `licenses:` and `formats:`, each matching one value whole as the other field
  tokens do, case and accents ignored as a tag's are: `licenses:fab-standard` finds every asset holding that license
  among its licenses.
- A MetaHuman is a `character`. A Blender add-on or an Unreal code plugin is a `plugin`; a standalone program is a
  `tool`; a sample project is a `template`.
- **`unknown` is a real value, not a missing one.** A scan that cannot classify an item writes `unknown`, so the items
  nobody has sorted are one filter away; a record made by hand may have no kind, which reads as not known.
- A site's scan maps the store's own listing type to a kind where the store states one, and writes `unknown`
  otherwise. It does not infer a kind from a title.

### §19.1.3 A record keeps its license text

[[[assets#licenses]]]

The terms are what decides whether an item can ship, and they are the store's to change or to take down. So **a
record keeps the texts themselves, in a sidecar beside it**: `<stem>.rehuterms`, one per record, never shared between
records. **An item is held under a list of licenses** (#705): an account can own one under several -- the Standard
License and its *UEFN - Reference only* tier, say -- so the block's `licenses` names each, in the user's order, by its
short id (what a library is filtered by) and, where the store states its terms, their `url`. Ids are unique in the list,
so Fab's Personal and Professional tiers, which grant the same rights, are one `fab-standard`.

- **The file is JSON, one text per license id.** Each id holds `title`, `url` (where the text was read), `read`, the
  date it was read -- a store's terms change, and a saved text is only as good as its date -- and `text`, the terms as
  Markdown **as a list of their lines**, so the file reads line by line and every line is kept exactly, trailing
  spaces included; text with no `url` has no `url` key. It is written as a `.rehu` is (two-space indents, characters
  as they are), read and written by `rehuco_core.license_terms`, an atomic write under the record's own lock, and a
  file that cannot be read is refused, never taken for empty terms. JSON over YAML (#705): a YAML block shows a text
  better, but turns any line ending in a space into one escaped string, and its parser is ten to five hundred times
  slower (0.5-25 ms against 0.05 ms for a 57 KB text), which Refresh License over a library of 20,000 feels; the
  cache's scan never opens the file.
- **It is bookkeeping, not content.** Named by its suffix alone, `<stem>.rehuterms` is left out of a record's content,
  size and checksums as a screenshot and a `.rehuser` are, so a scan writing it or an update replacing it never makes a
  checksum stale, and a move never refuses a record for it. The Files list shows it as the record's *license*.
- **The text kept is the one first read, and the store's later text only flags it** (#724). It is the one closest to
  when the item was got, and likely the most favorable. Each `licenses` entry whose text was read from a store holds
  `original_hash`, the hash of **the store's own text** as first read, and `changed_upstream`, whether the store's text
  read since differs. The hash is `xxh3_128` of the text content with its whitespace collapsed -- the Standard License's
  HTML read as text, CC BY's plain text -- never of our Markdown, so neither the store's markup nor our converter reads
  as a change of terms; it detects a change, not tampering. **An edited text holds no hash**: it is no longer the
  store's, so no store text can match it by hash, and an edit of the text in the License dock drops the hash and the
  flag, as a `url` typed there does; a text typed back to the one the file holds, before a save, takes back the hash and
  flag the file holds with it, so a word typed and taken out again saves the record as it was. `changed_upstream` is
  written with a hash, and without one only when set; an entry with a hash and no flag, or a cleared flag and no hash,
  is unreadable, which locks the record. **A check** -- a drop, a refresh -- sets the flag of an entry holding a hash
  when the store's text hashes otherwise, and clears it when it matches again. **An entry holding no hash is checked by
  its text**: the record's Markdown against the store's text as it would be kept, whitespace collapsed. One that reads
  as the store's takes the store's hash, unflagged, as if never edited -- a word typed and taken out again, or a record
  filed before the hash was; one that does not is flagged, with no hash, and the License Update offers it as a text of
  its own. The store's current text is never kept: only the flag says it differs. **A text that is empty, or whitespace
  alone, is no text** (#725): a check gives its license the store's, as it does one that never had any. **A text with no
  `url`, written for the item, is the item's own** and is never flagged; but one that reads as the store's at its
  license's `url`, whitespace collapsed, is the store's (#725): a check keeps it as read from the store, with its
  address and the store's hash, a license like any other from then on. A drop does so only when the license states the
  address the store's text was read at. The cache keeps every entry's address, hash and flag
  ([[data-model#cache-schema]]), which is how the License Update and the library scan find the records. **The library
  scan checks the records it holds** (#725, [[acquisition-tooling#library-scan-job]]): its last pass reads each distinct
  address once and has the cache name the records to write -- a hash unlike the store's with no flag, a flag with a hash
  that matches again, or an entry never checked, with no hash and no flag -- so a quiet run opens no record. An entry
  flagged without a hash is left to the License Update: a scan never reads the texts of thousands of records to find
  them still unlike the store's. A text of the item's own, unlike the store's, under a license stating a `url`, stays
  never checked, so every run opens its record and leaves it: the cache, which opens no `.rehuterms`, cannot tell it
  from a text not yet checked.
- **It belongs to the record as its screenshots and its `.rehuser` do.** A rename, a move and a delete carry it, and a
  record moved by hand takes it along with the rest of its files. A root that is offline takes nothing from another
  root's records, and a store that has gone leaves every text where it was.
- **The scan writes it with a new record** ([[acquisition-tooling#library-scan-job]]), reading each distinct license
  once per run, keyed by the store's license **path** rather than by its `url`, which differs between labels of one
  license and may be empty (below), each entry holding the hash of the text as its original's. The text is therefore
  the terms on the day of the scan, which for an item got years earlier is not the day it was got; `acquired` beside
  `read` shows the gap, and nothing recovers the older text.
- **An item owned under several tiers holds every one** (#684, #705): each is an entry of `licenses` with its text,
  broadest first -- Professional, Personal, *CC BY*, *UE Marketplace*, *UEFN - Reference only*, a tier no list names
  coming after under its own group and slug, with no `url` -- and an id met twice is kept once, its text read from the
  first tier of it. The tiers are the library entry's, never the public listing's, which offers all of them. A Fab URL
  dropped on a record reads them from the account's own state of that listing, when the persona browser is logged in to
  Fab, by the same rule (#702), and **reads the text of each** (#703): a license the record has no text for holds the
  one read, with its hash, as a preset picked in the dock does, and the record's next Save writes it; a text the record
  already has, saved or typed, is kept, and one read from the store is checked against the store's (#724), an edit of
  the document only when the entry's flag or hash changes. **A drop only adds** (#723): when the state cannot be read it
  edits no license and no text, and the one tier a listing offers is never a license, since it says what is for sale,
  not what the account owns. A license the record holds keeps its place, its `url` and its text, and only the License
  dock's Delete or a hand edit removes one, so no text is orphaned in the `.rehuterms`; the one exception is a held
  license with no `url`, which takes the owned one's when the text read there matches the record's saved text (Markdown,
  whitespace normalized), and is left alone when the record has no saved text: it takes neither the `url` nor the text
  read, which would fill the `url` at the next drop.
- **What Fab gives** (#686): each owned item names its license(s) as a `group` (`name`, `slug`, `url`) and a `path`
  (`license/standard/reference-plus-source`, `license/cc/cc-by`, `license/legacy/uem`). **The `path` is the stable
  identifier** and the short id is derived from it; the label is not (*Creative Commons* and *Creative Commons
  Attribution (CC BY 4.0)* are both `license/cc/cc-by`, and their URLs differ: a generic index page, and the license's
  own page). *Standard License* links to `/eula`, whose full text is public JSON at `/i/eula/fab_eula`; the CC pages
  read logged out; *UE Marketplace* has no URL, so its entry has an id and no text. An item may hold several
  licenses (a Personal and a UEFN *reference only* tier; 241 of 4,250), and three delisted items hold none.
- **A text with no `url` is terms written for that item alone**: typed in, never replaced or flagged, unless it reads
  as the store's text at its license's `url`, which a check then adopts (#725, above).
- **It is read and edited in a License subdock of its own** (#688, #705), as the description is, since the text can be
  long; the Main Editor shows no license. An asset's document has it, hidden by default. **At its top, a list of the
  record's licenses**, each its id and its `url`, growing with its rows and never scrolling; the first is selected when
  the record is shown, and the one selected is kept while the record still holds it, under a new id too. Below it, the
  selected license's terms **rendered as Markdown** under their title, with a line of the address they were read from
  and their day, `<url> (<day>)`, or the day alone for terms written for the item, its tooltip saying which (#724).
  **While the store's text of the selected license changed since it was read, a row says *License changed*** with a
  [Compare], the comparison below, and an [Update], which opens the License Update for that license -- offered only
  while the record is saved, since the update reads and writes the files on disk and would miss a flag a drop set and
  not saved yet, or write under unsaved edits. **F2** or the dock's *Edit* action makes the list editable and swaps the
  rendered terms for **an editor** of the text: the list shows an add and a delete button beside it and a grip at each
  row's left that drags the row to another place, as the Roots view's do. **The id is picked from a list**: *Custom*
  first, then the presets a scan writes, a preset another row holds shown but not to be picked. **A preset is its `url`
  and its text**: picking one sets the row's `url` and reads its text in the background over plain HTTP, as *Refresh
  License* does, the text landing when it arrives (none for `fab-ue-only`, which has no terms page; a text that cannot
  be read is logged, and a refresh fills it in later). **Picking *Custom* leaves that name in the cell, selected**, to
  be typed over or kept as it is, with no `url` or text of a preset's -- many records can hold a license so named, each
  with its own text; a custom license renamed keeps the `url` and text its user gave it. The `url` cell is typed into.
  An id is never emptied or given twice. **A row added stays while the dock edits**, wherever the focus goes, and is a
  license once it has an id; the rows still without one go when the editing stops or the record is saved. Deleting a
  license takes its text out of the file. Reading, the list shows neither buttons nor grips and takes no edit. A license
  with no text shows nothing but its row, the empty view saying so. The text's day, and its `url` where it was read, are
  shown and never edited. Typing into a license with none makes terms written for that item alone, titled by the
  license's id, with no `url` and today for the day; terms typed and emptied again before a save are gone, and a saved
  text is never removed by typing, only emptied. **A double-click on the record's `.rehuterms` row in the Files list
  shows the dock** in its reading mode; for a type with no such dock, as in the Roots view, the system's app opens the
  file. A file that cannot be read is named in the dock and left alone until it is fixed, and a document that cannot be
  written shows the terms and cannot edit them.
- **The dock's *Compare with Store* shows what the store says now beside what the record keeps** (#722), for a license
  with a text whose `url` a reader knows. It reads the store's text in the background, as a refresh does, into a window
  that does not block the app: the text the dock shows, unsaved edits and all, on the left, the store's on the right,
  each line beside its counterpart, a changed line tinted with its differing words marked and a line one side alone
  holds facing a blank. *Two panes* shows each text whole instead, the two scrolled together; switching keeps the row
  selected, or the one at the top. *Ignore whitespace* compares again, taking lines whose words are the same as the
  same, whatever blanks lie between or around them, and keeps the place too; both choices are remembered for the next
  window. Nothing is stored or replaced, and a text that cannot be read is said in the window and logged.
- **The text is saved with the record, by its Save** (#688). In memory the terms ride the document's payload as a
  per-user state does, under a reserved top-level key that no `.rehu` ever holds, so an edit makes the document dirty, a
  Revert drops it, and the save's check, a save kept across a quit and the conflict dialog treat it as one of the
  record's details. It is judged apart from the rest in one way: a save that finds its own text already in the file,
  as after one cut short between the text and the record, is no conflict, and a document that holds none takes the
  file's. The save writes the `.rehuterms` before the record, and only where its text differs. **A writer
  that read the record without the text -- progress, a Measure, a rename of a value -- leaves the file as it is**, and a
  file that cannot be read is never written over. A text changed on disk meanwhile is the record changed there: an open
  document without edits reads it again, and one with edits is told, and the save shows the difference.
- **Nothing reads a license from the net when a record is opened.** A saved text is checked by *Refresh License*, on
  the browser dock's selection: each distinct `url` among the selected records' licenses is read once and each record's
  license checked against it. A saved text changes only through the License Update, on the user's word.
- **A refresh never replaces a text** (#724). A license with none gets the store's, with its hash; one with a text is
  checked, by its hash or, with none, by its text, and its flag set or cleared. The text an item was got under may be
  the one that still applies to it, so it is not the tool's to overwrite.
- **How a refresh runs** (#688, #724). It is a job on the task queue, off the GUI thread, unchained and not kept across
  a quit. It reads each record for its type, its licenses and its saved texts, then each distinct `url` once, then reads
  each record again and **settles each license on its own**. **A record is written once, and only when something
  changed**: its text and its entries are saved together, against the version read, under its lock and inside the rename
  barrier, so a record written meanwhile is counted and left as it is. **Each record written is read into the catalog's
  cache at once**, as a scan reads the records it writes, and the browsers read its row again once the job ends: what
  the License Update finds there is current, not waiting for the file notifier. A text with no `url` is left as it is
  unless it reads as the store's (above), and a record that is not an asset, a license that states no address and one
  that states an address no reader knows are left as they are. The texts Fab's listings point at are read over plain
  HTTP, with no login: the Standard License from its public JSON and Creative Commons BY from its plain legal code (an
  address is matched to its reader whatever its case or closing slash, since the record's is the license's page and not
  where its text is read from); a text is kept with its lines ended in LF whatever the server sent. A store that does
  not answer costs the records of that license, counted as such, and no other; a record that is unreadable, locked, on a
  share that does not answer or gone is counted, logged and left as it was, and the rest go on. The row of the Tasks
  dock says what the run counted, and its log has a line for each record whose store text changed or whose edited text
  differs from the store's. **A refresh that leaves records holding a text unlike the store's says how many on the
  window's banner**, with an *Update…* button opening the License Update for every changed license, and an `[x]` sending
  it away; the next refresh's says it anew.
- **The License Update replaces old texts on the user's word** (#724). One window, not blocking the app, lists every
  changed license -- or the one a License dock's [Update] names -- each under a row spanning the table with its id and
  its address as a link, then **a row for each old text of it**: every record of the open catalog holding that license
  at that address with that original hash, flagged, found through the cache. Edited texts, which hold no hash, are each
  their own, but the records whose texts are the same, whitespace collapsed, share a row, their files read when the
  window opens; each is still updated on its own. Each row says how many records hold it, the day one of them read it,
  and has a [Compare] of that record's text beside the store's; **every row starts checked**, and *Cancel* changes
  nothing. *Update* enqueues one job: it reads each license's store text once and gives each chosen record that text
  with its hash as the new original, unflagged, **only while the record still holds the original it was shown, flagged**
  -- for an edited text, while it is still flagged and still reads as the text its row showed, so one edited again is
  left, even flagged again by a refresh meanwhile -- saved and read into the cache as a refresh's are. It writes the
  records on disk, so an open document reloads, or is told the record changed if it has edits, and Revert does not undo
  it.
- **A restriction is a different license, never a note.** Content a store limits to one engine gets an id of its own
  (`fab-ue-only`; Fab's UEFN *reference only* tier, `fab-uefn-reference-only`) so the limit is a filter, not a
  sentence in a description.
- ***Copy paths as JSON* names the file** (#688). The list holds an object for every selected resource, its `path` and,
  for an asset that has a `.rehuterms`, its `license`: the path of that file, so whatever reads the selection can read
  the terms. Whether a record has one is a question for its disk, so it is asked off the GUI thread and the clipboard
  is set once it answers; *Copy paths* stays immediate and plain.

Why the text is kept, and when a license binds the buyer, is [[appendices.assets#acquisition]].

A few thousand copies of two or three texts is the price, and it is paid on purpose: one shared copy per root, a
cache, or a license record of its own each leave some record without its terms the day a root is offline, a file is
moved by hand, or a store is gone.

### §19.1.4 A source carries the store's id

[[[assets#site-id]]]

`sources[]` ([[field-schema#sources]]) gains one optional key, **`site_id`**: the store's own identifier for the item,
a listing id or a SKU. It is a core field because any type's source can have one, though only the library scan needs
it.

- **It is the match key for a rescan.** A store renames items and serves one item under several URLs; the id is the
  one thing that stays.
- **It is a row of the source's card in the editor**, under the publisher: read, corrected, typed in for a source a
  scrape never filled, or emptied, which removes the key.
- **The cache indexes `(site, site_id)`**, where the site is the source's `publisher`, which a scraper fills with
  its `site_name` ([[acquisition-tooling#scraper-registry]]), compared ignoring case, so finding the record for a
  listing is one lookup and never a walk. A source has no site key of its own: a publisher edited by hand stops the
  match.
- **An item owned on two stores is one record with two sources**, each with its own id, as a tutorial sold on two
  platforms already is.

## §19.2 A record without its files

[[[assets#online-only]]]

**Most asset records hold no content, and that needs no field.** The measured `current_size` already says it: empty or
zero means nothing is local, a value means the files are there. This is the reading [[field-schema#online-flag]]
already gives a tutorial kept as a `.rehu`, its screenshots and a URL, and it closes the *online-only and mixed
local/online resources* question for this type.

- **`online`** keeps its meaning: the item can still be had from its source. A rescan that no longer finds an item in
  the account sets it false and changes nothing else; **a scan never deletes a record**.
- **Downloading is not this type's business.** Files reach a record's place by whatever means the store offers; the
  next size measurement finds them.

## §19.3 Using an asset, and installing one

[[[assets#install]]]

**There is no install action for assets in general**, because there is no one thing to do: a store's launcher adds its
packs to a project, a Blender add-on installs through Blender, and a loose model goes through whatever import pipeline
the project has. Unlike Daz3D ([[plugins#daz3d-plugin]]), where installing is registering with one application, none
of that is rehuco's to drive.

- **What the browser offers instead is *Open in Web Browser*** (#679) on the selected records, in the table's context
  menu above *Refresh License* and the two copies: each record's primary source URL, opened in the user's everyday
  browser, in the table's order and once however many records share it. From there the store's own page does the rest.
  Only an `http` or `https` address naming a host counts, since a `.rehu` is outside input; a record with none adds
  nothing, and with none selected that has one the entry is disabled. More than ten pages asks first, with Cancel the
  default.
- **A site may bring its own install manager later.** Daz3D is the first, and the per-user, per-machine `installed`
  field [[data-model]] reserves for it belongs to that manager's block, as does `current_version` when a manager sets
  it. A store that turns out to be worth the same treatment gets the same shape.
- **Daz3D is therefore `asset` plus a manager**: its `sku` is a `site_id`, and the `requires`/`provides` its
  products state are fields its design adds to this block. It is not a second type with a second set of columns.

## §19.4 What adding the type touches

[[[assets#new-type-touches]]]

The first type added since the original three, so the places that enumerate types are listed once, here, for whoever
adds the next.

- **`rehuco-core`:** the field tuples and `BUILTIN_PLUGINS` in `plugins/plugin_registry.py`, and the exports beside
  it; `BLOCK_TARGETS` and a migrations subpackage once the block's shape first changes (`asset` has neither yet: a
  block with no chain is version 0); the per-key value rules in `rehu_locks.py`, checked only where the type
  declares the key; the typed getters on `rehu_document.py`; `TYPE_FIELD_COLUMNS` (with `COLUMN_FIELDS` for a column
  named apart from its field, as `asset_kind` is), the column DDL and a schema step in `rehudb.py` and
  `migrations/rehudb/`, with the formats link table; `rehudb_scan.py`, which fills them; `PLUGIN_PLACEHOLDERS` in
  `location_pattern.py`; and, for a type with a sidecar of its own as this one has ([[assets#licenses]]), whatever
  enumerates a record's files.
- **`rehuco-agent`:** the field-to-widget map in `documents/document_fields.py`; `TYPE_DOCK_NAMES`; the browser's
  columns and presets; the root layouts editor; the per-type settings pages and location templates; `type_label`;
  `SCRAPED_FIELD_NAMES` and the scrape result schema. A type that adds filterable fields adds them to the filter line's
  `CatalogField` and to the in-memory matcher (`catalog_snapshot.py`), which the contract test holds to the cache's.
- **Specs:** the badge table in [[plugins#badge-colors]] and the mapping table in [[field-schema#resource-types]].

## §19.5 Deferral

[[[assets#deferral]]]

- **Measuring** `triangles` and `texture_size` from downloaded files. Until then they are typed in.
- **Install managers**, Daz3D's included ([[assets#install]]).
- **Licenses as something to browse.** A branch of the Tag Browser ([[plugins#tag-browser]]) listing the license ids
  in use, and a document per license, wait until someone wants more than the filter.
- **Any store beyond the first.** The wizard's protocol ([[acquisition-tooling#library-wizard]]) is what a second one
  is written against; none is designed here.
