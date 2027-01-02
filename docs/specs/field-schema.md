# §17. Field Schema (v1, `.tc`-compatible)

[[[field-schema]]]

## Overview

[[[field-schema#overview]]]

- [#6: decision: tutorial and reference-image field lists](https://github.com/borco/rehuco/issues/6)

The concrete starting field set for rehuco, derived from the fields a real tutcatalog4 (tc4)
`.tc` file carries. [[data-model#rehu-format]] settles the *scope* of the `.rehu` schema and defers the detail here.

## §17.1 Scope and intent

[[[field-schema#scope-and-intent]]]

The first release must **double-click an existing `.tc` and view it**. That goal — not a
speculative ideal schema — fixes the starting field set: rehuco has to accommodate whatever
tc4 actually stored.

- **Ground truth is tc4**, the only predecessor actually used to view and edit `.tc` files.
  Its data model (`Tutorial`) and viewer (`Viewer.qml`) are the reference, not the later
  tc5/resource-hub rewrites (design drafts, never shipped for this purpose).
- **`.tc` is YAML; `.rehu` is JSON** ([[data-model#rehu-format]]). v1 reads `.tc` through an adapter into rehuco's
  model; it does not write `.tc`. No line of the old reader survives verbatim — only its
  field list drives the mapping.
- **View-only defers editing-era calls** (e.g. whether dropped flags resurface as tags), but
  the schema is modeled at its **target shape** where that costs nothing — notably `sources`
  (title + publisher + URL per platform, [[field-schema#sources]]), which a legacy `.tc` fills as one primary
  entry. The `collections` / `learning_paths` membership fields are modeled too ([[field-schema#sources]]); only
  the Collection *type*'s field set stays deferred ([[field-schema#resource-types]]).

## §17.2 Field mapping: tc4 `.tc` → rehuco

[[[field-schema#field-mapping]]]

- [#196: feat: surface images_count as a ReferenceImages-only field](https://github.com/borco/rehuco/issues/196)
- [#198: feat: compute the content-image count — advertised_count / current_count with a measure/apply
  row](https://github.com/borco/rehuco/issues/198)

Every key a tc4 `.tc` carries, with its rehuco disposition. "Group" is the common/plugin split
([[data-model#rehu-format]], [[plugins#overview]]) and says **where the field lives on disk**: `common` in the reserved
`core` block, everything else under the type's plugin block ([[field-schema#resource-types]]). The boundary can be
refined post-v1 since the
generic editor ([[plugins#fallback-editor]]) does not depend on it.

| `.tc` key | tc4 label | rehuco field | type | group | shape | disposition |
| --- | --- | --- | --- | --- | --- | --- |
| `type` | — | `core.type` | enum | common | tutorial / reference_images / collection / asset | keep — selects resource type / plugin; tc4's capitalized spellings are aliases and normalize on write ([[plugins#core-vs-plugin]]) |
| `title` | Title | `sources[].title` | text | common | record + primary¹ | keep — see [[field-schema#sources]] |
| `publisher` | Publisher | `sources[].publisher` | text | common | record¹ | keep — see [[field-schema#sources]] |
| `url` | Homepage | `sources[].url` | URL | common | record¹ | keep — see [[field-schema#sources]] |
| — | *(none in tc4)* | `sources[].site_id` | text | common | record¹, optional | **new** — the store's id for the item ([[assets#site-id]]) |
| `author` | Authors | `authors` | text list | common | multi | keep, rename to `authors`; stays separate²; entries string or `{name, url}` ([[field-schema#authors]]) |
| `released` | Released | `released` | date | common | partial-precision | keep — Y / Y-M / Y-M-D; content publication date |
| — | *(none in tc4)* | `created` | datetime | common | scalar | **new** — record created; seed from file timestamp on import |
| — | *(none in tc4)* | `updated` | datetime | common | scalar | **new** — record last edited; seed from file mtime on import |
| `description` | *(bottom pane)* | `description` | Markdown | common | scalar | keep — embeds sibling `infoXX` images |
| — | *(new)* | `hidden_images` | text list | common | multi | **new** — screenshot basenames curated *out* of the lightbox ([[data-model#image-meanings]], #27); absent/empty = all shown |
| `tags` | Tags | `advertised_tags` | text list | common | multi | keep, rename — web-scraped |
| `extraTags` | Exta Tags *(sic)* | `extra_tags` | text list | common | multi | keep, rename to snake_case — personal edits |
| `original_size` | Original size | `original_size` | size (bytes) | common | scalar | keep — see [[field-schema#duration-size]]; empty for Collection |
| `current_size` | Current size | `current_size` | size (bytes) | common | scalar | keep — see [[field-schema#duration-size]]; empty for Collection |
| `complete` | Complete | `complete` | bool | Tutorial, RefImages | scalar | keep — "all files present"; default `true` |
| `online` | Online | `online` | bool | Tutorial, RefImages, Asset | scalar | keep — "source still available online" ([[field-schema#online-flag]]) |
| `rating` | Rating | `rating` | rating (int) | Tutorial, RefImages, Asset | scalar | keep — **per-user**; may be negative |
| `viewed` | Viewed | `viewed` | bool | Tutorial | scalar | keep — **per-user**; Tutorial-only since #195 ([[field-schema#boolean-flags]]) |
| `todo` | To Do | `todo` | bool | Tutorial | scalar | keep — **per-user**; Tutorial-only since #195 ([[field-schema#boolean-flags]]) |
| `keep` | Keep | `keep` | bool | Tutorial, RefImages | scalar | keep — **per-user** |
| — | *(new)* | `favorite` | bool | Tutorial, RefImages, Asset | scalar | **new** — **per-user**; separate UI ([[field-schema#boolean-flags]]) |
| `collection` | Collection | `collections[].title` | text | Tutorial, RefImages, Asset | record³ | keep — see [[field-schema#sources]] |
| `collection_index` | Index | `collections[].index` | int | Tutorial, RefImages, Asset | record³ | keep — see [[field-schema#sources]] |
| `learning_paths` | Learning Paths | `learning_paths[].title` (+ `.index`) | record | Tutorial, RefImages | multi, user-defined⁴ | keep — see [[field-schema#sources]] |
| `duration` | Duration | `original_duration` (+ `current_duration`, `advertised_duration`) | duration (seconds) | Tutorial | scalar | keep, split — see [[field-schema#duration-size]] |
| `level` | Level | `level` | multi-choice | Tutorial | multi | keep — beginner / intermediate / advanced / any |
| — | *(none in tc4)* | `current_count` | int | ReferenceImages | scalar | **new** — empty on import (not from `duration`), filled by scanning ([[field-schema#deferred-items]]); spelled `images_count` until [#198](https://github.com/borco/rehuco/issues/198), renamed on load by the block chain's v4 step |
| — | *(none in tc4)* | `advertised_count` | count claim (text) | ReferenceImages | scalar | **new** — what the pack claims of itself; text, so an open-ended `500+` stays weaker than `500` ([[field-schema#field-types]]) |

¹ `sources` is a list; each item is `{ title, publisher, url, site_id?, primary? }`. The item with
`primary: true` (or the first item if none is flagged) is canonical — its **title** is the
display title and the basis for folder/file-name suggestions ([[field-schema#sources]]).
² **`authors` stays one shared list**, not per-source — a differing author set signals a
*different* tutorial, not another source of the same one ([[field-schema#sources]]).
³ one **collection membership** = `{ title, index, url? }`; a resource may belong to several
series, and `url` is a cached copy of the series' own page rather than authored here
([[field-schema#sources]]).
⁴ **learning paths** are `{ title, index, ref }` when owned and `{ ref }` when subscribed, filed
under the owning identity in the block's `users` map — ownership is structural, and there is no
`visibility` flag ([[field-schema#learning-path-ownership]]).

Values tc4 derives rather than stores (not `.tc` keys): the folder/parent path (from the file
location), canonical folder-name suggestions, and the transient "Computed" duration/size from a
disk scan (which in rehuco feed `current_duration` / `current_size` — see [[field-schema#duration-size]]).

### §17.2.1 Resource types

[[[field-schema#resource-types]]]

`type` selects one of three resource types — `tutorial`, `reference_images` and `asset` — or, for a grouping entity
([[plugins#grouping-entities]]), one of
three entity types, `creator`, `collection` and `learning_path`. Fields fall into tiers so "common" means
*common to all types* only:

> [!NOTE]
> **Where a type's field list is authored: in the plugin declaration** (settled in
> [#195](https://github.com/borco/rehuco/issues/195)). A plugin declares the field *names* it
> contributes alongside its key list and badge colors ([[plugins#core-vs-plugin]]: schema extension is
> plugin-owned), and the common core declares its own the same way. Names only, no widget types — a
> node reads the same declaration to know a block's shape, and mapping a name to a toolkit widget is
> the agent's job ([[plugins#field-toolkit]]). The alternative — a per-type map in the agent's
> composition layer — was rejected as the layering inversion #151 had to undo once.
>
> Two consequences worth stating. **A type declares nothing when its plugin isn't installed here**, so
> it composes the common core alone and every key in its block reaches the generic fallback
> ([[plugins#fallback-editor]]) — narrowing what renders must never make a value invisible, so
> *recognition* narrows with it. And **the tiers below are an observation, not a third thing the
> registry knows**: Tutorial and ReferenceImages share the resource fields by both naming them, so one
> dropping a field is not a change to the other's schema.
>
> Still open: where each type's **ordered** list is authored
> ([[appendices.open-questions#still-open]]). Display order remains one hardcoded list spanning every
> type, filtered per type — the declarations are sets.

- **Common core (all types)** — `sources` (title/publisher/url), `authors`, `released`,
  `description`, `hidden_images` ([[data-model#image-meanings]]), `advertised_tags`, `extra_tags`, `created`,
  `updated`, and the measured
  `original_size` / `current_size` pair ([[field-schema#duration-size]]) — the sizes are core-scanner output, wanted by
  every file-backed type; a Collection leaves them empty (it may later fill them from member
  stats — see the Collection bullet below).
- **Resource fields (Tutorial + ReferenceImages)** — `rating`, the boolean flags
  `complete`, `online`, `keep` and `favorite` ([[field-schema#boolean-flags]]), and the `collections` /
  `learning_paths` memberships ([[field-schema#sources]]). An **Asset** takes `rating`, `online`, `favorite` and
  `collections` of these (#674). A **Collection** declares none of these.
  `complete` belongs here rather than with the durations because it means *the item has all its parts* —
  every video of a tutorial, every image of a reference pack.
- **Tutorial only** — `original_duration` / `current_duration` / `advertised_duration`,
  `level`, and the progress flags `viewed` / `todo`. Progress through timed material is not something a
  reference-image pack has: you consult one, you don't get through it. They sat on both types until
  [#195](https://github.com/borco/rehuco/issues/195); a `reference_images` block that still carries them
  is stripped by that chain's **v3** step ([[plugins#plugin-blocks]]), which is the first place the two
  block chains diverge.
- **ReferenceImages only** — the count pair `advertised_count` / `current_count` (what the pack claims,
  and what counting its archived and loose images finds — [[data-model#resource-scoping]]); declares **no** duration
  ([[field-schema#duration-size]]), so the value
  that leaked as `720` in tc4 has nowhere to land. Also `images`, what is made by hand for each image, and a map of the
  same name for each user, with their favorites ([[reference-images#layers]], #326).
- **Asset only** — the block in [[assets#block]]: `kind`, `licenses`, `formats`, `compatibility`, the store's dates,
  versions, size and advertised ranges, and the measured counts (#674, #705).
- **Grouping entities** ([[plugins#grouping-entities]]) — metadata-only documents, the common core plus one own field
  each: **`urls`**, a list of http(s) URLs. Their name is the primary source's title, their prose the core
  `description`.
  - **Creator** — an author, a publisher or both: the block adds the flags **`author`** and **`publisher`**. Members
    reference it by a credited name in `authors` or a source's `publisher`, matched by folded name.
  - **Collection** — a series/grouping node; its **`title` is the series name** that members reference via
    `collections[].title`. Whether it also carries a recomputed member-stats cache (in tc4 the extra fields it held
    were only such a cache, sparing a descent into member subfolders) is still deferred
    ([[field-schema#deferred-items]]). This is separate from the `collections` membership fields, which are settled
    ([[field-schema#sources]]).
  - **Learning path** — the entity a member's owned `learning_paths[]` entry names by `title`
    ([[field-schema#learning-path-ownership]]).

**On disk:** the common core is nested in the reserved **`core` block**; every non-common field is nested under a
**plugin block keyed by `type`** (`tutorial`, `reference_images`, `asset`), each carrying its own `format_version`
([[data-model#rehu-format]], [[data-model#schema-version]], [[plugins#plugin-blocks]]), so the file already has the
plugin shape and won't need restructuring when plugins land. A block `format_version` of **0 means "no plugin yet"** —
the fields live there but no plugin owns them; **`1`** is the first defined block layout — per-user state nested under
the block's `users` map ([[field-schema#per-user-shared]]). Fields shared by Tutorial and
ReferenceImages (`rating`, the boolean flags, `collections`, `learning_paths`)
live inside whichever plugin block the file has — the per-user subset under `users`. A grouping entity's block
holds its `urls` (and a creator's two roles). See
the [[field-schema#example-files]]
fixtures.

### §17.2.2 Per-user vs shared

[[[field-schema#per-user-shared]]]

- [#98: feat: per-user state under the plugin block's users map (block layout v1 + identity setting)](https://github.com/borco/rehuco/issues/98)
- [#99: feat: identity setting + per-user model plumbing over the users map](https://github.com/borco/rehuco/issues/99)
- [#109: feat: current + unknown identities — .tc imports file per-user state under "unknown", UI edits under the current user](https://github.com/borco/rehuco/issues/109)

`rating`, the per-user boolean flags (`viewed`, `todo`, `keep`, `favorite`), and **all**
`learning_paths` are **per-user** state, not properties of the resource. v1 is single-user/local
so this is invisible, but the schema must keep them separable from shared fields so the
multi-user model ([[sync#overview]], [[data-model#rehu-format]]'s per-user `progress`) does not have to relocate them
later. The shared flags (`complete`, `online`) and the `collections` memberships are properties of the
resource and stay inline in the block ([[field-schema#sources]], [[field-schema#boolean-flags]]).

**The map is keyed by scope, not strictly by person.** Two of its keys are not people: `unknown`, which
imported state is filed under because its real owner is unknown (below), and the reserved `public`,
which holds learning paths shared with everyone ([[field-schema#learning-path-ownership]]). `public`
must be **reserved** — unlike `unknown`, which is a configurable setting — since a real user by that
name would silently become the publishing scope, the same way `RESERVED_KEYS` protects `core` from a
plugin claiming it ([[data-model#rehu-format]]).

**Private is not secret.** A private path is one that is *not shown in another user's viewer* — it is not hidden
from anyone with the file, and a sidecar's permissions are the share's ([[data-model#single-file]]). The `users` map is
a **convention,
not a boundary**: any process that can read the document reads all of it, and two of the app's own docks
already print it verbatim ([[field-schema#source-inspection-docks]]). What each surface shows is a presentation
rule, applied consistently:

| Surface | Shows |
| --- | --- |
| Viewer | the current identity's own state only — one user's values never see another's |
| Editor | the file's editable content, other users' paths included, so subscribing is possible |
| Save Preview / On Disk | everything, unfiltered — that is what they are for |

**Stored per-user from day 1 — nested under the block's `users` map, keyed by username** (decided 2026-07, superseding
the earlier live-inline-for-now deferral):

```json
"users": { "admin": { "favorite": true, "rating": 4, "viewed": false } }
```

- **Why now:** migrations can reshape layout but cannot mint facts — a later inline→per-user move would have to
  *guess* whose flags these were, per file, on whichever machine touched it first. Recording the owner at write time
  is the only unambiguous version, and the single-user era is when the assignment is a fact rather than a guess. The
  **block `format_version` 1** defines this layout, and the v0→v1 block migration (moving inline per-user keys under
  the currently configured username) is written while that still holds — and **declines when the block already carries
  a `users` map** (#134), so a v1 block re-run through it is never clobbered.
- **The identity is an app setting — two usernames, by provenance** (#109): the **current** user, who *this
  install's* own UI edits are filed under (seeded from the OS login name, `admin` as the fallback), and the
  **unknown** user (default `unknown`), who **imported** per-user state is filed under — a favorite/rating
  carried in from a `.tc` was *not* set by this identity here, so its real owner is unknown. The editor's
  per-user writes go to the current user; a `.tc` opened in-app is shown under the unknown one, while every
  conversion — the dock's *Convert* and the Import Legacy Catalog wizard alike — files under the current user
  (#622), leaving values at a new record's defaults out, so a `.tc` with none off its defaults writes no sidecar.
  Both are editable on
  the settings identity page, and setting them to the same value (collapsing back to one identity) is
  supported — no uniqueness constraint. An open document keeps the names it was opened with, so another current user
  closes the open documents and opens that user's (#798, [[plugins#session-restore]]). **A username must be able to name a file** (#793): one with no letter or digit
  left after the fold ([[data-model#single-file]]), as `???`, is refused with the reason under its field, and one
  already stored reads as unset. Accents and other scripts are fine, since only the file's name is folded. Its white
  space is cleaned wherever it comes in: every run, tabs and line ends included, is one space, with none at the ends.
  *Designed, not built*, for when an install has several users: **a new username that folds to an existing user's is
  refused**, so `Søren` cannot be taken while a user `Soren` or `soren` exists: usernames are told apart without
  case, as the fold is lower case, and no two users share their files by accident.
  It needs a list of the users with their names as spelled, which nothing keeps yet: the files carry the fold alone,
  and a user who types their own name again, on a second machine or after a reinstall, must not be refused.
  A just-imported resource opened for editing carries its foreign
  per-user data under `unknown` **verbatim**, preserved untouched on round-trip; reassigning or dropping it is
  deferred to the username mass-rename job (#108; the earlier per-identity reassign/clear primitives #106 / #107 were
  closed not-planned).
- **Keyed by username, not a minted user-UUID — considered and rejected:** files move between machines by manual
  copy and over the share, and per-machine UUIDs could never merge state the same human owns, while equal usernames
  merge by construction — and name the user's sidecar ([[data-model#single-file]]). The cost — renaming a user
  rewrites files — is a rare, catalog-cache-era task-queue job (mass
  rename), cheap once the cache knows every file naming the user.
- **The web login adopts it unchanged:** a node's web user ([[discovery-trust-access#user-auth]]) is a username, and
  what the tutorial page writes lands in that name's sidecar; per-user `progress` and Daz3D's per-user/per-box
  `installed` land there too.

### §17.2.3 Sources (multi title / publisher / URL)

[[[field-schema#sources]]]

One resource can be published in several places — the same tutorial sold on more than one
platform under slightly different names and links ([[data-model#rehu-format]]). This is modeled as `sources`:

```yaml
sources:
  - { title, publisher, url, site_id, primary: true }
  - { title, publisher, url }
```

- `sources` is a **list**; each item binds a `{ title, publisher, url }` for one platform,
  replacing tc4's scalar `title` / `publisher` / `url` (the "Homepage").
- The item flagged **`primary: true`** is canonical (an inline marker, not a positional index).
  Its **title** is the display title and the basis for the folder/file-name suggestion widget
  ([[data-model#rehu-format]]). Every other source's title is an **alternate title**: a browser's search finds the
  record by it as by the primary's ([[plugins#rehuco-dock]], #756).
- **Resolution is permissive.** Normally exactly one item is flagged. If **none** is, the
  **first item** is primary; if **several** are, the **first** flagged one wins. Neither should
  happen — `.rehu` is not hand-written — but the reader tolerates it rather than erroring.
- **The top entry is the primary.** What an editor reads and writes is the list top-first with the flag
  stripped; a write puts `primary: true` on the first entry alone, and `title` / `publisher` / `url` are that
  entry's own values, empty or not. The permissive rule above still governs reading a file.
- **A scrape fills the primary's missing URL** — with or without a publisher — and never adds a URL a source
  already has (compared after trimming); any other new URL is appended below.
- **`site_id` is optional**: the store's own id for the item ([[assets#site-id]]). A scrape that reports one writes it
  on the source its URL lands on, only when that source names none; the cards do not show it and keep it on edit.
- **A repeated URL is a duplicate, and is only ever shown.** The 2nd, 3rd, … row carrying the same non-empty
  URL is flagged for the editor; nothing is deleted, merged or reordered automatically, a file holding
  duplicates opens clean, and a save writes what is there. An empty URL is never a duplicate.
- **The Main Editor edits the sources as cards** — one per source, holding `Title`, `URL` and `Publisher`
  line edits; the top card is the primary (nothing on the card marks it: moving a card must not make another look
  changed). `[+]` (on the Title row) inserts a card after it and `[x]` (on the Publisher row) deletes it; a card is
  moved by its grip or Ctrl+arrows, and the grip is hidden while there is a single source. Every source shows, always. A
  card whose trimmed URL a card above already has is tinted pink and stays until the user deletes it. An empty title, or
  a non-empty URL that is not `http(s)`, is flagged in the warning color with a tooltip and is **never refused**; a card
  may be started from its URL. A link dropped on a URL edit replaces its text. Editing merges into the source (keys the
  card does not show are kept; an emptied edit deletes its key).
- **`authors` are not part of a source** — one shared list serves the resource. The same course
  under a slightly different name elsewhere is still the same course; a *different* author set
  means it is probably a *different* tutorial, not another source of this one.
- **Legacy import** — a scalar `title` / `publisher` / `url` becomes a single `sources` entry,
  marked `primary: true`.

Collections and learning paths are **membership lists** (settled — distinct from the Collection
*type*, below). tc4's scalar `collection` + `collection_index` become a list, since a resource
may belong to several series, each with its own order and optional link:

```yaml
collections:
  - { title: "CollectionA", index: 1, url: "xxx" }
  - { title: "CollectionB", index: 10 }
```

- Each entry is `{ title, index, url? }`. `title` is the series name (it matches a
  `type: Collection` record's `title`); `index` is the position within that series. **Publisher-defined.**
- `url` is a **cached copy** of the series' own page, not authored here: the page belongs to the
  collection, which owns it once rather than once per member ([[plugins#grouping-entities]]). It is carried
  through untouched and gets **no editor cell** — the same child-caches-what-the-entity-owns rule the
  membership entries themselves follow. It never arrives from a `.tc`, which has no such field.
- **Duplicate `(title, index)` pairs are legal**, and entries sharing an `index` order
  **alphabetically by title**. `index` is a position, not a key: nothing enforces uniqueness, because
  the only writer that could is the entity, and it does not exist yet.
- **Renumbering every member of a collection** — dragging one into a new position and rewriting the
  rest — is an entity-era, multi-file operation ([[plugins#grouping-entities]]), not something a
  single document's editor can do.
- **`learning_paths`** use the `{ title, index }` shape and render apart from the tag fields (a plain
  tag can't carry an order), but they are **owned**, which collections are not — see
  [[field-schema#learning-path-ownership]] for the storage that expresses it.
- **Legacy import** — scalar `collection` + `collection_index` become one entry; the flat
  `learning_paths` names become owned entries under the importing identity, each with **`index: 0`**.
  tc4's list order was list order, never a curated position, so numbering them 1, 2, 3 … would mint an
  authority the source never had — the same reason absent scalars are omitted rather than defaulted
  ([[field-schema#deferred-items]]). All-zero plus the alphabetical tie-break above reads as *no order
  chosen yet*, which is the truth.

Only the **Collection *type*** stays deferred — which fields a `type: Collection` record
shows/edits, and whether it carries a recomputed member-stats cache ([[field-schema#resource-types]],
[[field-schema#deferred-items]]). The
membership *fields* above are settled.

Collections and learning paths (with authors) later gain optional **entity documents** — discovered vs. genuine,
entity-as-authority, materialize-on-description — as grouping-entity plugins ([[plugins#grouping-entities]]); the
membership fields above are the reference mechanism that design builds on and are unchanged on disk by it.

### §17.2.4 Learning-path ownership: owned, subscribed, public

[[[field-schema#learning-path-ownership]]]

- [#188: feat: import learning paths as owned entries — index 0, no visibility, minted ref](https://github.com/borco/rehuco/issues/188)
- [#189: fix: surface collections and learning paths — stop calling a v1 field a future one](https://github.com/borco/rehuco/issues/189)
- [#235: feat: memberships table editor — collections and learning paths](https://github.com/borco/rehuco/issues/235)

A collection is publisher-defined and belongs to nobody, so its entries sit inline in the plugin block.
A **learning path is somebody's** — one person curates its order — so its entries live in the block's
`users` map ([[field-schema#per-user-shared]]) and ownership is expressed by **where the entry sits and
what it carries**, with no `owner` field and no `visibility` flag:

```json
"users": {
  "public": { "learning_paths": [ { "title": "Sculpting Fundamentals", "index": 3, "ref": 1 } ] },
  "admin":  { "learning_paths": [ { "ref": 1 },
                                  { "title": "My Sculpting Order", "index": 7, "ref": 2 } ] },
  "foo":    { "learning_paths": [ { "ref": 1 }, { "ref": 2 } ] }
}
```

- **A full entry (`title`, `index`, `ref`) is an owned path.** Whoever holds it owns it — ownership is
  structural, so there is nothing to record at creation and nothing a later migration would have to guess.
- **A bare `{ ref }` is a subscription** to the owned entry carrying that `ref` in the same file. A
  subscriber has no title and no index of their own: a differently-named path is nobody's idea of a
  feature, and a different order means *a different path*, which they are free to own. So an owner's fix
  reaches every subscriber with no work, and one resource can sit at different positions in several paths
  by belonging to several.
- **`ref` is a file-scoped slot** — a small integer, unique across every block in that file, minted when
  a path is created. Deliberately not a UUID and never compared across files: it exists so a subscription
  survives its owner retitling the path, which linking by name could not.
- **`public` is a reserved scope**, not a user. Publishing **copies** a full entry into it; the original
  is untouched, so there is no un-publish — only deleting the public copy, which leaves every private one
  standing. A public path is visible to everyone without subscribing; subscription is for *other users'*
  paths.
- **An unresolvable `ref` is ignored** on read and dropped on the next save — a subscription whose target
  is gone is nothing, and must not render blank or raise.
- **An owner deleting a path that others subscribe to reparents it to the `unknown` identity** rather
  than stranding them, which leaves it ownerless and so maintainable only by the admin. With no
  subscribers it simply goes. (`unknown` is a configurable setting rather than a reserved name, so an
  install that points it at a real person inherits such paths — the same quirk imports already have.)
- **The document editor has no global rename.** Editing an owned entry's title renames the path **in this
  file**; other files keep the old name until the catalog can update them ([[plugins#grouping-entities]]).
  The cell is editable and says so, rather than being disabled for a limit that is temporary and usually
  irrelevant — most paths have one owner and one file's worth of members.

**Ordering is the entity's, cached on the members.** The per-member `index` is the pre-entity form of the
ordered item list a materialized learning path will own ([[plugins#grouping-entities]]); when one exists,
the members keep their copies *"not for authority but for self-description"*, so nothing here is undone by
that arrival.

### §17.2.5 The `online` flag and local backup

[[[field-schema#online-flag]]]

`online` means **the original source is still available online** — not "this is an online-only
resource" (the ambiguity [[data-model#rehu-format]] warns against). The driving case: many Udemy-style courses are
kept as just a `.rehu` with screenshots plus a pointer to the source (the primary listing's
`url`); the point of the flag is that the course can still be reached at that source.

It is **independent of whether the content is stored locally.** A resource can be
online-and-backed-up, online-but-screenshots-only (no local content), or offline-but-archived.
Local presence is read from `current_size` / `complete`, not from `online`. The tc4 name
**`online` is kept** — with the meaning documented here there is no competing "online-only"
sense to disambiguate against, so the finer `source_online` / `available_online` rename is not
worth it.

### §17.2.6 Record timestamps

[[[field-schema#record-timestamps]]]

`created` and `updated` are **new** full datetime values (not the partial-precision `released`, which
is the *content's* publication date): when the `.rehu` record was first written and last
edited. tc4 stored neither; on import they seed from the file's timestamps. Both are stored as
second-precision UTC ISO-8601 (`2026-01-15T09:30:00Z` — the example files' format).

`created` is stamped by the **save that first writes the record's file** — a document born in the app,
or mapped from a `.tc` that has no `.rehu` yet, has never been written until then. A value already
there is never overwritten (import seeds it from the `.tc`'s mtime), and a `.rehu` that simply carries
none keeps none: stamping on a later re-save would claim the record was created at that moment.

`updated` refreshes when a **save actually changes the record**: the save compares the canonical serialization of
its **metadata** — everything but the plugin blocks' per-user `users` maps — with the file it replaces, and stamps
the save's own UTC time only when they differ ([[nodes#access-seam]]); with no file to compare, as on a first write,
it compares with the load/last-save baseline. A per-user change (a rating, a progress entry, another user's state
merged in) describes one person, not the resource, and never moves it. A save that rewrites an *unchanged* record —
a format-upgrade restamp, a save-as copy, a conflict resolved the file's way that keeps only per-user changes —
leaves it alone, or takes the file's own `updated`: writing is not editing, and "record last edited" must not decay
into "record last written". A save whose details differ from the file's is an edit, even one restoring the values
the record was opened with. They are shared record state (a synced edit carries its refreshed `updated` with it),
and relate to the `resource_version` / timestamp markers used for staleness detection and sync
([[data-model#scan-and-staleness]]).

Once the `versions` list lands in the schema ([[sync#overview]] — v1 carries no versions yet), both become
**derivable**: `created` = the creation entry's date (index 0, which compaction never touches,
[[sync#overview]]) and `updated` = the latest entry's date. A later format version may then drop the stored
fields in favor of the derived values — [[data-model#schema-version]] makes that migration safe.

### §17.2.7 Boolean flags

[[[field-schema#boolean-flags]]]

For v1 the tc4 boolean flags stay **individual booleans**, as in tc4 — `complete`, `online`
([[field-schema#online-flag]]), `viewed`, `todo`, `keep` — plus a new `favorite`. Import is 1:1 (each tc4 bool maps
to the same-named bool); `favorite`, absent from tc4, defaults to `false`.

- **`favorite` is kept separate**, not lumped with the rest: it carries different semantics (it
  can drive behavior beyond a display flag) and its control may sit in a different place in the
  UI.
- **Scope.** `complete` and `online` are shared/objective; `viewed`, `todo`, `keep`, `favorite`
  are **per-user** ([[field-schema#per-user-shared]]) — stored under the block's `users` map, keyed by username
  (block layout v1, [[field-schema#per-user-shared]]). Per-user is a *storage* question, and orthogonal to
  which types have the field: `viewed` and `todo` are per-user **and** Tutorial-only
  ([[field-schema#resource-types]]), while `keep` and `favorite` are per-user on both types.
- **Which types.** `complete`, `online`, `keep` and `favorite` are on Tutorial and ReferenceImages;
  `viewed` and `todo` are Tutorial-only. `complete` reads as *has all its parts* — every video, or every
  image — so it is not a progress flag despite sitting near two.
- **`viewed` means fully watched, at two scales.** On a video file it is recorded as the file plays
  ([[field-schema#watch-progress]]); on the tutorial it is the user's own call — a tutorial can be `viewed` with some
  files never opened, because the ones that mattered were. One word, one meaning; a setting checks the tutorial's flag
  when its last file becomes viewed, but nothing else ever computes it from its files'.
- **Deferred: a `default_tags` toggle set.** Folding the fixed-vocabulary bools
  (`complete`/`online`/`viewed`/`todo`/`keep`) into one list rendered as UI toggles, with a
  vocabulary from `.rehuco` or defaults, was considered and **deferred** ([[field-schema#deferred-items]]): its payoff
  needs the plugin/config system, and [[data-model#schema-version]]'s per-block versioning makes the bool-to-list
  migration safe to do in a later revision. `favorite` would stay separate regardless. `rating`
  never folds in (it is an integer, not a toggle).

### §17.2.8 Author entries: plain name or `{name, url}` record

[[[field-schema#authors]]]

- [#92: feat: tolerant authors entries — string or {name, url} record](https://github.com/borco/rehuco/issues/92)
- [#95: feat: authors viewer links (url, tooltip, status tip) + comma-editor lossless guard](https://github.com/borco/rehuco/issues/95)
- [#97: feat: record-list editor machinery + simple/advanced authors editor](https://github.com/borco/rehuco/issues/97)

`authors` entries are tolerantly **string-or-record**: a plain string is the common case, and an entry that carries an
author-page URL is a `{ "name": …, "url": … }` record instead. Decided with
[[daz3d-personal-database#authors-urls]] — the URL is useful well before any Daz3D work lands.

- **Canonical minimal form.** The record form is written only when there is a URL to carry; a record reduced to a bare
  name is written back as a plain string, so "are all entries simple?" stays a trivial test.
- **Editing follows a lossless-round-trip rule.** The comma-separated single-line editor is available **iff** every
  entry survives a round-trip through it (all plain strings, none containing a comma); otherwise only the record-list
  editor is, and the mode never switches on its own. A name containing a comma (`Foo Bar, Jr.`) is expressible only as
  a record entry — an accepted limitation of the comma delimiter, not of the format. Both modes ship (#97): the
  editor row's misc-column toggle picks between them, the choice is remembered per resource, and a value the comma
  line cannot represent is shown as rows *without* rewriting that choice — so it returns to the comma line the moment
  the value can be shown there again. While that holds the toggle is disabled and says why, which is what the
  view-only lock indicator #95 put in that column was standing in for.
- **A row writes back into the entry it was built from**, changing only the field it owns, so a key beyond `name` and
  `url` — a later schema version's addition — survives an edit to the name beside it. Reconstructing the entry from
  the two cells would drop it on an entry nobody meant to touch, which is an *invisible* loss; an extra key is an
  unknown field, not a coercion failure, so it does not lock the document either ([[data-model#schema-version]]).
- **Validation splits by side.** The editor flags an empty name and a URL that does not parse strictly as
  http/https, and never refuses either. A row added in the editor can be started from its URL; until it has a name it
  stays on screen, flagged, and is left out of the value, and it is dropped only when it is left with both cells
  empty. The viewer is the safety boundary for what it reads ([[data-model#write-integrity]]): names are HTML-escaped
  before rich-text display (HTML is never *interpreted*, so no character is banned from a name), and the trailing
  `(url)` link renders only for a valid http/https value — anything else displays as if no URL were present. The URL
  shows as a tooltip and a status-bar message on hover, and opens in the external browser on click.
- **No aliases in documents.** An alias set is catalog-level identity, deferred to a future metadata-only
  **author record** type on the Collection precedent ([[field-schema#resource-types]],
  [[daz3d-personal-database#authors-urls]]); per-document URLs fold into it then. Each author name is itself a
  `filter://` link that filters the Root Catalog's current browser on it ([[plugins#filter-urls]], #398).

## §17.3 Duration and size model

[[[field-schema#duration-size]]]

Two orthogonal axes govern both duration and size — **how the value is known** (measured by
scanning files vs claimed by a publisher) and **what it covers** (the complete resource vs
what is still on disk). The second axis exists because the original tracking method was to
**delete files as they were watched**, so "what's left on disk" shrinks over time.

| | measured (scan) | claimed (web) |
| --- | --- | --- |
| **original** (complete resource) | `original_duration`, `original_size` | `advertised_duration` |
| **current** (files still on disk) | `current_duration`, `current_size` | — *(nobody advertises a remaining amount)* |

Fields, and the purpose each serves:

- `original_duration` — measured total of the complete download. Denominator for progress.
- `current_duration` — measured total of files still present; shrinks as watched files are
  deleted. `current_duration ÷ original_duration` ⇒ "how much is left."
- `advertised_duration` — the coarse web claim, kept to verify the download was complete
  (`original_duration` vs `advertised_duration` ⇒ "did I get everything").
- `original_size` — disk footprint when complete. The reference for judging whether an
  alternative source is better or worse: same content across archive schemes stays in the
  same ballpark, so 200 MB stored vs a 500 MB–1 GB candidate reads clearly as higher quality.
- `current_size` — disk currently used by this copy.

There is **no `advertised_size`** on a tutorial or a reference-image pack: sites publish duration, not tutorial size. The
`asset` block has one, because stores do publish a download size ([[assets#block]]). The comparison
against an alternative source is done at decision time against `original_size`; the candidate's
size is never stored.

`current_*` describes **this physical copy**, not a person — distinct from the future per-user
`progress` ([[data-model#rehu-format]]). The delete-to-track-progress method does not generalize to a shared
library, where remaining-on-disk (per copy) and watch-progress (per user) are two different things; the
schema keeps room for a separate `progress` so recording "watched" never again requires
deleting files.

`duration` does not apply to **ReferenceImages** — for that type it is an unknown field, not a
blank one, so it is simply not declared (which is what should have hidden the leaked value in
tc4's shared viewer). The leaked `720` is **not** reinterpreted as an image count: on import of
a reference-images `.tc` the old `duration` is dropped and `current_count` is left **empty**,
to be filled later by scanning ([[field-schema#deferred-items]]) rather than by guessing it was ever an image count.

### §17.3.1 Canonical unit and the millisecond-leak history

[[[field-schema#ms-leak-history]]]

- **Duration is stored as integer seconds.** At tutorial scale (minutes to hundreds of hours)
  sub-second precision is meaningless; milliseconds buy nothing and caused the historical bug.
- **The old bug was ms-vs-seconds, not a `×60` error.** MediaInfo reports track durations in
  **milliseconds**; a single `round(ms / 1000)` is the only conversion to seconds. A build
  that omitted it stored milliseconds — a 1000× inflation — so a legacy catalog can hold a
  **mix** of seconds and stray milliseconds with no marker. Compounding it, precision was lost
  by reconstructing the stored number from the coarse display string.
- **Two rules prevent recurrence:** (a) when scanning, sum in native precision and round to
  seconds **once at the end**, never per file; (b) the formatted string is **output only** —
  editing edits the underlying seconds; the stored number is never re-derived from the display.
- **Legacy `.tc` durations are untrusted.** On import, map the single `duration` into the
  `original_duration` slot (what tc4 displayed) and treat it as advisory until a real scan
  overwrites it. No "if it looks too big, divide by 1000" heuristic — that would corrupt
  genuinely long collections. **That scan exists since
  [#224](https://github.com/borco/rehuco/issues/224)**, as a compute/apply row on each measured
  duration — so an imported value stays advisory only until someone presses it, and is replaced by an
  explicit click rather than silently on open.

### §17.3.2 Human-readable duration format

[[[field-schema#duration-format]]]

Carried over verbatim from tc4 (it already matches the desired behavior), with one revision
(#101): `d` itself is `int | None` now, `None` meaning unmeasured/absent rather than a fabricated
`0` ([[field-schema#deferred-items]]). For a value `d` in seconds:

```text
if d is None:    render ""           # unmeasured -- not "0s"
if d == 0:       render "0s"         # a genuine zero renders honestly
h = d // 3600 ;  m = (d % 3600) // 60 ;  s = d % 60
parts = []
if h:            parts += "{h}h"
if m:            parts += "{m}m"
if s and h == 0: parts += "{s}s"     # seconds are noise once hours are present
render " ".join(parts)
```

- `2h 15m`, `2h` (minutes zero), `45m`, `45m 30s`, `30s`, `0s`.
- Hours are **never** rolled into days — large values read as `123h 45m`, not a time of day.

Size renders base-1000 (macOS-Finder style) with two decimals, e.g. `1.50 GB`; `None`
(unmeasured/absent) renders empty, a genuine `0` renders honestly (#101).

### §17.3.3 Per-user watch progress

[[[field-schema#watch-progress]]]

- [#316: feat: per-user watch progress — block data, immediate non-dirtying writes, per-file durations from the Measure, file and folder % in the Files sub-dock](https://github.com/borco/rehuco/issues/316)
- [#405: docs: spec root caching, borrowing UI, and per-file watch progress](https://github.com/borco/rehuco/issues/405)
- [#794: feat(core): last_watched per user in the .rehuser, indexed in the .rehudb](https://github.com/borco/rehuco/issues/794)

The per-user `progress` [[field-schema#duration-size]] keeps room for, made concrete. Progress is **per video file**,
stored in the tutorial block's `users` map ([[field-schema#per-user-shared]]) beside the measured, shared lengths it is
read against:

```json
"tutorial": {
  "videos": { "01 Basics/03 Brushes.mp4": { "duration": 640.0, "width": 1920, "height": 1080 } },
  "users": { "admin": {
    "viewed": false,
    "last_video": "01 Basics/03 Brushes.mp4",
    "last_watched": "2026-12-25T18:30:00Z",
    "progress": {
      "01 Basics/03 Brushes.mp4": { "position": 512.3, "duration": 640.0, "size": 183500800, "viewed": true }
    }
  } }
}
```

- **Two independent facts per file.** `position` is where playback last stopped — the resume point, and nothing more.
  `viewed` means *watched to the end at least once* — the same word, and the same meaning, as the tutorial's own
  `viewed`. Neither drives the other: a rewatch moves `position` and leaves `viewed` alone, so reviewing a finished
  video still resumes where the review stopped. Reaching the end — scrubbed there or not, within a second of the
  file's length, since a player stops a frame or two short — sets `viewed` **when a setting says so** (on by default);
  `viewed` is also a checkbox, so the user can set or clear it by hand. The common path needs no hands; the setting and
  the checkbox are the flexibility.
- **`last_video` is the video the player was last playing**, a key like the ones above, per user. Only the in-app
  player's own writes set it -- ticking *Viewed* by hand does not -- in the same write as the position, so the player
  opens on it ([[plugins#in-app-player]]). A video renamed or forgotten leaves it naming nothing, which reads as no
  last video: the player opens on the first.
- **`last_watched` is when the user last watched the tutorial** (#794), per user, in UTC to the second as the record's own
  stamps are ([[field-schema#record-timestamps]]). A player's write sets it, the agent's or the web's, in the same write
  as the position; ticking *Viewed* by hand does not. A tutorial without it reads as never watched, and
  nothing fills it in for one watched before it existed. Where two copies of a user's state are merged, the newest wins
  ([[sync#compare-and-swap]]). The `.rehudb` indexes it per user ([[data-model#cache-schema]]), so the tutorials a user
  watched last, which the web home page lists ([[nodes#web-pages]]), are one query.
- **The tutorial's `viewed` is the user's verdict** ([[field-schema#boolean-flags]]) that the tutorial is fully
  watched, which can be true with some files never opened, because the ones that mattered were. Setting it changes
  none of the files' flags. A **second setting** (on by default) checks it automatically **at the moment its last
  file becomes `viewed`** — every file on disk, and every missing file with an entry. It acts on that change only,
  never as a standing rule: a tutorial unchecked by hand while all its files are viewed stays unchecked, and
  unchecking a file never unchecks the tutorial.
- **Keys are paths relative to the record**, posix separators, so moving a resource as a whole keeps every key. For a
  directory-scoped `info.rehu` the key is the path under its directory. A **standalone `<stem>.rehu`** describes one
  single media file ([[data-model#single-file]]) — a tutorial of several files is a folder with its own `info.rehu`
  — and keys it by its name **with the stem removed**: `foo.rehu` describing `foo.mp4` keys it as `.mp4`, so renaming
  the stem ([[plugins#tutorial-plugin]]'s path row) keeps it too. The same rule keys `videos`.
- **A file that is gone keeps its entry.** An entry whose file is not on disk — or a note or favorite,
  [[field-schema#video-notes]] — is shown as *missing* — derived when listing, never stored — and still counts in
  every total below. Archival removes videos on purpose
  ([[borrowing#scheduled-archival]]), and the legacy habit was to delete videos as they were watched
  ([[field-schema#duration-size]]); erasing their progress would erase exactly the history worth keeping. The agent
  lists missing entries and offers to **forget** one by hand; nothing forgets one automatically.
- **A renamed file takes its entry with it.** When a keyed file is missing and one with no per-user data at all
  (no entry, note or favorite, [[field-schema#video-notes]]) is on disk anywhere in the resource — a renamed folder
  moves every file in it — the strongest evidence available decides, among the candidates whose size equals the one
  the entry recorded:
  1. The missing file has a hash recorded in its `.checksum` ([[data-model#checksums]]) — the candidates are hashed,
     and only **exactly one** equal hash moves the entry; a candidate that cannot be read leaves it undecided. No
     setting is involved, and equal sizes are told apart here.
  2. No usable hash — the record is absent, broken, or never covered that file — and **exactly one** candidate has the
     same size (and the same duration within a second, when both are known): the entry moves. This rung sits behind a
     setting, *match renamed files by size when no checksum is recorded*, on by default, for a reader who will not
     trust size alone.
  3. Anything else — two candidates, no candidate, the setting off, an entry with no recorded size, one candidate
     matched by two missing files — moves nothing; the entry stays missing for the user to reattach or forget.

  Only the listing user's data moves, as stored — the entry, and the video's note, favorite and size with it
  ([[field-schema#video-notes]]); `videos` is the Measure's to rebuild.
- **Why a progress entry records the file's size.** Rename detection needs the missing file's size, and once the
  file is gone nothing else holds it — `.checksum` records hashes, not sizes, and a Measure drops a deleted video
  from `videos`. The player's write stats the file into its entry, keeping the old value when the file cannot be
  read. The size also narrows which candidates are hashed: without it the hash rung would read every unwatched video
  at each listing, in a tutorial whose watched files are routinely deleted.
- **Totals are duration-weighted and derived, never stored.** A file counts its full duration once `viewed`, and its
  `position` otherwise; a folder and the resource sum their files recursively. Watching 90 of a folder's 100 minutes
  reads *90 min / 90% watched / 10 min left*. A `viewed` file counts its full length even while a rewatch has its
  `position` at 20%. Lengths come from `videos`; a played file's own entry supplies its length when `videos` lacks it.
- **Why a progress entry repeats the length `videos` already holds.** A video's length is the same for every user, so
  `videos` is its home and **wins whenever both exist**; the entry's `duration` is the length the player saw, kept as
  a fallback for the cases where `videos` cannot answer:
  - **The file was never measured.** `videos` is filled by the duration Measure, an explicit action, so most tutorials
    start without it. The player learns the length the moment it opens the file; without its own copy, a video just
    watched in an unmeasured tutorial could show no percentage until someone measured it.
  - **`videos` cannot be written where progress is.** A progress write touches the user's own state only — the
    sidecar, [[data-model#single-file]] — which is written wherever the user watches: on a borrowed copy, while the
    source is offline (as a queued save, [[sync#apply-payload]]), on the retained copy of a source that can never be
    written. `videos` is shared resource metadata in the record, written under its lock and only while the file is
    reachable. Recording the length into `videos` from the player would fail in exactly the
    places watching happens away from the source. Being the Measure's alone, it is never a save's edit: a save keeps
    the file's map and never conflicts over it ([[sync#compare-and-swap]]).
  - **A missing file's length outlives the file.** A Measure that rebuilds `videos` from disk drops a deleted video;
    its progress entry still carries the length, so the folder totals above keep counting it.

  Dropping the copy was considered: it would need the Measure to keep entries for vanished files, and would leave
  played videos blank until measured. A few bytes per played file was judged cheaper than either.
- **Recorded by rehuco's own players only** — the agent's player dock, whichever engine decodes for it (Qt Multimedia
  or the user's libvlc, #319), and the web UI ([[plugins#tutorial-plugin]]). A file opened in another player is not
  tracked; the agent edits progress by hand for that case.
- **Writes never bump `updated`** ([[field-schema#record-timestamps]]): that stamp describes the resource, not one
  person's viewing.
- **Neither a progress write nor a Measure is an edit.** Progress is the user's own state, written to their sidecar the
  moment it is recorded; the lengths of a Measure -- the main editor's duration Compute, which probes every video once
  and fills the total as an ordinary edit -- are written into the record the moment it finishes, under the record's
  lock, again without stamping `updated`. A player records the file's own length with its progress, so a video is
  known by being measured or by being played. An open document takes both in without a reload and without becoming dirty:
  its unsaved edits, its dirty flag and its form are left alone, and the next save is based on what was written.
  Nothing here asks the user to save, because progress is written when the record is not open at all — on the web, or
  by another node. Where a write cannot land — no file, a lock, an unreadable sidecar of the user's own, a share that
  does not answer — what was recorded is kept for the session and the document's banner says it is not being saved.
- **A source that can never be written** — a CD/DVD, a read-only share — records progress on its retained copy
  ([[mounts-and-storage#durable-retention]]), which is writable for per-user data only.
- **Sync.** Every connected node holding the resource — the owner and each borrower — gets a change immediately; a
  node that was off pushes its own changes and pulls what it missed when it comes back. Its changes are delayed, not
  lost, while it is off. The merge rules are [[sync#overview]]'s.

### §17.3.4 Per-user video notes and favorites

[[[field-schema#video-notes]]]

- [#571: feat(core): per-user video notes and favorites — notes, video_notes, video_favorites in the sidecar, record_notes, rename and Forget follow](https://github.com/borco/rehuco/issues/571)

The notes and timestamps Follow mode has always named ([[plugins#tutorial-plugin]], [[data-model#single-file]],
[[sync#compare-and-swap]]), made concrete. Four more per-user keys beside `progress`, in the same `users` map and so
in the same sidecar:

```json
"tutorial": { "users": { "admin": {
  "notes": "Markdown about the whole tutorial",
  "video_notes": {
    "01 Basics/03 Brushes.mp4": "- [12:34](rehuco-video:01%20Basics/03%20Brushes.mp4#t=754) the smudge trick"
  },
  "video_favorites": ["01 Basics/03 Brushes.mp4"],
  "video_sizes": { "01 Basics/03 Brushes.mp4": 183500800 }
} } }
```

- **`notes`** is markdown about the tutorial; **`video_notes`** is markdown per video, keyed exactly as `progress` is
  ([[field-schema#watch-progress]]: a path relative to the record, posix separators, the stem removed for a
  standalone `.rehu`); **`video_favorites`** is the set of keys the user starred. An empty string or an empty list is
  removed, never stored. The tutorial's own `favorite` ([[field-schema#boolean-flags]]) is a different fact, about
  the resource.
- **`video_sizes` is the file's size, kept for the rename detection** and written by the same call that writes a note or
  a favorite: each noted or starred video records the size its file has then, the stored one kept when the file cannot
  be read, and a video left with neither loses it. Why it exists is why a progress entry records its size
  ([[field-schema#watch-progress]]): once the file is gone nothing else holds it, and a video noted but never played has
  no progress entry to hold it.
- **There is no timestamp schema.** A timestamp is a line of a video's notes that carries a time: a link of the form
  `rehuco-video:<url-encoded key>#t=<seconds>`, which the agent's notes views turn into a seek of the player
  ([[plugins#video-notes-dock]]); without `#t` it loads the video. The full form is used everywhere, so a line pasted
  into the tutorial's notes still works. [[sync#compare-and-swap]]'s "timestamps a union by position" is therefore
  answered by the notes rule: two sets of notes that collide keep both.
- **A renamed file takes its notes and favorite with it**, by the rename detection that moves a progress entry, both
  rungs, on the size its entry or `video_sizes` recorded. Everything a user keeps about one video — entry, note,
  favorite, size — is that video's *data*, and moves together; a file already holding data is never where another's
  lands. **A file that is gone keeps them**, as it keeps its progress: deleting a video once watched and keeping
  its notes is the ordinary workflow, so a missing video is listed, and its notes are shown and editable, as any
  other's; **forget** removes all four together.
- **The search for a renamed file's data** runs when the Files list is listed, at a video's first play, and at the first
  note or favorite written on a video that has no data yet, so a renamed video is found before anything is written
  under its new name. A view that shows a note should have searched before it shows the video's, or what it shows is
  empty and what the user types over it replaces what the search then finds.
- **Writer-owned, like progress.** The rule the code already implies, stated: **a per-user field is either
  editor-owned — shown as a field, staged, dirtying the document, saved by Save — or writer-owned — written the
  moment it is recorded, through the locked merge-write that never stamps `updated`, and never shown as an editor
  field — and never both.** `progress` and `last_video` are writer-owned; so are these four. An open document takes
  a write in without a reload and without becoming dirty, exactly as it takes progress in, and a write that lands while
  a save is out waits for it. So a note is never an edit and never asks for a save, and a field can never be edited
  in one view while another writes it. The asymmetry this leaves — a video's favorite saves at once while the
  tutorial's `favorite`, `rating`, `viewed`, `todo` and `keep` still need Save — is recorded in
  [[appendices.open-questions#still-open]], not solved here.
- **Recorded by rehuco's own views** — the agent's notes dock and overlay, and later the web — through one core
  function, `record_notes`, Qt-free, beside `record_progress`.

## §17.4 Field types

[[[field-schema#field-types]]]

The distinct value types the viewer must handle:

| type | notes |
| --- | --- |
| text | single line |
| text list | comma-joined for display, deduplicated; `authors` (entries may be `{name, url}` records, [[field-schema#authors]]), `advertised_tags`, `extra_tags` |
| url | rendered as an external hyperlink |
| date | **partial precision** — year, year+month, or full date; sorts/compares across mixed precision |
| duration | integer seconds; rendered per [[field-schema#duration-format]] |
| size | integer bytes; rendered base-1000. A record states one only where a store does: an asset's `advertised_size` (#678) |
| rating | integer, may be negative; star-style widget |
| bool | yes/no; `complete` shows a warning color when false |
| multi-choice | fixed value set; `level` ∈ {beginner, intermediate, advanced, any} |
| Markdown | rich text; resolves embedded image paths relative to the file's folder |
| int | plain integer; `collection_index`, `current_count` (which adds a measure/apply row, [[data-model#resource-scoping]]) |
| count claim | a whole number, optionally suffixed `+` (`500`, `500+`); stored as **text**, never coerced to an integer — `advertised_count` |
| optional text | one line a record may leave out; empty is **absent**, never `""`. An asset's versions and its two advertised ranges (text in the notation of [[assets#ranges]], never refused) |
| choice | one of a closed list, or none; an asset's `kind` |
| string map | a table of keys and the values they map to; an asset's `compatibility` (#678) |
| record list | list of small records; `sources`, `collections`, `learning_paths` ([[field-schema#sources]]) |

**Line endings in `description` are normalized on read, stored verbatim on write.** The `description` getter returns
LF-only text regardless of the writing platform's convention — CRLF, a bare CR, or already-LF all read as `\n` — so
editing reads identically no matter which OS wrote the file. Like every other read-time coercion
([[data-model#write-integrity]]), it does **not** mutate the backing data: an untouched description keeps its on-disk
line endings until the setter runs, and the setter stores the incoming value as-is. This is a *value* normalization on
one Markdown field, distinct from the key-order and `null`-omission normalization the serializer imposes on the whole
file ([[field-schema#canonical-order]]).

## §17.5 tc4 viewer layout (reference for the v1 view)

[[[field-schema#tc4-viewer-layout]]]

The exact field order, labels, and widgets from tc4's `Viewer.qml`, as the concrete reference
for the v1 rendering. One shared layout served all types (which is why an inapplicable field
could leak); rehuco instead shows only the fields a type declares.

Field order, in the three groups the layout separates:

- **Header/metadata:** folder-name link → location link → publisher → collection / index
  *(hidden for Collection type or when empty)* → title → authors → released → duration
  *(formatted + Computed/Compute buttons)* → level → homepage *(link)*.
- **State/size:** current size *(formatted + Computed/Compute)* → original size →
  rating *(stars)* → complete *(yes/no, red when false)* → to-do → viewed → keep → online →
  tags → extra tags → learning paths.
- **Description:** Markdown rendered as rich text.

## §17.6 Deferred / open items

[[[field-schema#deferred-items]]]

- [#100: feat: optional scalars read as None — absent is not 0 (core)](https://github.com/borco/rehuco/issues/100)
- [#101: feat: None-aware widgets and display for optional scalars (agent)](https://github.com/borco/rehuco/issues/101)

- **Common/plugin boundary — settled (#195)** — the [[field-schema#field-mapping]] tiers (common core / resource fields
  / per-type) were a first cut until the field toolkit and plugin blocks ([[plugins#overview]]) landed; they are now
  the declarations themselves, each plugin naming its own fields and the core naming the common ones
  ([[field-schema#resource-types]]). The generic editor still does not depend on it — an undeclared key falls back
  ([[plugins#fallback-editor]]), which is what lets the boundary move without losing a value.
- **Collection *type* — designed** ([[field-schema#resource-types]], [[plugins#grouping-entities]]): the common core
  plus `urls`, placed above its members or in the collections' home, edited from the Tag Browser
  ([[plugins#tag-browser]]). Still deferred: whether it re-gains a **recomputed** member-stats cache.
- **Creator entity — designed** ([[plugins#grouping-entities]]): one `creator` type for authors and publishers, with
  `author`/`publisher` flags and `urls`, browsed and edited in the Tag Browser ([[plugins#tag-browser]]). Documents
  keep referencing creators by credited name, matched by folded name; a per-document `{name, url}` author entry
  ([[field-schema#authors]]) stays where it is. Still deferred: **aliases**
  ([[daz3d-personal-database#authors-urls]]) and references by id.
- **Optional scalars read as `None` — done (#100 core, #101 display)** — absent is not `0`: the measured/claimed
  numerics (`original_size` / `current_size`, the three durations, `current_count`), `rating` (it may be negative, so
  `0` is a real rating and unrated must be `None`), and `released` read as `None` when absent; strings, lists, and the
  boolean flags keep their coercion defaults. Absent-on-disk ↔ `None`-in-code: JSON `null` is accepted on read but
  never written — setting `None` omits the key (the fixtures' `images_count: null`, renamed to `current_count` by the
  block chain's v4 step, normalizes away on save). Display
  follows: `None` renders empty, so a genuine `0` renders honestly (revises [[field-schema#duration-format]]'s old
  "`0` renders empty" rule).
- **Membership by identity** — `collections[].title` links to a series by name today; move to
  resource identity ([[data-model#stable-identity]]) once UUIDs are minted.
- **Per-user storage — resolved** ([[field-schema#per-user-shared]]): per-user keys nest under the plugin block's
  `users` map from block layout v1. Still open here: the catalog-cache-era **mass-rename** job (old username → new,
  across every file naming the user — the same job family as the library-wide value rename, [[sync#value-rename]]) and
  where a **public** learning path lives (below).
- **Learning-path visibility storage — resolved** ([[field-schema#learning-path-ownership]]): a public path
  is a **copy** into the reserved `public` scope, leaving the owner's entry untouched, so there is no
  un-publish and no question of where an un-shared path lands. Ownership is structural (who holds the full
  entry) rather than a recorded field. Still open around it: whether **publishing also mints the entity
  document** ([[plugins#grouping-entities]]'s materialize-at-publication sketch) or only copies the entry —
  two acts that want one sentence; and how two users' same-titled paths reconcile when one is published.
- **Identity collapse on an in-app `.tc` open — undecided.** It files per-user state under `unknown` while the
  viewer shows the *current* identity, so a freshly converted resource shows none of its imported learning paths
  (or its rating) until the two usernames are set to the same value — which is explicitly supported. If
  that is the intended migration flow it should be said here; if it is not, "subscribe to the `unknown`
  identity's entries" becomes a third remedy alongside the mass-rename job (#108).
- **`default_tags` consolidation — deferred** ([[field-schema#boolean-flags]]) — a later revision may fold the
  fixed-vocabulary bools (`complete`/`online`/`viewed`/`todo`/`keep`) into one toggle-set list
  with a vocabulary from `.rehuco` (scope, labels/icons), migrated via a plugin-block
  `format_version` bump ([[data-model#schema-version]]). `favorite` stays separate. v1 keeps individual bools.
- **The image count on import — resolved (#198)** — a reference-images `.tc` imports with **neither** count
  written (the old `duration` is not assumed to be one). `current_count` is filled by counting the pack's
  content images, archived and loose ([[data-model#resource-scoping]]), on an explicit action that fills a label
  beside the stored value rather than overwriting it: a stored count disagreeing with the pack is evidence of a
  refreshed pack, not a stale number to correct silently. `advertised_count` is hand-entered — nothing measures a claim.
- **Size on disk — resolved ([#223](https://github.com/borco/rehuco/issues/223),
  [#232](https://github.com/borco/rehuco/issues/232))** — `original_size` and
  `current_size` are measured over the shared content-file set
  ([[data-model#resource-scoping]]) and the shared exclusion list
  ([#226](https://github.com/borco/rehuco/issues/226)), so a file counted by the size scan can never be
  skipped by the checksums. Both rows run the **same** scan — *when* you press one is the whole difference
  — so they are **one field with one Measure and one measured readout**, and a copy button per row: one
  walk of the tree, two acceptances, each still explicit and separate (#232). It means
  `original_size`'s copy on a partly-deleted resource replaces the denominator of "how
  much is left" with the remainder. That is accepted rather than guarded: two independent rows are what
  let a re-downloaded resource have its original refreshed on purpose, and the alternative (tc4's rule,
  where only `current_size` computes and seeds `original_size` when empty) cannot express it. Still no
  `advertised_size` ([[field-schema#duration-size]]) — nothing publishes one.
- **Duration on disk — resolved ([#224](https://github.com/borco/rehuco/issues/224),
  [#233](https://github.com/borco/rehuco/issues/233))** — `original_duration` and `current_duration` are
  measured over the same content-file set and exclusion list the sizes use, so a video the size scan
  counted is a video the duration sums. The same *when you press it* caveat as the sizes applies, and is
  accepted for the same reason — and, as with the sizes, they are **one field with one Measure and one
  measured readout**, and a copy button per row (#233): one reading of the videos, two acceptances, each
  still explicit and separate. This pair is where the merge pays off most, since the scan behind it is the
  slow one — a container header read per video, or a subprocess per video with the external backend.
  `advertised_duration` deliberately keeps **no** row: it is the claim `original_duration` is checked
  against ([[field-schema#duration-size]]), and measuring it would erase the comparison.
  Reading a container is delegated to a **probe backend**, of which two ship, selected by an `engine`
  name the way the Markdown renderer's is
  (the `Videos` settings page is where one is selected, #225): **MediaInfo**, whose
  library is bundled with the app and is therefore the default, and **FFmpeg's ffprobe**, an executable the user
  sets up on the Tools page ([[packaging-deployment#external-tools]]). A backend that cannot run *reports that*
  rather than measuring `0` — a silent zero is indistinguishable from a tutorial holding no video. The recognized video
  extensions are a list, not a constant, defaulting to tc4's set.
- **Measuring runs off the GUI thread — resolved (#223)** — every measure row (both sizes, both
  durations, and the content count) hands its measurement to a worker and is *busy* until it answers, so a
  multi-gigabyte tree on an SMB mount cannot freeze the window and a scan already running cannot be started again or
  half-applied. This is interim ownership: the task queue ([#201](https://github.com/borco/rehuco/issues/201)) and its
  dock ([#202](https://github.com/borco/rehuco/issues/202)) are where these belong, as jobs that can be watched, paused,
  resumed, canceled and reordered alongside the checksum runs ([#204](https://github.com/borco/rehuco/issues/204)) —
  which also supersedes the single app-wide "the disk is busy" flag tc4 carried.
- **`created` / `updated` seeding — resolved** — both seed from the `.tc` file's **mtime** on import (ctime is
  unreliable cross-platform, and tc4 tracked no separate creation history) ([[field-schema#record-timestamps]]).
- **Description image resolution** — confirm sibling-relative path handling matches [[data-model#image-meanings]]'s
  screenshot model.
- **UUID ([[data-model#stable-identity]]) and per-block format version ([[data-model#schema-version]],
  [[plugins#plugin-blocks]])** — the UUID is minted **at creation** (`RehuDocument.new`, #141), not only at import,
  and each block's `format_version` is **stamped where the block is built** (#134); neither is present in a legacy
  `.tc`, so an import mints them like any other new document.
- **Partial-date comparison semantics** — `released` stores ISO-prefix strings (`2025`,
  `2025-03`, `2025-03-08`); lexicographic sorting already orders them sensibly, but what a
  comparison or *filter* means for a partial value (treat it as the interval it covers?) is
  not decided — pin down before filtering lands ([[field-schema#field-types]]).

## §17.7 Example `.rehu` files (validation fixtures)

[[[field-schema#example-files]]]

Concrete `.rehu` documents (JSON, [[data-model#rehu-format]]) that exercise the field set above — usable as
parser/schema validation fixtures.

- A `.rehu` is `format_version` plus a **map of keyed blocks** ([[data-model#rehu-format]]): the **common core** sits in
  the reserved `core` block, and everything a type owns is nested under a **plugin block keyed by `type`** (`tutorial` /
  `reference_images`), each with its own `format_version`
([[data-model#schema-version]], [[plugins#plugin-blocks]]) — **`0` = no plugin yet**, **`1`** = the per-user
`users`-map layout ([[field-schema#per-user-shared]]) — so the
  layout already matches the future plugin structure. A **Collection** has no block yet
  (deferred, [[field-schema#resource-types]]) and carries only common core.
- `core["type"]` **is** the active block's key ([[plugins#plugin-blocks]]), spelled with the plugin's declared main key;
  tc4's `Tutorial` / `ReferenceImages` are aliases that normalize on write ([[plugins#core-vs-plugin]]).
- `sources` is a list; exactly one item carries `primary: true`.
- **Per-user** fields (`rating`, the per-user boolean flags, private `learning_paths`) nest under the plugin block's
  `users` map, keyed by the configured username ([[field-schema#per-user-shared]]); the shared fields stay inline
  beside it.
- The keys appear in **canonical save order** ([[field-schema#canonical-order]]): `core` then the active block lead,
  each led by its own leading keys and otherwise alphabetical; a `None`/absent field is omitted rather than written as
  `null`. Each fixture below was regenerated through a real `save()`, not hand-written.
- Values are illustrative; each example stresses the edge case named in its heading.

### Tutorial — multi-source, multi-collection, split duration, hidden screenshots, year-month date

```json
{
  "format_version": 2,
  "core": {
    "type": "tutorial",
    "id": "550e8400-e29b-41d4-a716-446655440000",
    "created": "2026-01-15T09:30:00Z",
    "updated": "2026-06-20T14:12:00Z",
    "sources": [
      {
        "title": "Intro to Sculpting",
        "publisher": "Example Publisher",
        "url": "https://example.com/intro-sculpting",
        "primary": true
      },
      {
        "title": "Sculpting, Extended Cut",
        "publisher": "Second Platform",
        "url": "https://second.example/sculpting"
      }
    ],
    "advertised_tags": [
      "sculpting",
      "3d",
      "modeling"
    ],
    "authors": [
      "First Author",
      "Second Author"
    ],
    "current_size": 1073741824,
    "description": "# Intro to Sculpting\n\nCovers the basics; see `info01.jpg` for reference.",
    "extra_tags": [
      "rework"
    ],
    "hidden_images": [
      "info03.jpg",
      "info07.jpg"
    ],
    "original_size": 5368709120,
    "released": "2025-03"
  },
  "tutorial": {
    "format_version": 1,
    "advertised_duration": 72000,
    "collections": [
      {
        "title": "Sculpting Series",
        "index": 1,
        "url": "https://example.com/series"
      },
      {
        "title": "Bundle 2025",
        "index": 10
      }
    ],
    "complete": true,
    "current_duration": 18000,
    "level": [
      "intermediate"
    ],
    "online": true,
    "original_duration": 71220,
    "users": {
      "admin": {
        "favorite": true,
        "keep": false,
        "learning_paths": [
          {
            "title": "My Sculpting Path",
            "index": 2,
            "ref": 1
          }
        ],
        "rating": 4,
        "todo": false,
        "viewed": false
      }
    }
  }
}
```

### ReferenceImages — absent counts, no duration, full date, unrated

```json
{
  "format_version": 2,
  "core": {
    "type": "reference_images",
    "id": "6ba7b810-9dad-11d1-80b4-00c04fd430c8",
    "created": "2026-02-01T11:00:00Z",
    "updated": "2026-02-01T11:00:00Z",
    "sources": [
      {
        "title": "Anatomy Reference Pack",
        "publisher": "Example Publisher",
        "url": "https://example.com/anatomy-pack",
        "primary": true
      }
    ],
    "advertised_tags": [
      "reference",
      "anatomy"
    ],
    "authors": [
      "Third Author"
    ],
    "current_size": 2147483648,
    "description": "Anatomy reference images.",
    "extra_tags": [],
    "original_size": 2147483648,
    "released": "2024-11-08"
  },
  "reference_images": {
    "format_version": 1,
    "collections": [],
    "complete": true,
    "online": false,
    "users": {
      "admin": {
        "favorite": false,
        "keep": false,
        "todo": false,
        "viewed": false
      }
    }
  }
}
```

### Collection — common core only, year-only date (provisional)

Field set provisional ([[field-schema#resource-types]]).

```json
{
  "format_version": 2,
  "core": {
    "type": "collection",
    "id": "3f2504e0-4f89-41d3-9a0c-0305e82c3301",
    "created": "2026-01-10T08:00:00Z",
    "updated": "2026-01-10T08:00:00Z",
    "sources": [
      {
        "title": "Sculpting Series",
        "publisher": "Example Publisher",
        "url": "https://example.com/series",
        "primary": true
      }
    ],
    "advertised_tags": [
      "sculpting",
      "series"
    ],
    "authors": [
      "First Author"
    ],
    "description": "The full sculpting series.",
    "extra_tags": [],
    "released": "2025"
  }
}
```

## §17.8 Canonical serialization order

[[[field-schema#canonical-order]]]

A `.rehu` is JSON and JSON objects are unordered, so key order is a property of the **write**, not of the document:
`RehuDocument.__data` carries its keys in whatever order construction and the setters left them, and one canonical
top-to-bottom layout is imposed only at the single boundary that produces a file. Two documents with identical content
therefore serialize to identical bytes regardless of how their keys were built up in memory — a converted `.tc` and a
migrated v1 file included. The §17.7 fixtures are shown in exactly this order; each was regenerated through a real
`save()`. The contract (source of truth `rehuco_core.rehu_serialization` —
`ordered_for_file` / `ordered_block` / `ordered_users_map` — and `RehuDocument.save`):

- **Top level:** `format_version` (it describes the file), then `core`, then the **active** plugin block (the one this
  file's `type` names — the block a reader opening the file by hand looks for first, right after the core it belongs to),
  then every remaining top-level key **alphabetically** — inactive/unknown blocks and any stray key carried verbatim
  ([[plugins#plugin-blocks]]), sorted together rather than each getting a category.
- **Inside `core`:** a short list of **leading keys** — `type`, `id`, `created`, `updated`, `sources`, in that order
  (what a reader looks for first: what it is, which record, when it was made, and — via `sources` — what it is *called*)
  — then every other core key **alphabetically**. The list is deliberately short and needs no maintenance: a core field
  missing from it merely sorts with the rest, never misplaced.
- **Inside the active block:** its own `format_version` leads ([[plugins#plugin-blocks]]), then every other block key
  **alphabetically**. If the block carries a `users` map ([[field-schema#per-user-shared]]) it is ordered one level
  deeper: **usernames alphabetically, and each user's own fields alphabetically**.
- **Inactive/foreign blocks are carried through, never reordered** — a block this build does not own keeps its bytes
  ([[data-model#write-integrity]]); reordering would churn the file to reorganize fields the document cannot interpret.
  Only the active block and `core` are laid out; a retained block that is malformed (not an object) is passed through
  as-is rather than dropped.
- **Formatting:** `indent=2`, `ensure_ascii=False` (non-ASCII is written literally as UTF-8, not `\uXXXX`-escaped), and
  a **trailing newline**.
- **`null` is accepted on read, never written** ([[field-schema#deferred-items]]): JSON `null` reads as `None`/absent,
  but setting a field to `None` **omits the key** rather than writing `null` — so a value that normalizes to `None` on
  load (an absent optional scalar, an emptied `hidden_images`) is simply gone from the next save, and no `.rehu` this
  build writes ever contains `null`. A block made active *mid-session* is normalized on the switch rather than on load,
  so this holds of every block a document writes, not only the one it opened at ([[plugins#plugin-blocks]]).

Which blocks are written at all — the block persistence invariant, an inactive block dropped only once its type was
claimed then abandoned this session — is decided by `RehuDocument` and passed in, so this layer stays a pure function of
the payload ([[plugins#plugin-blocks]]).

## §17.9 Source-inspection docks

[[[field-schema#source-inspection-docks]]]

- [#111: feat: source viewer dock — read-only raw `.rehu` JSON, hidden by default](https://github.com/borco/rehuco/issues/111)

Two read-only inspection docks let a developer (or a curious user) see the serialization boundary directly. Both are
hidden by default, live in the document's own dock shell ([[plugins#dock-shell]]) alongside the viewer/editor surfaces,
and render monospaced, mouse-selectable text.

- **Save Preview** — the document's **live re-serialization**: byte-for-byte what a `save()` would write *now*,
  reflecting unsaved edits and the in-memory format upgrade a just-loaded older file received before any write
  ([[data-model#schema-version]]). It is produced by the **`serialize()` seam** — `RehuDocument.serialize()`, the one
  place a `.rehu`'s bytes are made, applying exactly the canonical order and formatting of [[field-schema#canonical-order]]
  — which `save()` itself also calls (`save()` *is* `serialize()` plus an atomic write), so the preview can never drift
  from what a save produces. The seam deliberately **never checks the lock state and never touches disk**, so even a
  locked or legacy-`.tc` document still previews what its save *would* emit. Two fields lag by design: a save stamps a
  fresh `updated` just before writing, and a first-ever write stamps `created`
  ([[field-schema#record-timestamps]]), so the preview shows the *stored* values, not the yet-to-be-minted stamps.
- **On Disk** — the **verbatim file bytes**, read straight off the document's path, unparsed. For a legacy `.tc`-backed
  document the path is the `.tc` itself, so this shows the original source; a never-saved draft shows a placeholder
  instead of a file.

The two **diverge exactly** on the states worth seeing: an unsaved edit (Save Preview moves, On Disk does not), and a
just-loaded older file the model upgraded in memory but has not written back — which is how the On Disk view surfaced the
v1 → v2 / per-user-map migration during development, a concrete read on [[data-model#write-integrity]]'s
upgrade-on-first-save boundary.

Their **refresh disciplines differ deliberately**, and that difference is the substance of the #152 fix. Save Preview
mirrors the live in-memory document, reacting to every field change — but **only while visible**: a change while hidden
merely flags the preview stale, and the deferred re-serialization runs on show, so a large document is never
re-serialized on every keystroke behind a hidden dock. On Disk watches only the **file-touching seams** — and never value
edits, keeping a large on-disk file off the per-keystroke path entirely.

Which signals *are* those seams is the substance of the #174 fix. Watching the properties that a file-touching operation
happens to move — `dirty`, `path`, `lock_reasons` — is not the same as watching the operation: a property notifies only
on an **actual change**, so reverting a *clean, unlocked* document moves none of them (`dirty` was already false, `path`
and `lock_reasons` reseed to equal values) and the dock kept showing pre-revert bytes — on exactly the out-of-band-edit
workflow Revert exists for. The seam therefore has its own **unconditional** signal, `reloaded`, raised by every
`revert()` and every successful `convert()`; the property subscriptions stay, covering the seams that are *only* a
property move (a save clearing `dirty`, a new save path).
