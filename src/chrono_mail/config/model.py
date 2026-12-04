import re
from dataclasses import dataclass

from chrono_mail.core import LOCAL_ACCOUNT_ID, LOOK_FOLLOWS, LOOK_KEPT, LOOK_WAITING, Account, AccountKind, CollectionLook, ConfigurationError, PaletteColour, is_colour, palette_problem
from chrono_mail.core.words import digits

# --- Version ------------------------------------------------------------
__version__ = "model.py 4.8.668"

# --- Version history ----------------------------------------------------
# v4.8.668: Pop3Options is three tick boxes: leave a copy, remove after days, remove when deleted from Trash (the owner, D-373)
# v4.8.665: AccountSettings.refused_certificates (the owner, Q155, D-299)
# v4.6.646: AccountSettings.google_client_id: the client ID of the Google project the account signs in through, entered by the person (B-34, D-364)
# v4.5.626: AccountSettings.texts: the account's templates and signatures for new mail, replies and forwards, and where its signature stands (B-24, D-358)
# v4.4.608: AccountSettings.google_name: the person's name on Google, read again at every synchronisation, never the Shown as name (D-346)
# v4.4.603: One name per meaning: Shown as, Your name, E-mail address, Sign-in name (D-342)
# v4.4.593: AccountSettings.google: an account of Google's calendars or contacts, logged in with Google sign-in (D-335)
# v4.4.536: reminder_emails: who sends the e-mail reminders (D-313)
# v4.4.514: answers_by: the person may choose the server, also when it does not announce that it mails (D-310)
# v4.4.510: answers_by: who mails the answers, none when the person wants no such mails; dav_always_answers, dav_addresses (D-310)
# v4.4.505: invitation_answers: who mails the answers to invitations, the server or Chrono Mail (empty: what the server announces,
#           dav_auto_schedule), D-310
# v4.2.451: in_send_receive, the tick "Include this account in Send and Receive", replaces check_minutes, the per-account interval (D-059)
# v4.2.438: calendar_timed_background: Month shows the account's timed events in their colour (UR-02, D-297)
# v3.6.351: numbers are read only from the digits 0 to 9 (core.words.digits): "²" passed isdigit() and stopped the work with a ValueError
# v2.1.308: junk_filter: new mail of the account goes through the junk filter (D-238)
# v1.1.221: calendar_palette and calendar_own_colour_name: the account's appointment colours (D-191); collection_looks: the name and colour
#           of its server's collections as Chrono Mail holds them (D-192)
# v1.1.213: outgoing_same_login: the outgoing server uses the login of the incoming one (D-186)
# v1.1.211: account_name: how Chrono Mail names the account (D-184)
# v1.1.210: dav_left_out: the folders of the calendar and contacts server the person left out (D-183)
# v0.5.132: skip_known_mail: an imported account records mail that is already here on its first check
# v0.0.72: Accepted certificates belong to one server (host and port)
# v0.0.66: address and user name of the calendar and contacts server
# v0.0.45: storage of an account (own folders or Local Folders)
# v0.0.44: Folder choices, roles and check interval per account
# v0.0.43: accepted certificates per account
# v0.0.20: signature per account
# v0.0.9: Initial configuration model

ACCOUNT_ID_PATTERN: re.Pattern[str] = re.compile(r"[0-9a-f]{32}")  # used in directory names: nothing else may pass
MAXIMUM_DELETE_AFTER_DAYS: int = 3650
MAXIMUM_SIGNATURE_CHARACTERS: int = 4000
MAXIMUM_TRUSTED_CERTIFICATES: int = 10
_HEXADECIMAL = "0123456789abcdef"


def server_pin(host: str, port: int, fingerprint: str) -> str:
    """An accepted certificate for one server: host:port=fingerprint (host in lower case)."""
    return f"{host.strip().lower()}:{port}={fingerprint}"


def valid_pin(text: str) -> bool:
    """A bare SHA-256 fingerprint (an older entry, for every server of the account) or a server pin in exactly the form server_pin makes."""
    if "=" not in text:
        return len(text) == 64 and all(character in _HEXADECIMAL for character in text)
    server, _, fingerprint = text.rpartition("=")
    host, _, port = server.rpartition(":")
    return bool(host) and digits(port) and 1 <= int(port) <= 65535 and valid_pin(fingerprint) and "=" not in fingerprint and text == server_pin(host, int(port), fingerprint)


def fingerprints_for(pins: tuple[str, ...], host: str, port: int) -> frozenset[str]:
    """The fingerprints accepted for one server: the ones pinned to its host and port and the bare ones of older entries."""
    wanted = f"{host.strip().lower()}:{port}="
    return frozenset(pin.removeprefix(wanted) if pin.startswith(wanted) else pin for pin in pins if "=" not in pin or pin.startswith(wanted))
MAXIMUM_LEFT_OUT_FOLDERS: int = 1000
MAXIMUM_ACCOUNT_NAME_CHARACTERS: int = 200
MAXIMUM_COLLECTION_LOOKS: int = 1000
MAXIMUM_COLLECTION_NAME: int = 200
LOOK_STATES: frozenset[str] = frozenset({LOOK_FOLLOWS, LOOK_WAITING, LOOK_KEPT})


@dataclass(frozen=True, slots=True)
class Pop3Options:
    """What happens to a message on the POP3 server after it has been downloaded and verified (the owner, D-373): three tick boxes.
    Without leave_on_server it is removed at once; with it, after the days (remove_after_days) and when it is gone from Chrono Mail
    (remove_when_deleted, deleted from Trash), whichever comes first. A new account leaves a copy and removes it after 30 days."""

    leave_on_server: bool = True
    remove_after_days: bool = True
    days: int = 30  # kept while remove_after_days is off
    remove_when_deleted: bool = False

    def __post_init__(self) -> None:
        if not 1 <= self.days <= MAXIMUM_DELETE_AFTER_DAYS:
            raise ConfigurationError(f"The number of days must be between 1 and {MAXIMUM_DELETE_AFTER_DAYS}")

    @property
    def removes_by_the_list(self) -> bool:
        """It removes on the server what was downloaded and is no longer here."""
        return self.leave_on_server and self.remove_when_deleted

    @property
    def keeps_everything(self) -> bool:
        return self.leave_on_server and not self.remove_after_days and not self.remove_when_deleted


TEXT_ID_PATTERN: re.Pattern[str] = re.compile(r"(?:[0-9a-f]{12})?")  # a text of the library, or none ("")


@dataclass(frozen=True, slots=True)
class AccountTexts:
    """Which texts of the library an account puts in by itself (B-24, D-358): a template and a signature for new mail, replies and
    forwards ("" none, the start for every account), and whether its signature stands after the quoted text of a reply or forward."""

    template_new: str = ""
    template_reply: str = ""
    template_forward: str = ""
    signature_new: str = ""
    signature_reply: str = ""
    signature_forward: str = ""
    signature_below: bool = False

    def __post_init__(self) -> None:
        for chosen in (self.template_new, self.template_reply, self.template_forward, self.signature_new, self.signature_reply, self.signature_forward):
            if TEXT_ID_PATTERN.fullmatch(chosen) is None:
                raise ConfigurationError("A template or signature of an account is not a text of the library")


@dataclass(frozen=True, slots=True)
class AccountSettings:
    account: Account
    pop3: Pop3Options = Pop3Options()
    encrypted: bool = True
    signature: str = ""  # plain text, added to new messages
    trusted_certificates: tuple[str, ...] = ()  # SHA-256 fingerprints of server certificates the person accepted
    refused_certificates: tuple[str, ...] = ()  # host:port=fingerprint of certificates refused for good (Do not connect, Don't ask me again)
    dav_url: str = ""  # the address of the CalDAV and CardDAV server of this account; empty: no calendars, tasks and contacts from a server
    dav_username: str = ""  # the user name for it; empty: the same as for incoming mail
    dav_left_out: tuple[str, ...] = ()  # the folders of that server the person left out (folder_key: what it holds and where); every other one is kept in step
    storage: str = "own"  # where a POP3 account's mail is kept: its own folders (own) or the shared Local Folders (local)
    outgoing_same_login: bool = True  # the outgoing server uses the user name and password of the incoming one (D-186)
    account_name: str = ""  # how Chrono Mail names the account in its own lists (never in mail); empty: the e-mail address (D-184)
    skip_known_mail: bool = False  # an imported account: on its first check, mail that is already here is recorded as downloaded, not stored twice
    calendar_palette: tuple[PaletteColour, ...] | None = None  # the account's appointment colours after each calendar's own; None: never changed (the suggestions, D-191)
    calendar_own_colour_name: str = ""  # the name of a calendar's own colour in that palette; empty: "Default calendar colour"
    calendar_timed_background: bool = False  # Month shows the account's timed events in their colour, as all-day ones, not as a dot (D-297)
    collection_looks: tuple[CollectionLook, ...] = ()  # the name and colour of its server's collections as Chrono Mail holds them, by their place (D-192)
    junk_filter: bool = True  # new mail goes through the junk filter: junk to the Junk folder before the rules run (D-238)
    in_send_receive: bool = True  # the account takes part in every refresh that is not its own; unticked only its own Refresh menu entry (D-059)
    invitation_answers: str = ""  # who mails the answers to invitations in its calendars: "server", "chrono", "none"; "": as the server announces (D-310)
    dav_auto_schedule: bool = False  # its calendar server announced at the last look that it sends those answers itself (calendar-auto-schedule)
    dav_always_answers: bool = False  # its calendar server is one known to send those answers whatever it is told (D-310)
    dav_addresses: tuple[str, ...] = ()  # the addresses its calendar server knows as this user, in lower case; (): it does not say (D-310)
    google: bool = False  # the calendar or contacts server is Google's: Google sign-in, its refresh token kept as the password (D-335)
    google_name: str = ""  # the signed-in person's name on Google, read again at every synchronisation; never the Shown as name (D-346)
    google_client_id: str = ""  # the client ID of the Google project it signs in through, entered by the person; its secret is in the credential store (D-364)
    texts: AccountTexts = AccountTexts()  # its templates and signatures (B-24, D-358)
    reminder_emails: str = "chrono"  # who sends the e-mail reminders of its calendars: "chrono", "server", "none"; set per computer, so one of two can send (D-313)

    @property
    def sends_reminder_emails(self) -> bool:
        """Whether this computer sends the e-mail reminders of this account's calendars; without a calendar server there is nobody else to do it (D-313)."""
        return self.reminder_emails == "chrono" or self.reminder_emails == "server" and not self.dav_url

    @property
    def server_answers(self) -> bool:
        """Whether the calendar server, not Chrono Mail, mails the answers to invitations for this account's calendars (D-310)."""
        return self.answers_by == "server"

    @property
    def answers_by(self) -> str:
        """Who mails the answers to invitations for this account's calendars: "server", "chrono", or "none": the person wants no such mails
        (D-310). A server that always sends them leaves no choice; a server that does not announce it sends them only when the person says so."""
        if self.dav_url and self.dav_always_answers:
            return "server"
        if self.invitation_answers == "none":
            return "none"
        chosen = self.invitation_answers == "server" or (self.dav_auto_schedule and self.invitation_answers != "chrono")
        return "server" if self.dav_url and chosen else "chrono"

    def look(self, key: str) -> CollectionLook | None:
        return next((item for item in self.collection_looks if item.key == key), None)

    def __post_init__(self) -> None:
        if len(self.account_name) > MAXIMUM_ACCOUNT_NAME_CHARACTERS or self.account_name != self.account_name.strip():
            raise ConfigurationError(f"Shown as has at most {MAXIMUM_ACCOUNT_NAME_CHARACTERS} characters, without spaces at its ends")
        if len(self.signature) > MAXIMUM_SIGNATURE_CHARACTERS:
            raise ConfigurationError(f"A signature may have at most {MAXIMUM_SIGNATURE_CHARACTERS} characters")
        if self.invitation_answers not in ("", "server", "chrono", "none"):
            raise ConfigurationError("Who answers invitations is 'server', 'chrono', 'none' or empty (as the server announces)")
        if self.reminder_emails not in ("server", "chrono", "none"):
            raise ConfigurationError("Who sends reminder emails is 'chrono', 'server' or 'none'")
        if self.storage not in ("own", "local"):
            raise ConfigurationError("The storage of an account is 'own' (its own folders) or 'local' (Local Folders)")
        if self.storage == "local" and self.account.kind is not AccountKind.POP3:
            raise ConfigurationError("Only a POP3 account can keep its mail in Local Folders")
        if self.dav_url and not self.dav_url.startswith(("https://", "http://")):
            raise ConfigurationError("The address of the calendar and contacts server starts with https:// (or http:// for this computer)")
        if len(self.dav_url) > 500 or len(self.dav_username) > 200:
            raise ConfigurationError("The address or sign-in name of the calendar and contacts server is too long")
        if len(self.dav_left_out) > MAXIMUM_LEFT_OUT_FOLDERS or any(not 0 < len(item) <= 1000 for item in self.dav_left_out):
            raise ConfigurationError("Too many folders of the calendar and contacts server are left out (or one is not a folder)")
        if len(self.trusted_certificates) > MAXIMUM_TRUSTED_CERTIFICATES or len(set(self.trusted_certificates)) != len(self.trusted_certificates):
            raise ConfigurationError("Too many accepted certificates (or one twice)")
        if self.calendar_palette is not None and (problem := palette_problem(self.calendar_palette, self.calendar_own_colour_name)):
            raise ConfigurationError(problem)
        if len(self.collection_looks) > MAXIMUM_COLLECTION_LOOKS or len({item.key for item in self.collection_looks}) != len(self.collection_looks):
            raise ConfigurationError("Too many names and colours of the server's calendars are kept (or one twice)")
        for item in self.collection_looks:
            if not 0 < len(item.key) <= 1000 or item.name_state not in LOOK_STATES or item.colour_state not in LOOK_STATES:
                raise ConfigurationError("A kept name or colour of a server calendar is damaged")
            if len(item.name) > MAXIMUM_COLLECTION_NAME or len(item.base_name) > MAXIMUM_COLLECTION_NAME or (item.name_state != LOOK_FOLLOWS and not item.name.strip()):
                raise ConfigurationError("A kept name of a server calendar is empty or too long")
            if any(value and not is_colour(value) for value in (item.colour, item.base_colour)):
                raise ConfigurationError("A kept colour of a server calendar is not #rrggbb")
        if not all(valid_pin(item) for item in self.trusted_certificates):
            raise ConfigurationError("An accepted certificate is a server (host:port) and a SHA-256 fingerprint of 64 lower-case hexadecimal characters")


@dataclass(frozen=True, slots=True)
class AppConfig:
    accounts: tuple[AccountSettings, ...] = ()
    key_id: str | None = None  # id of the data key in the credential store; the key itself is never stored here

    def __post_init__(self) -> None:
        seen: set[str] = set()
        for settings in self.accounts:
            identifier = settings.account.account_id
            if ACCOUNT_ID_PATTERN.fullmatch(identifier) is None:
                raise ConfigurationError("An account id must be 32 lower-case hexadecimal characters")
            if identifier in seen:
                raise ConfigurationError("Two accounts have the same id")
            seen.add(identifier)
        if self.key_id is not None and re.fullmatch(r"[0-9a-f]{16}", self.key_id) is None:
            raise ConfigurationError("The key id must be 16 lower-case hexadecimal characters")

    def local_folders(self) -> AccountSettings | None:
        """The Local Folders mailbox, if it exists."""
        return next((item for item in self.accounts if item.account.account_id == LOCAL_ACCOUNT_ID), None)

    def find(self, account_id: str) -> AccountSettings:
        for settings in self.accounts:
            if settings.account.account_id == account_id:
                return settings
        raise ConfigurationError("Unknown account")

    def with_account(self, settings: AccountSettings) -> "AppConfig":
        """A copy with this account added, or replacing the account with the same id."""
        if any(item.account.account_id == settings.account.account_id for item in self.accounts):  # the same place in the list
            return AppConfig(tuple(settings if item.account.account_id == settings.account.account_id else item for item in self.accounts), self.key_id)
        return AppConfig((*self.accounts, settings), self.key_id)

    def without_account(self, account_id: str) -> "AppConfig":
        self.find(account_id)
        return AppConfig(tuple(item for item in self.accounts if item.account.account_id != account_id), self.key_id)

    def with_key_id(self, key_id: str | None) -> "AppConfig":
        return AppConfig(self.accounts, key_id)
