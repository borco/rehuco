"""The special `path` field: a native-path viewer and a `PathEditor` for its editor
([[plugins#field-toolkit]]).
"""

import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final, override

from borco_pyside.file_browser import reveal_in_file_browser
from PySide6.QtCore import QPoint, SignalInstance

from .field import Field, FieldBinding, FieldEditorWidgets, FieldsTab, FieldViewerWidgets
from .widgets import DestinationRow, LocationLine, PathEditor, PathMiscColumn

REVEAL_HINT: Final = {"win32": "Show in Explorer", "darwin": "Reveal in Finder"}.get(
    sys.platform, "Show in file manager"
)
"""What a click on the location does, named for the tooltip -- the OS's own term where the two
main desktops have one, else the generic phrase (#314)."""


class PathField(Field[str]):  # pylint: disable=too-many-instance-attributes
    """The special ``path`` field ([[plugins#field-toolkit]], [[field-schema#field-mapping]]): a
    file's location, common to every ``.rehu`` and unlike the record fields in that its editor is
    driven by *other* fields' values (rename suggestions built from title/publisher/etc). It is
    therefore constructed directly by its owner (`DocumentSubDocks`) with model-aware callbacks, not
    resolved generically through the field list.

    **Viewer** -- the value as a link that reveals the folder; the text is the value
    rendered with the OS-native path separators (backslashes on Windows), even though the bound value
    itself is stored posix-style.

    **Editor** -- a :class:`~rehuco_agent.fields.widgets.PathEditor` (current name, itself the same
    link, over collapsible clickable rename suggestions). ``suggestions`` and ``current_name``
    are pushed into it on build, on every bound-value change, and whenever ``suggestions_changed``
    fires -- so editing a field a suggestion is built from (title/authors/publisher/released) updates
    the list live. A clicked
    suggestion is forwarded to ``on_suggestion_selected``; this field never touches the filesystem.

    :param name: the field's identifier on its model.
    :param label: display label; derived from ``name`` when omitted.
    :param suggestions: called with no arguments for the current raw candidate names; omit for a
        read-only editor (viewer-style label, no rename panel).
    :param on_suggestion_selected: called with a suggestion's sanitized name when it is clicked.
    :param current_name: called with no arguments for the resource's current name.
    :param suggestions_changed: fires when a field the suggestions are built from changes, to
        re-pull ``suggestions``/``current_name`` live.
    :param conflicts: called with a sanitized candidate name for whether something already occupies
        it, so the editor can show it as unavailable rather than offer a rename that could only fail
        (#162). Omit to leave every candidate offerable. This field still touches no filesystem
        itself -- it forwards the owner's answer, exactly as it forwards a click.
    :param expanded: the suggestions panel's starting expand state.
    :param destinations: called with no arguments for the places the roots' layouts give the record, shown under the
        names (#579, #339). Pulled whenever the suggestions are.
    :param on_destination_selected: called with the index of the place clicked.
    :param renamable: called with no arguments for whether the resource may be renamed at all (#641); omit for
        one that always may. Pulled whenever the suggestions are.
    :param blocked: called with no arguments for why no suggestion may be chosen, empty when they may (#681); omit for
        one whose always may. Pulled whenever the suggestions are.
    :param destinations_changed: fires when a place changes by something other than the suggestions' fields -- the
        record's move (#741) -- to pull ``redrawn_destinations``, the names left alone.
    :param redrawn_destinations: called with no arguments for the places as ``destinations_changed`` leaves them.
    :param on_task_requested: called with a task's serial when the button beside its place is clicked (#741).
    :param on_task_menu_requested: called with the serial and a global position when that button's menu is asked for.
    """

    TYPE = "path"

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
        self,
        name: str,
        label: str | None = None,
        suggestions: Callable[[], Sequence[str]] | None = None,
        on_suggestion_selected: Callable[[str], None] | None = None,
        current_name: Callable[[], str] | None = None,
        suggestions_changed: SignalInstance | None = None,
        conflicts: Callable[[str], bool] | None = None,
        expanded: bool = False,
        *,
        viewer_tab: FieldsTab,
        editor_tab: FieldsTab,
        destinations: Callable[[], Sequence[DestinationRow]] | None = None,
        on_destination_selected: Callable[[int], None] | None = None,
        renamable: Callable[[], bool] | None = None,
        blocked: Callable[[], str] | None = None,
        destinations_changed: SignalInstance | None = None,
        redrawn_destinations: Callable[[], Sequence[DestinationRow]] | None = None,
        on_task_requested: Callable[[int], None] | None = None,
        on_task_menu_requested: Callable[[int, QPoint], None] | None = None,
    ) -> None:
        super().__init__(name, label, viewer_tab=viewer_tab, editor_tab=editor_tab)
        self.__destinations = destinations
        self.__on_destination_selected = on_destination_selected
        self.__renamable = renamable
        self.__blocked = blocked
        self.__destinations_changed = destinations_changed
        self.__redrawn_destinations = redrawn_destinations
        self.__on_task_requested = on_task_requested
        self.__on_task_menu_requested = on_task_menu_requested
        self.__suggestions = suggestions
        self.__on_suggestion_selected = on_suggestion_selected
        self.__current_name = current_name
        self.__suggestions_changed = suggestions_changed
        self.__conflicts = conflicts
        self.__expanded = expanded
        self.__location = ""
        """The bound location as last seen, for the link to reveal: a `FieldBinding` holds only its value
        at bind time, so a click reads this, kept current by ``__track``."""

    @override
    def make_viewer(self, binding: FieldBinding[str]) -> FieldViewerWidgets:
        return FieldViewerWidgets(self.viewer_tab, self.make_label(), self.__make_location_line(binding))

    @override
    def make_editor(self, binding: FieldBinding[str]) -> FieldEditorWidgets:
        if self.__suggestions is None:
            # read-only variant: the same native-path line as the viewer, no rename panel or toggle
            return FieldEditorWidgets(self.editor_tab, self.make_label(), self.__make_location_line(binding))

        editor = PathEditor(open_hint=REVEAL_HINT)
        editor.open_requested.connect(self.__reveal)
        self.__track(binding)
        editor.setObjectName(self.name)
        editor.expanded = self.__expanded
        # set before the first __refresh below, so the opening render already marks the taken names
        editor.set_conflict_check(self.__conflicts)
        if self.__on_suggestion_selected is not None:
            editor.suggestion_selected.connect(self.__on_suggestion_selected)
        if self.__on_destination_selected is not None:
            editor.destination_selected.connect(self.__on_destination_selected)

        editor.set_openable(bool(binding.value))
        editor.set_path(self.__native(binding.value))
        self.__refresh(editor)
        self.bind_external(binding.changed, lambda value: self.__on_value_changed(editor, value))
        if self.__suggestions_changed is not None:
            self.bind_external(self.__suggestions_changed, lambda *_: self.__refresh(editor))
        if self.__destinations_changed is not None and (redrawn := self.__redrawn_destinations) is not None:
            self.bind_external(self.__destinations_changed, lambda *_: editor.set_destinations(redrawn()))

        misc = PathMiscColumn(editor)
        if self.__on_task_requested is not None:
            misc.button.task_requested.connect(self.__on_task_requested)
        if self.__on_task_menu_requested is not None:
            misc.button.menu_requested.connect(self.__on_task_menu_requested)
        return FieldEditorWidgets(self.editor_tab, self.make_label(), editor, misc)

    def __make_location_line(self, binding: FieldBinding[str]) -> LocationLine:
        """Build the native path as a link, bound to ``binding`` --
        the viewer, and the read-only (no-suggestions) editor variant.

        :param binding: the value/signal to bind.
        :returns: a `LocationLine` that re-renders on every change.
        """
        line = LocationLine(hint=REVEAL_HINT)
        line.open_requested.connect(self.__reveal)
        self.__track(binding)
        self.__render_line(line, binding.value)
        self.bind_external(binding.changed, lambda value: self.__render_line(line, value))
        return line

    def __track(self, binding: FieldBinding[str]) -> None:
        """Keep the remembered location current with ``binding``.

        :param binding: the location's binding.
        """
        self.__location = binding.value
        self.bind_external(binding.changed, self.__set_location)

    def __set_location(self, value: str) -> None:
        """Remember the new location.

        :param value: the new location.
        """
        self.__location = value

    def __reveal(self) -> None:
        """Reveal the location in the system file browser; nothing while there is none."""
        if self.__location:
            reveal_in_file_browser(Path(self.__location))

    def __on_value_changed(self, editor: PathEditor, value: str) -> None:
        """Draw the name as a link only while there is a path, then re-pull the name and suggestions.

        :param editor: the editor to update.
        :param value: the new location.
        """
        editor.set_openable(bool(value))
        editor.set_path(self.__native(value))
        self.__refresh(editor)

    def __refresh(self, editor: PathEditor) -> None:
        """Re-pull whether it may be renamed, and why not, the current name, the raw suggestions and the roots' places
        into the editor.

        :param editor: the editor to update.
        """
        editor.set_renamable(self.__renamable() if self.__renamable is not None else True)
        editor.set_blocked(self.__blocked() if self.__blocked is not None else "")
        editor.set_current_name(self.__current_name() if self.__current_name is not None else "")
        editor.set_suggestions(self.__suggestions() if self.__suggestions is not None else [])
        editor.set_destinations(self.__destinations() if self.__destinations is not None else ())

    @staticmethod
    def __native(value: str) -> str:
        """A stored location as the system writes it.

        :param value: the location, stored posix-style; empty for none.
        :returns: it with the native separators, or an empty string.
        """
        return str(Path(value)) if value else ""

    @staticmethod
    def __render_line(line: LocationLine, value: str) -> None:
        """Show ``value`` as a middle-elided link with native-separator display -- or nothing when empty,
        since there is nothing to reveal.

        :param line: the viewer line to update.
        :param value: the new path (stored posix-style; displayed OS-native).
        """
        line.set_location(PathField.__native(value))
        line.set_path(PathField.__native(value))
        line.set_openable(bool(value))
