""".rehu document model: JSON read/write that preserves unknown fields on round-trip.

A ``.rehu`` is ``format_version`` plus a map of **keyed blocks** ([[data-model#rehu-format]]): the
reserved ``core`` block holding the common fields every type shares, and one block per plugin, exactly
one of which is **active** ([[plugins#plugin-blocks]]). The parsed JSON object is kept verbatim as the
source of truth; typed accessors read and write the core block's fields
([[field-schema#resource-types]]) on top of it. Keys the model does not understand -- including every
inactive plugin block -- are never dropped, satisfying the preserve-unknown-fields rule
([[data-model#schema-version]]). Older layouts are upgraded in memory on load by
`rehuco_core.migrations`. Writes go through :func:`borco_core.atomic_write_text` so a crash never yields
a torn file ([[data-model#write-integrity]]).
"""

# the document has a broad surface (common-core accessors, the plugin block model -- identity, versioning,
# and lock reasons alike -- round-trip fidelity); one cohesive module reads better than an arbitrary split,
# so the module-length cap is lifted here rather than fragmenting it.
# pylint: disable=too-many-lines

import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, NamedTuple
from uuid import uuid4

from borco_core import atomic_write_text

from .asset_license import AssetLicense
from .collection_entries import COLLECTIONS_KEY, CollectionEntry, collection_entries, collection_records
from .learning_path_entries import (
    LEARNING_PATHS_KEY,
    LearningPathEntry,
    learning_path_records_by_scope,
    learning_path_ref,
    visible_learning_paths,
)
from .license_terms import (
    LicenseTermsError,
    LicenseTermsSet,
    license_terms_path,
    read_license_terms,
    write_license_terms,
)
from .lock_reasons import IN_TRANSIT_MESSAGE, SAVE_BLOCKING_LOCK_KINDS, LockReason, LockReasonKind
from .migrations import (
    CURRENT_FORMAT_VERSION,
    current_block_version,
    migrate_block_data,
    migrate_rehu_data,
    stamped_version,
)
from .plugins import (
    DEFAULT_CURRENT_USERNAME,
    DEFAULT_PLUGIN_REGISTRY,
    USERS_KEY,
    PluginRegistry,
)
from .record_versions import metadata_text
from .rehu_format import CORE_BLOCK_KEY, FORMAT_VERSION_KEY, LICENSE_TERMS_KEY, RESERVED_KEYS
from .rehu_locks import (
    OPTIONAL_ASSET_SCALAR_KEYS,
    OPTIONAL_INT_BLOCK_KEYS,
    OPTIONAL_INT_CORE_KEYS,
    OPTIONAL_INT_USER_KEYS,
    OPTIONAL_STR_BLOCK_KEYS,
    OPTIONAL_STR_CORE_KEYS,
    OPTIONAL_STR_SOURCE_KEYS,
    asset_kind,
    coerced_str,
    coerced_str_list,
    coerced_str_map,
    invalid_field_reasons,
    is_author_entry,
    newer_block_format_reason,
    optional_int,
    optional_str,
)
from .rehu_parse_limits import (
    excessive_entry_reason,
    excessive_nesting_reason,
    oversized_file_reason,
)
from .rehu_serialization import ordered_for_file
from .user_sidecars import (
    UnreadableSidecar,
    join_user_sidecars,
    joined_text,
    read_user_sidecars,
    sidecar_text,
    slug_or_none,
    split_user_sidecars,
    write_user_sidecars,
)

LOG: Final = logging.getLogger(__name__)

PRIMARY_KEY: Final = "primary"
"""Marker key on the canonical entry in ``sources`` ([[field-schema#sources]])."""

SITE_ID_KEY: Final = "site_id"
"""A ``sources`` entry's optional store id for the item ([[assets#site-id]]): a listing id or a SKU, the match key a
library rescan finds the record by."""

# One ``authors`` entry ([[field-schema#authors]]): a plain name string, or a ``{"name", "url"}``
# record carrying an author-page URL. The record form is canonical only when it has a URL to carry --
# a bare name is stored as a plain string (:attr:`RehuDocument.authors` setter).
type AuthorEntry = str | dict[str, Any]


class JoinedLicense(NamedTuple):
    """What reading a record's license text gave besides the text in its payload ([[assets#licenses]]).

    :param text: what it adds to the text a record's version is hashed from; empty for none.
    :param unreadable: why the ``.rehuterms`` could not be read; empty when it could, or is not there.
    """

    text: str
    unreadable: str


@dataclass(frozen=True)
class PluginBlock:
    """One plugin block found in a document, classified for the block persistence invariant
    ([[plugins#plugin-blocks]]).

    :param key: the block's top-level key, already normalized to its plugin's main spelling when that
        plugin is installed here.
    :param fields: the block's own fields, held **by reference** into the document's backing data --
        mutating it in place is reflected on the next save.
    :param active: whether this is the one block the document's ``type`` names.
    :param claimed: whether this block's key has been the active type at some point **this editing
        session** (document open -> close, :attr:`RehuDocument.claimed_block_keys`). The active block is
        always claimed; an inactive block is claimed only when it was switched *to* and then *away* from.
        This is what decides an inactive block's fate on save -- a claimed one was abandoned and is
        **dropped**, a never-claimed one is foreign payload and is **carried** (:attr:`dropped_on_save`).
    """

    key: str
    fields: dict[str, Any]
    active: bool
    claimed: bool

    @property
    def dropped_on_save(self) -> bool:
        """Whether this block is **dropped** on the next save rather than written ([[plugins#plugin-blocks]]).

        ``True`` only for a **claimed-then-abandoned** block -- made active this session, then switched
        away from, so by claiming and leaving it the user asserted the file is no longer that type. The
        active block is always written (never dropped), and a never-claimed foreign block is carried
        verbatim, so both of those read ``False``. The exact contrast in the worked example's steps 1 and
        4 ([[plugins#plugin-blocks]]): the same key carries when it was never active, drops once it has
        been.
        """
        return self.claimed and not self.active


class RehuFormatError(ValueError):
    """Raised when a ``.rehu`` payload cannot be read as valid: not a JSON object, unparsable, or
    misusing a reserved key ([[data-model#rehu-format]])."""


class RehuDocument:  # pylint: disable=too-many-public-methods,too-many-instance-attributes
    """In-memory view over one ``.rehu`` JSON document.

    Wraps the parsed object and exposes the common-core fields as typed properties while
    keeping every other key untouched for round-trips. A ``.rehu`` holds *several* keyed plugin blocks,
    exactly one of which is active ([[plugins#plugin-blocks]]): see :meth:`plugin_blocks`.

    :param data: the parsed JSON object backing this document.
    :param path: the file this document was loaded from, used as the default save target.
    :param legacy_tc: whether this document was mapped from a legacy ``.tc`` file
        ([[acquisition-tooling#tc-to-rehu]]) rather than loaded from a genuine ``.rehu``; see
        :attr:`legacy_tc`.
    :param plugins: the plugins installed here ([[plugins#core-vs-plugin]]), used **only** to normalize
        alias spellings to their main key on the way in; defaults to this build's shipped set. Never
        consulted to decide which block is active -- that follows from ``type`` alone
        ([[plugins#plugin-blocks]]).
    :param username: the active identity whose per-user state this document reads, writes, and files a
        v0->v1 block migration under ([[field-schema#per-user-shared]]); defaults to
        :data:`~rehuco_core.plugins.DEFAULT_CURRENT_USERNAME` since core has no settings to seed a real one (the
        agent supplies that in a later slice). One value serves both consumers -- the per-user accessors
        (:meth:`active_user_field`) and the block migration run at construction -- so they can never
        disagree about whose data a file holds.
    :param on_disk_format_version: the version of the file this payload was read from; see
        :attr:`on_disk_format_version`. Set only by :meth:`load`, which is the only caller that knows a
        file was involved -- constructing a document does not make one exist. Defaults to ``None``: no
        file.
    :param on_disk_active_block_format_version: the active block's own version, as it was on the file
        this payload was read from, before construction migrated it; see
        :attr:`on_disk_active_block_format_version`. Set only by :meth:`load`, for the same reason as
        ``on_disk_format_version``. Defaults to ``None``: no on-disk block to compare against.
    :param load_failure: the reason this document stands in for a file that could not be read at all
        (:attr:`~LockReasonKind.MISSING` / :attr:`~LockReasonKind.INVALID_FILE`); set only by
        :meth:`locked_stub_for_error`. Defaults to ``None``: a genuinely-parsed document.
    :param unreadable_sidecars: the per-user sidecars beside the file that could not be read, left out of the payload;
        see :attr:`unreadable_sidecars`. Set only by :meth:`load_with_text`. Defaults to none.
    :param license_unreadable: why the ``.rehuterms`` beside the file could not be read, left out of the payload; see
        :attr:`license_unreadable`. Set only by :meth:`load_with_text`. Defaults to empty: it was read, or is not there.
    """

    def __init__(  # pylint: disable=too-many-arguments
        self,
        data: dict[str, Any],
        path: Path | None = None,
        *,
        legacy_tc: bool = False,
        plugins: PluginRegistry = DEFAULT_PLUGIN_REGISTRY,
        username: str = DEFAULT_CURRENT_USERNAME,
        on_disk_format_version: int | None = None,
        on_disk_active_block_format_version: int | None = None,
        load_failure: LockReason | None = None,
        unreadable_sidecars: tuple[UnreadableSidecar, ...] = (),
        license_unreadable: str = "",
    ) -> None:
        # Final forbids rebinding __data to a different dict, not mutating this one -- every
        # setter edits __data (or a dict nested inside it) in place, so it is always current
        # and save() never needs a separate sync step. __path has no such guarantee: save()
        # legitimately rebinds it when called with an explicit path.
        self.__data: Final = data
        self.__path = path
        self.__legacy_tc: Final = legacy_tc
        self.__plugins: Final = plugins
        self.__username: Final = username
        self.__on_disk_format_version = on_disk_format_version
        self.__on_disk_active_block_format_version = on_disk_active_block_format_version
        self.__unreadable_sidecars = unreadable_sidecars
        """See :attr:`unreadable_sidecars`. Not ``Final``: :meth:`reload` rebinds it."""
        self.__license_unreadable = license_unreadable
        """See :attr:`license_unreadable`. Not ``Final``: :meth:`reload` rebinds it."""
        self.__load_failure = load_failure
        """The load-failure reason (:attr:`load_failed`), or ``None`` for a genuinely-parsed document.
        Not ``Final``: :meth:`reload` rebinds it, which is what makes revert the fix-retry loop
        ([[data-model#write-integrity]])."""
        self.__in_transit = False
        """See :attr:`in_transit`."""
        self.__check_reserved_keys(data)
        migrate_rehu_data(data)
        self.__check_reserved_keys(data)
        self.__normalize()
        self.__migrate_active_block()
        self.__normalize_optional_scalars()
        self.__claimed_keys: Final[set[str]] = set()
        """The block keys made active at least once this session ([[plugins#plugin-blocks]]) -- the
        session state the block persistence invariant turns on. Seeded below with the type the document
        opened at (a block active from the first moment counts as claimed), grown by
        :meth:`set_active_type`, reset by :meth:`reload`. ``Final`` forbids rebinding the set, not
        mutating it -- :meth:`set_active_type` adds and :meth:`reload` clears the same object, so it is
        always this session's live claim set."""
        self.__seed_initial_claim()
        self.__logged_discarded_keys: Final[set[str]] = set()
        """Block keys :meth:`__log_discarded_blocks` has already recorded this session (#139).
        :meth:`__dropped_block_keys` names every currently-dropped block on *every* save, not just the
        save that first dropped it, so logging would otherwise repeat one discard event once per
        subsequent save. Grown by :meth:`__log_discarded_blocks`; a key's mark is dropped there the
        moment a save *writes* the block again (resurrected by switching back to its type), so a later
        re-abandonment is a fresh discard event with a fresh record. Reset by :meth:`reload` alongside
        :attr:`__claimed_keys` -- a reverted document begins a clean session, discard log included."""
        self.__saved_metadata = self.__metadata_text()
        """The canonical metadata text (:meth:`__metadata_text`) of this document as of construction, the last
        successful :meth:`save`, or :meth:`reload` -- the baseline :meth:`save` compares against to
        decide whether a save actually *changes* the record and so must refresh ``updated``
        ([[field-schema#record-timestamps]], #142). Metadata only (#416): a per-user field describes one person,
        not the resource, and a save merges other writers' ones in, so neither may move ``updated``. Captured
        after migration and normalization, which is what keeps a pure layout upgrade (load old file, save) reading
        as *unchanged*: the baseline already carries the migrated layout. Not ``Final``: every successful save and
        every reload rebinds it."""

    def __check_reserved_keys(self, data: dict[str, Any]) -> None:
        """Refuse a payload that misuses a reserved key ([[data-model#rehu-format]]); run twice, once
        before migration and once just after it, one pass per misuse it refuses.

        The stamp misuse must be caught **before** :func:`~rehuco_core.migrations.migrate_rehu_data`: an unstamped
        ``format_version`` reads as v1, and the v1->v2 step restamps it, overwriting the very evidence
        of misuse this checks for. The reserved-*type* misuse is the opposite (#135): migration is what
        settles which value *is* the type -- the v1->v2 step moves a flat payload's top-level ``type``
        into the fresh ``core`` block -- so only the **after** pass sees the flat-v1 spelling
        (``{"type": "format_version"}``); let through, the first active-block write would clobber the
        file's version stamp, saving a file this same build refuses on reopen. A stray top-level
        ``type`` beside an existing ``core`` (which that step declines to move) is refused by neither
        pass: it never becomes the type, just an unknown key carried verbatim
        ([[data-model#schema-version]]). Unlike an unrecognized plugin block ([[plugins#fallback-editor]]),
        there is no coherent reading to fall back to here -- the payload contradicts the format's own
        grammar, so construction itself refuses rather than producing a document that is quietly
        incoherent.

        :param data: the payload as handed to ``__init__``, not yet migrated (first pass), or freshly
            migrated, not yet normalized (second pass).
        :raises RehuFormatError: if ``format_version`` holds an object (a plugin's data, mistaken for
            the version stamp), or ``core.type`` names a reserved key (which is not a resource type).
        """
        if isinstance(data.get(FORMAT_VERSION_KEY), dict):
            raise RehuFormatError(
                f"{FORMAT_VERSION_KEY!r} holds an object, but it is the file's version number, not a plugin block."
            )
        core = data.get(CORE_BLOCK_KEY)
        if isinstance(core, dict):
            resource_type = core.get("type")
            if isinstance(resource_type, str) and resource_type in RESERVED_KEYS:
                raise RehuFormatError(
                    f"'type' is {resource_type!r}, which is a reserved key rather than a resource type."
                )

    @classmethod
    def load(
        cls,
        path: Path | str,
        *,
        plugins: PluginRegistry = DEFAULT_PLUGIN_REGISTRY,
        username: str = DEFAULT_CURRENT_USERNAME,
        license_terms: bool = False,
    ) -> RehuDocument:
        """Read and parse a ``.rehu`` file from disk.

        A ``.rehu`` is untrusted outside input ([[data-model#write-integrity]]) -- a double-clicked file
        is not this app's just because of its extension -- so a payload that cannot be parsed, or trips a
        sanity cap (:mod:`rehuco_core.rehu_parse_limits`, #88), is **refused** as a `RehuFormatError`
        rather than being allowed to escape as whatever the parser happened to raise, or to exhaust memory
        or wedge the app. ``json.loads`` raises more than ``JSONDecodeError``: deep nesting exhausts the
        interpreter stack (``RecursionError``), and an over-long integer literal trips CPython's
        integer-digit limit (a bare ``ValueError``). Catching ``ValueError`` covers both that and
        ``JSONDecodeError``, which is a subclass of it.

        The sanity caps run in cheapest-first order, each **before** the step it would otherwise let
        through unbounded: the byte cap against ``stat()`` before the file is read into memory at all, the
        nesting-depth cap against the raw text before ``json.loads`` parses it (CPython's JSON scanner
        does not consult the interpreter's recursion limit, so ``RecursionError`` alone cannot be trusted
        to catch this), and the collection/string-length cap against the parsed value.

        :param path: path to the ``.rehu`` file.
        :param plugins: the plugins installed here, for alias normalization; see :class:`RehuDocument`.
        :param username: the active identity; see :class:`RehuDocument`. Threaded so a file opened at an
            older block layout is migrated under the caller's identity, not a bare default.
        :param license_terms: read the ``.rehuterms`` beside the file into the document too (:meth:`load_with_text`);
            only a reader that shows or saves the text asks, so a scan opens nothing more than the record.
        :returns: a document backed by the parsed JSON object.
        :raises RehuFormatError: if the file cannot be parsed, its top-level JSON value is not an object,
            or it trips a sanity cap.
        """
        return cls.load_with_text(path, plugins=plugins, username=username, license_terms=license_terms)[0]

    @classmethod
    def load_with_text(
        cls,
        path: Path | str,
        *,
        plugins: PluginRegistry = DEFAULT_PLUGIN_REGISTRY,
        username: str = DEFAULT_CURRENT_USERNAME,
        license_terms: bool = False,
    ) -> tuple[RehuDocument, str]:
        """:meth:`load`, also handing back the text the document was parsed from -- so what is derived from the
        file's content (a :class:`~rehuco_core.RecordVersion`, #416) describes this very read.

        The record's per-user sidecars are read with it and joined into its ``users`` maps
        (:mod:`~rehuco_core.user_sidecars`, [[data-model#single-file]]), so the text is theirs too. One that cannot be
        read costs its own scope only: it is left out and named in :attr:`unreadable_sidecars`.

        **The license text** (:attr:`license_terms`, [[assets#licenses]]) is joined in too when asked for, from the
        ``.rehuterms``, and one that cannot be read is named in :attr:`license_unreadable`. A ``.rehu`` that holds the
        key itself has it left out: only the sidecar may say it.

        :param path: path to the ``.rehu`` file.
        :param plugins: the plugins installed here; see :class:`RehuDocument`.
        :param username: the active identity; see :class:`RehuDocument`.
        :param license_terms: read the license text too.
        :returns: the document, and the file's text followed by the sidecars' that were read
            (:func:`~rehuco_core.user_sidecars.joined_text`) and the license text's.
        :raises RehuFormatError: as :meth:`load`.
        """
        path = Path(path)
        oversized = oversized_file_reason(path.stat().st_size)
        if oversized is not None:
            raise RehuFormatError(f"Refusing to parse — {oversized}")
        text = path.read_text(encoding="utf-8")
        nested_too_deep = excessive_nesting_reason(text)
        if nested_too_deep is not None:
            raise RehuFormatError(f"Refusing to parse — {nested_too_deep}")
        try:
            data: object = json.loads(text)
        except (ValueError, RecursionError) as exc:
            raise RehuFormatError(f"Invalid JSON — {exc}.") from exc
        if not isinstance(data, dict):
            raise RehuFormatError("Expected a JSON object at the top level.")
        oversized_entry = excessive_entry_reason(data)
        if oversized_entry is not None:
            raise RehuFormatError(f"Refusing to parse — {oversized_entry}")
        if stamped_version(data) is None and CORE_BLOCK_KEY in data:
            # No build wrote this: `core` arrived with format v2, and saving has stamped since v1, so a
            # file cannot honestly have the one without the other. Not fatal -- it is carried verbatim
            # and read as best it can be ([[data-model#schema-version]]) -- but it is not a v2 file
            # either, and silence would let a broken one pass for one.
            LOG.warning("%s: has a 'core' block but no usable format_version -- reading it as unversioned", path)
        if data.pop(LICENSE_TERMS_KEY, None) is not None:
            LOG.warning("%s: holds a %r key, which only its .rehuterms may; left out", path, LICENSE_TERMS_KEY)
        sidecars, unreadable = read_user_sidecars(path)
        join_user_sidecars(data, sidecars, username, unreadable)
        joined = cls.__join_license_terms(data, path, license_terms)
        # read the file's own stamp before constructing: the migrator restamps the payload to the current
        # version on the way in, so this is the last moment the *file*'s version is visible
        document = cls(
            data,
            path,
            plugins=plugins,
            username=username,
            on_disk_format_version=cls.__coerced_version(data),
            on_disk_active_block_format_version=cls.__raw_active_block_version(data, plugins),
            unreadable_sidecars=tuple(unreadable),
            license_unreadable=joined.unreadable,
        )
        return document, joined_text(text, sidecars) + joined.text

    @staticmethod
    def __join_license_terms(data: dict[str, Any], record: Path, wanted: bool) -> JoinedLicense:
        """Put the record's license text into its payload, if it was asked for and has a sidecar that can be read.

        :param data: the record's payload, joined into.
        :param record: the ``.rehu``.
        :param wanted: whether the reader wants the text at all.
        :returns: what the text adds to the text a version is hashed from, and why the sidecar could not be read --
            empty when it could, or is not there, or was not asked for.
        """
        if not wanted:
            return JoinedLicense("", "")
        name = license_terms_path(record).name
        try:
            terms = read_license_terms(record)
        except LicenseTermsError as error:
            LOG.warning("%s", error)
            return JoinedLicense("", str(error))
        except OSError as error:
            LOG.warning("%s could not be read: %s", name, error)
            return JoinedLicense("", f"{name}: could not be read — {error}.")
        if terms is None:
            return JoinedLicense("", "")
        data[LICENSE_TERMS_KEY] = terms.to_data()
        return JoinedLicense(f"\0{name}\0{terms.to_text()}", "")

    @classmethod
    def open_or_locked(
        cls,
        path: Path | str,
        *,
        plugins: PluginRegistry = DEFAULT_PLUGIN_REGISTRY,
        username: str = DEFAULT_CURRENT_USERNAME,
        license_terms: bool = False,
    ) -> RehuDocument:
        """Load ``path``, or return an **empty document bound to it, locked**, when it cannot be read.

        The one place the *refuse-vs-lock* line is drawn ([[data-model#write-integrity]]): a file that is
        missing, unparsable, or refused by :meth:`load` does not raise past here and does not surface as a
        modal error box -- it opens as a locked, never-dirty, never-savable view whose
        :attr:`lock_reasons` name the failure, so the file stays inspectable in exactly the tool best
        suited to hand-fixing it. :meth:`reload` retries through here, which is what makes revert the
        fix-retry loop rather than a reopen cycle.

        A ``FileNotFoundError`` is :attr:`~LockReasonKind.MISSING`; any other ``OSError`` or a
        :class:`RehuFormatError` is :attr:`~LockReasonKind.INVALID_FILE` (:meth:`locked_stub_for_error`
        draws that distinction once). Loading a legacy ``.tc`` is *not* routed here -- that path goes
        through :func:`rehuco_core.load_tc` -- but its failures reach the same stub via
        :meth:`locked_stub_for_error`.

        :param path: path to the ``.rehu`` file.
        :param plugins: the plugins installed here, for alias normalization; see :class:`RehuDocument`.
        :param username: the active identity; see :class:`RehuDocument`.
        :param license_terms: read the license text too (:meth:`load_with_text`).
        :returns: the loaded document, or an empty locked stub bound to ``path``.
        """
        path = Path(path)
        try:
            return cls.load(path, plugins=plugins, username=username, license_terms=license_terms)
        except (OSError, RehuFormatError) as error:
            return cls.locked_stub_for_error(path, error, plugins=plugins, username=username)

    @classmethod
    def locked_stub_for_error(
        cls,
        path: Path | str,
        error: Exception,
        *,
        plugins: PluginRegistry = DEFAULT_PLUGIN_REGISTRY,
        username: str = DEFAULT_CURRENT_USERNAME,
    ) -> RehuDocument:
        """Build the empty, locked document that stands in for a file ``error`` prevented reading.

        Bound to ``path`` so the failure is repairable in place, but with **no data** -- so nothing is
        ever written back over the broken/absent original (:meth:`save` refuses,
        :data:`SAVE_BLOCKING_LOCK_KINDS`). A ``FileNotFoundError`` becomes :attr:`~LockReasonKind.MISSING`;
        anything else becomes :attr:`~LockReasonKind.INVALID_FILE`, carrying the error's own text (a JSON
        parser's line/column included). This is the single seam both :meth:`open_or_locked` (``.rehu``) and
        the legacy ``.tc`` open path route their failures through, so the missing-vs-unparsable line is
        drawn exactly once.

        :param path: the path the failed read was for; the stub is bound to it for a later revert.
        :param error: the exception that prevented reading (``OSError`` or :class:`RehuFormatError`).
        :param plugins: the plugins installed here; see :class:`RehuDocument`.
        :param username: the active identity; see :class:`RehuDocument`.
        :returns: an empty document bound to ``path``, locked with the matching reason.
        """
        kind = LockReasonKind.MISSING if isinstance(error, FileNotFoundError) else LockReasonKind.INVALID_FILE
        return cls({}, Path(path), plugins=plugins, username=username, load_failure=LockReason(kind, str(error)))

    @classmethod
    def new(
        cls,
        path: Path | str | None = None,
        *,
        plugins: PluginRegistry = DEFAULT_PLUGIN_REGISTRY,
        username: str = DEFAULT_CURRENT_USERNAME,
    ) -> RehuDocument:
        """Start a brand-new, empty, unlocked document with a freshly minted ``id``
        ([[data-model#stable-identity]]).

        The single seam that mints an identity outside `.tc` import (:func:`~rehuco_core.tc_conversion.convert_tc`
        mints its own, in the same format): every other constructor here (:meth:`load`,
        :meth:`locked_stub_for_error`) stands for a payload that already exists, or failed to load, so
        minting there would fabricate an identity for something that is not actually new. A caller starting
        a document from nothing -- :meth:`~rehuco_agent.documents.rehu_document_model.RehuDocumentModel.create_new`
        included -- gets one for free by coming through here instead of constructing ``RehuDocument`` directly.

        ``created`` is deliberately **not** stamped here (#168): it records when the record was first
        *written* ([[field-schema#record-timestamps]]), which is its first save -- a document started
        here and abandoned before any save never became a record at all.

        :param path: destination this document will eventually save to; see :class:`RehuDocument`. Defaults
            to ``None`` -- no destination decided yet.
        :param plugins: the plugins installed here; see :class:`RehuDocument`.
        :param username: the active identity; see :class:`RehuDocument`.
        :returns: a fresh document, typeless and pathless unless ``path`` is given, already carrying its
            own ``id``.
        """
        data: dict[str, Any] = {CORE_BLOCK_KEY: {"id": str(uuid4())}}
        return cls(data, Path(path) if path is not None else None, plugins=plugins, username=username)

    def save(self, path: Path | str | None = None, *, touch_updated: bool = True, edited: bool | None = None) -> None:
        """Atomically write the document back to disk as pretty-printed JSON, in canonical key order.

        Every rule about the file's *content* was already applied to ``__data`` at construction, and
        nothing here re-derives them.

        - The **upgrade-on-write** half of [[data-model#schema-version]] lands because
          `rehuco_core.migrations` upgraded the payload *and* restamped it on the way in, so the new
          layout and its version reach disk together. A document loaded at a **newer** version keeps that
          version: migrations never lower a stamp, since such a file still carries fields from a schema
          this build has never seen ([[data-model#schema-version]]'s preserve-unknown-fields rule) and
          relabeling it would mislead the build that *can* read them.
        - The **block persistence invariant** decides which blocks are written
          (:meth:`__dropped_block_keys` and :func:`~rehuco_core.rehu_serialization.ordered_for_file`,
          [[plugins#plugin-blocks]]): the active block, plus every inactive block **never claimed** this
          session (foreign payload, carried verbatim with its alias key already normalized to its main
          spelling, :meth:`__normalize`). An inactive block **claimed then abandoned** this session is
          **dropped** -- the one place ``__data`` is not written wholesale. The drop is a write-time
          filter, so the dropped block stays resurrectable in memory until close, and a save to a *new*
          path (save-as) applies the same invariant: the session, and its claims, continue unchanged
          across a save. Each block the invariant drops is recorded to the activity log
          (:meth:`__log_discarded_blocks`, #86) once the write succeeds, so the *fact* of a claimed
          block's discard stays traceable even though its values are gone ([[sync#overview]]).

        - **``created`` is stamped by the record's first write** ([[field-schema#record-timestamps]],
          #168): a document with no file behind it yet (:attr:`on_disk_format_version` is ``None`` --
          born in-app through :meth:`new`, or mapped from a `.tc`) gets the save's own UTC time, because
          that write *is* when the record was first written. A non-empty value is never overwritten (the
          `.tc` import's mtime seed), and a loaded file that simply carries none keeps none: stamping
          there would claim the record was created the moment someone happened to re-save it.

        - **``updated`` refreshes on a changed save** ([[field-schema#record-timestamps]], #142): when
          the canonical metadata differs from the load/last-save baseline (:attr:`__saved_metadata`) --
          per-user fields left out (#416) -- the record was actually edited, and ``updated`` is stamped with the
          save's own UTC time before
          writing. A save that rewrites an *unchanged* record -- the #89 Upgrade restamp (the baseline
          already carries the migrated layout), a save-as copy -- leaves it alone: writing is not
          editing, and "record last edited" must not decay into "record last written".
        - **``edited`` overrides the baseline comparison** (#416): a caller that knows what the file holds now --
          a read-merge-write -- decides whether this write changes the resource *as stored*, which the in-memory
          baseline cannot tell once another writer moved the file on.
        - **``touch_updated=False`` stamps neither timestamp** (#410): a per-user write such as watch
          progress describes one person's viewing, not the resource, so it must not move ``updated``
          ([[field-schema#watch-progress]]); and it goes through
          :func:`~rehuco_core.record_merge.merge_write`, which only ever rewrites a file that exists, so
          there is no first write for ``created`` to mark.

        **Key order is imposed on the way out, and only there**: the text this writes comes from
        :meth:`serialize`, which lays the keys out with
        :func:`~rehuco_core.rehu_serialization.ordered_for_file` (#143 moved that out of the document
        itself, so a read-only preview renders the same bytes a save would). Order cannot be
        maintained in ``__data`` -- every setter appends -- and it does not need to be: JSON objects are
        unordered, so order is purely how the file reads to a human, which makes it a property of the
        rendering rather than of the document. Doing it at the one boundary that produces the file's text
        is also what keeps two documents with the same fields byte-identical regardless of how each was
        built -- a converted `.tc` and a migrated v1 file otherwise serialize their common fields in
        completely different orders.

        :param path: destination; defaults to the path the document was loaded from.
        :param touch_updated: whether a changed save stamps ``updated`` (and a first write ``created``);
            ``False`` for per-user writes. Defaults to ``True``.
        :param edited: whether this save changes the record, deciding the ``updated`` stamp (with ``touch_updated``);
            ``None``, the default, compares the metadata with the load/last-save baseline.
        :raises ValueError: if no path is given and the document has no loaded path, or if a
            save-blocking lock is in force (:data:`SAVE_BLOCKING_LOCK_KINDS`) -- an ``INVALID_FIELD``
            document (whose coerced defaults would overwrite the malformed-but-recoverable original) or
            an ``INVALID_FILE`` / ``MISSING`` stub (whose empty payload would clobber the broken/absent
            file). Editing is disabled while a document is locked, so a save reaches here only by a path
            that bypassed that guard; refusing is the backstop the write-integrity rule requires
            ([[data-model#write-integrity]]). Not a :class:`RehuFormatError`: a lock is not a malformed
            payload, and this way callers can tell "the file is bad" apart from "you may not save right
            now".
        """
        blocking = next((reason for reason in self.lock_reasons if reason.kind in SAVE_BLOCKING_LOCK_KINDS), None)
        if blocking is not None:
            # no trailing "." of its own: a lock message is a sentence its emitter already punctuated
            # (`rehu_locks`), or a parser's / OS error's own text (INVALID_FILE, MISSING), which is quoted
            # here as-is rather than re-terminated
            raise ValueError(f"Refusing to save a locked document ({blocking.kind}): {blocking.message}")
        target = Path(path) if path is not None else self.__path
        if target is None:
            raise ValueError("No path given and document was not loaded from a file.")
        core_writable = isinstance(self.__data.get(CORE_BLOCK_KEY, {}), dict)
        if touch_updated and self.__on_disk_format_version is None and core_writable and not self.created:
            # no file was ever written for this record, so this write *is* the first: stamp `created`
            # ([[field-schema#record-timestamps]], #168). Ahead of the changed-check below, so a new
            # document saved without a single edit carries one too -- and the stamp is itself a change,
            # so that save stamps `updated` as well, leaving the two equal on a record written once and
            # never edited since. A value that is already there stands (the `.tc` import's mtime seed),
            # and a *malformed* `core` is left alone entirely: writing into it would install a fresh
            # block over the file's own content, and a save must never be what discards it
            # ([[data-model#schema-version]]).
            self.created = self.__utc_now_timestamp()
        changed = edited if edited is not None else self.__metadata_text() != self.__saved_metadata
        if touch_updated and changed:
            # the record's content changed since load/last save, so this save is an *edit* landing on
            # disk: stamp `updated` with the save's own time ([[field-schema#record-timestamps]], #142).
            # An unchanged save -- an upgrade restamp or a save-as copy -- skips this branch: writing is
            # not editing. Stamped before the write (the file must carry the new value), so a *failed*
            # write leaves the in-memory value ahead of disk -- harmless: the baseline only advances
            # below on success, so a retried save restamps fresh, and a revert restores the disk value.
            self.updated = self.__utc_now_timestamp()
        self.__write(target)
        self.__saved_metadata = self.__metadata_text()
        self.__path = target
        self.__log_discarded_blocks(target)
        # a file now exists, at whatever version was just written -- assigned only after the write, so a
        # failed save leaves the document still describing the file that is actually there
        self.__on_disk_format_version = self.format_version
        self.__on_disk_active_block_format_version = self.__coerced_active_block_version()

    def __write(self, target: Path) -> None:
        """Write the record and its per-user sidecars ([[data-model#single-file]]): the sidecars first, so a write cut
        short between the two leaves the per-user half landed, which the retried save merges onto; then the record,
        only where its text changes -- so a per-user write leaves the file everyone edits untouched.

        **The license text goes between them** ([[assets#licenses]], #688), to its ``.rehuterms`` and only where it
        differs from what is there. A payload that holds none leaves the file as it is: a writer that read the record
        without the text -- progress, a Measure, a value rename -- never removes it. A payload that holds texts is
        written as it is: a license taken off the record leaves its text out (#705).

        :param target: the record's path.
        :raises UserSidecarError: the payload holds fields for a sidecar that cannot be read, which is never written
            over.
        :raises LicenseTermsError: the payload holds license text and the ``.rehuterms`` cannot be read, which is
            never written over either.
        :raises OSError: a file could not be read or written.
        """
        payload = self.payload_to_write()
        terms = payload.pop(LICENSE_TERMS_KEY, None)
        record, sidecars = split_user_sidecars(payload)
        write_user_sidecars(target, sidecars)
        if terms is not None:
            wanted = LicenseTermsSet.from_data(terms)
            if read_license_terms(target) != wanted:
                write_license_terms(target, wanted)
        text = self.__record_text(record)
        try:
            current = target.read_text(encoding="utf-8")
        except FileNotFoundError:
            current = None
        if current != text:
            atomic_write_text(target, text)

    def serialize(self) -> str:
        """Render this document as the exact pretty-printed JSON text :meth:`save` writes to disk.

        The one place the file's *bytes* are produced -- ordered
        (:func:`~rehuco_core.rehu_serialization.ordered_for_file`), ``indent=2``, ``ensure_ascii=False``,
        trailing newline -- so any read-only view of "what would be written" (the agent's source dock,
        #111) shows byte-for-byte what a save would, without reaching into the ordering. Two fields can lag
        by design: a save that detects a changed
        record stamps a fresh ``updated`` just before writing (#142), and a first-ever write stamps
        ``created`` (#168), so a preview rendered ahead of that save shows the *stored* values (an empty
        ``created`` on a never-written record), not the stamps the save will mint -- a future timestamp is
        exactly the one thing a preview cannot know. Unlike :meth:`save`, this never checks the lock
        state and never touches disk: a locked or legacy ``.tc``-backed document still has a live
        in-memory payload worth showing, even though saving it is refused.

        The record's text only: its ``users`` maps go to the sidecars (:meth:`serialize_user_sidecars`,
        [[data-model#single-file]]), as a save writes them.

        :returns: the document's canonical on-disk text, trailing newline included.
        """
        return self.__record_text(split_user_sidecars(self.__without_terms())[0])

    def serialize_user_sidecars(self) -> dict[str, str]:
        """Render each per-user sidecar a save writes beside this document, the way :meth:`serialize` renders the
        record ([[data-model#single-file]]).

        :returns: each sidecar's text, by the slug its file name carries (:func:`~rehuco_core.user_slug`), in slug
            order.
        """
        sidecars = split_user_sidecars(self.__without_terms())[1]
        return {slug: sidecar_text(sidecars[slug]) for slug in sorted(sidecars)}

    def serialize_license_terms(self) -> str | None:
        """Render the ``.rehuterms`` a save writes beside this document, the way :meth:`serialize` renders the record
        ([[assets#licenses]]).

        :returns: its text; ``None`` when the document holds no license text, which a save leaves as it is.
        """
        terms = self.license_terms
        return None if terms is None else terms.to_text()

    def __without_terms(self) -> dict[str, Any]:
        """What a save writes to the record and its per-user sidecars: the payload without the license text, which has a
        file of its own.

        :returns: the payload, sharing its values with :attr:`data`.
        """
        return {key: value for key, value in self.payload_to_write().items() if key != LICENSE_TERMS_KEY}

    @staticmethod
    def __record_text(record: dict[str, Any]) -> str:
        """A record's payload as its file's text.

        :param record: the payload, its ``users`` maps already split off.
        :returns: pretty-printed JSON, trailing newline included.
        """
        return json.dumps(record, indent=2, ensure_ascii=False) + "\n"

    def payload_to_write(self) -> dict[str, Any]:
        """The payload a save would write: :attr:`data` in file order, without the blocks the persistence invariant
        drops ([[plugins#plugin-blocks]]) -- what to compare with a file, where :attr:`data` still holds them.

        :returns: the payload, sharing its values with :attr:`data`.
        """
        return ordered_for_file(self.__data, self.active_block_key, self.__dropped_block_keys())

    def __metadata_text(self) -> str:
        """The metadata of what a save would write, as one canonical text: the blocks a save keeps, without their
        per-user fields (:func:`~rehuco_core.record_versions.metadata_text`).

        :returns: the text :attr:`__saved_metadata` is compared with.
        """
        return metadata_text(self.payload_to_write())

    def __dropped_block_keys(self) -> list[str]:
        """The block keys the persistence invariant **drops** on the next save ([[plugins#plugin-blocks]]).

        A block present in :attr:`data` that is inactive and **claimed** this session -- made active and
        then abandoned, so by claiming and leaving it the user asserted the file is no longer that type.
        This is exactly the set :func:`~rehuco_core.rehu_serialization.ordered_for_file` filters out at
        serialization time *and* the set :meth:`save` records to the activity log (#86); it is one
        predicate precisely so the recorded discard can never name a block a save keeps, nor miss one it
        drops -- a wrong trigger here would be a silent audit failure.

        The active block and every never-claimed foreign block are absent (both are written), and a
        claimed key with no block on :attr:`data` (a type switched to but never given a block) is absent
        too -- nothing was dropped, so nothing is recorded.

        :returns: the dropped keys, sorted for a stable order.
        """
        active_key = self.active_block_key
        return sorted(
            key for key in self.__data if key not in RESERVED_KEYS and key != active_key and key in self.__claimed_keys
        )

    def __log_discarded_blocks(self, target: Path) -> None:
        """Record each claimed-then-abandoned block this save just dropped (#86, [[plugins#plugin-blocks]]).

        The safety net for the claim rule: because making a block active **arms its deletion on abandon**
        -- and a user may switch to a type merely to preview it -- a save that drops a previously-claimed
        block records the discard so the *fact* of it stays traceable even though the values are gone by
        design ([[sync#overview]]). Only the fact -- block key and the document it left -- not the values:
        this is an audit trail, not an undo. The log record's own timestamp is the "date X" the entry
        carries.

        Fires only from :meth:`save`, and only after the write has succeeded -- never from
        :meth:`serialize`. A read-only preview (#111) renders the same invariant but discards nothing, and
        a failed write dropped nothing on disk, so logging in either case would cry a discard that never
        happened -- exactly the wrong trigger :meth:`__dropped_block_keys` exists to avoid.

        **Logged once per discard event, not once per save** (#139): :meth:`__dropped_block_keys` still
        names a claimed-then-abandoned block on every save after the one that dropped it -- the block
        stays in :attr:`data` by design -- so this method records only the keys not already in
        :attr:`__logged_discarded_keys`, then adds them there. A key's mark lasts exactly as long as the
        block stays dropped: a save that writes the block again (resurrected by switching back to its
        type) clears it, so a later re-abandonment is a *new* discard event and gets its own record.
        The set is also reset alongside :attr:`__claimed_keys` on :meth:`reload`, so a block reclaimed
        and abandoned again after a revert is logged again too.

        The sink is the process logging stack for now; the in-app log dock and the activity log proper
        ([[sync#overview]]) re-point it at the real sink when they exist -- this method is what gets
        re-pointed (#86).

        :param target: the file just written -- the document the block was dropped from.
        """
        dropped = self.__dropped_block_keys()
        # forget marks for blocks no longer dropped: this save just *wrote* them (resurrected by
        # switching back to their type), so a future abandonment is a fresh discard event, owed a
        # fresh record
        self.__logged_discarded_keys.intersection_update(dropped)
        for key in dropped:
            if key in self.__logged_discarded_keys:
                continue
            LOG.info("%s block discarded on save from %s", key, target)
            self.__logged_discarded_keys.add(key)

    def unlogged_dropped_block_keys(self) -> tuple[str, ...]:
        """The blocks the next save drops that no save has logged yet (#86) -- what a save made elsewhere from a
        snapshot of this document logs once it lands (#497).

        :returns: the keys, sorted.
        """
        return tuple(key for key in self.__dropped_block_keys() if key not in self.__logged_discarded_keys)

    def note_written(self, written: dict[str, Any], discarded: Sequence[str]) -> None:
        """Adopt what a save made elsewhere from a snapshot of this document left on disk (#497), as :meth:`save`
        would have: the file's versions, the baseline ``updated`` is judged against, and the discards it logged.

        :param written: the record as written.
        :param discarded: the blocks that save logged as dropped (:meth:`unlogged_dropped_block_keys`).
        """
        self.__saved_metadata = metadata_text(written)
        self.__on_disk_format_version = self.__coerced_version(written)
        self.__on_disk_active_block_format_version = self.__raw_active_block_version(written, self.__plugins)
        dropped = self.__dropped_block_keys()
        self.__logged_discarded_keys.intersection_update(dropped)
        self.__logged_discarded_keys.update(key for key in discarded if key in dropped)

    def reload(self) -> None:
        """Re-read this document from its own path, replacing all in-memory data in place.

        Picks up an out-of-band change ([[data-model#write-integrity]]) -- an edit made outside this
        app -- rather than just resetting to the last-loaded snapshot. Keeps this document's identity
        (the same backing :attr:`data` object a caller may already hold a reference to): the dict is
        cleared and refilled, not replaced.

        Always re-reads :attr:`path` as JSON, even when :attr:`legacy_tc` is set -- nothing calls
        ``reload()`` on a ``.tc``-backed document yet ([[acquisition-tooling#tc-to-rehu]]'s Phase 1 is
        exercised directly, not through the app's real open/revert path), so re-parsing a `.tc` path as
        JSON here would lock the document rather than convert it; that follow-up lands with Phase 2's
        open-path wiring.

        **Never raises on an unreadable file** -- that is what makes revert the fix-retry loop
        ([[data-model#write-integrity]]). The re-read goes through :meth:`open_or_locked`, so a file that
        has since gone missing or become unparsable leaves this document **empty and locked** with a
        refreshed reason, and a re-read that now succeeds refills the data and **drops** the lock. Only a
        genuinely path-less document (never loaded or saved) still raises, since there is nothing to
        re-read.

        **Session claim-tracking resets** ([[plugins#plugin-blocks]]): revert discards this session's
        edits, type switches included, so the claim set is re-seeded from the freshly-read type -- the
        block on disk is the sole claim, and any type this session had switched to and abandoned is
        forgotten (it is back to whatever the file says it is). This is the deliberate answer to "what
        happens to claims on revert": a reverted document begins a clean session.

        :raises ValueError: if this document has no path (never loaded from or saved to a file).
        """
        if self.__path is None:
            raise ValueError("no path to reload from -- document was not loaded from a file")
        fresh = RehuDocument.open_or_locked(
            self.__path, plugins=self.__plugins, username=self.__username, license_terms=True
        )
        self.__data.clear()
        self.__data.update(fresh.data)
        self.__claimed_keys.clear()
        self.__seed_initial_claim()
        self.__logged_discarded_keys.clear()
        # adopt what the freshly-read file says its version is: a reload is how an out-of-band change is
        # picked up, and that change may have been another build rewriting the file at a different version
        self.__on_disk_format_version = fresh.on_disk_format_version
        self.__on_disk_active_block_format_version = fresh.on_disk_active_block_format_version
        # adopt the fresh read's load-failure verdict: None when it parsed (dropping any prior lock), or a
        # refreshed MISSING/INVALID_FILE reason when it still cannot be read. Read off the fresh document's
        # public surface -- a stub's lock_reasons is exactly its single load-failure reason (lock_reasons)
        self.__load_failure = fresh.lock_reasons[0] if fresh.load_failed else None
        self.__unreadable_sidecars = fresh.unreadable_sidecars
        self.__license_unreadable = fresh.license_unreadable
        # the freshly-read file is, by definition, unchanged: rebase the `updated` bump's baseline on it
        # (#142), so a save right after a revert reads as the no-op it is
        self.__saved_metadata = self.__metadata_text()

    def adopt_disk_versions(self, read: RehuDocument) -> None:
        """Take what the file says its versions are from ``read``, a fresh read of it, keeping everything else -- for a
        document that shows something other than the file, such as a save of it not landed yet, and has just learned
        what the file underneath is.

        :param read: the file, as just read.
        """
        self.__on_disk_format_version = read.on_disk_format_version
        self.__on_disk_active_block_format_version = read.on_disk_active_block_format_version

    def rebind_path(self, path: Path | str) -> None:
        """Re-point this document at ``path`` after its file moved on disk underneath it -- a completed
        rename (:func:`~rehuco_core.rename_rehu_resource`, [[plugins#toolkit-surfaces]]).

        Nothing is read and nothing is written: the bytes are the same bytes, only their location
        changed. That is what makes this deliberately *not* a :meth:`reload` -- the save baseline
        (:attr:`__saved_metadata`), the on-disk version stamps, this session's block claims, and any
        load-failure verdict all still describe this very file, so re-deriving them would only risk
        replacing correct state with a re-read of the same content. A later :meth:`save` or
        :meth:`reload` simply targets the new location.

        :param path: the file's new location.
        """
        self.__path = Path(path)

    @property
    def data(self) -> dict[str, Any]:
        """The backing JSON object (the source of truth, including unknown keys)."""
        return self.__data

    @property
    def path(self) -> Path | None:
        """The file this document was loaded from or last saved to, if any."""
        return self.__path

    @property
    def username(self) -> str:
        """The active identity whose per-user state this document reads and writes
        ([[field-schema#per-user-shared]]); :data:`~rehuco_core.plugins.DEFAULT_CURRENT_USERNAME` unless a caller
        set one. Fixed for the document's life -- a per-user accessor is never told whose data it wants,
        and the v0->v1 block migration filed under exactly this name at construction."""
        return self.__username

    @property
    def legacy_tc(self) -> bool:
        """Whether this document was mapped from a legacy ``.tc`` file rather than loaded from a
        genuine ``.rehu`` ([[acquisition-tooling#tc-to-rehu]]).

        Set only by :func:`rehuco_core.tc_document.load_tc`. Locks the document independently of
        :attr:`format_version`, and *must*: the mapping emits the **current** layout, stamp included
        ([[acquisition-tooling#tc-to-rehu]]), so a ``.tc``-derived document is never a version this build
        would refuse -- the newer-format-version lock rule could not catch it under any stamp. This flag
        is the document's own reason to lock, surfaced through :attr:`lock_reasons`: what makes it
        read-only is that no ``.rehu`` exists for it yet, which is a fact about the *file*, not about
        any schema version."""
        return self.__legacy_tc

    @property
    def load_failed(self) -> bool:
        """Whether this document is an **empty stub** standing in for a file that could not be read at all
        ([[data-model#write-integrity]]) -- missing (:attr:`~LockReasonKind.MISSING`) or unparsable
        (:attr:`~LockReasonKind.INVALID_FILE`), as opposed to a genuinely-loaded document that merely
        locked (a newer format, a legacy ``.tc``, a present-but-uncoercible field).

        The load-vs-lock distinction a caller needs when a lock alone is too coarse: whether anything was
        actually read. "Don't record a file you couldn't open into recent-files", for one, keys off this
        rather than off :attr:`lock_reasons` being non-empty (a real newer-format file is locked too).
        Tracks :meth:`reload`, so a later re-read that succeeds clears it."""
        return self.__load_failure is not None

    @property
    def unreadable_sidecars(self) -> tuple[UnreadableSidecar, ...]:
        """The per-user sidecars beside the file that could not be read ([[data-model#single-file]]).

        Not a lock: the record and every scope that was read stay editable. Each one's scope is left out of the
        payload, and a save never writes over its file (:func:`~rehuco_core.user_sidecars.write_user_sidecars`).
        Tracks :meth:`reload`, so a hand-fix is picked up by it.
        """
        return self.__unreadable_sidecars

    @property
    def license_terms(self) -> LicenseTermsSet | None:
        """The record's license texts, by license id ([[assets#licenses]], #688, #705), held in the payload as the
        per-user sidecars' fields are and written to its ``.rehuterms`` by a save, never to the record.

        :returns: the texts; ``None`` when there are none -- no sidecar, one that could not be read
            (:attr:`license_unreadable`), or a payload kept from elsewhere that holds something else.
        """
        try:
            data = self.__data.get(LICENSE_TERMS_KEY)
            return None if data is None else LicenseTermsSet.from_data(data)
        except LicenseTermsError as error:
            LOG.warning("%s: the license text is left out: %s", self.__path, error)
            return None

    @license_terms.setter
    def license_terms(self, terms: LicenseTermsSet | None) -> None:
        if terms is None:
            self.__data.pop(LICENSE_TERMS_KEY, None)
        else:
            self.__data[LICENSE_TERMS_KEY] = terms.to_data()

    @property
    def license_unreadable(self) -> str:
        """Why the ``.rehuterms`` beside the record could not be read, starting with its file name; empty when it could,
        or is not there. Not a lock: the record stays editable, and a save never writes the text over that file.
        Tracks :meth:`reload`, so a hand-fix is picked up by it.
        """
        return self.__license_unreadable

    @property
    def in_transit(self) -> bool:
        """Whether the file is a move's staged copy, opened from inside a root's temporary folder (#735): locked
        :attr:`~LockReasonKind.IN_TRANSIT`, so :meth:`save` refuses. Set by whoever opens it, which knows the roots;
        kept across :meth:`reload`, since a revert does not move the file out of the folder."""
        return self.__in_transit

    @in_transit.setter
    def in_transit(self, value: bool) -> None:
        self.__in_transit = value

    @property
    def own_sidecar_unreadable(self) -> bool:
        """Whether the current user's own sidecar is among :attr:`unreadable_sidecars` -- what locks per-user editing,
        and nothing else: the record's details stay editable.
        """
        own = slug_or_none(self.__username)
        return own is not None and any(sidecar.slug == own for sidecar in self.__unreadable_sidecars)

    @property
    def lock_reasons(self) -> list[LockReason]:
        """Every named cause this document is read-only ([[data-model#write-integrity]]); empty when it is
        freely editable. ``RehuDocumentModel.locked`` is derived from whether this is non-empty.

        A **load failure** (:attr:`~LockReasonKind.INVALID_FILE` / :attr:`~LockReasonKind.MISSING`) is the
        *sole* reason when present: the document is an empty stub standing in for a file that could not be
        read at all (:meth:`open_or_locked`), so no in-memory field could contribute a further cause.

        Otherwise the causes accumulate from the genuinely-parsed payload, and a document can carry more
        than one at once:

        - :attr:`~LockReasonKind.LEGACY_TC` -- a ``.tc`` mapping with no ``.rehu`` yet (:attr:`legacy_tc`).
        - :attr:`~LockReasonKind.NEWER_FORMAT` -- :attr:`format_version` above what this build understands
          ([[data-model#schema-version]]). The stamp itself is never *malformed*-locked: repairing a
          missing/bad stamp is a specified deduction, not a default masking data, so it does not appear as
          an ``INVALID_FIELD`` here.
        - :attr:`~LockReasonKind.NEWER_BLOCK_FORMAT` -- the **active** block's own ``format_version``
          above what its plugin understands ([[plugins#plugin-blocks]]); the same fail-safe as
          ``NEWER_FORMAT``, scoped to one block.
        - :attr:`~LockReasonKind.INVALID_FIELD` -- one per owned field that is **present but fails
          coercion** (:func:`~rehuco_core.rehu_locks.invalid_field_reasons`), so an edit can never save the
          coerced default over the malformed-but-recoverable original.

        :attr:`~LockReasonKind.IN_TRANSIT` comes first when the file is a move's staged copy
        (:attr:`in_transit`, #735), before every reason above but a load failure, which stands alone and blocks the
        save already.

        Recomputed on every read from the current payload, so :meth:`reload` (hence revert) picks up a
        hand-fix without any cached-reason bookkeeping.

        :returns: the lock reasons, or an empty list when the document is editable.
        """
        if self.__load_failure is not None:
            return [self.__load_failure]
        reasons: list[LockReason] = []
        if self.__in_transit:
            reasons.append(LockReason(LockReasonKind.IN_TRANSIT, IN_TRANSIT_MESSAGE))
        if self.__legacy_tc:
            reasons.append(
                LockReason(
                    LockReasonKind.LEGACY_TC,
                    "a legacy .tc file with no .rehu on disk yet -- convert it to edit",
                )
            )
        if self.format_version > CURRENT_FORMAT_VERSION:
            reasons.append(
                LockReason(
                    LockReasonKind.NEWER_FORMAT,
                    f"format_version {self.format_version} is newer than this build understands "
                    f"({CURRENT_FORMAT_VERSION}).",
                )
            )
        block_reason = newer_block_format_reason(
            self.active_block_key, self.__coerced_active_block_version(), self.__plugins
        )
        if block_reason is not None:
            reasons.append(block_reason)
        reasons.extend(
            invalid_field_reasons(
                self.core,
                self.active_block,
                self.__active_user_map(self.__username),
                self.primary_source,
                self.__plugins.field_names(self.active_block_key),
            )
        )
        return reasons

    @property
    def core(self) -> dict[str, Any]:
        """The **core block**'s fields -- the common core every type shares
        ([[field-schema#resource-types]], [[data-model#rehu-format]]); an empty dict when the block is
        absent (a brand-new document) or malformed (not an object, [[data-model#write-integrity]]).

        Read-only in the same sense every accessor here is: the typed properties below are the supported
        way to edit a common field, and they create the block on demand. Exposed because a plugin's core
        layer needs to *read* the common fields ([[plugins#core-vs-plugin]]) without going through the
        agent's view-model."""
        block = self.__data.get(CORE_BLOCK_KEY)
        return block if isinstance(block, dict) else {}

    def __core_or_create(self) -> dict[str, Any]:
        """Return the mutable core block, installing a fresh one when absent or malformed.

        :returns: the block dict, attached by reference to ``data`` so mutating it in place is reflected
            on the next :meth:`save`.
        """
        block = self.__data.get(CORE_BLOCK_KEY)
        if not isinstance(block, dict):
            block = {}
            self.__data[CORE_BLOCK_KEY] = block
        return block

    @property
    def format_version(self) -> int:
        """The layout version this document is at ([[data-model#schema-version]]).

        Never below :data:`CURRENT_FORMAT_VERSION` in practice, and never ``0``: `rehuco_core.migrations`
        upgrades and restamps the payload at construction, so by the time anything can read this the
        stamp and the layout agree. A **higher** value is the case that matters -- a file written by a
        newer build, which ``RehuDocumentModel.locked`` compares against
        :data:`CURRENT_FORMAT_VERSION` to open the document read-only.

        Still coerces defensively (``0`` for an absent or malformed key): a `.rehu` is untrusted
        input ([[data-model#write-integrity]]), and this must not raise on one just because the migrator
        is expected to have gotten there first."""
        return self.__coerced_version(self.__data)

    @property
    def on_disk_format_version(self) -> int | None:
        """The format version of the **file**, as it currently sits on disk
        ([[data-model#schema-version]]); ``None`` when there is no file yet.

        A different question from :attr:`format_version`, which is what the in-memory payload *is* --
        always current, because loading upgrades it. This one is what the *file* is, so the two differ
        exactly when a document was read from an older `.rehu` and not yet saved. That gap is the thing
        worth acting on: it is what makes an upgrade **possible and pending** (#89).

        ``None`` is not the same as ``0``, and the distinction is load-bearing: ``0`` means "a file
        exists and is unstamped" (so it *is* older, and upgradeable), while ``None`` means **no file
        exists to upgrade**. A brand-new document reads ``None`` even once it has been handed a path,
        since a path is a destination, not a file. So is a ``.tc``-derived document
        ([[acquisition-tooling#tc-to-rehu]]): its path is a `.tc`, and no `.rehu` lives there until it is
        converted.

        Set only where a `.rehu` is genuinely read or written -- :meth:`load`, :meth:`reload`,
        :meth:`save` -- so ``on_disk_format_version < CURRENT_FORMAT_VERSION`` is never true of a file
        that isn't there."""
        return self.__on_disk_format_version

    @property
    def on_disk_active_block_format_version(self) -> int | None:
        """The active block's own ``format_version``, as it currently sits on disk
        ([[plugins#plugin-blocks]]); the per-block sibling of :attr:`on_disk_format_version`, same
        ``None``-vs-``0`` distinction and the same set of seams (:meth:`load`, :meth:`reload`,
        :meth:`save`).

        ``None`` when there is no on-disk block to compare against: no file yet, or the active type
        names no top-level object on it. A brand-new or ``.tc``-derived document also reads ``None``,
        for the same reason :attr:`on_disk_format_version` does."""
        return self.__on_disk_active_block_format_version

    @property
    def active_block_upgrade_pending(self) -> bool:
        """Whether the active block, as it currently sits on disk, predates what its plugin
        understands ([[plugins#plugin-blocks]]) -- the per-block sibling of comparing
        :attr:`on_disk_format_version` against :data:`~rehuco_core.migrations.CURRENT_FORMAT_VERSION`,
        so a caller offering a single, layer-agnostic "Upgrade" action (#89) can ask one question
        instead of two.

        ``False`` when there is nothing to compare -- no on-disk block (:attr:`on_disk_active_block_format_version`
        is ``None``), or no plugin installed for the active key to say what "current" even means."""
        on_disk = self.__on_disk_active_block_format_version
        if on_disk is None or self.__plugins.resolve(self.active_block_key) is None:
            return False
        return on_disk < current_block_version(self.active_block_key)

    @staticmethod
    def __coerced_version(data: dict[str, Any]) -> int:
        """Read a payload's ``format_version`` as a plain number ([[data-model#write-integrity]]).

        Defers the "is this stamp usable" judgment to `rehuco_core.migrations`, so this class and the
        migrator can never disagree about what a stamp says. The two differ only in what they do when it
        says nothing: this reports **v0**, while the migrator goes on to read the payload's shape.

        :param data: the parsed JSON object.
        :returns: the stamped version, or ``0`` when absent or malformed.
        """
        stamp = stamped_version(data)
        return stamp if stamp is not None else 0

    @staticmethod
    def __raw_active_block_version(data: dict[str, Any], plugins: PluginRegistry) -> int | None:
        """The active block's own stamp, read straight off ``data`` as parsed -- the same moment
        :meth:`load` reads the file-wide stamp, before construction migrates anything
        ([[plugins#plugin-blocks]]).

        Resolves the active key from the raw payload's own shape (``core.type`` if present, else a
        top-level ``type`` for a not-yet-migrated v1 file) rather than through :attr:`active_block_key`,
        which only exists once a document -- and its normalization -- does. The block itself resolves
        **alias-aware** (:meth:`__raw_active_block`, #138): a type and a block spelling the same plugin
        differently -- exactly the legacy files most likely to need the #89 Upgrade affordance -- still
        find each other, where an exact-key read would report no block and silently hide the pending
        upgrade.

        :param data: the parsed JSON object, not yet touched by ``__init__``.
        :param plugins: the registry the document is about to be constructed with, for alias resolution.
        :returns: the raw block's stamp (``0`` if absent or malformed), or ``None`` when there is no
            active block at all yet -- the type is unset, or names no top-level object under any spelling.
        """
        core = data.get(CORE_BLOCK_KEY)
        resource_type = core.get("type") if isinstance(core, dict) else data.get("type")
        if not isinstance(resource_type, str) or not resource_type:
            return None
        block = RehuDocument.__raw_active_block(data, resource_type, plugins)
        if not isinstance(block, dict):
            return None
        stamp = stamped_version(block)
        return stamp if stamp is not None else 0

    @staticmethod
    def __raw_active_block(data: dict[str, Any], resource_type: str, plugins: PluginRegistry) -> Any:
        """Resolve the raw payload's active block **alias-aware**, mirroring the pairing
        :meth:`__normalize` is about to establish (#138).

        The type and its block may spell the same plugin differently on disk (``core.type:
        "Tutorial"`` over a ``tutorial:`` block), so an exact-key read misses the block. Resolution
        follows what normalization actually pairs the type with, in order:

        - the block keyed **exactly** as the type is spelled -- whether the pair then renames to the
          main key or a refused rename keeps the alias on both sides, they move together (#137);
        - else the block under the type's **main key**, the spelling the type will normalize to. A
          non-block value squatting on the main key resolves here too (to no stamp): it refuses any
          alias-mate's rename in :meth:`__normalize` just the same;
        - else the **first alias-mate in document order** -- with two mate blocks, that is the one
          :meth:`__normalize` renames to the main key (the later mate's rename is refused, and it is
          carried inactive under its alias), hence the one the type ends up naming.

        :param data: the parsed JSON object, not yet touched by ``__init__``.
        :param resource_type: the raw payload's type, as spelled on disk; non-empty.
        :param plugins: the registry the document is about to be constructed with.
        :returns: the block value the normalized type will name -- possibly a non-dict for a
            malformed block, which the caller reads as no stamp -- or ``None`` when nothing matches.
        """
        if isinstance(data.get(resource_type), dict):
            return data[resource_type]
        main_key = plugins.main_key(resource_type)
        if main_key in data:
            return data[main_key]
        return next(
            (
                value
                for key, value in data.items()
                if key not in RESERVED_KEYS and isinstance(value, dict) and plugins.main_key(key) == main_key
            ),
            None,
        )

    @property
    def type(self) -> str:
        """The resource type selector (``Tutorial`` / ``ReferenceImages`` / ``Collection``); empty when
        the key is absent **or** present with a non-string value.

        Read by type rather than stringified ([[data-model#write-integrity]]): ``str()`` would turn a JSON
        ``null`` into the type ``"None"`` and a stray ``123`` into ``"123"``, each then naming an active
        block key (:attr:`active_block_key`), seeding the session claim set (:meth:`__seed_initial_claim`)
        and ordering serialization around a token no file ever carried. Reading such a value as *typeless*
        instead matches what the raw-payload reader has always required
        (:meth:`__raw_active_block_version`), and the document loads locked
        (:attr:`~LockReasonKind.INVALID_FIELD`) so an edit cannot save that emptiness over the
        malformed-but-recoverable original. An **empty string** is not malformed -- that is a genuinely
        typeless document, the state :meth:`new` starts in.
        """
        return coerced_str(self.core.get("type"))

    @property
    def plugins(self) -> PluginRegistry:
        """The plugins installed here ([[plugins#core-vs-plugin]]) -- the registry this document was
        opened with, used to normalize aliases ([[plugins#plugin-blocks]]).

        Read-only: identity, not active/inactive classification (which follows from :attr:`type` alone).
        Exposed so a caller building a type selector can pair its
        :attr:`~rehuco_core.plugins.PluginRegistry.main_keys` with this document's own block keys
        (:meth:`plugin_blocks`) -- the same registry :meth:`set_active_type` normalizes a chosen type
        against, so the selector offers exactly the spellings a switch would store."""
        return self.__plugins

    @property
    def id(self) -> str:
        """The resource UUID ([[data-model#stable-identity]]); minted by :meth:`new` or `.tc` import
        (:func:`~rehuco_core.tc_conversion.convert_tc`) -- empty string only for a document neither
        constructor built, e.g. a load-failure stub (:meth:`locked_stub_for_error`), or one whose stored
        ``id`` is not a string -- read empty and locked
        (:func:`~rehuco_core.rehu_locks.invalid_string_reasons`), rather than stringified into ``"None"``
        as this resource's stable identity."""
        return coerced_str(self.core.get("id"))

    @property
    def sources(self) -> list[dict[str, Any]]:
        """The ``sources`` list ([[field-schema#sources]]); empty when the key is absent, or present with
        a non-list value -- which locks (:data:`~rehuco_core.rehu_locks.INVALID_SOURCES_MESSAGE`), since
        it empties :attr:`title`/:attr:`publisher`/:attr:`url` in one stroke and the title setter would
        try to append an entry to it. Non-dict *entries* are tolerated unlocked: primary resolution skips
        them and every save carries them verbatim, so nothing coerced can overwrite them."""
        sources = self.core.get("sources", [])
        return sources if isinstance(sources, list) else []

    @property
    def primary_source(self) -> dict[str, Any] | None:
        """The canonical source, resolved permissively per [[field-schema#sources]].

        The first entry flagged ``primary: true`` wins; if none is flagged, the first entry
        is treated as primary; if there are no sources, ``None``. Non-object entries in a
        malformed ``sources`` are skipped in both passes rather than crashing the accessors
        ([[data-model#write-integrity]]).

        :returns: the primary source object, or ``None`` when there are no sources.
        """
        sources = self.sources
        for source in sources:
            if isinstance(source, dict) and source.get(PRIMARY_KEY) is True:
                return source
        return next((source for source in sources if isinstance(source, dict)), None)

    @property
    def source_records(self) -> list[Any]:
        """The ``sources`` entries as an editor shows them, **primary first** ([[field-schema#sources]]).

        The entry :attr:`primary_source` resolves (the first one flagged ``primary``, else the first
        object) leads, the rest follow in stored order, and each object comes back as a **copy with the
        ``primary`` key stripped**: position says which is primary, so an editor holds no flag to keep in
        step. Non-object entries are carried through in order behind it, so a save writes them back untouched.
        Writing the list back is :meth:`set_source_records`.
        """
        primary = self.primary_source
        records: list[Any] = [
            {key: value for key, value in source.items() if key != PRIMARY_KEY} if isinstance(source, dict) else source
            for source in self.sources
        ]
        if primary is not None:
            top = next(row for row, source in enumerate(self.sources) if source is primary)
            records.insert(0, records.pop(top))
        return records

    def set_source_records(self, records: Sequence[Any]) -> None:
        """Replace ``sources`` with ``records``, the **top object entry** becoming the primary
        ([[field-schema#sources]]).

        The whole list at once, like :meth:`set_collection_records`. Every object entry is copied without a
        stale ``primary`` key and the first one is flagged ``primary: true`` -- the same entry
        :attr:`primary_source` would resolve, so :attr:`title`/:attr:`publisher`/:attr:`url` read the top
        row's own values, empty or not. Non-object entries are carried through unflagged. An **empty** list
        removes the key rather than storing ``[]`` ([[field-schema#deferred-items]]). Nothing is deduplicated
        or merged here: :func:`duplicate_source_rows` only names the repeats.

        :param records: the entries to store, top first; copied, so a caller's own list is not adopted.
        """
        if not records:
            self.core.pop("sources", None)
            return
        stored: list[Any] = []
        flagged = False
        for record in records:
            if isinstance(record, dict):
                entry = {key: value for key, value in record.items() if key != PRIMARY_KEY}
                if not flagged:
                    entry[PRIMARY_KEY] = True
                    flagged = True
                stored.append(entry)
            else:
                stored.append(record)
        self.__core_or_create()["sources"] = stored

    @property
    def title(self) -> str:
        """The display title -- the primary source's ``title`` ([[field-schema#sources]]); empty if there
        is no source, or its ``title`` is present but not a string (which locks,
        :func:`~rehuco_core.rehu_locks.invalid_string_reasons`). Only the *primary* source is read, which
        is why only its strings are validated."""
        primary = self.primary_source
        return coerced_str(primary.get("title")) if primary else ""

    @title.setter
    def title(self, value: str) -> None:
        self.__primary_source_or_create()["title"] = value

    @property
    def publisher(self) -> str:
        """The primary source's ``publisher`` ([[field-schema#sources]]); empty if there is no source, or
        its ``publisher`` is present but not a string (which locks, as for :attr:`title`)."""
        primary = self.primary_source
        return coerced_str(primary.get("publisher")) if primary else ""

    @publisher.setter
    def publisher(self, value: str) -> None:
        self.__primary_source_or_create()["publisher"] = value

    @property
    def url(self) -> str:
        """The primary source's ``url`` ([[field-schema#sources]]); empty if there is no source, or its
        ``url`` is present but not a string (which locks, as for :attr:`title`)."""
        primary = self.primary_source
        return coerced_str(primary.get("url")) if primary else ""

    @url.setter
    def url(self, value: str) -> None:
        self.__primary_source_or_create()["url"] = value

    @property
    def site_id(self) -> str | None:
        """The primary source's ``site_id``, the store's own id for the item ([[assets#site-id]]); ``None`` if there
        is no source, it has none, or it is present but not a string (which locks,
        :func:`~rehuco_core.rehu_locks.invalid_scalar_reasons`)."""
        primary = self.primary_source
        return optional_str(primary.get(SITE_ID_KEY)) if primary else None

    @site_id.setter
    def site_id(self, value: str | None) -> None:
        if value is not None:
            self.__primary_source_or_create()[SITE_ID_KEY] = value
            return
        primary = self.primary_source
        if primary is not None:
            primary.pop(SITE_ID_KEY, None)

    def __primary_source_or_create(self) -> dict[str, Any]:
        """Return the mutable primary source, appending a new flagged entry to ``sources`` if none exists.

        :returns: the primary source dict ([[field-schema#sources]]), attached by reference to ``sources`` so
            mutating it in place is reflected on the next :meth:`save`.
        """
        primary = self.primary_source
        if primary is None:
            primary = {PRIMARY_KEY: True}
            self.__core_or_create().setdefault("sources", []).append(primary)
        return primary

    @property
    def active_block_key(self) -> str:
        """The **active** plugin block's key -- the one this document's ``type`` names
        ([[plugins#plugin-blocks]]); empty when the type is.

        The type's value *is* the key, which is why this is a plain read rather than a lookup: alias
        spellings were normalized away at construction (:meth:`__normalize`), so by the time anything
        asks, ``type`` and its block are spelled the same. A type no installed plugin claims keeps its
        own spelling and therefore still names its block -- which is what keeps active/inactive independent
        of what happens to be installed here.
        """
        return self.type

    @property
    def active_block(self) -> dict[str, Any]:
        """The active plugin block's own fields ([[plugins#plugin-blocks]]); an empty dict when the block
        is absent or malformed (not an object), or the document is typeless
        (:meth:`__stored_active_block`)."""
        block = self.__stored_active_block()
        return block if isinstance(block, dict) else {}

    def __stored_active_block(self) -> Any:
        """The value stored under :attr:`active_block_key`, exactly as :attr:`data` holds it -- and
        ``None`` on a **typeless** document, whatever a ``""`` key happens to carry (#166).

        The one place "an empty type names no block" is decided, for every path that resolves the active
        block by key. An empty ``type`` is a genuinely typeless document (:attr:`type`), and a ``""``-keyed
        top level is not a block any plugin or reader would ever resolve (#136, which is why
        :meth:`__active_block_or_create` refuses to create one) -- so it is foreign payload like any other
        unrecognized top-level key: enumerated **inactive** (:meth:`plugin_blocks`) and carried verbatim on
        save, never read, written or normalized as though it were this document's own block.

        :returns: the stored value -- possibly malformed, which each caller reads defensively
            ([[data-model#write-integrity]]) -- or ``None`` when there is no active block key.
        """
        return self.__data.get(self.active_block_key) if self.active_block_key else None

    def set_active_type(self, resource_type: str) -> None:
        """Switch the document's active type, **claiming** the newly-active block ([[plugins#plugin-blocks]]).

        The session seam the block persistence invariant turns on. Making a block active "claims" it: from
        here until the document closes, its key counts as having-been-active
        (:attr:`claimed_block_keys`), so if the user later switches away, that block is **dropped on
        save** rather than carried (:meth:`save`, :attr:`PluginBlock.dropped_on_save`). The switch is
        otherwise non-destructive -- the previously-active block is left in :attr:`data`, inactive and
        resurrectable, until the file closes, so switching back and forth is lossless until save.

        The newly-active block **is normalized on the way in** (:meth:`__normalize_active_block_scalars`,
        #167), exactly as construction normalizes the block a document opens at: a JSON ``null`` under a
        known optional scalar is dropped, so the active block never carries one into a
        :meth:`serialize` that forbids writing it ([[field-schema#deferred-items]]). This is a deliberate
        write into payload that was foreign a line earlier, and it is the same act as the claim above --
        activation is what gives this document standing over a block, so both the claim and the
        normalization attach to it. Nothing readable is lost either way, because ``null`` *is* absent
        under that mapping; what a later switch-back finds is a block missing a key that read as
        ``None`` before, which is the shape a save would have left anyway. Revert
        (:meth:`reload`) re-reads the file, so a dropped ``null`` returns whenever it is still on disk.

        The requested type is normalized to its plugin's declared main key
        (:meth:`~rehuco_core.plugins.PluginRegistry.main_key`), the same rewrite construction applies to a
        type read from disk (:meth:`__normalize`), so ``type`` and its block key stay one token and an
        alias claims the same key its main spelling would. An empty type is stored verbatim and claims
        nothing -- there is no block to claim. A **reserved key** is refused outright: ``core`` and
        ``format_version`` are grammar, not resource types ([[data-model#rehu-format]]), and storing one
        as the type would build, from a live session, the same refused-on-reopen state construction
        refuses in a payload (#135, :meth:`__check_reserved_keys`).

        The type-switching UI that drives this is #83's ([[plugins#plugin-blocks]]); this is the model seam
        it edits, exercised directly here.

        :param resource_type: the resource type to switch to (a main key or any alias spelling).
        :raises ValueError: if ``resource_type`` names a reserved key, which is not a resource type.
        """
        main_key = self.__plugins.main_key(resource_type)
        if main_key in RESERVED_KEYS:
            raise ValueError(f"{main_key!r} is a reserved key rather than a resource type.")
        self.__core_or_create()["type"] = main_key
        if main_key:
            self.__claimed_keys.add(main_key)
            self.__normalize_active_block_scalars()

    def __seed_initial_claim(self) -> None:
        """Claim the type the document opened at, at construction ([[plugins#plugin-blocks]]).

        A block active from the document's first moment has "been active this session" as much as one
        switched to later, so it is claimed too -- which is what makes the *former* active type drop on
        save once abandoned (the worked example's step 1). A type-less document (an empty or locked stub)
        claims nothing.
        """
        if self.active_block_key:
            self.__claimed_keys.add(self.active_block_key)

    @property
    def claimed_block_keys(self) -> frozenset[str]:
        """The block keys made active at least once this session -- document open to close
        ([[plugins#plugin-blocks]]).

        Seeded with the type the document opened at, grown by each :meth:`set_active_type`, and reset to
        the freshly-read type by :meth:`reload` (revert begins a clean session, the deliberate answer to
        "what does the claim set do on revert"). A key here that is no longer the active type is a
        **claimed-then-abandoned** block, dropped on the next save; the current active key is in the set
        too. Exposed read-only (a copy) for callers that classify a block by its fate
        (:attr:`PluginBlock.dropped_on_save`) without reaching into session state."""
        return frozenset(self.__claimed_keys)

    def __coerced_active_block_version(self) -> int | None:
        """The active block's own ``format_version``, defensively coerced -- the block-scoped sibling
        of :meth:`__coerced_version` ([[plugins#plugin-blocks]]).

        :returns: the stamped version (``0`` if absent or malformed), or ``None`` when there is no
            active block at all -- the document is typeless, or the key is not present in :attr:`data`.
        """
        if not self.active_block_key or self.active_block_key not in self.__data:
            return None
        stamp = stamped_version(self.active_block)
        return stamp if stamp is not None else 0

    def plugin_blocks(self) -> list[PluginBlock]:
        """Enumerate this document's plugin blocks, each classified active or inactive ([[plugins#plugin-blocks]]).

        A block is any top-level key outside :data:`~rehuco_core.plugins.RESERVED_KEYS` whose value is a JSON object --
        which is what tells a block apart from an ordinary unknown top-level key: a stray scalar or list
        is carried verbatim but is not a block. Because the common fields live in ``core`` rather than at
        the top level, no list of their names is consulted, and a common field this build has never heard
        of can never be mistaken for a block.

        At most one block is active: the one :attr:`active_block_key` names, **regardless of whether a
        matching plugin is installed**. Every other block is inactive even when its own plugin *is*
        installed -- a ``reference_images:`` block inside an ``audiopack``-typed file is inactive, and
        treated as unknown, because the file's type isn't reference-images. Installed-ness only decides
        whether the *active* block renders richly or falls back to the generic editor
        ([[plugins#fallback-editor]]); it never promotes an inactive block to active.

        A **typeless** document has no active block at all, and a ``""``-keyed top level does not become
        one (#166, :meth:`__stored_active_block`): it is enumerated here like any other foreign block,
        inactive and carried, rather than resolving as the block an empty ``type`` names.

        Each block also carries whether it was **claimed** this session
        (:attr:`PluginBlock.claimed`) -- active at some point since the document opened -- which is what
        splits the inactive blocks into the *carried* (never claimed, foreign payload) and the *dropped*
        (claimed then abandoned) on save ([[plugins#plugin-blocks]], :meth:`save`).

        :returns: the blocks, in document order.
        """
        active_key = self.active_block_key
        return [
            PluginBlock(
                key=key, fields=value, active=bool(active_key) and key == active_key, claimed=key in self.__claimed_keys
            )
            for key, value in self.__data.items()
            if key not in RESERVED_KEYS and isinstance(value, dict)
        ]

    def inactive_blocks(self) -> list[PluginBlock]:
        """This document's non-active plugin blocks ([[plugins#plugin-blocks]]).

        Two kinds, told apart by :attr:`PluginBlock.dropped_on_save`: a **never-claimed** block is foreign
        payload the file is merely custodian of and is **carried verbatim** on :meth:`save`, while one
        **claimed then abandoned** this session (switched to and away from) is **dropped on save** -- by
        making it active and leaving it the user asserted the file is no longer that type. Both stay in
        :attr:`data`, inactive and resurrectable, until the file closes ([[plugins#plugin-blocks]]).

        :returns: the inactive blocks, in document order.
        """
        return [block for block in self.plugin_blocks() if not block.active]

    def active_field(self, key: str, default: Any = None) -> Any:
        """Read a value from the active plugin block ([[plugins#plugin-blocks]]).

        Generic value access only -- **not** the block save invariant (#82, [[plugins#plugin-blocks]]).

        :param key: the key to read inside the block.
        :param default: value to return when the block or key is absent.
        :returns: the stored value, or ``default`` when absent.
        """
        return self.active_block.get(key, default)

    def set_active_field(self, key: str, value: Any) -> None:
        """Write a value into the active plugin block ([[plugins#plugin-blocks]]), creating the block if it
        is absent or malformed.

        Generic value access only -- **not** the block save invariant (#82, [[plugins#plugin-blocks]]).

        :param key: the key to write inside the block.
        :param value: the value to store.
        :raises ValueError: if the document's :attr:`type` is unset -- there is no block to write into.
        """
        self.__active_block_or_create()[key] = value

    def remove_active_field(self, key: str) -> bool:
        """Delete a key from the active plugin block ([[plugins#plugin-blocks]]).

        Generic value access only -- **not** the block save invariant (#82, [[plugins#plugin-blocks]]).
        Used to drop an unrecognized field the user explicitly discards via the fallback editor's remove
        action ([[plugins#fallback-editor]], #28); an unremoved unknown field is otherwise carried
        verbatim on round-trip.

        :param key: the key to delete inside the block.
        :returns: ``True`` if the key was present and removed, ``False`` if the key was absent, or there is
            no active block to remove it from -- a typeless document included (#166).
        """
        block = self.__stored_active_block()
        if isinstance(block, dict) and key in block:
            del block[key]
            return True
        return False

    def remove_block(self, key: str) -> bool:
        """Drop a whole **inactive** plugin block from the document ([[plugins#fallback-editor]], #84).

        The block-level sibling of :meth:`remove_active_field`: where that drops one unrecognized key
        *inside* the active block, this drops an entire inactive block the file was merely custodian of --
        the explicit *drop* half of the fallback editor's carry-vs-drop choice, for a foreign block the
        user does not want carried. The active block is never droppable this way (a file always keeps the
        block its own ``type`` names), nor is a reserved key (``core``/``format_version`` are not blocks),
        so either is refused rather than deleted. A **typeless** document has no active block to protect,
        so its ``""``-keyed payload, if any, is droppable like the foreign block it is (#166,
        :meth:`__stored_active_block`) -- the refusal guards a real active block, not an empty key.

        A plain deletion of the top-level key, marking nothing on its own: the caller
        (`RehuDocumentModel.drop_inactive_block`) is what dirties the model, and a :meth:`reload`/revert
        restores the block from disk, exactly like a dropped unknown field.

        :param key: the inactive block's top-level key to delete.
        :returns: ``True`` if an inactive block by that key was present and removed, ``False`` if ``key``
            names the active block, a reserved key, an absent key, or a non-object value (not a block).
        """
        if key in RESERVED_KEYS or (self.active_block_key and key == self.active_block_key):
            return False
        if isinstance(self.__data.get(key), dict):
            del self.__data[key]
            return True
        return False

    def __active_block_or_create(self) -> dict[str, Any]:
        """Return the mutable active block, installing a fresh one when absent or malformed.

        A fresh block is **stamped** with its plugin's current block ``format_version`` at creation --
        whatever builds a payload stamps it ([[data-model#schema-version]]'s stamp-where-known rule), the
        same stamp the ``.tc`` mapping writes on the blocks it builds. Left unstamped, the block would
        read as v0 on the next load and be run through migrations that real v0 data earned but a
        current-layout block did not (#134's data-loss chain). An *existing* block is returned as-is --
        its stamp is the migration path's business (:meth:`__migrate_active_block`), never rewritten here.

        Refused outright on a **typeless** document: with no active key, the only place to write would be
        the ``""``-keyed top level, which is not a block any plugin or reader would ever resolve (#136).
        The agent never offers plugin fields without a type, so this is a caller-misuse guard, not a
        recoverable state.

        :returns: the block dict, attached by reference to ``data`` so mutating it in place is reflected
            on the next :meth:`save`.
        :raises ValueError: if the document's :attr:`type` is unset.
        """
        if not self.active_block_key:
            raise ValueError("Cannot write a plugin field on a typeless document.")
        block = self.__data.get(self.active_block_key)
        if not isinstance(block, dict):
            block = {}
            block[FORMAT_VERSION_KEY] = current_block_version(self.active_block_key)
            self.__data[self.active_block_key] = block
        return block

    def active_user_field(self, key: str, default: Any = None) -> Any:
        """Read a **per-user** value from the active block's ``users`` map, for this document's own
        username ([[field-schema#per-user-shared]]).

        The per-user sibling of :meth:`active_field`: where that reads a shared field sitting inline in the
        block, this reaches into ``active_block["users"][<username>]`` (block layout v1). Reading one
        user's value never sees another's, and an absent block, an absent ``users`` map, an absent user, or
        an absent key all read as ``default`` -- so an uninstalled or blockless type answers sanely rather
        than crashing, the same defensive read every accessor here gives ([[data-model#write-integrity]]).

        :param key: the per-user key to read inside this user's sub-map.
        :param default: value to return when the block, the ``users`` map, this user, or the key is absent.
        :returns: the stored value, or ``default`` when absent.
        """
        return self.user_field(self.__username, key, default)

    def user_field(self, username: str, key: str, default: Any = None) -> Any:
        """Read a **per-user** value for the given ``username`` ([[field-schema#per-user-shared]], #410).

        :meth:`active_user_field` for a caller that serves several users -- a node answering each user's
        request, a progress write naming whose progress it records -- where the document's own username,
        fixed at construction, is only the agent's identity. Same defensive read: anything absent or
        malformed reads as ``default``.

        :param username: whose submap to read.
        :param key: the per-user key to read inside that user's sub-map.
        :param default: value to return when the block, the ``users`` map, the user, or the key is absent.
        :returns: the stored value, or ``default`` when absent.
        """
        return self.__active_user_map(username).get(key, default)

    def set_active_user_field(self, key: str, value: Any) -> None:
        """Write a **per-user** value into the active block's ``users`` map, under this document's own
        username ([[field-schema#per-user-shared]]), creating the block, the ``users`` map, and this user's
        sub-map on demand.

        The per-user sibling of :meth:`set_active_field`. A ``users`` map or a per-user sub-map that is
        present but malformed (not an object) is replaced rather than crashed on, the same way
        :meth:`set_active_field` replaces a malformed block ([[data-model#write-integrity]]).

        ``None`` **removes** the key instead of writing a JSON ``null`` (:meth:`set_user_field`).

        :param key: the per-user key to write inside this user's sub-map.
        :param value: the value to store, or ``None`` to remove the key.
        :raises ValueError: if the document's :attr:`type` is unset -- there is no block to write into.
        """
        self.set_user_field(self.__username, key, value)

    def set_user_field(self, username: str, key: str, value: Any) -> None:
        """Write a **per-user** value for the given ``username`` ([[field-schema#per-user-shared]], #410),
        creating the block, the ``users`` map, and that user's sub-map on demand.

        ``None`` **removes** the key rather than storing a JSON ``null``: an unset per-user field is an
        absent key, the same rule the typed scalar properties keep for shared fields
        ([[field-schema#deferred-items]]). The rule lives here, in core, so the agent's form, the node and a
        progress write all clear a field the same way; removing never creates a submap
        (:meth:`remove_user_field`).

        :param username: whose submap to write.
        :param key: the per-user key to write inside that user's sub-map.
        :param value: the value to store, or ``None`` to remove the key.
        :raises ValueError: if the document's :attr:`type` is unset and ``value`` is not ``None``.
        """
        if value is None:
            self.remove_user_field(username, key)
            return
        self.__active_user_or_create(username)[key] = value

    def __active_user_or_create(self, username: str) -> dict[str, Any]:
        """Return ``username``'s mutable per-user sub-map, installing the ``users`` map and the sub-map when
        either is absent or malformed.

        :param username: whose submap to return.
        :returns: the per-user dict, attached by reference into ``data`` so mutating it in place is
            reflected on the next :meth:`save`.
        """
        users = self.__active_users_or_create()
        user = users.get(username)
        if not isinstance(user, dict):
            user = {}
            users[username] = user
        return user

    def __active_user_map(self, username: str) -> dict[str, Any]:
        """This document's per-user submap **as stored** ([[field-schema#per-user-shared]]), or an empty
        dict when the block, the ``users`` map, or this user is absent or malformed.

        The **non-creating** half of the pair, distinct from :meth:`__active_user_or_create`: it never
        installs a submap, so merely reading a per-user field, validating one
        (:func:`~rehuco_core.rehu_locks.invalid_scalar_reasons`), or removing one cannot make a document
        dirty by touching payload it was only asked to inspect. Every path that resolves this user's
        submap without writing goes through here -- :meth:`active_user_field`,
        :meth:`remove_active_user_field`, and :attr:`lock_reasons` -- so the "absent block, absent map,
        absent user, malformed anything" walk is written once rather than three times.

        A **present** submap is returned by reference (the empty stand-in is not, which is exactly why
        it stands in for nothing): deleting through it edits the document, while deleting through the
        stand-in is the no-op the absent case wants.

        :param username: whose submap to resolve."""
        users = self.active_block.get(USERS_KEY)
        user = users.get(username) if isinstance(users, dict) else None
        return user if isinstance(user, dict) else {}

    def remove_active_user_field(self, key: str) -> bool:
        """Delete a **per-user** key from this document's own user submap ([[field-schema#per-user-shared]]);
        the per-user sibling of :meth:`remove_active_field`. Only this user's submap is touched, never
        another's -- the same isolation :meth:`active_user_field` reads under.

        :param key: the per-user key to delete inside this user's submap.
        :returns: ``True`` if the key was present and removed, ``False`` if the block, the ``users`` map,
            this user, or the key was absent.
        """
        return self.remove_user_field(self.__username, key)

    def remove_user_field(self, username: str, key: str) -> bool:
        """Delete a **per-user** key from ``username``'s submap (#410); :meth:`remove_active_user_field` for
        a caller serving several users. Never creates anything, so removing an absent key leaves the
        document unchanged.

        :param username: whose submap to edit.
        :param key: the per-user key to delete.
        :returns: ``True`` if the key was present and removed, ``False`` otherwise.
        """
        user = self.__active_user_map(username)
        if key in user:
            del user[key]
            return True
        return False

    @property
    def collections(self) -> list[CollectionEntry]:
        """This resource's **collection memberships**, resolved for display ([[field-schema#sources]]).

        A collection is publisher-defined and belongs to nobody, so its entries sit inline in the active
        block, alongside the shared flags. A **display projection**, sorted by ``index`` then ``title``,
        that never touches the stored records -- whatever else an entry carries (the cached ``url`` the
        collection itself owns) stays in the document untouched. The records an editor writes back into
        are :attr:`collection_records` (#235).
        """
        return collection_entries(self.active_field(COLLECTIONS_KEY))

    @property
    def collection_records(self) -> list[dict[str, Any]]:
        """This resource's collection memberships **as stored** ([[field-schema#sources]]) -- what the
        memberships editor binds to, where :attr:`collections` is what the viewer binds to (#235).

        Returned **by reference**, in stored order, so an editor can recognize the record a row was built
        from; writing one back is :meth:`set_collection_records`, which expects the merged copies rather
        than in-place mutation ([[data-model#write-integrity]]).
        """
        return collection_records(self.active_field(COLLECTIONS_KEY))

    def set_collection_records(self, records: Sequence[dict[str, Any]]) -> None:
        """Replace this resource's collection memberships with ``records`` ([[field-schema#sources]]).

        The whole list at once, because that is the shape a table edit produces: a row inserted, dropped
        or retyped is one new list, and diffing it back to per-record writes would buy nothing a caller
        can use. An **empty** list removes the key rather than storing ``[]`` -- absent is not empty
        ([[field-schema#deferred-items]]), and a resource belonging to no series should read the same way
        one imported from a ``.tc`` with no collection does.

        :param records: the records to store, in the order to store them; copied into a fresh list, so a
            caller's own list is not adopted and later mutations of it cannot reach the document.
        :raises ValueError: if there are records to write and the document's :attr:`type` is unset --
            there is no block to write them into. Clearing a typeless document's memberships is instead a
            no-op: there is nothing there to remove.
        """
        if not records:
            self.remove_active_field(COLLECTIONS_KEY)
            return
        self.set_active_field(COLLECTIONS_KEY, list(records))

    @property
    def learning_paths(self) -> list[LearningPathEntry]:
        """The learning paths **this document's identity sees**, resolved for display
        ([[field-schema#learning-path-ownership]]).

        A learning path is somebody's, so its entries live in the active block's ``users`` map and
        ownership is structural. This reads :attr:`username`'s own entries, its subscriptions (resolved
        against whichever owned entry in the block carries that ``ref``), and the reserved ``public``
        scope -- never another identity's private paths (:func:`~rehuco_core.visible_learning_paths`).

        Stored like :attr:`collections` and read-only for the same reason, but a different thing and so a
        different type: a path is owned, a collection isn't. Note that a
        freshly imported document files its paths under the **unknown** identity while this reads the
        *current* one, so a just-converted ``.tc`` shows none of them until the two names agree -- the
        identity-collapse item in [[field-schema#deferred-items]], equally true of an imported rating.
        """
        return visible_learning_paths(self.learning_path_records, username=self.__username)

    @property
    def learning_path_records(self) -> dict[str, list[dict[str, Any]]]:
        """Every scope's learning-path records in the active block, **as stored**
        ([[field-schema#learning-path-ownership]]) -- what the memberships editor binds to, where
        :attr:`learning_paths` is what the viewer binds to (#235).

        Not the ``users`` map: the learning-path slice of it, keyed by scope. The map also holds ratings
        and per-user flags, and an editor handed the whole thing would be handed the power to lose them
        ([[data-model#write-integrity]]). Every scope is here, not just the visible ones -- *what is in
        this file* is a different question from *what am I in*, and the editor's all-scopes view is the
        one that asks it.

        Returned with the records **by reference**, so an editor can recognize the record a row was built
        from; writing them back is :meth:`set_learning_path_records`.
        """
        return learning_path_records_by_scope(self.active_block.get(USERS_KEY))

    def set_learning_path_records(self, records_by_scope: Mapping[str, Sequence[dict[str, Any]]]) -> None:
        """Replace the active block's learning-path records, scope by scope
        ([[field-schema#learning-path-ownership]]).

        The mapping is the **whole** picture: a scope that carries records today and is absent (or empty)
        here has its :data:`~rehuco_core.learning_path_entries.LEARNING_PATHS_KEY` removed, which is how
        the last path leaving a scope stops being ``learning_paths: []``. Only that key is ever touched --
        a scope's rating and flags sit beside it and are none of this field's business -- and a scope
        submap left holding *nothing at all* is dropped too, so subscribing and then unsubscribing leaves
        no empty identity behind that the file never had.

        :param records_by_scope: the records to store per scope, in the order to store them; each list is
            copied, so a caller's own lists are not adopted.
        :raises ValueError: if there are records to write and the document's :attr:`type` is unset --
            there is no block to write them into.
        """
        wanted = {scope: list(records) for scope, records in records_by_scope.items() if records}
        if not wanted and not self.learning_path_records:
            return
        users = self.__active_users_or_create()
        for scope in [*users, *wanted]:
            user = users.get(scope)
            if not isinstance(user, dict):
                user = {}
                users[scope] = user
            records = wanted.get(scope)
            if records:
                user[LEARNING_PATHS_KEY] = records
            else:
                user.pop(LEARNING_PATHS_KEY, None)
            if not user:
                del users[scope]

    def next_learning_path_ref(self) -> int:
        """The next free learning-path slot for this **file** ([[field-schema#learning-path-ownership]]).

        File-scoped, not block-scoped: :data:`~rehuco_core.learning_path_entries.REF_KEY` is unique across
        every block in the file, and keeping it so is the invariant of whoever *mints* one -- a per-block
        migration can only promise as much as the one block it is handed
        (:func:`~rehuco_core.migrations.shared.migrate_learning_path_refs`), so a writer that can see the
        whole file is what closes the gap. Every top-level object is scanned, the reserved keys included:
        a slot taken by a block this build has no plugin for is taken all the same.

        One past the highest slot in use, rather than the lowest free one: a reused slot is a
        subscription silently re-pointed at a different path, where an ever-climbing counter can at worst
        leave a gap nothing reads.

        :returns: the slot to mint the next owned path with; ``1`` for a file holding none.
        """
        highest = 0
        for block in self.__data.values():
            if not isinstance(block, dict):
                continue
            for records in learning_path_records_by_scope(block.get(USERS_KEY)).values():
                for record in records:
                    highest = max(highest, learning_path_ref(record) or 0)
        return highest + 1

    def __active_users_or_create(self) -> dict[str, Any]:
        """Return the active block's mutable ``users`` map, installing it when absent or malformed.

        The scope-agnostic half of :meth:`__active_user_or_create`, which reaches one identity's submap:
        a learning-path write spans every scope in the block (an owner's record, a subscriber's ``ref``,
        the reserved ``public`` copy), so it takes the map itself.

        :returns: the ``users`` map, attached by reference into ``data``.
        :raises ValueError: if the document's :attr:`type` is unset.
        """
        block = self.__active_block_or_create()
        users = block.get(USERS_KEY)
        if not isinstance(users, dict):
            users = {}
            block[USERS_KEY] = users
        return users

    def __normalize(self) -> None:
        """Rewrite alias spellings to their plugin's main key, in place, at construction
        ([[plugins#plugin-blocks]]).

        Prior art from TutCatalog5 (`base_item.py`'s ``KEY``): a plugin *declares* its keys rather than
        having one derived from its name, the first is the main key, and storing rewrites an alias to it
        -- a rename/migration path for free, and the only way to express a key like ``daz3d`` that is the
        snake_case of no type name at all.

        Doing this on the way **in** rather than on the way out is what buys the rest of this class its
        simplicity: from here on the document is canonical, so :attr:`active_block_key` is a read and
        :meth:`plugin_blocks` classifies by plain key identity, with the registry out of the picture. The
        on-disk rewrite still happens -- ``__data`` is the source of truth :meth:`save` dumps.

        A block whose main key is **already taken** keeps its alias spelling rather than clobbering the
        occupant (or another alias racing it for the same key). It is then simply a different key, so it
        classifies inactive and is carried verbatim -- foreign payload, which is what it looks like.

        ``core["type"]`` normalizes with its block or not at all: rewriting the type while its block's
        rename was refused would silently re-point the active type at the occupant and orphan the block
        it was paired with, so a refused rename keeps the alias spelling on both sides (#137).
        """
        taken = set(self.__data)
        renames: dict[str, str] = {}
        for key, value in self.__data.items():
            if key in RESERVED_KEYS or not isinstance(value, dict):
                continue
            main_key = self.__plugins.main_key(key)
            if main_key == key:
                continue
            if main_key in taken:
                LOG.warning("Not normalizing block %r to %r: that key is already present", key, main_key)
                continue
            renames[key] = main_key
            taken.add(main_key)
        self.__normalize_type(renames)
        if not renames:
            return
        # rebuild rather than pop/insert, so a renamed block keeps its position instead of jumping to
        # the end of the file on the next save
        normalized = {renames.get(key, key): value for key, value in self.__data.items()}
        self.__data.clear()
        self.__data.update(normalized)

    def __normalize_type(self, renames: dict[str, str]) -> None:
        """Rewrite an alias-spelled ``core["type"]`` to its plugin's main key -- but only when that
        leaves the type paired with the same block (:meth:`__normalize`, [[plugins#plugin-blocks]]).

        The type and its block key are one token, so they normalize together: when the alias-keyed
        block is in ``renames`` the pair moves as one, and when no block sits under the alias spelling
        there is nothing to unpair. Only the refused-rename case -- an alias-keyed block whose main key
        another block already owns -- keeps the alias, because rewriting the type alone would re-point
        it at the occupant and orphan its own block (#137).

        :param renames: the alias -> main-key block renames :meth:`__normalize` is about to apply.
        """
        core = self.__data.get(CORE_BLOCK_KEY)
        if not isinstance(core, dict):
            return
        resource_type = core.get("type")
        if not isinstance(resource_type, str) or not resource_type:
            return
        main_key = self.__plugins.main_key(resource_type)
        if main_key == resource_type:
            return
        if resource_type in renames or not isinstance(self.__data.get(resource_type), dict):
            core["type"] = main_key
            return
        LOG.warning("Not normalizing type %r to %r: its block kept the alias key", resource_type, main_key)

    def __migrate_active_block(self) -> None:
        """Bring the **active** block up to its plugin's ``current_block_version``, in place, at
        construction -- the per-block mirror of the file-wide upgrade-on-load step
        ([[plugins#plugin-blocks]], [[data-model#schema-version]]).

        Only the active block is ever touched: an inactive block has no standing to be restamped by a
        plugin that is not even reading it (:meth:`inactive_blocks`), and a type no installed plugin
        declares has no ``current_block_version`` to migrate toward -- both cases are simply skipped,
        leaving the block exactly as constructed.
        """
        if self.__plugins.resolve(self.active_block_key) is None:
            return
        block = self.__data.get(self.active_block_key)
        if isinstance(block, dict):
            migrate_block_data(block, self.active_block_key, self.__username)

    def __normalize_optional_scalars(self) -> None:
        """Drop a JSON ``null`` stored under any known optional scalar, in place, at construction
        ([[field-schema#deferred-items]]).

        The whole-document pass: ``core`` plus whichever block is active at construction. A block that
        becomes active *later* gets the block-scoped half on the switch itself
        (:meth:`__normalize_active_block_scalars`), so the contract below holds of every block this
        document ever writes, not only the one it opened at (#167).

        The absent-on-disk ↔ ``None``-in-code mapping's read half: ``null`` is *accepted* on disk but **is**
        the in-memory ``None``, and ``None`` is never written -- so a loaded ``null`` normalizes to absent
        here, matching what a cleared scalar leaves and letting :meth:`save` round-trip a ``null`` file to
        one without the key. Only the reserved ``core`` block (the primary source's ``site_id`` included) and the
        **active** block's own scalars (its shared fields and *this* user's ``rating``) are touched: an inactive
        block or another user's submap is foreign payload, carried verbatim ([[plugins#plugin-blocks]],
        [[field-schema#per-user-shared]]).
        """
        core = self.__data.get(CORE_BLOCK_KEY)
        if isinstance(core, dict):
            self.__drop_null_keys(core, (*OPTIONAL_INT_CORE_KEYS, *OPTIONAL_STR_CORE_KEYS))
        primary = self.primary_source
        if primary is not None:
            self.__drop_null_keys(primary, OPTIONAL_STR_SOURCE_KEYS)
        self.__normalize_active_block_scalars()

    def __normalize_active_block_scalars(self) -> None:
        """Drop a JSON ``null`` stored under any known optional scalar of the **active** block, in place
        -- the block-scoped half of :meth:`__normalize_optional_scalars`, run again by
        :meth:`set_active_type` on whichever block a switch just made active (#167).

        A block only earns this while it *is* the active one: an inactive block or another user's submap
        is foreign payload, carried verbatim ([[plugins#plugin-blocks]], [[field-schema#per-user-shared]]).
        Which is why the switch is where it re-runs -- normalizing a block ahead of its activation would
        edit payload this document has no standing over, and normalizing it never would let the file the
        switch saves carry a ``null`` the "``None`` is never written" contract forbids.
        """
        block = self.__stored_active_block()
        if isinstance(block, dict):
            self.__drop_null_keys(block, (*OPTIONAL_INT_BLOCK_KEYS, *OPTIONAL_STR_BLOCK_KEYS))
            # an asset scalar only where the type declares it: another type's ``kind`` is not this build's to drop
            declared = self.__plugins.field_names(self.active_block_key)
            self.__drop_null_keys(block, [key for key in OPTIONAL_ASSET_SCALAR_KEYS if key in declared])
            users = block.get(USERS_KEY)
            user = users.get(self.__username) if isinstance(users, dict) else None
            if isinstance(user, dict):
                self.__drop_null_keys(user, OPTIONAL_INT_USER_KEYS)

    @staticmethod
    def __drop_null_keys(block: dict[str, Any], keys: Sequence[str]) -> None:
        """Delete each of ``keys`` from ``block`` when it is present with a JSON ``null`` value."""
        for key in keys:
            if block.get(key) is None and key in block:
                del block[key]

    @property
    def authors(self) -> list[AuthorEntry]:
        """The shared ``authors`` list ([[field-schema#authors]]); empty when absent.

        Entries are tolerantly **string-or-record** ([[field-schema#authors]]): a plain name string
        passes through, and a ``{"name": <str>, "url"?: <str>}`` record is preserved so an
        author-page URL survives a read rather than being flattened. Anything else -- a number,
        ``None``, a list, a record without a string ``name`` -- is a malformed entry and is
        **skipped**, the same defensive coercion ``sources`` applies to a non-object entry
        ([[data-model#write-integrity]]): a getter must never crash on a value's type, and skipping
        is safer than inventing a name by stringifying it. This shapes *reading* only -- the backing
        list is untouched, so an unedited document round-trips byte-identical
        ([[data-model#write-integrity]]). A present ``authors`` the getter has to coerce this way is
        exactly what :attr:`lock_reasons` reports as an :attr:`~LockReasonKind.INVALID_FIELD`, so the
        coerced reading is safe to display but the document loads **locked** rather than letting an edit
        save the coerced list over the original. Which entries count is asked of one predicate,
        :func:`~rehuco_core.rehu_locks.is_author_entry`, by both this getter and that check: split, the
        two could disagree about a single entry, and the disagreement's shape decides whether the
        document merely locks for nothing or saves a shortened list unlocked.
        """
        authors = self.core.get("authors", [])
        if not isinstance(authors, list):
            return []
        return [entry for entry in authors if is_author_entry(entry)]

    @authors.setter
    def authors(self, value: Sequence[AuthorEntry]) -> None:
        self.__core_or_create()["authors"] = [self.__canonical_author(entry) for entry in value]

    @staticmethod
    def __canonical_author(entry: AuthorEntry) -> AuthorEntry:
        """Reduce one entry to its canonical minimal form for storage ([[field-schema#authors]]).

        A record is written only when it carries a URL; a record reduced to a bare name -- no
        ``url``, or a non-string/empty one -- is written back as a plain string, so "are all entries
        simple?" stays a trivial test (:func:`authors_comma_editable`). A plain string, and anything
        this build does not recognize as an author record, pass through untouched: the setter is a
        lossless write boundary, while the *reading* :attr:`authors` getter is where a malformed
        entry is skipped.
        """
        if isinstance(entry, dict) and isinstance(entry.get("name"), str):
            url = entry.get("url")
            return {"name": entry["name"], "url": url} if isinstance(url, str) and url else entry["name"]
        return entry

    @property
    def released(self) -> str | None:
        """The partial-precision content release date ([[field-schema#field-mapping]]), as stored; ``None``
        when absent or JSON ``null`` -- absent is not ``""`` ([[field-schema#deferred-items]]). A present
        non-string is malformed -> ``None`` and locks the document (:attr:`~LockReasonKind.INVALID_FIELD`)."""
        return optional_str(self.core.get("released"))

    @released.setter
    def released(self, value: str | None) -> None:
        self.__set_or_delete(self.__core_or_create(), "released", value)

    @property
    def created(self) -> str:
        """When this record was first written ([[field-schema#record-timestamps]]), as stored; empty if
        absent, or present with a non-string value -- which locks
        (:func:`~rehuco_core.rehu_locks.invalid_string_reasons`), so a stamp nobody can read is not
        replaced by an empty one.

        Stamped by :meth:`save` on the write that first creates the record's file (#168); the setter
        stays public for the same reason :attr:`updated`'s does."""
        return coerced_str(self.core.get("created"))

    @created.setter
    def created(self, value: str) -> None:
        self.__core_or_create()["created"] = value

    @property
    def updated(self) -> str:
        """When this record was last edited ([[field-schema#record-timestamps]]), as stored; empty if
        absent, or present with a non-string value, which locks like :attr:`created`'s does -- and the
        lock is what keeps :meth:`save`'s refresh from being the write that discards it.
        Refreshed by :meth:`save` when the save actually changes the record (#142); the setter
        stays public for seeding paths that know better (`.tc` import writes the file's own mtime)."""
        return coerced_str(self.core.get("updated"))

    @updated.setter
    def updated(self, value: str) -> None:
        self.__core_or_create()["updated"] = value

    @staticmethod
    def __utc_now_timestamp() -> str:
        """The current moment as the second-precision UTC ISO-8601 string the record timestamps store
        ([[field-schema#record-timestamps]]), e.g. ``"2026-07-23T09:30:00Z"`` -- the same spelling
        `.tc` import seeds ``created``/``updated`` with (:class:`~rehuco_core.tc_conversion.TcConverter`),
        so a stamped and a seeded value are indistinguishable in format."""
        return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    @staticmethod
    def __set_or_delete(block: dict[str, Any], key: str, value: Any) -> None:
        """Write ``value`` under ``key``, or **delete** the key when ``value`` is ``None`` -- the
        absent-on-disk ↔ ``None``-in-code mapping ([[field-schema#deferred-items]]): ``None`` is never
        written, so clearing an optional scalar leaves no key rather than a ``null``."""
        if value is None:
            block.pop(key, None)
        else:
            block[key] = value

    def __set_active_or_remove(self, key: str, value: Any) -> None:
        """Write ``value`` into the active plugin block, or **remove** the key when ``value`` is ``None`` --
        the block-scalar sibling of :meth:`__set_or_delete` ([[field-schema#deferred-items]])."""
        if value is None:
            self.remove_active_field(key)
        else:
            self.set_active_field(key, value)

    @property
    def original_size(self) -> int | None:
        """Measured total size, in bytes, of the complete download ([[field-schema#duration-size]]);
        ``None`` when absent (e.g. a Collection, which has none of its own) or JSON ``null`` -- absent is
        not ``0`` ([[field-schema#deferred-items]]). A present non-int coerces to ``None`` for display and
        locks the document (:attr:`~LockReasonKind.INVALID_FIELD`), so an edit never saves the coerced
        ``None`` over a recoverable original ([[data-model#write-integrity]])."""
        return optional_int(self.core.get("original_size"))

    @original_size.setter
    def original_size(self, value: int | None) -> None:
        self.__set_or_delete(self.__core_or_create(), "original_size", value)

    @property
    def current_size(self) -> int | None:
        """Disk space, in bytes, currently used by this copy ([[field-schema#duration-size]]); ``None``
        when absent or JSON ``null`` -- absent is not ``0`` ([[field-schema#deferred-items]]). A present
        non-int coerces to ``None`` for display and locks ([[data-model#write-integrity]])."""
        return optional_int(self.core.get("current_size"))

    @current_size.setter
    def current_size(self, value: int | None) -> None:
        self.__set_or_delete(self.__core_or_create(), "current_size", value)

    @property
    def original_duration(self) -> int | None:
        """Measured total running time, in integer seconds, of the complete download
        ([[field-schema#duration-size]]); a shared field on the active plugin block. ``None`` when absent
        or JSON ``null``; a present non-int coerces to ``None`` for display and locks
        ([[field-schema#deferred-items]])."""
        return optional_int(self.active_field("original_duration"))

    @original_duration.setter
    def original_duration(self, value: int | None) -> None:
        self.__set_active_or_remove("original_duration", value)

    @property
    def current_duration(self) -> int | None:
        """Integer seconds still on disk for this copy ([[field-schema#duration-size]]); a shared field on
        the active plugin block. ``None`` when absent or JSON ``null``; a present non-int coerces to ``None``
        and locks ([[field-schema#deferred-items]])."""
        return optional_int(self.active_field("current_duration"))

    @current_duration.setter
    def current_duration(self, value: int | None) -> None:
        self.__set_active_or_remove("current_duration", value)

    @property
    def advertised_duration(self) -> int | None:
        """The coarse web-claimed running time in integer seconds ([[field-schema#duration-size]]); a shared
        field on the active plugin block. ``None`` when absent or JSON ``null``; a present non-int coerces to
        ``None`` and locks ([[field-schema#deferred-items]])."""
        return optional_int(self.active_field("advertised_duration"))

    @advertised_duration.setter
    def advertised_duration(self, value: int | None) -> None:
        self.__set_active_or_remove("advertised_duration", value)

    @property
    def current_count(self) -> int | None:
        """The **measured** content-image count ([[field-schema#field-types]]) -- how many content images
        the resource actually holds, archived and loose ([[data-model#resource-scoping]]); a shared field on the active
        plugin block, filled by scanning rather than fabricated on import
        ([[field-schema#deferred-items]]). ``None`` when absent or JSON ``null``; a present non-int coerces
        to ``None`` and locks. Spelled ``images_count`` before the count split in two (#198), renamed on
        load by the ``reference_images`` chain's v4 step ([[data-model#schema-version]])."""
        return optional_int(self.active_field("current_count"))

    @current_count.setter
    def current_count(self, value: int | None) -> None:
        self.__set_active_or_remove("current_count", value)

    @property
    def advertised_count(self) -> str | None:
        """The pack's **own claim** about how many images it holds ([[field-schema#field-types]]); a shared
        field on the active plugin block, stored as text so an open-ended ``500+`` survives as the weaker
        claim it is. ``None`` when absent or JSON ``null`` -- absent is not ``""``
        ([[field-schema#deferred-items]]); a present non-string coerces to ``None`` and locks. Nothing
        measures it: its counterpart :attr:`current_count` is what a scan fills."""
        return optional_str(self.active_field("advertised_count"))

    @advertised_count.setter
    def advertised_count(self, value: str | None) -> None:
        self.__set_active_or_remove("advertised_count", value)

    @property
    def kind(self) -> str | None:
        """What an asset is, one of :data:`~rehuco_core.ASSET_KINDS` ([[assets#kind]]); a shared field on the active
        plugin block. ``None`` when absent or JSON ``null`` -- not known, which is not the stored ``unknown`` a scan
        writes; a present value outside the list reads ``None`` and locks."""
        return asset_kind(self.active_field("kind"))

    @kind.setter
    def kind(self, value: str | None) -> None:
        self.__set_active_or_remove("kind", value)

    @property
    def licenses(self) -> list[AssetLicense]:
        """The licenses an asset is held under, in the user's order, unique by id ([[assets#licenses]], #705); a shared
        field on the active plugin block. Empty when absent; an entry that cannot be read, or repeats an id, is skipped
        and locks. Setting it empty removes the key, as :attr:`formats` does."""
        return AssetLicense.read_list(self.active_field("licenses"))

    @licenses.setter
    def licenses(self, value: list[AssetLicense]) -> None:
        self.__set_active_or_remove("licenses", AssetLicense.list_data(value) or None)

    @property
    def formats(self) -> list[str]:
        """The file formats an asset is delivered in, such as ``fbx`` or ``blend`` ([[assets#block]]); a shared field
        on the active plugin block. Empty when absent, with :attr:`advertised_tags`' skip-and-lock reading. Setting
        it empty removes the key: a missing field is *not known*, and an empty list says no more."""
        return coerced_str_list(self.active_field("formats"))

    @formats.setter
    def formats(self, value: list[str]) -> None:
        self.__set_active_or_remove("formats", list(value) or None)

    @property
    def compatibility(self) -> dict[str, str]:
        """What an asset works with, and in which versions, such as ``{"blender": ">=4,<5"}`` ([[assets#block]]); a
        shared field on the active plugin block. Empty when absent; a value that is not a string is skipped and
        locks. Setting it empty removes the key, as :attr:`formats` does."""
        return coerced_str_map(self.active_field("compatibility"))

    @compatibility.setter
    def compatibility(self, value: Mapping[str, str]) -> None:
        self.__set_active_or_remove("compatibility", dict(value) or None)

    @property
    def source_updated(self) -> str | None:
        """The partial-precision date the store last changed an asset ([[assets#block]]) -- not :attr:`updated`,
        which is the record's own. ``None`` when absent or JSON ``null``; a present non-string reads ``None`` and
        locks."""
        return optional_str(self.active_field("source_updated"))

    @source_updated.setter
    def source_updated(self, value: str | None) -> None:
        self.__set_active_or_remove("source_updated", value)

    @property
    def advertised_version(self) -> str | None:
        """The version the store offers ([[assets#block]]); ``None`` when absent or JSON ``null``; a present
        non-string reads ``None`` and locks."""
        return optional_str(self.active_field("advertised_version"))

    @advertised_version.setter
    def advertised_version(self, value: str | None) -> None:
        self.__set_active_or_remove("advertised_version", value)

    @property
    def current_version(self) -> str | None:
        """The version of the local files ([[assets#block]]); ``None`` when absent or JSON ``null``; a present
        non-string reads ``None`` and locks."""
        return optional_str(self.active_field("current_version"))

    @current_version.setter
    def current_version(self, value: str | None) -> None:
        self.__set_active_or_remove("current_version", value)

    @property
    def advertised_size(self) -> int | None:
        """The download size, in bytes, the store states ([[assets#block]]); ``None`` when absent or JSON ``null`` --
        absent is not ``0``; a present non-int reads ``None`` and locks."""
        return optional_int(self.active_field("advertised_size"))

    @advertised_size.setter
    def advertised_size(self, value: int | None) -> None:
        self.__set_active_or_remove("advertised_size", value)

    @property
    def advertised_triangles(self) -> str | None:
        """The triangle count the store states ([[assets#block]]), as a range's text
        (:class:`~rehuco_core.ValueRange`: ``12``, ``1000-4999``); ``None`` when absent or JSON ``null``; a present
        non-string reads ``None`` and locks. Not the measured :attr:`triangles`."""
        return optional_str(self.active_field("advertised_triangles"))

    @advertised_triangles.setter
    def advertised_triangles(self, value: str | None) -> None:
        self.__set_active_or_remove("advertised_triangles", value)

    @property
    def advertised_texture_size(self) -> str | None:
        """The longest side, in pixels, of the largest texture the store states ([[assets#block]]), as a
        range's text (:class:`~rehuco_core.ValueRange`: ``1024``, ``1024,2048``); ``None`` when absent or JSON
        ``null``; a present non-string reads ``None`` and locks. Not the measured :attr:`texture_size`."""
        return optional_str(self.active_field("advertised_texture_size"))

    @advertised_texture_size.setter
    def advertised_texture_size(self, value: str | None) -> None:
        self.__set_active_or_remove("advertised_texture_size", value)

    @property
    def triangles(self) -> int | None:
        """The triangle count of an asset's heaviest mesh at full detail ([[assets#block]]), measured, never scraped;
        ``None`` when absent or JSON ``null``; a present non-int reads ``None`` and locks."""
        return optional_int(self.active_field("triangles"))

    @triangles.setter
    def triangles(self, value: int | None) -> None:
        self.__set_active_or_remove("triangles", value)

    @property
    def texture_size(self) -> int | None:
        """The longest side, in pixels, of an asset's largest texture ([[assets#block]]), measured, never scraped;
        ``None`` when absent or JSON ``null``; a present non-int reads ``None`` and locks."""
        return optional_int(self.active_field("texture_size"))

    @texture_size.setter
    def texture_size(self, value: int | None) -> None:
        self.__set_active_or_remove("texture_size", value)

    @property
    def acquired(self) -> str | None:
        """When the account got an asset, where the store says ([[assets#block]]): a UTC time
        (``2024-05-03T12:34:56.789123Z``) or a partial-precision date; ``None`` when absent or JSON ``null``; a present
        non-string reads ``None`` and locks."""
        return optional_str(self.active_field("acquired"))

    @acquired.setter
    def acquired(self, value: str | None) -> None:
        self.__set_active_or_remove("acquired", value)

    @property
    def rating(self) -> int | None:
        """This user's ``rating`` ([[field-schema#per-user-shared]]); ``None`` when *unrated* (absent or
        JSON ``null``). ``0`` is a genuine rating -- ratings may be negative -- so unrated must read as
        ``None``, never a coerced ``0`` ([[field-schema#deferred-items]]). A present non-int coerces to
        ``None`` for display and locks ([[data-model#write-integrity]])."""
        return optional_int(self.active_user_field("rating"))

    @rating.setter
    def rating(self, value: int | None) -> None:
        if value is None:
            self.remove_active_user_field("rating")
        else:
            self.set_active_user_field("rating", value)

    @property
    def advertised_tags(self) -> list[str]:
        """The web-scraped ``advertised_tags`` list ([[field-schema#field-mapping]]); empty when absent.

        Entries that are not strings are **skipped**, not stringified -- a tag reading ``"None"`` or
        ``"7"`` is a value nobody typed, and the list editor would save it back. A non-list value, or a
        list holding any such entry, locks (:func:`~rehuco_core.rehu_locks.invalid_string_reasons`)."""
        return coerced_str_list(self.core.get("advertised_tags"))

    @advertised_tags.setter
    def advertised_tags(self, value: list[str]) -> None:
        self.__core_or_create()["advertised_tags"] = list(value)

    @property
    def extra_tags(self) -> list[str]:
        """The personal ``extra_tags`` list ([[field-schema#field-mapping]]); empty when absent, with the
        same skip-and-lock reading as :attr:`advertised_tags`."""
        return coerced_str_list(self.core.get("extra_tags"))

    @extra_tags.setter
    def extra_tags(self, value: list[str]) -> None:
        self.__core_or_create()["extra_tags"] = list(value)

    @property
    def description(self) -> str:
        """The Markdown ``description`` ([[field-schema#field-types]]), as stored; empty when absent, or
        when present with a non-string value -- which locks
        (:func:`~rehuco_core.rehu_locks.invalid_string_reasons`), the longest free-text field in the file
        being the last one an edit should be able to flatten to ``"None"``.

        Line endings are normalized to LF regardless of the source platform's convention (CRLF,
        bare CR, or already LF) -- editing should read the same no matter which platform wrote the
        file. Read-time only, like every other coercion here: this does not mutate the backing
        dict, so a file whose description is never actually edited keeps its original on-disk line
        endings until something calls the setter.
        """
        value = coerced_str(self.core.get("description"))
        return value.replace("\r\n", "\n").replace("\r", "\n")

    @description.setter
    def description(self, value: str) -> None:
        self.__core_or_create()["description"] = value

    @property
    def hidden_images(self) -> list[str]:
        """The screenshot filenames curated *out* of the lightbox ([[data-model#image-meanings]], #27).

        App-managed presentation metadata: the lightbox defaults to showing every ``<stem>NN`` sibling
        screenshot, so only the **hidden exceptions** are stored -- an empty/absent list means all are
        shown. Filenames (basenames) only, never paths. Empty when the key is absent or malformed, with
        the same skip-and-lock reading as :attr:`advertised_tags` ([[data-model#write-integrity]]) -- a
        stringified entry here would name a file that cannot exist, hiding nothing while claiming to."""
        return coerced_str_list(self.core.get("hidden_images"))

    @hidden_images.setter
    def hidden_images(self, value: list[str]) -> None:
        self.__core_or_create()["hidden_images"] = list(value)


def author_name(entry: AuthorEntry) -> str:
    """The display name of one ``authors`` entry ([[field-schema#authors]]).

    A plain-string entry is its own name; a ``{"name", "url"}`` record reduces to its ``name``. This is
    the entry-shape knowledge in one place, for a consumer that wants names rather than the mixed
    entries -- e.g. building a rename candidate. Assumes an entry the :attr:`RehuDocument.authors`
    getter would yield (a string, or a record with a string ``name``); a stray non-string ``name`` is
    stringified defensively rather than raising.

    :param entry: one author entry, string or record.
    :returns: the plain author name.
    """
    return entry if isinstance(entry, str) else str(entry.get("name", ""))


def authors_comma_editable(authors: Sequence[AuthorEntry]) -> bool:
    """Whether every ``authors`` entry survives a round-trip through the comma-separated line editor.

    The single-line comma editor is lossless **iff** every entry is a plain string containing no
    comma ([[field-schema#authors]]): a record entry (an author-page URL) has no comma-line
    representation, and a name containing a comma (``Foo Bar, Jr.``) would split into two on
    re-parse -- expressible only as a record ([[field-schema#authors]]). An empty list is trivially
    editable. This is the predicate the deferred record-list editor and the comma editor's own
    disable guard gate on (#95, #97); a pure function of the entries, so a widget can ask it directly
    without reaching for a document.

    :param authors: the entries, as :attr:`RehuDocument.authors` yields them.
    :returns: whether the comma line editor can represent every entry without loss.
    """
    return all(isinstance(entry, str) and "," not in entry for entry in authors)


def duplicate_source_rows(records: Sequence[Any]) -> list[int]:
    """The rows of ``records`` that repeat a URL an earlier row already has ([[field-schema#sources]]).

    A pure rule, never acted on by the document: the editor shows these rows so the user can delete them,
    and a file holding duplicates opens clean and saves as it is. URLs are compared after trimming, an
    empty URL is never a duplicate (any number of sources may be address-less), and the first row with a
    URL is never marked -- only the 2nd, 3rd, ... are, counted top to bottom. Non-object entries have no
    URL and are skipped.

    :param records: the source entries, top to bottom, as :attr:`RehuDocument.source_records` yields them.
    :returns: the indexes of the duplicate rows, ascending.
    """
    seen: set[str] = set()
    rows: list[int] = []
    for row, record in enumerate(records):
        url = coerced_str(record.get("url")).strip() if isinstance(record, dict) else ""
        if not url:
            continue
        if url in seen:
            rows.append(row)
        seen.add(url)
    return rows
