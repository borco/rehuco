"""Composes an ordered field list into per-tab viewer or editor 3-column grids ([[plugins#field-toolkit]])."""

import weakref
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import QObject, SignalInstance
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QVBoxLayout, QWidget

from .field import (
    Field,
    FieldBinding,
    FieldEditorWidgets,
    FieldModel,
    FieldsTab,
    FieldViewerWidgets,
    FilterRequester,
    HeaderPinned,
    ImageActivator,
    ImageCurator,
    ImageExportable,
    LockAware,
    StatusReporter,
)
from .widgets import ImageExporter, ImageSelector

LABEL_COLUMN: Final = 0
MISC_COLUMN: Final = 1
CONTENT_COLUMN: Final = 2

type WidgetRefs = tuple[weakref.ref[QWidget], ...]


class FieldsForm:
    """Builds a viewer or editor form from an ordered list of fields ([[plugins#field-toolkit]]).

    Fields are **grouped by their `FieldsTab`**: each factory returns one 3-column `QGridLayout`
    widget per tab (``{tab: grid}``), which the owner (`DocumentSubDocks`) hosts as one dock per tab.
    Rows are laid out **label** | **misc** | **content** -- a field can place an extra control (the
    ``path`` field's expand toggle, the ``misc`` slot of its
    :class:`~rehuco_agent.fields.field.FieldEditorWidgets`) in the middle column. The label and misc
    columns take their preferred width and don't grow; the content column takes the remaining width.

    A bundle may instead request a **vertical** row (``vertical=True``): it spans the whole grid width
    and stacks its widgets in an inner ``QVBoxLayout`` -- the label (and the editor's optional
    ``misc``) on top, the viewer/editor full-width below -- which reads better for prose (the Markdown
    ``description``).

    Emptiness cascades: a field whose row widgets are all ``None`` contributes no row, and a tab that
    ends up with no rows is absent from the returned mapping (so no empty dock is built).

    A field contributes **exactly one editor row** and **one or more viewer rows**. The asymmetry is the
    grid's: `CONTENT_COLUMN` is a single cell, so two editor bundles would be two independent widgets
    with nothing aligning their internals, which is why a composite holds its own layout instead
    ([[plugins#field-toolkit]]). A viewer row carries no such internals, so the size pair -- one editor
    over two model fields -- still renders its two formatted rows separately (#232).

    :param fields: the fields to lay out, in display order.
    """

    def __init__(self, fields: Sequence[Field[Any]]) -> None:
        self.__fields: Final = tuple(fields)
        self.__editor_widgets: dict[int, WidgetRefs] = {}
        """The widgets of each field's editor row (its misc control and its editor), by the field's index in
        :attr:`__fields`, as :meth:`make_editor` last built them. Weak: the grids own them, and a reference held here
        would outlive their teardown."""
        self.__read_only: WidgetRefs = ()
        """The widgets :meth:`set_read_only_fields` disabled, so it enables those and no others."""

    def clear_external(self) -> None:
        """Disconnect every field's long-lived-signal connections (:meth:`Field.clear_external`).

        The owner (`DocumentSubDocks`) calls this before rebuilding the form and when it is torn down or
        destroyed, so each field's ``binding.changed`` (and settings) connections are severed while the
        fields are still alive -- the deterministic teardown the lambda connections need
        ([[plugins#field-toolkit]]).
        """
        for field in self.__fields:
            field.clear_external()

    def delete_later(self) -> None:
        """Delete every field that is a `QObject`, when control next returns to the event loop (#529).

        Such a field connects its own signals to bound methods, so it sits in a reference cycle, and left to the
        cyclic collector it would be destroyed on whichever thread allocated next -- a pool thread included,
        where ``~QObject`` takes a signal-slot mutex and then waits for the GIL a GUI thread may hold. The owner
        calls this once the widgets the fields built have been handed to ``deleteLater``, so those go first.

        At exit PySide destroys every `QObject` Python still owns along with the application, which may be before
        the owner asks, so a field already gone is left be.
        """
        for field in self.__fields:
            if isinstance(field, QObject):
                try:
                    field.deleteLater()
                except RuntimeError:  # already destroyed with the application, at exit
                    pass

    def connect_status_messages(self, sink: SignalInstance) -> None:
        """Route every status-reporting field's ``status_message`` into ``sink`` ([[plugins#field-toolkit]]).

        A field that reports transient status-bar text (`StatusReporter` -- e.g. the ``authors`` viewer's
        hovered-link URL) emits it as a signal rather than reaching for the status bar itself; the owner
        (`DocumentSubDocks`) passes its own re-emitting signal here, and each such field is wired to it. The
        owner calls this once per form it builds -- on construction and on every rebuild -- so a rebuilt
        form's fresh fields report through the same ``sink``; the outgoing form's fields drop the
        connection when they are collected (Qt severs a connection whose `QObject` sender dies), so no
        explicit teardown is needed here, unlike the lambda connections :meth:`clear_external` severs.

        :param sink: the owner's signal to forward each reporting field's ``status_message`` into.
        """
        for field in self.__fields:
            if isinstance(field, StatusReporter):
                field.status_message.connect(sink)

    def connect_filter_requests(self, sink: SignalInstance) -> None:
        """Route every link-offering field's ``filter_requested`` into ``sink`` ([[plugins#filter-urls]]).

        The `FilterRequester` counterpart of :meth:`connect_status_messages`, and wired the same way: once per form
        built, the outgoing form's fields dropping the connection when they are collected.

        :param sink: the owner's signal to forward each clicked ``filter://`` link into.
        """
        for field in self.__fields:
            if isinstance(field, FilterRequester):
                field.filter_requested.connect(sink)

    def connect_image_activations(
        self, activated: Callable[[Path], None], curated_changed: Callable[[list[Path]], None]
    ) -> None:
        """Route every image-activating field's whole `ImageActivator` contract into the owner's
        handlers ([[plugins#field-toolkit]]).

        The `ImageActivator` counterpart of :meth:`connect_status_messages`, and wired the same way:
        the owner calls this once per form it builds, and the outgoing form's fields drop the
        connection when they are collected (Qt severs a connection whose `QObject` sender dies).
        Unlike the status sink, these are plain callables rather than a relaying signal -- the owner
        acts on the activation itself (it opens the viewer) instead of passing it further up.

        Both halves are wired here rather than in separate calls, because both must be in place
        **before** the field builds its widgets: seeding a field's viewer is itself a rebuild, and the
        curated set it reports there is the one an activation opens against (#161).

        :param activated: the owner's handler, called with the activated image's path.
        :param curated_changed: the owner's handler, called with the field's whole current image set
            whenever it is rebuilt.
        """
        for field in self.__fields:
            if isinstance(field, ImageActivator):
                field.image_activated.connect(activated)
                field.curated_images_changed.connect(curated_changed)

    def connect_image_export(self, exporter: ImageExporter | None) -> None:
        """Hand every image-dragging field what stages an image taken out of the app (#395).

        The `ImageExportable` counterpart of :meth:`connect_image_activations`, and called at the same moment for the
        same reason: before the field builds its widgets, which read it as they are made.

        :param exporter: the owner's exporter.
        """
        for field in self.__fields:
            if isinstance(field, ImageExportable):
                field.set_image_exporter(exporter)

    def connect_image_curations(
        self, requested: Callable[[ImageSelector, int], None], rows_changed: Callable[[ImageSelector], None]
    ) -> None:
        """Route every image-curating field's `ImageCurator` contract into the owner's handlers (#370).

        The editor-side counterpart of :meth:`connect_image_activations`, wired the same way and for
        the same reason: the owner opens the viewer, the field only reports the ask.

        :param requested: the owner's handler, called with the editor and the row to open on.
        :param rows_changed: the owner's handler, called with the editor whenever its rows change.
        """
        for field in self.__fields:
            if isinstance(field, ImageCurator):
                field.curation_viewer_requested.connect(requested)
                field.curation_rows_changed.connect(rows_changed)

    def set_locked(self, locked: bool) -> None:
        """Hand the document's lock state to every lock-aware field (`LockAware`, #292).

        The `StatusReporter`/`ImageActivator` shape once more: the owner routes, and each field
        decides what the lock means for its own controls. A field that is not lock-aware hears
        nothing -- the owner disables its whole tab instead (:attr:`lock_aware_editor_tabs`).

        :param locked: whether the document is currently locked.
        """
        for field in self.__fields:
            if isinstance(field, LockAware):
                field.set_locked(locked)

    def set_read_only_fields(self, names: frozenset[str]) -> None:
        """Disable the editor of every field binding one of ``names``, and enable what an earlier call disabled.

        The part-lock beside :meth:`set_locked`'s whole one: the labels stay as they are. A new :meth:`make_editor`
        builds fresh widgets, which this is asked about again; the old ones, once deleted, are skipped.

        :param names: the model fields whose editors are read-only; empty for none.
        """
        for reference in self.__read_only:
            if (widget := reference()) is not None:
                widget.setEnabled(True)
        self.__read_only = tuple(
            reference
            for index, field in enumerate(self.__fields)
            if names.intersection(field.names)
            for reference in self.__editor_widgets.get(index, ())
        )
        for reference in self.__read_only:
            if (widget := reference()) is not None:
                widget.setEnabled(False)

    @property
    def lock_aware_editor_tabs(self) -> frozenset[FieldsTab]:
        """The editor surfaces the owner may leave **enabled** while the document is locked (#292).

        A tab qualifies only when *every* field on it is lock-aware: one ordinary editor sharing the
        surface would otherwise stay editable on a locked document, since disabling a control under
        an enabled parent is nobody's job here. So a mixed tab keeps the wholesale lock and the field
        beside it loses its read-only view -- the safe half of the trade, and not a situation the
        document's own composition has today (the curation editor has its tab to itself).

        :returns: the qualifying tabs; empty when no field is lock-aware.
        """
        by_tab: dict[FieldsTab, list[bool]] = {}
        for field in self.__fields:
            by_tab.setdefault(field.editor_tab, []).append(isinstance(field, LockAware))
        return frozenset(tab for tab, lock_aware in by_tab.items() if all(lock_aware))

    def make_viewer(self, model: FieldModel) -> dict[FieldsTab, QWidget]:
        """Build the read-only viewer grids, one per tab, bound to the model.

        :param model: the reactive view-model each field resolves its binding against.
        :returns: a ``{tab: grid widget}`` mapping, in first-seen tab order; each grid holds one
            label -> viewer row per field on that tab (the misc column stays empty in the viewer).
        """
        by_tab: dict[FieldsTab, list[FieldViewerWidgets]] = {}
        for field in self.__fields:
            for bundle in field.make_viewer_rows(self.__bindings(field, model)):
                if bundle.label is None and bundle.viewer is None:
                    continue
                by_tab.setdefault(bundle.tab, []).append(bundle)

        grids: dict[FieldsTab, QWidget] = {}
        for tab, bundles in by_tab.items():
            widget = QWidget()
            grid = self.__make_grid(widget)
            for row, bundle in enumerate(bundles):
                if bundle.vertical:
                    self.__add_vertical_row(grid, row, (bundle.label,), bundle.viewer)
                    continue
                if bundle.label is not None:
                    grid.addWidget(bundle.label, row, LABEL_COLUMN)
                if bundle.viewer is not None:
                    grid.addWidget(bundle.viewer, row, CONTENT_COLUMN)
            self.__distribute_vertical_space(grid, bundles)
            grids[tab] = widget
        return grids

    def make_editor(self, model: FieldModel) -> dict[FieldsTab, QWidget]:
        """Build the editor grids, one per tab, bound to the model.

        :param model: the reactive view-model each field resolves its binding against.
        :returns: a ``{tab: grid widget}`` mapping, in first-seen tab order; each grid holds one
            label | misc | editor row per field on that tab.
        """
        by_tab: dict[FieldsTab, list[FieldEditorWidgets]] = {}
        editor_widgets: dict[int, WidgetRefs] = {}
        for index, field in enumerate(self.__fields):
            bundle = field.make_editor_row(self.__bindings(field, model))
            if bundle.label is None and bundle.misc is None and bundle.editor is None:
                continue
            editor_widgets[index] = tuple(
                weakref.ref(widget) for widget in (bundle.misc, bundle.editor) if widget is not None
            )
            by_tab.setdefault(bundle.tab, []).append(bundle)
        self.__editor_widgets = editor_widgets

        grids: dict[FieldsTab, QWidget] = {}
        for tab, bundles in by_tab.items():
            widget = QWidget()
            grid = self.__make_grid(widget)
            for row, bundle in enumerate(bundles):
                if bundle.vertical:
                    self.__add_vertical_row(grid, row, (bundle.label, bundle.misc), bundle.editor)
                    continue
                if isinstance(bundle.editor, HeaderPinned):
                    self.__add_header_pinned_row(
                        grid, row, bundle.label, bundle.misc, bundle.editor, bundle.editor.header_height
                    )
                    continue
                if bundle.label is not None:
                    grid.addWidget(bundle.label, row, LABEL_COLUMN)
                if bundle.misc is not None:
                    grid.addWidget(bundle.misc, row, MISC_COLUMN)
                if bundle.editor is not None:
                    grid.addWidget(bundle.editor, row, CONTENT_COLUMN)
            self.__distribute_vertical_space(grid, bundles)
            grids[tab] = widget
        return grids

    @staticmethod
    def __bindings(field: Field[Any], model: FieldModel) -> tuple[FieldBinding[Any], ...]:
        """Resolve every name ``field`` binds against ``model``, in the field's own order.

        One binding for nearly every field, and two for a composite spanning two model fields (the size
        pair, #232) -- resolved here rather than by the field, so a field still never sees the model
        ([[plugins#field-toolkit]]).

        :param field: the field to resolve for.
        :param model: the view-model to resolve against.
        :returns: the bindings, positionally matching ``field.names``.
        """
        return tuple(model.bind(field, name) for name in field.names)

    @staticmethod
    def __add_vertical_row(
        grid: QGridLayout,
        row: int,
        header: tuple[QWidget | None, ...],
        content: QWidget | None,
    ) -> None:
        """Add a full-width vertical row: the ``header`` widgets on a top line, ``content`` stacked below.

        The row spans all three grid columns. Its widgets are stacked in an inner ``QVBoxLayout``; the
        header widgets (label, and the editor's optional ``misc``) share the top line via a
        ``QHBoxLayout`` when more than one is present. ``None`` slots are skipped.

        :param grid: the grid to add the row to.
        :param row: the grid row index.
        :param header: the top-line widgets (label, optional misc), in order.
        :param content: the full-width body widget (viewer or editor) placed below the header.
        """
        top = [widget for widget in header if widget is not None]
        span = CONTENT_COLUMN - LABEL_COLUMN + 1
        if not top and content is not None:
            # a header-less row is its content alone, placed directly: hiding the content then hides the
            # whole row, and the grid drops a hidden row's spacing, where a wrapper would keep it (#620)
            grid.addWidget(content, row, LABEL_COLUMN, 1, span)
            return
        container = QWidget()
        column = QVBoxLayout(container)
        column.setContentsMargins(0, 0, 0, 0)
        # past the early return the header is non-empty: an all-``None`` bundle never reaches here
        if len(top) == 1:
            column.addWidget(top[0])
        else:
            line = QHBoxLayout()
            for widget in top:
                line.addWidget(widget)
            line.addStretch()
            column.addLayout(line)
        if content is not None:
            column.addWidget(content)
        grid.addWidget(container, row, LABEL_COLUMN, 1, span)

    @staticmethod
    def __add_header_pinned_row(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        grid: QGridLayout,
        row: int,
        label: QWidget | None,
        misc: QWidget | None,
        editor: QWidget,
        header_height: int,
    ) -> None:
        """Add a label | misc | editor row whose label, misc, and the editor's first line are all
        pinned to a shared top-aligned reference instead of re-centering against the row's live
        height ([[plugins#field-toolkit]]'s `HeaderPinned` contract) -- e.g. the ``path`` editor's
        suggestions panel or a `multi_choice` checkbox `FlowLayout`, both of which grow well past
        their first line.

        Each widget is wrapped in its own top-pinned container (:meth:`__pin_to_top`), so none of
        them is stretched by the grid to the row's full height. The reference is whichever of
        ``header_height``/``label``/``misc`` is tallest -- usually ``header_height`` (the editor's own
        first line), but a misc control can be taller (#104's `ExpandToggleButton`, at its natural,
        un-shrunk size) -- and each of the three gets a fixed top margin sized to *look* centered
        against that shared reference, reproducing the plain-fill appearance when the editor is at its
        natural (single-line) height, but as a fixed offset that can't drift when the editor grows.
        Since none of the three inputs change with ``expanded``, the whole group's relative alignment
        stays fixed regardless -- only the editor's own growth below its first line moves.

        :param grid: the grid to add the row to.
        :param row: the grid row index.
        :param label: the field's name label, or ``None`` for none.
        :param misc: the optional middle-column control, or ``None`` for none.
        :param editor: the `HeaderPinned` editor.
        :param header_height: ``editor.header_height``, passed in already resolved.
        """
        label_height = label.sizeHint().height() if label is not None else 0
        # a misc control that grows below its first line is aligned by that line, as the editor is (#741)
        misc_height = 0
        if misc is not None:
            misc_height = misc.header_height if isinstance(misc, HeaderPinned) else misc.sizeHint().height()
        reference = max(header_height, label_height, misc_height)
        if label is not None:
            grid.addWidget(FieldsForm.__pin_to_top(label, (reference - label_height) // 2), row, LABEL_COLUMN)
        if misc is not None:
            grid.addWidget(FieldsForm.__pin_to_top(misc, (reference - misc_height) // 2), row, MISC_COLUMN)
        grid.addWidget(FieldsForm.__pin_to_top(editor, (reference - header_height) // 2), row, CONTENT_COLUMN)

    @staticmethod
    def __pin_to_top(widget: QWidget, top_margin: int) -> QWidget:
        """Wrap ``widget`` in a container that holds it at its natural height, ``top_margin`` pixels
        below the container's top, with the rest of any leftover space absorbed by a trailing stretch
        -- so a grid cell taller than ``widget`` can't grow or re-center it.

        :param widget: the widget to pin (opaque to this method -- any `QWidget` works).
        :param top_margin: the fixed vertical offset, in pixels.
        :returns: the wrapping container, ready to add to the grid.
        """
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, top_margin, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(widget)
        layout.addStretch()
        return container

    @staticmethod
    def __distribute_vertical_space(
        grid: QGridLayout, bundles: Sequence[FieldViewerWidgets | FieldEditorWidgets]
    ) -> None:
        """Decide which grid row(s) absorb a tab's leftover vertical height.

        Each row a field marks ``fill`` (the prose ``description``, the image *selector* editor) is
        given the stretch, so it grows to take the available space. When **no** row fills, a trailing
        empty stretch row is added instead, so the plain fields keep their natural height and pack at
        the top rather than spreading apart to fill a taller dock. A vertical row that doesn't fill
        (the fixed-height image *strip* in the viewer) is treated as a plain row here.

        :param grid: the grid to set row stretches on.
        :param bundles: the tab's row bundles, in order (index = row; its length is the trailing row).
        """
        fill_rows = [row for row, bundle in enumerate(bundles) if bundle.fill]
        if fill_rows:
            for row in fill_rows:
                grid.setRowStretch(row, 1)
        else:
            grid.setRowStretch(len(bundles), 1)

    @staticmethod
    def __make_grid(widget: QWidget) -> QGridLayout:
        """Install a 3-column grid on ``widget`` with the label/misc columns fixed and content stretching.

        :param widget: the widget to install the grid on.
        :returns: the installed grid layout.
        """
        grid = QGridLayout(widget)
        grid.setColumnStretch(LABEL_COLUMN, 0)
        grid.setColumnStretch(MISC_COLUMN, 0)
        grid.setColumnStretch(CONTENT_COLUMN, 1)
        return grid
