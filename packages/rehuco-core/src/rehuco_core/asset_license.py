"""One license an asset is held under ([[assets#licenses]], #705): an entry of its block's ``licenses``.

An item can be owned under several licenses at once -- a Fab item under the Standard License and its *UEFN - Reference
only* tier, say -- so the block holds a list, in the user's order, each entry naming one license by its short id and,
where the store states its terms, where they are. The terms themselves are in the record's ``.rehuterms``, one text per
id (:mod:`rehuco_core.license_terms`).

**The text kept is the one first read** (#724): an entry whose text was read from a store holds ``original_hash``, the
hash of the store's text that day, and ``changed_upstream``, whether the store's text read since hashes otherwise. **An
edited text holds no hash**: it is no longer the store's, so no store text can match it by hash. Such an entry is
checked by its text instead: one that reads as the store's again takes the store's hash, one that does not is flagged
with none. ``changed_upstream`` is written with a hash and whenever it is set; an entry with neither key, as every one
filed before them, stays valid.
"""

import dataclasses
from dataclasses import dataclass
from typing import Any, Final

import xxhash

LICENSE_KEY: Final = "license"
"""An entry's key holding the license's short id, such as ``fab-standard``."""

URL_KEY: Final = "url"
"""An entry's key holding where the store states the terms; absent when it states none."""

ORIGINAL_HASH_KEY: Final = "original_hash"
"""An entry's key holding the hash of the store's text as first read (:meth:`AssetLicense.source_hash`)."""

CHANGED_UPSTREAM_KEY: Final = "changed_upstream"
"""An entry's key saying whether the store's text, read since, differs from the one first read."""


@dataclass(frozen=True, slots=True)
class AssetLicense:
    """One entry of an asset's ``licenses``.

    :param license: the license's short id, such as ``fab-standard`` (:data:`~rehuco_core.ASSET_LICENSES`); unique
        within one record's list.
    :param url: where the store states the terms, or ``None`` when it states none (``fab-ue-only``).
    :param original_hash: the hash of the store's text as first read, or ``None`` for an entry whose text is not the
        store's as read -- typed, edited, or filed before the hash was kept.
    :param changed_upstream: whether the store's text, read since, differs from the one kept: by hash with one, by text
        without.
    """

    license: str
    url: str | None = None
    original_hash: str | None = None
    changed_upstream: bool = False

    @staticmethod
    def source_hash(text: str) -> str:
        """The hash an entry's ``original_hash`` holds of a store's text: ``xxh3_128`` of its text content, the
        whitespace collapsed, so a page's line breaks and indents never read as a change of terms. It detects a
        change, not tampering.

        :param text: the store's text as text content -- an HTML page read as text, never our Markdown of it.
        :returns: the hash, as hex.
        """
        return xxhash.xxh3_128_hexdigest(" ".join(text.split()).encode("utf-8"))

    @staticmethod
    def reads_as(kept: str, store: str) -> bool:
        """Whether a text a record keeps reads as the store's: the same Markdown, the whitespace collapsed.

        :param kept: the text the record keeps, as Markdown.
        :param store: the store's text read now, as the same Markdown a text read from it is kept as.
        :returns: whether they read alike.
        """
        return " ".join(kept.split()) == " ".join(store.split())

    def with_original(self, source_hash: str) -> AssetLicense:
        """This entry holding a text just read from the store as its original.

        :param source_hash: the hash of the store's text (:meth:`source_hash`).
        :returns: the entry, with that hash and no change flagged.
        """
        return dataclasses.replace(self, original_hash=source_hash, changed_upstream=False)

    def without_original(self) -> AssetLicense:
        """This entry once its text is gone, edited, or replaced by one not read from a store.

        :returns: the entry, with no hash and no flag.
        """
        return dataclasses.replace(self, original_hash=None, changed_upstream=False)

    def checked(self, source_hash: str, kept: str, store: str) -> AssetLicense:
        """This entry after the store's text was read again (#724): flagged when it differs from the one kept.

        An entry holding a hash is checked by it. One holding none -- an edited text, or one kept before the hash was
        -- is checked by its text, the whitespace collapsed: when it reads as the store's it takes the store's hash,
        unflagged, as if never edited; otherwise it is flagged, and keeps no hash.

        :param source_hash: the hash of the store's text read now (:meth:`source_hash`).
        :param kept: the text the record keeps, as Markdown.
        :param store: the store's text read now, as the same Markdown a text read from it is kept as.
        :returns: the entry; equal to this one when nothing changed.
        """
        if self.original_hash is not None:
            return dataclasses.replace(self, changed_upstream=source_hash != self.original_hash)
        if AssetLicense.reads_as(kept, store):
            return self.with_original(source_hash)
        return dataclasses.replace(self, changed_upstream=True)

    def to_data(self) -> dict[str, Any]:
        """This entry as the block stores it.

        :returns: ``license``, ``url`` where there is one, ``original_hash`` where there is a hash, and
            ``changed_upstream`` with a hash or whenever it is set.
        """
        data: dict[str, Any] = {LICENSE_KEY: self.license}
        if self.url is not None:
            data[URL_KEY] = self.url
        if self.original_hash is not None:
            data[ORIGINAL_HASH_KEY] = self.original_hash
        if self.original_hash is not None or self.changed_upstream:
            data[CHANGED_UPSTREAM_KEY] = self.changed_upstream
        return data

    @classmethod
    def from_data(cls, data: Any) -> AssetLicense | None:
        """Read one stored entry.

        :param data: what the block holds at one place of its list.
        :returns: the entry; ``None`` for one that is not an object of a non-empty ``license`` string, an optional
            ``url`` string, an optional non-empty ``original_hash`` string, and a ``changed_upstream`` boolean --
            required with a hash, and without one only ever ``true``, as :meth:`to_data` writes it.
        """
        if not isinstance(data, dict):
            return None
        license_id, url = data.get(LICENSE_KEY), data.get(URL_KEY)
        if not isinstance(license_id, str) or not license_id or not (url is None or isinstance(url, str)):
            return None
        original_hash, changed = data.get(ORIGINAL_HASH_KEY), data.get(CHANGED_UPSTREAM_KEY, False)
        hash_read = ORIGINAL_HASH_KEY not in data or (isinstance(original_hash, str) and bool(original_hash))
        flag_read = isinstance(changed, bool) and (
            CHANGED_UPSTREAM_KEY in data if original_hash is not None else CHANGED_UPSTREAM_KEY not in data or changed
        )
        if not (hash_read and flag_read):
            return None
        return cls(license_id, url, original_hash, changed)

    @classmethod
    def read_list(cls, value: Any) -> list[AssetLicense]:
        """A stored ``licenses`` list's read value: its readable entries, in order, the first of each id.

        An entry that cannot be read, or repeats an id, is skipped rather than guessed at; the record locks for it
        (:func:`~rehuco_core.rehu_locks.invalid_asset_reasons`), so the original stays recoverable by hand.

        :param value: the stored value.
        :returns: the entries; empty when the key is absent or holds a non-list.
        """
        if not isinstance(value, list):
            return []
        entries: list[AssetLicense] = []
        seen: set[str] = set()
        for item in value:
            entry = cls.from_data(item)
            if entry is not None and entry.license not in seen:
                seen.add(entry.license)
                entries.append(entry)
        return entries

    @staticmethod
    def list_data(entries: list[AssetLicense]) -> list[dict[str, Any]]:
        """Entries as the block stores them.

        :param entries: the entries, in order.
        :returns: each one's :meth:`to_data`.
        """
        return [entry.to_data() for entry in entries]
