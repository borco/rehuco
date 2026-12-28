"""Shared constants with no single owning module ([[data-model#image-meanings]])."""

from typing import Final

REHU_SUFFIX: Final = ".rehu"
"""A resource record's file extension ([[data-model#rehu-format]]) -- what makes a file *a resource*
rather than one of the files a resource is named after, which is the distinction a stem-wide sweep
(:mod:`rehuco_core.rehu_rename`) turns on."""

REHUCO_SUFFIX: Final = ".rehuco"
"""A rehuco file's extension ([[data-model#local-file-trio]], #371) -- the machine-local declaration of which
folder roots to browse together (:mod:`rehuco_core.rehuco_file`)."""

REHUDB_SUFFIX: Final = ".rehudb"
"""The catalog cache's file extension ([[data-model#cache-schema]], #372) -- one SQLite file per ``.rehuco``,
named by its rehuco id (:mod:`rehuco_core.rehudb`)."""

USER_SIDECAR_SUFFIX: Final = ".rehuser"
"""A per-user sidecar's file extension ([[data-model#single-file]], #513) -- ``<stem>.user-<name>.rehuser`` beside a
record, holding one user's state for it (:mod:`rehuco_core.user_sidecars`)."""

LICENSE_SIDECAR_SUFFIX: Final = ".rehuterms"
"""A license sidecar's file extension ([[assets#licenses]], #677) -- ``<stem>.rehuterms`` beside a record, holding the
terms it was got under (:mod:`rehuco_core.license_terms`)."""

SCAN_SIDECAR_SUFFIX: Final = ".rehuimg"
"""A scan sidecar's file extension ([[reference-images#scan-sidecar]], #323) -- ``<stem>.rehuimg`` beside a record,
holding what a scan found in its content images (:mod:`rehuco_core.scan_sidecar`)."""

SCAN_JOURNAL_SUFFIX: Final = f"{SCAN_SIDECAR_SUFFIX}-journal"
"""What SQLite names a scan sidecar's rollback journal by: there during a write, and after a crash in one."""

LEGACY_SUFFIX: Final = ".tc"
"""A legacy tc4 record's file extension -- the source format a conversion consumes
([[acquisition-tooling#convert-mechanics]]), and the second thing that makes a file *a resource*
(:data:`~rehuco_core.resource_scoping.RECORD_SUFFIXES`)."""

INFO_REHU_FILENAME: Final = "info.rehu"
"""A directory-scoped resource's filename ([[data-model#resource-scoping]]) -- the one name that says a
``.rehu`` describes the directory it sits in rather than a file beside it.

Compared through :func:`~rehuco_core.resource_scoping.is_directory_scoped` rather than directly, so the
scope question is asked in one voice and :data:`INFO_TC_FILENAME` gets the same answer (#250)."""

INFO_TC_FILENAME: Final = f"info{LEGACY_SUFFIX}"
"""A directory-scoped legacy resource's filename, the counterpart of :data:`INFO_REHU_FILENAME` -- tc4
wrote one per resource directory, which is exactly what that name means here
([[data-model#resource-scoping]])."""

IMAGE_EXTENSIONS: Final = (".jpg", ".jpeg", ".png", ".gif", ".webp")
"""Screenshot file extensions to recognize, case-insensitively -- shared by both the legacy ``.tc``
scanner (:mod:`rehuco_core.tc_screenshots`) and the live ``.rehu`` scanner
(:mod:`rehuco_core.rehu_screenshots`), since a screenshot is a ``.rehu``-level concept (a
numbered sibling of the document itself), not specific to either side of the conversion."""

ARCHIVE_EXTENSIONS: Final = (".zip", ".cbz")
"""Archive file extensions to recognize, case-insensitively, as a reference-images resource's content
([[data-model#resource-scoping]]) -- a ``.cbz`` is the same zip container under another name, so it is
registered and opened everywhere a ``.zip`` is: the shell verb and the System Integration page's Windows
registration entry (:mod:`rehuco_agent.archives`, #43) and the content-image enumeration
(:mod:`rehuco_core.rehu_content_images`). One constant serves both uses deliberately."""

CHECKSUM_RECORD_SUFFIX: Final = ".checksum"
"""A checksum record's file extension ([[data-model#checksums]], #203) -- the ``<record>.checksum``
sibling holding each content file's hash, when it was last verified and what the answer was
(:mod:`rehuco_core.checksum_record`). The **only** one of
:data:`CHECKSUM_MANIFEST_EXTENSIONS` this build ever writes, which is why it is named on its own."""

CHECKSUM_MANIFEST_EXTENSIONS: Final = (
    CHECKSUM_RECORD_SUFFIX,
    ".md5",
    ".sfv",
    ".sha1",
    ".sha224",
    ".sha256",
    ".sha384",
    ".sha512",
)
"""A checksum record's file extensions, case-insensitively ([[data-model#resource-scoping]]) -- the
``<record>.<extension>`` sibling that records a resource's content hashes, so
:mod:`rehuco_core.rehu_content_files` can keep one out of the content it describes.

**Only ``.checksum`` is written** ([[data-model#checksums]], #203): one JSON record per resource, holding
each file's hash, when it was last verified and what the answer was -- which no single-algorithm manifest
format can express. The rest are what a predecessor or an external checker such as ``cfv`` leaves beside
a resource, listed here so a catalog that already carries them never counts one as content. Recognizing
more than is written is the safe direction; the reverse would make a size scan and a verify disagree
about the same directory.

**Deliberately wider than :data:`~rehuco_core.CHECKSUM_ALGORITHMS`**, and not to be trimmed to match it:
this list is about files that exist on a disk, that one is about hashes this build can compute. A
``foo.sha1`` sitting beside ``foo.rehu`` is bookkeeping whether or not anything here can still verify
SHA-1, and dropping it from here would silently turn it into content the size scan counts."""

CONTENT_IMAGE_EXTENSIONS: Final = (".jpg", ".jpeg", ".png", ".webp", ".avif", ".heic", ".heif")
"""Default image extensions a reference-images resource's content images are recognized by, inside its
archives and loose in its folders alike (#392), case-insensitively ([[data-model#image-meanings]]) --
distinct from :data:`IMAGE_EXTENSIONS`, since a content image is checksummed content, never a screenshot.
What :func:`~rehuco_core.rehu_content_images.enumerate_content_images` falls back to when no set is given;
the agent's ``ReferenceImagesSettings`` (#222) is what makes the set the user's to change."""

VIDEO_EXTENSIONS: Final = (
    ".asf",
    ".avi",
    ".flv",
    ".m4v",
    ".mkv",
    ".mov",
    ".mp4",
    ".mpeg",
    ".mpg",
    ".ts",
    ".vob",
)
"""Default video file extensions to recognize inside a tutorial's content, case-insensitively
([[field-schema#duration-size]], #224) -- the set tc4 measured durations over, carried across unchanged.
What :func:`~rehuco_core.rehu_content_duration.content_duration` falls back to when no set is given; the
agent's ``VideosSettings`` (#225) is what makes the set the user's to change. A container this omits is
skipped by the sum rather than probed and reported as zero, so adding one is a preference change rather
than a rebuild."""

AUDIO_EXTENSIONS: Final = (".aac", ".flac", ".m4a", ".mp3", ".oga", ".ogg", ".opus", ".wav", ".wma")
"""Audio file extensions to recognize, case-insensitively -- what a file browser draws an audio glyph
for ([[plugins#files-subdock]], #266).

Presentation only, and deliberately so: nothing measures, hashes or scopes a resource by it, which is
what separates it from :data:`VIDEO_EXTENSIONS` (a duration sum, #224) and
:data:`ARCHIVE_EXTENSIONS` (a reference-images resource's content). A lecture series ships its audio
beside its video and a reader wants to tell them apart in the listing; that is the whole of it, so it
is not a setting either."""

SUBTITLE_EXTENSIONS: Final = (".ass", ".idx", ".smi", ".srt", ".ssa", ".sub", ".sup", ".vtt")
"""Subtitle file extensions, case-insensitively: the files a tutorial's web page leaves out of its tree
([[nodes#web-pages]], #797). Presentation only, as :data:`AUDIO_EXTENSIONS` is: they are content to a size and a
checksum."""

EXCLUDED_FILE_PATTERNS: Final = ("Thumbs.db", "ehthumbs.db", "desktop.ini", ".DS_Store", "._*")
"""Default filename globs to leave out of a directory-scoped resource's content, matched
case-insensitively against the *file name* ([[data-model#checksums]], #226) -- what the OS and other
tools leave behind, none of it content, all of it changing a size and a checksum without anyone touching
the resource. ``Thumbs.db`` earns its place because Windows still writes per-folder thumbnail caches on
network shares, and this catalog lives on one ([[packaging-deployment#ts230-as-nas]]); ``._*`` is the
macOS AppleDouble residue that appears for the same reason.

What :func:`~rehuco_core.rehu_content_files.enumerate_content_files` falls back to when no set is given;
the agent's ``ExcludedFilesSettings`` (#226) is what makes the set the user's to change. The *structural*
exclusions -- the record, its screenshots, its checksum manifest, and the ``.orig`` backups a conversion
retains (#253) -- are not listed here and are not the user's: :mod:`rehuco_core.rehu_content_files`
derives them from *every* record it finds while scanning -- the resource's own and any nested or
neighboring one's -- and the backups from
:func:`~rehuco_core.tc_conversion_backups.is_conversion_backup`. Both apply whatever this set says."""
