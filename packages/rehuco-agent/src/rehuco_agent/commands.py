"""Every user-facing shortcut this app has, declared once as a command (#343).

The catalog is the single source of the keys: no `.ui` file or widget spells one out. A widget binds its
action to a command id through :func:`shared_command_registry`, and the user's overrides
(:mod:`~rehuco_agent.settings.shortcuts_settings`) reach every live action from there. A command with no
default keys is still listed, so the user can give it some.

**Scopes** follow from what the action belongs to:

- the main window's own actions are `CommandScope.WINDOW`;
- a per-document action is `CommandScope.DOCUMENT_FOCUSED` -- one action per open document, and only the
  focused document's fires, which is what keeps two documents from canceling out on one key (#41);
- a per-document action the user may want from anywhere also allows `CommandScope.DOCUMENT_APP_WIDE`, under
  which the window's `DocumentCommandRouter` carries the key and passes it on to the focused document (#345);
- a key that must work from a torn-out dock too, with one action carrying it, is `CommandScope.APP_WIDE`;
- a key that belongs to one widget, leaving an in-place editor's keys alone, is `CommandScope.WIDGET`.

A **focus group** says the command only ever reaches one kind of widget, so two such commands in
different groups may share a key -- the Files view's and Content Images' F5 are never both armed.
"""

from functools import lru_cache
from typing import Final

from borco_pyside.logging import LOG_COMMANDS
from borco_pyside.shortcuts import Command, CommandRegistry, CommandScope
from borco_pyside.widgets import CARD_LIST_COMMANDS, LIST_EDITOR_COMMANDS
from borco_pyside.widgets.item_actions import LIST_EDITOR_FOCUS_GROUP
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence

from .settings.shortcuts_settings import shared_shortcuts_settings

WINDOW: Final = (CommandScope.WINDOW,)
DOCUMENT: Final = (CommandScope.DOCUMENT_FOCUSED, CommandScope.DOCUMENT_APP_WIDE)
WIDGET: Final = (CommandScope.WIDGET,)

# region the main window

OPEN_REHU: Final = Command("app.open_rehu", "Open rehu", "Open a .rehu file", ("Ctrl+O",), WINDOW)
OPEN_FOLDER: Final = Command("app.open_folder", "Open folder", "Open the resource in a folder", (), WINDOW)
OPEN_COMPANION: Final = Command(
    "app.open_companion", "Open companion", "Open the resource a companion file belongs to", (), WINDOW
)
NEW_REHUCO: Final = Command(
    "app.new_rehuco", "New root catalog", "Create a root catalog (.rehuco) and open it", (), WINDOW
)
OPEN_REHUCO: Final = Command("app.open_rehuco", "Open root catalog", "Open a root catalog (.rehuco)", (), WINDOW)
CLOSE_DOCUMENT: Final = Command("app.close_document", "Close", "Close the focused document", ("Ctrl+W",), WINDOW)
CLOSE_MISSING: Final = Command(
    "app.close_missing", "Close missing files", "Close every document whose file is gone", (), WINDOW
)
CLOSE_ALL: Final = Command("app.close_all", "Close all", "Close every open document", ("Ctrl+Shift+W",), WINDOW)
SAVE_ALL: Final = Command("app.save_all", "Save all", "Save every modified document", ("Ctrl+Shift+S",), WINDOW)
IMPORT_LEGACY_CATALOG: Final = Command(
    "app.import_legacy_catalog",
    "Import legacy catalog",
    "Bulk-convert a folder tree of legacy .tc resources to .rehu",
    (),
    WINDOW,
)
OPEN_PERSONA_BROWSER: Final = Command(
    "app.open_persona_browser",
    "Open Persona Browser",
    "Open the scrapers' browser, to log in to a site by hand",
    (),
    WINDOW,
)
TOGGLE_LOCAL_NODE: Final = Command("app.local_node", "Local Node", "Turn the local node on or off", (), WINDOW)
TOGGLE_WEB_SERVER: Final = Command(
    "app.web_server", "Web Server", "Turn the local node's web pages on or off", (), WINDOW
)
CONNECT_DEVICE: Final = Command(
    "app.connect_device",
    "Connect a Device",
    "Show a QR code that logs a tablet or a phone in to the local node's web pages",
    (),
    WINDOW,
)
QUIT: Final = Command("app.quit", "Quit", "Quit the app", ("Ctrl+Q",), WINDOW)
CYCLE_THEME: Final = Command("view.cycle_theme", "Cycle theme", "Cycle theme: follow system, light, dark", (), WINDOW)
IMAGE_PREVIEWS: Final = Command(
    "view.image_previews",
    "Image previews",
    "Show or hide the images of every open document",
    ("Ctrl+Shift+`",),
    # app-wide first: a torn-out dock is a top-level window of its own, and a window-scoped key would go
    # deaf the moment one had focus -- safe, since exactly one action carries this key
    (CommandScope.APP_WIDE, CommandScope.WINDOW),
)
REDACT_IMAGES: Final = Command(
    "view.redact_images",
    "Redact images",
    "Draw over the parts of content images chosen on the Redaction settings page, or show the images as they are",
    ("Ctrl+Shift+B",),
    # app-wide first, as IMAGE_PREVIEWS is
    (CommandScope.APP_WIDE, CommandScope.WINDOW),
)

# endregion

# region a document

SAVE_DOCUMENT: Final = Command(
    "document.save", "Save", "Save the focused document", (QKeySequence.StandardKey.Save,), DOCUMENT
)
MAXIMIZE_DOCK: Final = Command(
    "document.maximize",
    "Maximize current dock",
    "Maximize the focused document's current dock over its other docks, or restore them",
    ("Ctrl+Shift+M",),
    DOCUMENT,
)
REFRESH_FILES: Final = Command(
    "document.files.refresh", "Refresh files", "Read the browsed folder again", (Qt.Key.Key_F5,), DOCUMENT, "files_view"
)
REFRESH_CONTENT_IMAGES: Final = Command(
    "document.content_images.refresh",
    "Refresh content images",
    "Read the resource's content images again",
    (Qt.Key.Key_F5,),
    DOCUMENT,
    "content_images",
)
COPY_IMAGE: Final = Command(
    "images.copy",
    "Copy image",
    "Copy the selected images, or the one shown, to paste into another app",
    (QKeySequence.StandardKey.Copy,),
    # focused-only on purpose: app-wide, it would take Ctrl+C from every text field
    (CommandScope.DOCUMENT_FOCUSED,),
    # armed on the Content Images grid and on a lightbox, never both, and on no text field
    "images",
)
SELECT_ALL_IMAGES: Final = Command(
    "document.content_images.select_all",
    "Select all content images",
    "Select every one of the resource's content images",
    (QKeySequence.StandardKey.SelectAll,),
    # the grid's alone: anywhere else, the key selects that place's own text or rows
    WIDGET,
    "content_images",
)
LICENSE_EDIT: Final = Command(
    "document.license.edit",
    "Edit license",
    "Edit the record's license text, or go back to reading it",
    ("F2",),
    # focused-only on purpose, as the player's keys are: app-wide, it would take F2 from every field
    (CommandScope.DOCUMENT_FOCUSED,),
    # armed on the License dock's subtree (#688), a group of its own so its F2 and the player's notes' share the key
    "license",
)
BOOKMARKS_ADD: Final = Command(
    "bookmarks.add",
    "Bookmark this rehu",
    "Bookmark the focused document, or edit its bookmark",
    ("Ctrl+D",),
    # app-wide first, as the image previews' key is: a torn-out document is a window of its own, and one action
    # carries this key
    (CommandScope.APP_WIDE, CommandScope.WINDOW),
    # a list editor's own Ctrl+D (duplicate) keeps the key while its list has focus
    yields_to=LIST_EDITOR_FOCUS_GROUP,
)
BOOKMARKS_FOCUS_GROUP: Final = "bookmarks"
"""The Bookmarks dock's own keys (#781): armed on its two lists alone, so a name being typed keeps its Delete."""
BOOKMARKS_OPEN: Final = Command(
    "bookmarks.open",
    "Open bookmarks",
    "Open the selected bookmarks, and those directly in a selected folder",
    (),
    WIDGET,
    BOOKMARKS_FOCUS_GROUP,
)
BOOKMARKS_RENAME: Final = Command(
    "bookmarks.rename", "Rename bookmark", "Rename a bookmark or a folder", ("F2",), WIDGET, BOOKMARKS_FOCUS_GROUP
)
BOOKMARKS_DELETE: Final = Command(
    "bookmarks.delete",
    "Delete bookmarks",
    "Delete the selected bookmarks, folders and separators",
    ("Del",),
    WIDGET,
    BOOKMARKS_FOCUS_GROUP,
)
BOOKMARKS_CREATE_FOLDER: Final = Command(
    "bookmarks.create_folder",
    "Create bookmarks folder",
    "Create a folder in the selected one, or beside the selected bookmark",
    (),
    WIDGET,
    BOOKMARKS_FOCUS_GROUP,
)
BOOKMARKS_ADD_SEPARATOR: Final = Command(
    "bookmarks.add_separator",
    "Add bookmarks separator",
    "Add a separator after the selected bookmark or folder",
    (),
    WIDGET,
    BOOKMARKS_FOCUS_GROUP,
)
COMPLETE_IMAGES: Final = Command(
    "document.description.complete_images",
    "Complete image names",
    "Offer this resource's image filenames in the description editor",
    ("Ctrl+Space",),
    WIDGET,
    "markdown_edit",
)
PLAYER_FOCUS_GROUP: Final = "player"
"""The player's own keys (#317): armed on the player dock's subtree, so its arrows never reach a field."""
PLAYER_SCOPE: Final = (CommandScope.DOCUMENT_FOCUSED,)
"""Focused-only on purpose: app-wide, the arrows and Space would be taken from every text field and table."""
PLAYER_PLAY_PAUSE: Final = Command(
    "document.player.play_pause",
    "Play or pause",
    "Play or pause the video",
    ("Space",),
    PLAYER_SCOPE,
    PLAYER_FOCUS_GROUP,
)
PLAYER_BACK: Final = Command(
    "document.player.back",
    "Back 5 seconds",
    "Jump 5 seconds back in the video",
    ("Left",),
    PLAYER_SCOPE,
    PLAYER_FOCUS_GROUP,
)
PLAYER_FORWARD: Final = Command(
    "document.player.forward",
    "Forward 5 seconds",
    "Jump 5 seconds forward in the video",
    ("Right",),
    PLAYER_SCOPE,
    PLAYER_FOCUS_GROUP,
)
PLAYER_PREVIOUS: Final = Command(
    "document.player.previous",
    "Previous video",
    "Play the previous video of the folder, from where it was left",
    ("Ctrl+Left",),
    PLAYER_SCOPE,
    PLAYER_FOCUS_GROUP,
)
PLAYER_NEXT: Final = Command(
    "document.player.next",
    "Next video",
    "Play the next video of the folder, from where it was left",
    ("Ctrl+Right",),
    PLAYER_SCOPE,
    PLAYER_FOCUS_GROUP,
)
PLAYER_TO_START: Final = Command(
    "document.player.to_start",
    "To the start",
    "Move to the start of the video",
    ("Ctrl+Home",),
    PLAYER_SCOPE,
    PLAYER_FOCUS_GROUP,
)
PLAYER_TO_END: Final = Command(
    "document.player.to_end",
    "To the end",
    "Finish the video: mark it watched and load the next one",
    ("Ctrl+End",),
    PLAYER_SCOPE,
    PLAYER_FOCUS_GROUP,
)
PLAYER_ADD_NOTE_AT: Final = Command(
    "document.player.add_note_at",
    "Add note at the current time",
    "Add a note to the video at the time it is at",
    ("B",),
    PLAYER_SCOPE,
    PLAYER_FOCUS_GROUP,
)
PLAYER_INFO: Final = Command(
    "document.player.info",
    "Video info",
    "Show or hide the video's info beside it",
    ("I",),
    PLAYER_SCOPE,
    PLAYER_FOCUS_GROUP,
)
PLAYER_TREE: Final = Command(
    "document.player.tree",
    "Video tree",
    "Show or hide the tutorial's videos beside the video",
    ("T",),
    PLAYER_SCOPE,
    PLAYER_FOCUS_GROUP,
)
PLAYER_NOTES: Final = Command(
    "document.player.notes",
    "Video notes",
    "Show or hide the notes beside the video",
    ("N",),
    PLAYER_SCOPE,
    PLAYER_FOCUS_GROUP,
)
PLAYER_EDIT_NOTES: Final = Command(
    "document.player.edit_notes",
    "Edit notes",
    "Start editing the notes beside the video, or end it",
    ("F2",),
    PLAYER_SCOPE,
    PLAYER_FOCUS_GROUP,
)
PLAYER_VOLUME_UP: Final = Command(
    "document.player.volume_up", "Volume up", "Raise the volume", ("Up",), PLAYER_SCOPE, PLAYER_FOCUS_GROUP
)
PLAYER_VOLUME_DOWN: Final = Command(
    "document.player.volume_down", "Volume down", "Lower the volume", ("Down",), PLAYER_SCOPE, PLAYER_FOCUS_GROUP
)
PLAYER_SPEED_UP: Final = Command(
    "document.player.speed_up",
    "Faster",
    "Play at the next higher speed",
    ("Ctrl+Up", "]"),
    PLAYER_SCOPE,
    PLAYER_FOCUS_GROUP,
)
PLAYER_SPEED_DOWN: Final = Command(
    "document.player.speed_down",
    "Slower",
    "Play at the next lower speed",
    ("Ctrl+Down", "["),
    PLAYER_SCOPE,
    PLAYER_FOCUS_GROUP,
)
PLAYER_SUBTITLE_NEXT: Final = Command(
    "document.player.subtitle_next",
    "Next subtitle",
    "Show the next subtitle track, then none, then the first again (VLC only)",
    ("V",),
    PLAYER_SCOPE,
    PLAYER_FOCUS_GROUP,
)
PLAYER_SUBTITLE_PREVIOUS: Final = Command(
    "document.player.subtitle_previous",
    "Previous subtitle",
    "Show the previous subtitle track (VLC only)",
    ("Alt+V",),
    PLAYER_SCOPE,
    PLAYER_FOCUS_GROUP,
)
PLAYER_SUBTITLE_TOGGLE: Final = Command(
    "document.player.subtitle_toggle",
    "Subtitles on or off",
    "Hide the subtitles, or show the track shown last (VLC only)",
    ("Shift+V",),
    PLAYER_SCOPE,
    PLAYER_FOCUS_GROUP,
)
CONVERT_SCREENSHOT: Final = Command(
    "document.screenshots.convert",
    "Convert screenshot",
    "Take the current image into the numbered set",
    (Qt.Key.Key_C,),
    WIDGET,
    # armed on the screenshot list, beside the list-editor actions it shares that list with
    LIST_EDITOR_FOCUS_GROUP,
)
TOGGLE_SCREENSHOT_VISIBILITY: Final = Command(
    "document.screenshots.toggle_visibility",
    "Toggle screenshot visibility",
    "Show or hide the current screenshot in the lightbox",
    (Qt.Key.Key_Space,),
    WIDGET,
    LIST_EDITOR_FOCUS_GROUP,
)

# endregion

COMMANDS: Final = (
    OPEN_REHU,
    OPEN_FOLDER,
    OPEN_COMPANION,
    NEW_REHUCO,
    OPEN_REHUCO,
    CLOSE_DOCUMENT,
    CLOSE_MISSING,
    CLOSE_ALL,
    SAVE_ALL,
    IMPORT_LEGACY_CATALOG,
    OPEN_PERSONA_BROWSER,
    TOGGLE_LOCAL_NODE,
    TOGGLE_WEB_SERVER,
    CONNECT_DEVICE,
    QUIT,
    CYCLE_THEME,
    IMAGE_PREVIEWS,
    REDACT_IMAGES,
    SAVE_DOCUMENT,
    MAXIMIZE_DOCK,
    REFRESH_FILES,
    REFRESH_CONTENT_IMAGES,
    COPY_IMAGE,
    SELECT_ALL_IMAGES,
    PLAYER_PLAY_PAUSE,
    PLAYER_BACK,
    PLAYER_FORWARD,
    PLAYER_PREVIOUS,
    PLAYER_NEXT,
    PLAYER_TO_START,
    PLAYER_TO_END,
    PLAYER_ADD_NOTE_AT,
    PLAYER_INFO,
    PLAYER_TREE,
    PLAYER_NOTES,
    PLAYER_EDIT_NOTES,
    PLAYER_VOLUME_UP,
    PLAYER_VOLUME_DOWN,
    PLAYER_SPEED_UP,
    PLAYER_SPEED_DOWN,
    PLAYER_SUBTITLE_NEXT,
    PLAYER_SUBTITLE_PREVIOUS,
    PLAYER_SUBTITLE_TOGGLE,
    LICENSE_EDIT,
    BOOKMARKS_ADD,
    BOOKMARKS_OPEN,
    BOOKMARKS_RENAME,
    BOOKMARKS_DELETE,
    BOOKMARKS_CREATE_FOLDER,
    BOOKMARKS_ADD_SEPARATOR,
    COMPLETE_IMAGES,
    CONVERT_SCREENSHOT,
    TOGGLE_SCREENSHOT_VISIBILITY,
    *LIST_EDITOR_COMMANDS,
    *CARD_LIST_COMMANDS,
    *LOG_COMMANDS,
)
"""The whole catalog, in the order a settings page lists it."""


@lru_cache(maxsize=1)
def shared_command_registry() -> CommandRegistry:
    """The app's one registry: the :data:`COMMANDS` under the user's keymap, installed so the generic
    widgets bind through it too.

    Built first thing in `MainWindow.__init__`, before any widget binds; a widget built without a window
    (a test) builds it on first use all the same.

    :returns: the shared registry.
    """
    registry = CommandRegistry()
    registry.register(*COMMANDS)
    registry.set_keymap(shared_shortcuts_settings().keymap)
    registry.install()
    return registry
