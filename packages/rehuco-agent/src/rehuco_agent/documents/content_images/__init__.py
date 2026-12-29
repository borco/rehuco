"""The Content Images dock: a justified-row browse over a reference-images resource's images (#221, #392).

A document's own surface for the images a reference pack *is* -- its archive members and its loose
images, all checksummed content that is never edited ([[data-model#image-meanings]]). Their bytes are
read through core's :class:`~rehuco_core.ArchiveCache`. The pieces, bottom up:

- `banner_rows` / `group_name` -- the pure rule for which boundaries get a banner row, and what it says.
- `pack_rows` -- the pure justified-row packing pass, geometry precomputed for the whole sequence.
- `ContentImagesModel` -- the entries, their dimensions read from headers on demand, and the
  `ArchiveImageSource` the lightbox and the thumbnail loader decode through.
- `ContentImagesView` -- paints the packed rows from the table, requesting only what is in view.
"""

from .banners import ContentDisplayFlags, banner_rows, group_name
from .content_images_model import ArchiveImageSource, ContentImagesModel
from .content_images_view import ContentImagesPanel, ContentImagesView
from .justified_layout import LayoutItem, PackedLayout, Row, pack_rows

__all__ = [
    "ArchiveImageSource",
    "ContentDisplayFlags",
    "ContentImagesModel",
    "ContentImagesPanel",
    "ContentImagesView",
    "LayoutItem",
    "PackedLayout",
    "Row",
    "banner_rows",
    "group_name",
    "pack_rows",
]
