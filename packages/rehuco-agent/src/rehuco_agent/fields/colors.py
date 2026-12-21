"""Shared color tokens -- originally the field toolkit's ([[plugins#field-toolkit]]), now also the
inline notice banner's (#94) severity colors, kept in the one place so a value drawing attention
reads consistently everywhere it appears, not just within one field or widget.
"""

from typing import Final

WARNING_COLOR: Final = "#F4511E"
"""Coral, the brand accent ([[architecture-design]] palette): reads on both light and dark themes.
Shared by any field that needs to draw attention to a value (e.g. ``BooleanField``'s ``complete``
warning, ``RatingField``'s negative stars) and by the inline notice banner's ``warning`` severity."""

INFO_COLOR: Final = "#64B5F6"
"""Material Blue 300 -- the same Material palette family as :data:`WARNING_COLOR` (Deep Orange 600)
and :data:`ERROR_COLOR` (Red 800), but a lighter, more pastel step of it: nothing here is wrong or
blocking, so the color reads calmer than the other two rather than matching their full intensity.
The inline notice banner's ``info`` severity."""

ERROR_COLOR: Final = "#C62828"
"""A deeper red than :data:`WARNING_COLOR`'s orange-leaning coral, so the two read as distinct
severities at a glance rather than the same color with a different icon. The inline notice banner's
``error`` severity."""

QUEUED_COLOR: Final = "#FFB300"
"""Material Amber 600 -- the task queue's ``QUEUED`` row tint (#251), distinct from :data:`INFO_COLOR`'s
blue ``RUNNING`` tint so queued and running read apart at a glance, the pair a reader scans for most."""

DONE_COLOR: Final = "#43A047"
"""Material Green 600 -- the task queue's ``DONE`` row tint (#251); the first token here marking
something that finished rather than something to watch."""

DIRTY_COLOR: Final = "#F48FB1"
"""Material Pink 200 -- the settings dialog's dirty-frame highlight (#77), pink being the one hue
none of the severity tokens above already claim. The lighter 200 step, not 400: the latter reads as a
cold, saturated magenta at any real strength, where this one stays a soft, warm blush."""

FLAGGED_COLOR: Final = DIRTY_COLOR
"""The tint of a card flagged in a card list -- a source repeating the address of one above it (#391). The
same soft pink as :data:`DIRTY_COLOR`: both say "look at this one", and neither is a severity."""

DIRTY_BACKGROUND: Final = "rgba(244, 143, 177, 24)"
""":data:`DIRTY_COLOR` at low alpha, for tinting a dirty settings frame's background without
overpowering the labels and controls painted on top of it."""

MOVE_TASK_COLOR: Final = "#26A69A"
"""Material Teal 400 -- a move, among the tasks a change of a root lists (#772). This and the next two are kept off the
task states' own colors, which stand in the cell beside them."""

SCAN_TASK_COLOR: Final = "#AB47BC"
"""Material Purple 400 -- a scan or a sweep, in the same list (#772)."""

LIBRARY_TASK_COLOR: Final = "#8D6E63"
"""Material Brown 400 -- a balance of buckets or a library scan, in the same list (#772)."""

REMOVED_BACKGROUND: Final = "#30C62828"
""":data:`ERROR_COLOR` at low alpha: a line one text holds and the other lacks, in a comparison of two texts (#722).
Written ``#AARRGGBB``, which both ``QColor`` and Qt's rich text read, where ``rgba()`` is rich text's alone."""

ADDED_BACKGROUND: Final = "#3043A047"
""":data:`DONE_COLOR` at low alpha: a line the other text adds, in a comparison of two texts (#722)."""

CHANGED_BACKGROUND: Final = "#24FFB300"
""":data:`QUEUED_COLOR` at low alpha: a line both texts hold, changed, in a comparison of two texts (#722)."""

CHANGED_WORDS_BACKGROUND: Final = "#60FFB300"
""":data:`QUEUED_COLOR` at a stronger alpha than :data:`CHANGED_BACKGROUND`: the words that differ in a changed line,
marked over the line's own tint (#722)."""
