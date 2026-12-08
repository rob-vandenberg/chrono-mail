import json
import os
from dataclasses import dataclass, field, fields

from PySide6.QtCore import QSettings

from chrono_mail.core.colours import accent_value
from chrono_mail.ui import calendarlayout
from chrono_mail.ui.columns import valid_columns
from chrono_mail.ui.scale import STANDARD, VIEWS, clamp
from chrono_mail.ui.weekstart import WEEK_STARTS
from chrono_mail.core.jsontext import load_json

# --- Version ------------------------------------------------------------
__version__ = "prefs.py 5.1.678"

# --- Version history ----------------------------------------------------
# v5.1.678: shortcuts: a list of keys per action; a single key text of an older version is read as one key (D-378)
# v4.6.652: calendar_scale, contacts_scale, tasks_scale: the size of each view; settle_view_sizes gives each that is not stored the Main window's size once (D-367)
# v4.5.626: sent_from_line: Settings > Templates and Signatures > Attach "Sent from Chrono Mail" (B-24, D-358)
# v4.4.623: Settings > Writing > Default font: compose_font_family and compose_font_points (D-354)
# v4.4.617: save_startup: Show on startup saved by the program through this module, never by its name elsewhere (D-211)
# v4.4.616: Settings > Calendar: the days of Upcoming, the weeks of the custom view, week numbers, short events as 30 minutes, past events
#           less bright, Start week on (D-352)
# v4.4.585: Comments: tags are a block below the folder list, no entries in it (D-334)
# v4.4.562: secondary_sort: messages with the same value by when they were received, newest (the default) or oldest first (D-320)
# v4.4.510: send_invitation_answers gone: the choice is per account now (D-310)
# v4.4.505: send_invitation_answers: Settings > Calendar's tick: Chrono Mail makes the answer to an invitation for the composer (D-310)
# v4.2.467: reading_pane_fits_message: the reading pane widens to fit a message (off by default: it keeps the width the person gave it, D-304)
# v4.2.419: update_check: look for a newer version with a Refresh that goes online, at most once a day (D-293)
# v4.2.402: start_minimized: the window choice of the start at login, kept while the start at login is off (D-284)
# v4.2.401: settings can be tried without being saved: Settings > Message list shows its changes at once (D-104)
# v4.2.397: automatic refresh every 30 minutes by default (was 5)
# v4.2.396: unread_leaves_on_read: a message the person marks as read leaves a list of unread mail (off by default, D-282)
# v4.2.390: every Browse with an empty field opens where the last Browse picked, remembered at once (the owner's report)
# v4.2.389: Remembered keeps the paths the Import and Export windows used last (on this computer); a path that is gone reads as "";
#           last_picked_folder: the folder of the last file or folder any of their Browse buttons picked
# v3.6.350: JSON is read with core.jsontext.load_json: nested without end it is damaged, never a crash
# v2.3.316: start_refresh: what the refresh at start does, apart from the automatic one (the owner)
# v2.3.315: scheduled_refresh may also be send (only sends, the owner)
# v2.2.314: scheduled_refresh (Send and Receive, or Receive only), send_delay with its seconds, send_on_refresh, warn_outbox_on_quit (B-21, B-20)
# v2.0.280: Columns per folder (B-16): the columns are no longer one setting of the Settings window; Remembered keeps the setup of each folder
#           and of each kind of folder (folder_columns, type_columns) and hands the one setup of earlier versions over once (earlier_setup)
# v1.9.275: R-19 round 5: the engine's answers kept as their real types and read by their fields (Pyrefly checks them); a getattr stays only with its reason (# getattr:)
# v1.9.264: InUse: the settings a window has in use, read fresh and kept, shared by the parts of the main window (R-17)
# v1.2.253: Every setting is read and written here only (R-12): Preferences (what the Settings window edits, typed, each with its default,
#           its allowed values or limits, checked the same way at start and after OK), StartupView (Show on startup, read once), Remembered
#           (what the window keeps by itself: the last folder and section, the sort, the column layout, the open branches, the search
#           history, the pane sizes, Show groups); the settings file keeps its names and values
# v1.1.182: accent_dark and accent_light (D-164)
# v1.1.172: The setting "style" is gone (Fusion always, D-158); a saved value is ignored
# v0.5.145: The three settings of the Operations window (show on send and receive, hide when it completes, show on an error)
# v0.5.144: windows_scale, the size of the other windows and dialogs
# v0.5.135: show_tags, tag_text_colour
# v0.3.108: list_scale replaces list_font_size; reading_scale (a factor, for reading and writing) replaces reader_zoom (percent) and compose_font_size (points)
# v0.3.106: interface_scale (a factor) replaces ui_font_size (points)
# v0.0.82: Text size of the interface (8 to 48 pt, the system size at the first start) under Appearance; the Menu button uses the three-bar character U+2630
# v0.0.78: Composer: new look (Send in blue on top, rounded fields, flat toolbar) and rich text is the default for new messages
# v0.0.70: The Inboxes section is removed from the folder tree
# v0.0.51: Colour scheme and style settings, dark mode, icons that suit both schemes
# v0.0.46: Favorites, Inboxes and Local Folders in the folder list; combined views
# v0.0.42: Initial preferences (the keys of the settings file and their standard values)

DEFAULTS: dict[str, object] = {
    # general
    "check_on_start": True,
    "auto_check": True,
    "auto_check_minutes": 30,
    "start_refresh": "send_receive",  # what the refresh when the program starts does: send_receive, receive or send
    "scheduled_refresh": "send_receive",  # what a refresh the person did not click does: send_receive, receive (only fetches) or send (only sends)
    "send_delay": False,  # Send puts the message in the Outbox for send_delay_seconds, with a notice to send it now or cancel (B-21)
    "send_delay_seconds": 10,
    "send_on_refresh": False,  # Send leaves the message in the Outbox until the next refresh (B-21)
    "warn_outbox_on_quit": True,  # quitting with messages in the Outbox asks first (B-20)
    "notifications": True,
    "tray": True,
    "close_to_tray": False,
    "start_minimized": False,  # a start at login opens the window minimized; the start itself is the system's own entry (D-284)
    "update_check": True,  # a Refresh that goes online also looks for a newer version, at most once a day; never a connection of its own (D-293)
    "operations_show_on_send_receive": True,  # the Operations window opens when a send and receive starts
    "operations_hide_when_done": True,  # it closes itself when everything is done (not after an error while operations_show_on_error is on)
    "operations_show_on_error": True,  # it opens for an error, and stays open after one
    # appearance
    "color_scheme": "system",  # system, light or dark
    "accent_dark": "",  # the accent colour of the dark theme, #rrggbb ("": the theme's blue, D-164)
    "accent_light": "",  # the same for the light theme
    "interface_scale": 1.0,  # the size of the main window: a factor of the system's size (scale.py); an older ui_font_size in points is converted
    "windows_scale": 1.0,  # the size of the other windows and dialogs: a factor (scale.py); when missing, the size of the main window (they shared it before)
    # message list
    "list_layout": "columns",
    "reading_pane": "right",
    "date_style": "short",
    "list_density": "normal",
    "list_scale": 1.0,  # the size of the message list: a factor (scale.py); an older list_font_size in points is converted
    "calendar_scale": 1.0,  # the size of the Calendar view right of the sidebar: a factor (scale.py, D-367); stored at the first start (settle_view_sizes)
    "contacts_scale": 1.0,  # the same for Contacts
    "tasks_scale": 1.0,  # the same for Tasks
    "conversations": False,
    "show_favorites": True,
    "show_local_folders": True,
    "show_tags": True,  # the Tags block below the folder list (D-334)
    "tag_text_colour": False,  # the text of a tagged message in the colour of its first tag
    "unread_leaves_on_read": False,  # a message the person marks as read leaves a list of unread mail (D-282)
    "secondary_sort": "newest",  # messages with the same value in a sort: by when they were received, newest or oldest first (D-320)
    # reading
    "mark_read": "delay",  # delay: after a moment, never: only when I mark it, window: only when opened in a window of its own
    "mark_read_delay_ms": 700,
    "reading_scale": 1.0,  # the size of the text of messages: a factor (scale.py); an older reader_zoom in percent is converted
    "prefer_plain": False,
    "remote_always": False,
    "remote_senders": "",
    "links_ask": True,
    "reading_pane_fits_message": False,  # the reading pane widens to fit the message shown (D-304)
    # composing
    "default_account": "",
    "compose_html": True,
    "reply_quote": "above",  # above: my text above the quote, below: under it, none: no quote
    "autosave_seconds": 30,
    "warn_no_subject": True,
    "sent_from_line": False,
    "compose_font_family": "",  # Settings > Writing > Default font: "" the program's own font (D-354)
    "compose_font_points": 0,  # its size in points, sent with every HTML message; 0 the system's size
    "startup_view": "",  # Show on startup (StartupView): "" the last selected folder, "mail\taccount\tkind\tpath" or "section\tname"
    "shortcuts": "{}",  # the keys the person chose, JSON: action name -> list of key texts (an older version wrote one text)
    # calendar (D-352)
    "calendar_upcoming_days": calendarlayout.UPCOMING_DAYS,  # the days Upcoming shows, from left to right
    "calendar_custom_weeks": calendarlayout.CUSTOM_WEEKS,  # the weeks the n weeks view shows, from top to bottom
    "calendar_week_numbers": False,  # the week number at each row of Month and n weeks, and above Day and Week
    "calendar_short_as_half_hour": False,  # an event shorter than 30 minutes drawn as one of 30
    "calendar_dim_past": False,  # an event that has ended drawn less bright
    "calendar_week_start": "system",  # Start week on: system (the language and region's), saturday, sunday or monday
}
COLOR_SCHEMES: tuple[str, ...] = ("system", "light", "dark")
LIST_LAYOUTS: tuple[str, ...] = ("columns", "cards")
READING_PANES: tuple[str, ...] = ("right", "bottom", "off")
DATE_STYLES: tuple[str, ...] = ("short", "full", "iso")
SECONDARY_SORTS: tuple[str, ...] = ("newest", "oldest")  # messages with the same value by when they were received (D-320)
MARK_READ: tuple[str, ...] = ("delay", "never", "window")
REPLY_QUOTES: tuple[str, ...] = ("above", "below", "none")
SCHEDULED_REFRESHES: tuple[str, ...] = ("send_receive", "receive", "send")
DENSITIES: tuple[str, ...] = ("compact", "normal", "roomy")


def get_bool(settings: QSettings, key: str) -> bool:
    """QSettings may hand back the text 'true' or 'false' from an ini file."""
    value = settings.value(key, DEFAULTS[key])
    return value if isinstance(value, bool) else str(value).lower() == "true"


def get_int(settings: QSettings, key: str, low: int, high: int) -> int:
    try:
        value = int(str(settings.value(key, DEFAULTS[key])))
    except ValueError:
        value = int(str(DEFAULTS[key]))
    return max(low, min(high, value))


def get_text(settings: QSettings, key: str, allowed: tuple[str, ...] | None = None) -> str:
    value = str(settings.value(key, DEFAULTS[key]))
    if allowed is not None and value not in allowed:
        return str(DEFAULTS[key])
    return value


def allowed_senders(settings: QSettings) -> set[str]:
    """The addresses whose pictures and other remote content are shown without asking (lower case)."""
    return {line.strip().lower() for line in str(settings.value("remote_senders", "")).splitlines() if "@" in line}


def shortcuts(settings: QSettings) -> dict[str, tuple[str, ...]]:
    """The keys the person chose: action name -> its keys (empty: no key). An older version wrote one key text per action ('' for
    none): it is read as that one key (D-378)."""
    try:
        data = load_json(str(settings.value("shortcuts", "{}")))
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    chosen: dict[str, tuple[str, ...]] = {}
    for name, value in data.items():
        if not isinstance(name, str):
            continue
        if isinstance(value, str) and len(value) <= 40:
            chosen[name] = (value,) if value else ()
        elif isinstance(value, list):
            chosen[name] = tuple(dict.fromkeys(key for key in value if isinstance(key, str) and key and len(key) <= 40))
    return chosen



# --- the sizes: read with the conversions of the sizes older versions saved -------------------------------------------------------------

def saved_factor(settings: QSettings, system_points: float) -> float:
    """The factor in the settings; a text size in points saved by an older version becomes the factor that gives it."""
    if settings.contains("interface_scale"):
        try:
            return clamp(float(str(settings.value("interface_scale"))))
        except ValueError:
            return STANDARD
    if settings.contains("ui_font_size") and system_points > 0:
        try:
            return clamp(float(str(settings.value("ui_font_size"))) / system_points)
        except ValueError:
            return STANDARD
    return STANDARD


def _stored(settings: QSettings, key: str) -> float | None:
    if not settings.contains(key):
        return None
    try:
        return clamp(float(str(settings.value(key))))
    except ValueError:
        return STANDARD


def saved_windows(settings: QSettings, system_points: float) -> float:
    """The size of the other windows and dialogs; before it had a slider of its own they followed the interface, so that size."""
    stored = _stored(settings, "windows_scale")
    return stored if stored is not None else saved_factor(settings, system_points)


def saved_reading(settings: QSettings) -> float:
    """The size of the text of messages; a zoom in percent of an older version (reader_zoom) becomes the factor."""
    stored = _stored(settings, "reading_scale")
    if stored is not None:
        return stored
    if settings.contains("reader_zoom"):
        try:
            return clamp(float(str(settings.value("reader_zoom"))) / 100)
        except ValueError:
            return STANDARD
    return STANDARD


def saved_list(settings: QSettings, system_points: float) -> float:
    """The size of the message list; a text size in points of an older version (list_font_size, 0 the system's) becomes the factor."""
    stored = _stored(settings, "list_scale")
    if stored is not None:
        return stored
    if settings.contains("list_font_size") and system_points > 0:
        try:
            points = float(str(settings.value("list_font_size")))
        except ValueError:
            return STANDARD
        return clamp(points / system_points) if points > 0 else STANDARD
    return STANDARD


def saved_view(settings: QSettings, view: str) -> float:
    """The size of a view (calendar, contacts, tasks); not stored yet: the Main window's, the size it had before it had a slider (D-367)."""
    stored = _stored(settings, f"{view}_scale")
    if stored is not None:
        return stored
    main = _stored(settings, "interface_scale")
    return main if main is not None else STANDARD


def settle_view_sizes(settings: QSettings) -> None:
    """At the start: each view size not stored yet is stored at the Main window's size, once, so it no longer follows that slider
    (the owner, Q122: at the update nothing changes size; after it the sliders are each the person's own, D-367)."""
    for view in VIEWS:
        if not settings.contains(f"{view}_scale"):
            settings.setValue(f"{view}_scale", saved_view(settings, view))


def _accent(value: object) -> str:
    """An accent colour as #rrggbb, or "" (the theme's blue) for anything else."""
    return accent_value(str(value or "")) or ""


def _factor(settings: QSettings, key: str) -> float:
    try:
        return float(str(settings.value(key, DEFAULTS[key])))
    except ValueError:
        return float(str(DEFAULTS[key]))


@dataclass(frozen=True, slots=True)
class StartupView:
    """What Show on startup opens (Settings > General), read once from its saved text."""

    kind: str = ""  # "": the last selected folder; "mail": an entry of the folder list; "section": Calendar, Contacts or Tasks
    account: str = ""  # mail: the entry's account ("" for Favorites and Tags)
    entry_kind: str = ""  # mail: folder, favorite, pinlink, tagview, account, unread, flagged …
    path: str = ""  # mail: the folder, favorite, pin's folder or tag
    section: str = ""  # section: its name

    @classmethod
    def parse(cls, text: str) -> "StartupView":
        parts = text.split("\t")
        if parts[0] == "mail" and len(parts) == 4:
            return cls("mail", parts[1], parts[2], parts[3])
        if parts[0] == "section" and len(parts) == 2 and parts[1]:
            return cls("section", section=parts[1])
        return cls()

    @property
    def text(self) -> str:
        if self.kind == "mail":
            return "\t".join(("mail", self.account, self.entry_kind, self.path))
        if self.kind == "section":
            return f"section\t{self.section}"
        return ""


@dataclass(frozen=True, slots=True)
class Preferences:
    """Every setting the Settings window edits, as the program uses it: typed, with its default, and checked the same way wherever it is
    read (a damaged or unknown value gives the default). Read with read_preferences, saved with save_preferences; the sizes are read with
    their conversions of older versions in scale.py and only saved from here."""

    check_on_start: bool = True
    auto_check: bool = True
    auto_check_minutes: int = 30
    start_refresh: str = "send_receive"
    scheduled_refresh: str = "send_receive"
    send_delay: bool = False
    send_delay_seconds: int = 10
    send_on_refresh: bool = False
    warn_outbox_on_quit: bool = True
    notifications: bool = True
    tray: bool = True
    close_to_tray: bool = False
    start_minimized: bool = False
    update_check: bool = True
    operations_show_on_send_receive: bool = True
    operations_hide_when_done: bool = True
    operations_show_on_error: bool = True
    color_scheme: str = "system"
    accent_dark: str = ""
    accent_light: str = ""
    interface_scale: float = 1.0
    windows_scale: float = 1.0
    list_layout: str = "columns"
    reading_pane: str = "right"
    date_style: str = "short"
    list_density: str = "normal"
    list_scale: float = 1.0
    calendar_scale: float = 1.0
    contacts_scale: float = 1.0
    tasks_scale: float = 1.0
    conversations: bool = False
    show_favorites: bool = True
    show_local_folders: bool = True
    show_tags: bool = True
    tag_text_colour: bool = False
    unread_leaves_on_read: bool = False
    secondary_sort: str = "newest"
    mark_read: str = "delay"
    mark_read_delay_ms: int = 700
    reading_scale: float = 1.0
    prefer_plain: bool = False
    remote_always: bool = False
    remote_senders: tuple[str, ...] = ()  # lower case, sorted
    links_ask: bool = True
    reading_pane_fits_message: bool = False
    default_account: str = ""
    compose_html: bool = True
    reply_quote: str = "above"
    autosave_seconds: int = 30
    warn_no_subject: bool = True
    sent_from_line: bool = False  # every message sent ends with "Sent from Chrono Mail" (B-24, D-358)
    compose_font_family: str = ""
    compose_font_points: int = 0
    startup: StartupView = field(default_factory=StartupView)
    shortcuts: dict[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])  # action name -> its keys (empty: none)
    calendar_upcoming_days: int = calendarlayout.UPCOMING_DAYS
    calendar_custom_weeks: int = calendarlayout.CUSTOM_WEEKS
    calendar_week_numbers: bool = False
    calendar_short_as_half_hour: bool = False
    calendar_dim_past: bool = False
    calendar_week_start: str = "system"


_LIMITS: dict[str, tuple[int, int]] = {"auto_check_minutes": (1, 240), "mark_read_delay_ms": (0, 10_000), "autosave_seconds": (0, 600), "send_delay_seconds": (1, 999), "compose_font_points": (0, 72),
                                     "calendar_upcoming_days": calendarlayout.UPCOMING_LIMITS, "calendar_custom_weeks": calendarlayout.WEEKS_LIMITS}
_CHOICES: dict[str, tuple[str, ...]] = {
    "color_scheme": COLOR_SCHEMES, "list_layout": LIST_LAYOUTS, "reading_pane": READING_PANES, "date_style": DATE_STYLES, "list_density": DENSITIES, "secondary_sort": SECONDARY_SORTS,
    "mark_read": MARK_READ, "reply_quote": REPLY_QUOTES, "scheduled_refresh": SCHEDULED_REFRESHES, "start_refresh": SCHEDULED_REFRESHES,
    "calendar_week_start": WEEK_STARTS,
}
_KEY_OF: dict[str, str] = {"startup": "startup_view"}  # the field and its name in the settings file, where they differ


def read_preferences(settings: QSettings) -> Preferences:
    """Every setting from the settings file, each checked as its field says (a damaged or unknown value gives its default)."""
    def choice(key: str) -> str:
        return get_text(settings, key, _CHOICES[key])

    def number(key: str) -> int:
        return get_int(settings, key, *_LIMITS[key])

    return Preferences(
        check_on_start=get_bool(settings, "check_on_start"),
        auto_check=get_bool(settings, "auto_check"),
        auto_check_minutes=number("auto_check_minutes"),
        start_refresh=choice("start_refresh"),
        scheduled_refresh=choice("scheduled_refresh"),
        send_delay=get_bool(settings, "send_delay"),
        send_delay_seconds=number("send_delay_seconds"),
        send_on_refresh=get_bool(settings, "send_on_refresh"),
        warn_outbox_on_quit=get_bool(settings, "warn_outbox_on_quit"),
        notifications=get_bool(settings, "notifications"),
        tray=get_bool(settings, "tray"),
        close_to_tray=get_bool(settings, "close_to_tray"),
        start_minimized=get_bool(settings, "start_minimized"),
        update_check=get_bool(settings, "update_check"),
        operations_show_on_send_receive=get_bool(settings, "operations_show_on_send_receive"),
        operations_hide_when_done=get_bool(settings, "operations_hide_when_done"),
        operations_show_on_error=get_bool(settings, "operations_show_on_error"),
        color_scheme=choice("color_scheme"),
        accent_dark=_accent(settings.value("accent_dark", "")),
        accent_light=_accent(settings.value("accent_light", "")),
        interface_scale=_factor(settings, "interface_scale"),
        windows_scale=_factor(settings, "windows_scale"),
        list_layout=choice("list_layout"),
        reading_pane=choice("reading_pane"),
        date_style=choice("date_style"),
        list_density=choice("list_density"),
        list_scale=_factor(settings, "list_scale"),
        calendar_scale=saved_view(settings, "calendar"),
        contacts_scale=saved_view(settings, "contacts"),
        tasks_scale=saved_view(settings, "tasks"),
        conversations=get_bool(settings, "conversations"),
        show_favorites=get_bool(settings, "show_favorites"),
        show_local_folders=get_bool(settings, "show_local_folders"),
        show_tags=get_bool(settings, "show_tags"),
        tag_text_colour=get_bool(settings, "tag_text_colour"),
        unread_leaves_on_read=get_bool(settings, "unread_leaves_on_read"),
        secondary_sort=choice("secondary_sort"),
        mark_read=choice("mark_read"),
        mark_read_delay_ms=number("mark_read_delay_ms"),
        reading_scale=_factor(settings, "reading_scale"),
        prefer_plain=get_bool(settings, "prefer_plain"),
        remote_always=get_bool(settings, "remote_always"),
        remote_senders=tuple(sorted(allowed_senders(settings))),
        links_ask=get_bool(settings, "links_ask"),
        reading_pane_fits_message=get_bool(settings, "reading_pane_fits_message"),
        default_account=str(settings.value("default_account", "") or ""),
        compose_html=get_bool(settings, "compose_html"),
        reply_quote=choice("reply_quote"),
        autosave_seconds=number("autosave_seconds"),
        warn_no_subject=get_bool(settings, "warn_no_subject"),
        sent_from_line=get_bool(settings, "sent_from_line"),
        compose_font_family=str(settings.value("compose_font_family", "") or "")[:200],
        compose_font_points=number("compose_font_points"),
        startup=StartupView.parse(str(settings.value("startup_view", "") or "")),
        shortcuts=shortcuts(settings),
        calendar_upcoming_days=number("calendar_upcoming_days"),
        calendar_custom_weeks=number("calendar_custom_weeks"),
        calendar_week_numbers=get_bool(settings, "calendar_week_numbers"),
        calendar_short_as_half_hour=get_bool(settings, "calendar_short_as_half_hour"),
        calendar_dim_past=get_bool(settings, "calendar_dim_past"),
        calendar_week_start=choice("calendar_week_start"),
    )


def _saved_form(name: str, value: object) -> object:
    """A value as the settings file keeps it (the same names and forms as always)."""
    if isinstance(value, StartupView):
        return value.text
    if name == "remote_senders" and isinstance(value, tuple):
        return "\n".join(str(sender) for sender in value)
    if name == "shortcuts" and isinstance(value, dict):
        return json.dumps(value)
    return value


def save_startup(settings: QSettings, startup: StartupView) -> None:
    """Show on startup saved by itself, in the form the settings file keeps it (a choice the program changes for the person)."""
    settings.setValue(_KEY_OF["startup"], _saved_form("startup", startup))


def save_preferences(settings: QSettings, chosen: Preferences) -> None:
    """Write the settings that differ from what the file gives now (nothing else is touched)."""
    now = read_preferences(settings)
    for item in fields(Preferences):
        value = getattr(chosen, item.name)  # getattr: every setting compared field by field
        if value != getattr(now, item.name):  # getattr: every setting compared field by field; a setting not in the file and left at its default stays out of it
            settings.setValue(_KEY_OF.get(item.name, item.name), _saved_form(item.name, value))


class InUse:
    """The settings as one window has them in use: read fresh from the file, and a change the window makes itself (a menu, the column
    header) saved and taken as in use at once; Settings OK compares the file with what is in use and applies what differs (R-13)."""

    def __init__(self, settings: QSettings) -> None:
        self.settings: QSettings = settings
        self.applied: Preferences = read_preferences(settings)
        self.trying: Preferences | None = None  # Settings open: what it shows at once, in use without being saved (D-104)

    def read(self) -> Preferences:
        """The settings in use: as they are in the settings file now, each checked; while Settings tries some, the tried ones."""
        return self.trying if self.trying is not None else read_preferences(self.settings)

    def saved(self) -> Preferences:
        """The settings as they are in the settings file now, also while Settings tries some."""
        return read_preferences(self.settings)

    def try_out(self, chosen: Preferences | None) -> None:
        """Settings open: these settings are in use without being saved; None: the file's again (Settings closed)."""
        self.trying = chosen

    def keep(self, chosen: Preferences) -> None:
        """Save a change of the settings made in the window itself. While Settings tries some, it stays a try: OK or Cancel decides."""
        if self.trying is not None:
            self.trying = self.applied = chosen
            return
        save_preferences(self.settings, chosen)
        self.applied = read_preferences(self.settings)

    def take_in(self) -> tuple[Preferences, Preferences]:
        """Settings OK, Cancel or a try: what was in use and what is in use from now on (the file's, or the tried ones)."""
        before, self.applied = self.applied, self.read()
        return before, self.applied


class Remembered:
    """What the main window keeps by itself between starts (not in the Settings window), each with its one default: read and written here
    only, under the names the settings file has always had."""

    def __init__(self, settings: QSettings) -> None:
        self._settings: QSettings = settings

    def _text(self, key: str, default: str = "") -> str:
        return str(self._settings.value(key, default) or default)

    def _flag(self, key: str, default: bool) -> bool:
        value = self._settings.value(key, default)
        return value if isinstance(value, bool) else str(value).lower() == "true"

    @property
    def last_account(self) -> str:
        return self._text("last_account")

    @property
    def last_folder(self) -> str:
        return self._text("last_folder")

    @property
    def last_kind(self) -> str:
        return self._text("last_kind", "folder")

    def remember_view(self, account: str, folder: str, kind: str) -> None:
        self._settings.setValue("last_account", account)
        self._settings.setValue("last_folder", folder)
        self._settings.setValue("last_kind", kind)

    @property
    def last_section(self) -> str:
        return self._text("last_section")

    @last_section.setter
    def last_section(self, section: str) -> None:
        self._settings.setValue("last_section", section)

    @property
    def folder_columns(self) -> str:
        """The setup of every folder and view whose columns or sort the person changed (columnsetup.read_setups)."""
        return self._text("folder_columns")

    @folder_columns.setter
    def folder_columns(self, text: str) -> None:
        self._settings.setValue("folder_columns", text)

    @property
    def type_columns(self) -> str:
        """The setup each kind of folder starts with, where Apply to all folders set one (columnsetup.read_setups)."""
        return self._text("type_columns")

    @type_columns.setter
    def type_columns(self, text: str) -> None:
        self._settings.setValue("type_columns", text)

    def earlier_setup(self) -> tuple[tuple[str, ...], str, tuple[str, bool] | None] | None:
        """The one setup of versions before 2.0.280, once, then gone: the columns the person chose (() for none), the column
        layout ("" for none) and the sort ((sort, oldest first), None when none was saved). None when there is nothing to hand over."""
        names = ("columns", "column_layout", "sort", "oldest_first")
        if not any(self._settings.contains(name) for name in names):
            return None
        columns = [part for part in self._text("columns").split(",") if part]
        sort = (self._text("sort", "date"), self._flag("oldest_first", False)) if self._settings.contains("sort") else None
        found = (valid_columns(columns) if columns else (), self._text("column_layout"), sort)
        for name in names:
            self._settings.remove(name)
        return found

    @property
    def show_groups(self) -> bool:
        return self._flag("show_groups", True)

    @show_groups.setter
    def show_groups(self, on: bool) -> None:
        self._settings.setValue("show_groups", on)

    def column_added(self, which: str) -> bool:
        """Whether a column that later versions added (contact_and_delete, snoozed) was put into the person's columns already."""
        return self._flag(f"columns_{which}_added", False)

    def remember_column_added(self, which: str) -> None:
        self._settings.setValue(f"columns_{which}_added", True)

    @property
    def tree_state(self) -> dict[str, bool]:
        """Which headings, accounts and folders the person opened or closed in the folder list."""
        try:
            data = load_json(self._text("tree_state", "{}"))
        except ValueError:
            return {}
        return {key: value for key, value in data.items() if isinstance(key, str) and isinstance(value, bool)} if isinstance(data, dict) else {}

    @tree_state.setter
    def tree_state(self, state: dict[str, bool]) -> None:
        self._settings.setValue("tree_state", json.dumps(state))

    @property
    def search_history(self) -> str:
        return self._text("search_history")

    @search_history.setter
    def search_history(self, text: str) -> None:
        self._settings.setValue("search_history", text)

    def sizes(self, key: str) -> object:
        """The saved sizes of a pane splitter (splitter2, content_splitter), as Qt saved them, or None."""
        return self._settings.value(key)

    def remember_sizes(self, key: str, sizes: list[int]) -> None:
        self._settings.setValue(key, sizes)

    def _existing(self, key: str) -> str:
        """A remembered path, or "" when it no longer exists on this computer."""
        path = self._text(key)
        return path if path and os.path.exists(path) else ""

    @property
    def import_settings_file(self) -> str:
        """The settings export (.xml) the Import window used last."""
        return self._existing("import_settings_file")

    @import_settings_file.setter
    def import_settings_file(self, path: str) -> None:
        self._settings.setValue("import_settings_file", path)

    @property
    def import_mail_folder(self) -> str:
        """The folder of the mail export the Import window used last."""
        return self._existing("import_mail_folder")

    @import_mail_folder.setter
    def import_mail_folder(self, path: str) -> None:
        self._settings.setValue("import_mail_folder", path)

    @property
    def import_backup_file(self) -> str:
        """The backup (.zip) the Import window used last."""
        return self._existing("import_backup_file")

    @import_backup_file.setter
    def import_backup_file(self, path: str) -> None:
        self._settings.setValue("import_backup_file", path)

    @property
    def import_data_file_folder(self) -> str:
        """The folder of the data files the Import window used last."""
        return self._existing("import_data_file_folder")

    @import_data_file_folder.setter
    def import_data_file_folder(self, path: str) -> None:
        self._settings.setValue("import_data_file_folder", path)

    @property
    def last_picked_folder(self) -> str:
        """The folder of the file or folder the last Browse of the Import or Export window picked."""
        return self._existing("last_picked_folder")

    @last_picked_folder.setter
    def last_picked_folder(self, path: str) -> None:
        self._settings.setValue("last_picked_folder", path)

    @property
    def export_folder(self) -> str:
        """The folder the Export window wrote to last."""
        return self._existing("export_folder")

    @export_folder.setter
    def export_folder(self, path: str) -> None:
        self._settings.setValue("export_folder", path)
