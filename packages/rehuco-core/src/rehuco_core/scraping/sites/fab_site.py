"""Fab's address and the licenses its listings name: what the scraper (`.fab`) and the readers of a license's text
(`.fab_license_texts`) both stand on, apart so neither imports the other (#703)."""

from typing import Final

SITE_URL: Final = "https://www.fab.com"
"""Where Fab is; the origin of every address below."""

EULA_URL: Final = SITE_URL + "/eula"
"""Where Fab states the Standard License."""

LICENSES: Final = {
    ("standard", "personal"): ("fab-standard", EULA_URL),
    ("standard", "professional"): ("fab-standard", EULA_URL),
    ("standard", "uefn-reference-only"): ("fab-uefn-reference-only", EULA_URL),
    ("cc", "cc-by"): ("cc-by-4.0", "https://creativecommons.org/licenses/by/4.0/"),
    ("legacy", "legacy-uem"): ("fab-ue-only", ""),
}
"""Fab's license ``(group, slug)`` to the record's short id and the URL of its terms ([[assets#licenses]]); the
Marketplace license is limited to Unreal Engine, so it is the ``fab-ue-only`` restriction, with no terms page, and
the Standard License's *UEFN - Reference only* tier is a restriction too, so it has an id of its own. A pair
not here, as a listing of several tiers, is left out: the account's state of the listing, or its library, names
those that are owned (:meth:`Fab.apply_owned_licenses`)."""
