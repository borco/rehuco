"""Draws a bookmark's or a folder's name with its glyph ([[plugins#bookmarks]], #781)."""

from typing import Final, override

from borco_pyside.widgets import RowBandDelegate
from borco_pyside.widgets.row_band_delegate import TEXT_PADDING
from PySide6.QtCore import QModelIndex, QObject, QPersistentModelIndex, QRect, QSize, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QAbstractItemView, QLineEdit, QStyleOptionViewItem, QWidget
from rehuco_core.bookmarks import ItemKind

from ..svg_icon_cache import SvgIconCache
from .bookmarks_tree_model import KIND_ROLE

GLYPH_SIZE: Final = 16
"""How big a glyph is drawn, in pixels, as in the Files panel."""

GLYPHS: Final = {
    ItemKind.FOLDER: ":/icons/file_browser_folder.svg",
    ItemKind.BOOKMARK: ":/icons/file_browser_rehu.svg",
}
"""What each kind of row wears; a separator is drawn by its view."""


class BookmarkNameDelegate(RowBandDelegate):
    """A name after the glyph of what it names, both in the row's own color, so a missing record's glyph is red too.

    :param parent: optional Qt parent.
    """

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.__icons: Final = SvgIconCache()

    @override
    def paint(
        self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> None:
        glyph = GLYPHS.get(index.data(KIND_ROLE))
        view = option.widget
        # a name being edited is its editor's alone
        if glyph is None or (isinstance(view, QAbstractItemView) and view.indexWidget(index) is not None):
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        painter.save()
        try:
            color = self.paint_band(painter, opt, index)
            box = QRect(0, 0, GLYPH_SIZE, GLYPH_SIZE)
            box.moveCenter(opt.rect.center())
            box.moveLeft(opt.rect.left() + TEXT_PADDING)
            self.__icons.icon(glyph, color).paint(painter, box)
            rect = opt.rect.adjusted(2 * TEXT_PADDING + GLYPH_SIZE, 0, -TEXT_PADDING, 0)
            painter.setFont(opt.font)
            text = painter.fontMetrics().elidedText(opt.text, opt.textElideMode, rect.width())
            painter.drawText(rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
        finally:
            painter.restore()

    @override
    def setEditorData(  # noqa: N802  (Qt API name)
        self, editor: QWidget, index: QModelIndex | QPersistentModelIndex
    ) -> None:
        # asked again whenever the row changes: a path that follows its record, or a scan's end (#787)
        if not (isinstance(editor, QLineEdit) and editor.isModified()):
            super().setEditorData(editor, index)

    @override
    def sizeHint(  # noqa: N802  (Qt API name)
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        hint = super().sizeHint(option, index)
        return QSize(hint.width() + GLYPH_SIZE + TEXT_PADDING, max(hint.height(), GLYPH_SIZE))
