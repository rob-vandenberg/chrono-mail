"""Reading the three exports of eM Client: its settings file (.xml, accounts, passwords and rules), its mail export
(a folder tree of .eml files) and its backup (.zip, which adds the read, flagged and replied marks and the contacts).
Every file is hostile input: sizes are capped and anything that cannot be read is reported, never a crash."""

import base64
import lzma
import os
import re
import shutil
import sqlite3
import tempfile
import xml.etree.ElementTree as ElementTree
import zipfile
import zlib
try:
    from compression.zstd import ZstdError
    _ZSTD_ERRORS: tuple[type[Exception], ...] = (ZstdError,)
except ImportError:  # a Python without Zstandard refuses such an entry with RuntimeError, caught as well
    _ZSTD_ERRORS = ()
from collections.abc import Generator, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Literal

from chrono_mail.config import Action, Condition
from chrono_mail.config.rules import HEADER_NAME
from chrono_mail.config.signatures import MAXIMUM_HTML_BYTES, MAXIMUM_ITEMS, MAXIMUM_NAME
from chrono_mail.core import ChronoMailError, FolderRole, MessageFlag
from chrono_mail.core.colours import NEW_TAG
from chrono_mail.core.folder import roles_by_name

# --- Version ------------------------------------------------------------
__version__ = "emclient_source.py 5.1.674"

# --- Version history ----------------------------------------------------
# v5.1.674: the comments name the owner's rule (OR-2, OR-3, OR-6), no longer a private document
# v4.5.629: the settings export's signatures and templates (name, HTML, which account uses each for new mail, replies or forwards, and the
#           signature's place) and its "Sent from eM Client" tick; a template's pictures (attachments named by cid:) put inside its HTML (D-359)
# v4.2.462: a Local Folders file of the backup that is damaged (also when packed with LZMA or Zstandard), encrypted, packed in an unknown
#           way or cut short gives "The backup cannot be read" instead of an unhandled error
# v4.2.461: the backup's store of each POP3 account (a folder named by its id, UR-09) gives that account's mail its read, flagged and
#           replied marks and its categories, as Local Folders' does; a store that cannot be read leaves only its marks out, and says so
# v4.2.458: export_layout: where Local Folders is in the mail export (the chosen folder is it or holds it, else its parent is it, else the
#           highest one further down) and the other accounts' stores next to it, matched to the mail accounts of the settings export
# v4.2.452: IMAP accounts and calendar accounts (Dav: their address, login and password) are read too, with "include in global operations"
#           (the account takes part in Send and Receive, D-059); local calendars and tasks of the backup (UR-01)
# v4.2.387: the standard folders by name in ten languages (core roles_by_name) instead of an English table; Outbox still goes to Drafts
# v1.2.254: A rule that moves to a standard folder by its name ("Junk E-mail", "Deleted Items", "Sent Items" …) goes to Chrono Mail's own
#           standard folder, as the mail of that folder does (STANDARD_FOLDERS, one table for both): to Junk is Move to Junk, to Trash is Delete;
#           before, the name was kept and the rule made an ordinary folder of that name
# v1.1.172: A category without a valid colour gets the colour file's colour for a new tag (D-158)
# v0.5.141: The 9th character of the password key corrected (it came from a misremembered password)
# v0.5.137: Categories (as tags, with colour and what they are for), the categories of the messages in the backup, and the category parts of rules
# v0.5.132: Initial version: settings file, mail export and backup of eM Client; every rule as it is (also the blocked-senders rule and rules written as a script)


class ImportSourceError(ChronoMailError):
    """An export cannot be read (missing, too large or not what it should be)."""


MAXIMUM_SETTINGS_BYTES: int = 50 * 1024 * 1024
MAXIMUM_DATABASE_BYTES: int = 8 * 1024 * 1024 * 1024
MAXIMUM_ACCOUNTS: int = 1000
MAXIMUM_RULES: int = 1000
MAXIMUM_CONTACTS: int = 200_000
MAXIMUM_HEADER_BYTES: int = 256 * 1024
MAXIMUM_MESSAGE_BYTES: int = 256 * 1024 * 1024  # the same limit as a download
Security = Literal["tls", "starttls", "none"]
_TICKS_AT_1970: int = 621_355_968_000_000_000  # .NET ticks (100 ns since the year 1) at 1970-01-01 UTC
_READ_BIT, _FLAGGED_BIT = 2, 4
_BACKUP_FILES: tuple[str, ...] = (
    "Local Folders/folders.dat", "Local Folders/mail_index.dat", "Local Folders/contact_index.dat",
    "Local Folders/event_index.dat", "Local Folders/event_data.dat", "Local Folders/task_index.dat", "Local Folders/task_data.dat", "Local Folders/note_data.dat",
)  # by number: 0.dat, 1.dat …; the first two must be there
UNPACK_ERRORS: tuple[type[Exception], ...] = (  # what unpacking a damaged, encrypted, oddly packed or cut-short entry of a zip raises
    OSError, zipfile.BadZipFile, zlib.error, lzma.LZMAError, *_ZSTD_ERRORS, NotImplementedError, RuntimeError, EOFError,
    UnicodeDecodeError,  # an entry's name marked as UTF-8 that is not
)
MAXIMUM_ITEMS: int = 200_000  # events or tasks of Local Folders read from a backup

# The passwords in the settings file are XOR-ed with a fixed key of the program. The key is kept here as two rows that
# only mean something together, so that it is not a readable string in the source or in the built program.
_KEY_ROWS: tuple[tuple[int, ...], tuple[int, ...]] = (
    (30, 118, 161, 79, 228, 36, 127, 167, 27, 82, 194, 222),
    (90, 19, 199, 46, 145, 72, 11, 230, 115, 61, 168, 157),
)


def _key() -> bytes:
    return bytes(first ^ second for first, second in zip(*_KEY_ROWS, strict=True))


def decode_password(text: str) -> str | None:
    """The password stored in the settings file, or None when it cannot be decoded (empty, or longer than the 12 known characters of the key)."""
    try:
        data = base64.b64decode(text.strip(), validate=True)
    except ValueError:
        return None
    key = _key()
    if not data or len(data) > len(key):
        return None
    try:
        password = bytes(byte ^ mask for byte, mask in zip(data, key)).decode("utf-8")
    except UnicodeDecodeError:
        return None
    return password if password.isprintable() else None


def _local(tag: str) -> str:
    return tag.rpartition("}")[2]


def _child(element: ElementTree.Element, name: str) -> ElementTree.Element | None:
    return next((item for item in element if _local(item.tag) == name), None)


def _text(element: ElementTree.Element | None, name: str) -> str:
    found = None if element is None else _child(element, name)
    return "" if found is None or found.text is None else found.text.strip()


def _number(text: str, default: int) -> int:
    return int(text) if re.fullmatch(r"-?\d{1,9}", text) else default


# --- accounts -------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SourceServer:
    host: str
    port: int
    security: Security  # as account.add takes it
    username: str
    password: str | None  # None: not stored or not decodable


@dataclass(frozen=True, slots=True)
class SourceAccount:
    uid: str
    name: str  # the name of the account in eM Client
    person_name: str  # the name in the From of sent mail
    email_address: str
    kind: str  # pop3, imap or dav (calendars and contacts only); another protocol is not imported
    incoming: SourceServer  # dav: its login (host and port are in dav_url)
    outgoing: SourceServer  # dav: empty
    leave_on_server: bool
    delete_after_days: int  # -1 or 0: never
    remove_when_deleted: bool
    included: bool = True  # "include in global operations": the account takes part in Send and Receive (D-059)
    dav_url: str = ""  # dav: the address of its calendar and contacts server


def _security(encryption: str, port: int) -> Security:
    """Certificates are always checked (OR-6), so 'if available' is STARTTLS too; a TLS port means implicit TLS."""
    value = encryption.upper()
    if value in ("NONE", "NO", "OFF"):
        return "none"
    if value == "SSL" or port in (465, 993, 995):
        return "tls"
    return "starttls"


def _server(protocol: ElementTree.Element, account: ElementTree.Element, crypted: bool) -> SourceServer:
    port = _number(_text(protocol, "Port"), 0)
    username = _text(protocol, "LoginName") or _text(account, "LoginName")
    stored = _text(protocol, "Password") or _text(account, "Password")
    password = (decode_password(stored) if crypted else stored) if stored else None
    return SourceServer(_text(protocol, "Server"), port, _security(_text(protocol, "Encryption"), port), username, password)


def _account(item: ElementTree.Element, crypted: bool) -> SourceAccount | None:
    account = _child(item, "Account")
    if account is None:
        return None
    protocols = [element for element in account if _local(element.tag) == "Protocol"]
    addresses = _child(account, "Addresses")
    email = _text(addresses, "Address") if addresses is not None else ""
    included = _text(account, "IncludeInGlobalOperations").lower() != "false"
    dav = next((element for element in protocols if _text(element, "Type").upper() == "DAV"), None)
    if dav is not None and len(protocols) == 1:  # an account of calendars or contacts (eM Client keeps CalDAV and CardDAV apart)
        login = _server(dav, account, crypted)
        url = _text(dav, "Server")
        if not url:
            return None
        return SourceAccount(
            account.get("uid", ""), _text(item, "AccountName") or email, _text(account, "PersonName"), email, "dav", login,
            SourceServer("", 0, "tls", "", None), True, -1, False, included, url,
        )
    outgoing = next((element for element in protocols if _text(element, "Type").upper() == "SMTP"), None)
    incoming = next((element for element in protocols if _text(element, "Type").upper() not in ("SMTP", "DAV")), None)  # never its calendar server
    if incoming is None or outgoing is None:
        return None
    return SourceAccount(
        account.get("uid", ""),
        _text(item, "AccountName") or email,
        _text(account, "PersonName"),
        email,
        _text(incoming, "Type").lower(),
        _server(incoming, account, crypted),
        _server(outgoing, account, crypted),
        _text(incoming, "LeaveMessagesOnServer").lower() != "false",
        _number(_text(incoming, "DeleteMessageInDays"), -1),
        _text(incoming, "RemoveWhenDeleted").lower() == "true",
        included,
    )


# --- rules ----------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SourceRule:
    name: str
    enabled: bool
    account_uid: str | None  # the rule is for this account only
    conditions: tuple[Condition, ...]
    match: str  # all or any
    actions: tuple[Action, ...]
    problem: str | None  # why the rule cannot be imported; None when it can
    left_out: tuple[str, ...] = ()  # parts of the rule that were not imported


# Conditions of the rule editor that have a Chrono Mail counterpart: element -> field of a rule condition.
_CONDITION_FIELDS: dict[str, str] = {"wordsInSubject": "subject", "fromPeople": "from", "sentToPeople": "to", "wordsInBody": "body"}
_SIMPLE_ACTIONS: dict[str, str] = {"markAsRead": "mark_read", "markAsFlagged": "flag", "deleteMail": "delete", "permanentlyDeleteMail": "delete", "moveToJunk": "mark_junk"}
_IGNORED: frozenset[str] = frozenset({"active", "dataEntered", "invocation", "name", "usingAccount", "expandFolder"})
_ACTION_NAMES: dict[str, str] = {
    "forwardToPeople": "forward", "forwardToPeopleAsAttachment": "forward as attachment", "moveCopyToFolder": "copy to a folder",
    "archive": "archive", "addNote": "add a note", "skipNotification": "no notification",
}


# The standard folders a rule names as special://<name>.
_SPECIAL_FOLDERS: dict[str, Action] = {
    "spam": Action("mark_junk"), "junk": Action("mark_junk"), "trash": Action("delete"), "deleted": Action("delete"),
    "inbox": Action("move_to", "Inbox"), "sent": Action("move_to", "Sent"), "drafts": Action("move_to", "Drafts"), "archive": Action("move_to", "Archive"),
}


def standard_roles(names: Sequence[str]) -> dict[int, FolderRole]:
    """The standard folders of the export by their names (core roles_by_name: the language of all of them), for its mail and for its
    rules alike: each goes to Chrono Mail's own. Its Outbox goes to Drafts: never sent by importing it."""
    return {index: FolderRole.DRAFTS if role is FolderRole.OUTBOX else role for index, role in roles_by_name(names).items()}


# The name of each standard folder in Local Folders, for a rule that moves into a folder inside one ("Deleted Items/Old" -> "Trash/Old").
_STANDARD_NAMES: dict[FolderRole, str] = {
    FolderRole.INBOX: "Inbox", FolderRole.SENT: "Sent", FolderRole.DRAFTS: "Drafts", FolderRole.TRASH: "Trash", FolderRole.JUNK: "Junk",
    FolderRole.ARCHIVE: "Archive",
}


def _move(text: str) -> Action | None:
    """The action for "move to this folder": a standard folder (special://spam, or named like "Junk E-mail") or a folder of Local Folders."""
    if text.lower().startswith("special://"):
        return _SPECIAL_FOLDERS.get(text[len("special://"):].strip("/").lower())
    folder = _folder(text)
    if folder is None:
        return None
    role = standard_roles([folder[0]]).get(0)  # one name: its own language
    if role is FolderRole.JUNK and len(folder) == 1:
        return Action("mark_junk")  # the same as special://spam: Move to Junk
    if role is FolderRole.TRASH and len(folder) == 1:
        return Action("delete")  # the same as special://trash: to Trash
    if role is not None:
        folder = (_STANDARD_NAMES[role], *folder[1:])
    return Action("move_to", "/".join(folder))


def _folder(text: str) -> tuple[str, ...] | None:
    """'/Local Folders/Clients/Rob' -> ('Clients', 'Rob'): the first part names the mailbox."""
    if "://" in text or not text.startswith("/"):
        return None
    parts = tuple(part.strip() for part in text.strip("/").split("/"))
    return parts[1:] if len(parts) > 1 and all(parts) else None


def _words(element: ElementTree.Element, name: str) -> tuple[str, ...]:
    data = _child(element, name + "Data")
    if data is None:
        return ()
    return tuple(value for value in ((item.text or "").strip() for item in data) if value)


def _composed(name: str, enabled: bool, account_uid: str | None, element: ElementTree.Element) -> SourceRule:
    def refused(problem: str) -> SourceRule:
        return SourceRule(name, enabled, account_uid, (), "all", (), problem)

    switched_on = {_local(item.tag) for item in element if (item.text or "").strip().lower() == "true"} - _IGNORED
    groups: list[tuple[Condition, ...]] = []
    actions: list[Action] = []
    left_out: list[str] = []
    stop = False
    for tag in sorted(switched_on):
        if tag in _CONDITION_FIELDS:
            words = _words(element, tag)
            if not words:
                return refused("a condition without words")
            groups.append(tuple(Condition(_CONDITION_FIELDS[tag], "contains", word[:500]) for word in words))
        elif tag == "hasAttachment":
            groups.append((Condition("attachment", "is", "yes"),))
        elif tag == "hasCategory":
            names = _words(element, tag)
            if not names:
                return refused("a category condition without a category")
            groups.append(tuple(Condition("tag", "is", name[:100]) for name in names))
        elif tag in ("addCategories", "removeCategories"):
            names = _words(element, tag)
            if not names:
                return refused("a category action without a category")
            actions.extend(Action("add_tag" if tag == "addCategories" else "remove_tag", name[:100]) for name in names)
        elif tag == "moveToFolder":
            move = _move(_text(element, "moveToFolderData"))
            if move is None:
                return refused("it moves to a folder outside Local Folders")
            actions.append(move)
        elif tag in _SIMPLE_ACTIONS:
            actions.append(Action(_SIMPLE_ACTIONS[tag]))
            if tag == "permanentlyDeleteMail":
                left_out.append("delete for good (it moves to Trash instead)")
        elif tag == "terminateProcessing":
            stop = True
        elif tag in _ACTION_NAMES:
            left_out.append(_ACTION_NAMES[tag])
        else:
            return refused(f"a condition Chrono Mail does not have ({tag})")
    several = [group for group in groups if len(group) > 1]
    if several and len(groups) > 1:
        return refused("several words in more than one condition")
    match = "any" if several else "all"
    conditions = tuple(condition for group in groups for condition in group)
    if not actions:
        return refused("no action that Chrono Mail has")
    if not conditions and account_uid is None:
        return refused("no condition and no account: it would act on all mail")
    if stop:
        actions.append(Action("stop"))
    return SourceRule(name, enabled, account_uid, conditions, match, tuple(actions[:10]), None, tuple(left_out))


def _rule(item: ElementTree.Element, account_uids: set[str]) -> SourceRule:
    name = (_text(item, "name") or "Imported rule")[:100]
    enabled = _text(item, "active").lower() != "false"
    account = _child(item, "account")
    uid = account.get("uid") if account is not None else None
    for_account = _text(item, "scope") == "SpecifiedAccount"
    if for_account and uid not in account_uids:
        return SourceRule(name, enabled, None, (), "all", (), "its account is not in the settings file")
    account_uid = uid if for_account else None
    xml = _text(item, "composeXml")
    if not xml:  # a rule written as a script
        try:
            return _scripted(name, enabled, account_uid, _text(item, "sieve"))
        except ChronoMailError as error:
            return SourceRule(name, enabled, account_uid, (), "all", (), str(error))
    try:
        element = ElementTree.fromstring(xml)
    except ElementTree.ParseError:
        return SourceRule(name, enabled, account_uid, (), "all", (), "it cannot be read")
    try:
        return _composed(name, enabled, account_uid, element)
    except ChronoMailError as error:  # a value Chrono Mail does not accept, such as a folder name
        return SourceRule(name, enabled, account_uid, (), "all", (), str(error))


# --- rules written as a script (Sieve, RFC 5228) ----------------------------------------------------

MAXIMUM_SCRIPT_CHARACTERS: int = 20_000
_TOKEN = re.compile(r'\s+|#[^\n]*|/\*.*?\*/|"((?:[^"\\]|\\.)*)"|(:?[A-Za-z_][A-Za-z0-9_]*)|([()\[\],;{}])', re.DOTALL)
_FIELDS: dict[str, str] = {"from": "from", "to": "to", "cc": "cc", "subject": "subject"}
_FLAGS: dict[str, str] = {"\\seen": "mark_read", "\\flagged": "flag"}


class _ScriptError(ChronoMailError):
    pass


def _tokens(script: str) -> list[tuple[str, str]]:
    """(kind, text): kind is "string", "word", "tag" (:matches) or the punctuation itself."""
    found: list[tuple[str, str]] = []
    position = 0
    while position < len(script):
        match = _TOKEN.match(script, position)
        if match is None:
            raise _ScriptError("the script cannot be read")
        position = match.end()
        if match.group(1) is not None:
            found.append(("string", re.sub(r"\\(.)", r"\1", match.group(1))))
        elif match.group(2) is not None:
            word = match.group(2).lower()
            found.append(("tag" if word.startswith(":") else "word", word))
        elif match.group(3) is not None:
            found.append((match.group(3), match.group(3)))
    return found


class _Script:
    """Reads the one shape a rule editor writes: require …; if <test> { <actions> }."""

    def __init__(self, script: str) -> None:
        self.tokens = _tokens(script)
        self.position = 0

    def peek(self) -> tuple[str, str]:
        return self.tokens[self.position] if self.position < len(self.tokens) else ("end", "")

    def take(self, kind: str) -> str:
        found = self.peek()
        if found[0] != kind:
            raise _ScriptError("the script has a form Chrono Mail does not know")
        self.position += 1
        return found[1]

    def strings(self) -> list[str]:
        if self.peek()[0] == "string":
            return [self.take("string")]
        self.take("[")
        values = [self.take("string")]
        while self.peek()[0] == ",":
            self.take(",")
            values.append(self.take("string"))
        self.take("]")
        return values

    def test(self) -> tuple[str, list[Condition]]:
        """("one", "all" or "any", the conditions)."""
        word = self.take("word")
        if word in ("allof", "anyof"):
            self.take("(")
            parts = [self.test()]
            while self.peek()[0] == ",":
                self.take(",")
                parts.append(self.test())
            self.take(")")
            wanted = "all" if word == "allof" else "any"
            if len(parts) == 1:
                return parts[0]
            if any(kind not in ("one", wanted) for kind, _ in parts):
                raise _ScriptError("its conditions are nested in a way Chrono Mail cannot hold")
            return wanted, [condition for _, conditions in parts for condition in conditions]
        if word not in ("header", "address"):
            raise _ScriptError(f"a test Chrono Mail does not have ({word})")
        match = ":is"
        while self.peek()[0] == "tag":
            tag = self.take("tag")
            if tag in (":is", ":contains", ":matches"):
                match = tag
            elif tag == ":comparator":
                self.take("string")
            elif tag not in (":all", ":localpart", ":domain"):
                raise _ScriptError(f"a test Chrono Mail does not have ({tag})")
        names, values = self.strings(), self.strings()
        conditions = [_condition(name, match, value) for name in names for value in values]
        return ("one" if len(conditions) == 1 else "any"), conditions

    def actions(self) -> list[Action]:
        self.take("{")
        found: list[Action] = []
        while self.peek()[0] != "}":
            word = self.take("word")
            if word == "fileinto":
                move = _move(self.take("string"))
                if move is None:
                    raise _ScriptError("it moves to a folder outside Local Folders")
                found.append(move)
            elif word in ("addflag", "setflag"):
                for flag in self.strings():
                    if flag.lower() not in _FLAGS:
                        raise _ScriptError(f"a mark Chrono Mail does not have ({flag})")
                    found.append(Action(_FLAGS[flag.lower()]))
            elif word == "discard":
                found.append(Action("delete"))
            elif word == "stop":
                found.append(Action("stop"))
            elif word != "keep":
                raise _ScriptError(f"an action Chrono Mail does not have ({word})")
            self.take(";")
        self.take("}")
        return found


def _condition(name: str, match: str, value: str) -> Condition:
    lowered = name.strip().lower()
    field, header = (_FIELDS[lowered], "") if lowered in _FIELDS else ("header", name.strip())
    if field == "header" and HEADER_NAME.fullmatch(header) is None:
        raise _ScriptError(f"a header name Chrono Mail does not accept ({name})")
    operator, text = ("contains", value) if match == ":contains" else ("equals", value)
    if match == ":matches":
        if "\\" in value or "?" in value or "*" in value.strip("*"):
            raise _ScriptError("a pattern Chrono Mail cannot hold")
        starts, ends = value.startswith("*"), value.endswith("*")
        operator = "contains" if starts and ends else "ends_with" if starts else "starts_with" if ends else "equals"
        text = value.strip("*")
    if not text:
        raise _ScriptError("a condition without text")
    return Condition(field, operator, text[:500], header)


def _scripted(name: str, enabled: bool, account_uid: str | None, script: str) -> SourceRule:
    if not script.strip():
        raise _ScriptError("it is empty")
    if len(script) > MAXIMUM_SCRIPT_CHARACTERS:
        raise _ScriptError("the script is far too long")
    reader = _Script(script)
    while reader.peek() == ("word", "require"):
        reader.take("word")
        reader.strings()
        reader.take(";")
    if reader.take("word") != "if":
        raise _ScriptError("the script has a form Chrono Mail does not know")
    kind, conditions = reader.test()
    actions = reader.actions()
    if reader.peek()[0] != "end":
        raise _ScriptError("the script has more than one part")
    if not actions:
        raise _ScriptError("no action that Chrono Mail has")
    stop = [action for action in actions if action.type == "stop"]
    ordered = [action for action in actions if action.type != "stop"] + stop[:1]
    return SourceRule(name, enabled, account_uid, tuple(conditions), "any" if kind == "any" else "all", tuple(ordered[:10]), None)


@dataclass(frozen=True, slots=True)
class SourceCategory:
    """A category of eM Client: a tag in Chrono Mail."""

    name: str
    colour: str  # #rrggbb
    kinds: tuple[str, ...]  # mail, events, contacts, tasks


_KIND_OF_TYPE: dict[str, str] = {"mail": "mail", "event": "events", "task": "tasks", "contact": "contacts"}
ALL_KINDS: tuple[str, ...] = ("mail", "events", "contacts", "tasks")
MAXIMUM_CATEGORIES: int = 2000


def _kinds(text: str) -> tuple[str, ...]:
    """'Contact, Event, Task, Note' -> the kinds Chrono Mail has; All, None, or only Notes (Chrono Mail has no notes) -> all."""
    found = {_KIND_OF_TYPE[part.strip().lower()] for part in text.split(",") if part.strip().lower() in _KIND_OF_TYPE}
    return tuple(kind for kind in ALL_KINDS if kind in found) or ALL_KINDS


def _categories(root: ElementTree.Element) -> tuple[SourceCategory, ...]:
    element = _child(root, "categories")
    found: list[SourceCategory] = []
    for item in [] if element is None else [child for child in element if _local(child.tag) == "category"][:MAXIMUM_CATEGORIES]:
        name = " ".join(_text(item, "name").split())[:100]
        colour = _text(item, "color").lower()
        if not name:
            continue
        if re.fullmatch(r"#[0-9a-f]{6}", colour) is None:
            colour = NEW_TAG
        found.append(SourceCategory(name, colour, _kinds(_text(item, "parentTypes"))))
    return tuple(found)


@dataclass(frozen=True, slots=True)
class TextUse:
    """One account's use of a signature or template: its address, "new", "reply" or "forward", and (a signature) after the quoted text."""

    address: str
    use: Literal["new", "reply", "forward"]
    below: bool = False


@dataclass(frozen=True, slots=True)
class SourceText:
    """A signature or template of eM Client: a text of the library in Chrono Mail (D-359). Its HTML is kept as written, pictures included;
    a template's subject, recipients and font are not kept (a text is a name and its HTML, D-358)."""

    kind: Literal["signature", "template"]
    name: str
    html: str
    uses: tuple[TextUse, ...]


_USES: dict[str, Literal["new", "reply", "forward"]] = {"new": "new", "reply": "reply", "forward": "forward"}


def _uses(element: ElementTree.Element) -> tuple[TextUse, ...]:
    found: list[TextUse] = []
    for item in [child for child in element if _local(child.tag) == "UseFor"][:MAXIMUM_ACCOUNTS * 3]:
        use = _USES.get(item.get("type", "").strip().lower())
        address = (item.text or "").strip()
        if use is not None and address:
            found.append(TextUse(address, use, item.get("position", "BeforeQuotedText").strip().lower() != "beforequotedtext"))
    return tuple(found)


_CID_PICTURE: re.Pattern[str] = re.compile(r"""(<img\b[^>]*?\bsrc\s*=\s*)(["'])cid:(.*?)\2""", re.IGNORECASE | re.DOTALL)


def _with_pictures(name: str, html: str, item: ElementTree.Element, problems: list[str]) -> str:
    """A template's pictures put inside its HTML as data addresses: the export keeps each as an attachment the text names by its
    content id (cid:). An attachment the text does not show as a picture is a file Chrono Mail's texts cannot hold: named, not kept."""
    pictures: dict[str, tuple[str, str]] = {}  # content id -> (type, base64)
    files: list[str] = []
    holder = _child(item, "attachments")
    for attachment in [] if holder is None else [child for child in holder if _local(child.tag) == "attachment"]:
        content_id = _text(attachment, "contentId").strip("<>")
        kind = _text(attachment, "contentType").lower()
        data = "".join(_text(attachment, "attachmentData").split())
        if content_id and kind.startswith("image/") and data and re.fullmatch(r"[A-Za-z0-9+/]*={0,2}", data):
            pictures[content_id] = (kind, data)
        else:
            files.append(_text(attachment, "filename") or kind or "a file")
    shown: set[str] = set()

    def inside(match: re.Match[str]) -> str:
        found = pictures.get(match.group(3).strip())
        if found is None:
            return match.group(0)
        shown.add(match.group(3).strip())
        return f"{match.group(1)}{match.group(2)}data:{found[0]};base64,{found[1]}{match.group(2)}"

    html = _CID_PICTURE.sub(inside, html)
    files.extend(pictures[content_id][0] for content_id in pictures if content_id not in shown)
    if files:
        problems.append(f"{name}: its attached files are not kept, the text is ({', '.join(files)})")
    return html


def _library_texts(root: ElementTree.Element) -> tuple[tuple[SourceText, ...], tuple[str, ...]]:
    """The signatures and templates of the settings export, and the ones that cannot be imported, each with why."""
    texts: list[SourceText] = []
    problems: list[str] = []
    kinds: tuple[Literal["signature", "template"], ...] = ("signature", "template")
    for kind in kinds:
        element = _child(root, f"{kind}s")
        for item in [] if element is None else [child for child in element if _local(child.tag) == kind][:MAXIMUM_ITEMS]:
            name = " ".join(item.get("name", "").split())[:MAXIMUM_NAME]
            html = _text(item, "content")
            if name and kind == "template":
                html = _with_pictures(name, html, item, problems)
            if not name:
                problems.append(f"A {kind} without a name was not imported")
            elif len(html.encode("utf-8", "surrogatepass")) > MAXIMUM_HTML_BYTES:
                problems.append(f"{name}: larger than {MAXIMUM_HTML_BYTES // (1024 * 1024)} MB, not imported")
            else:
                holder = _child(item, "addresses") if kind == "template" else item
                texts.append(SourceText(kind, name, html, _uses(holder) if holder is not None else ()))
    return tuple(texts), tuple(problems)


@dataclass(frozen=True, slots=True)
class SettingsExport:
    accounts: tuple[SourceAccount, ...]
    rules: tuple[SourceRule, ...]
    passwords_encrypted: bool
    categories: tuple[SourceCategory, ...] = ()
    texts: tuple[SourceText, ...] = ()  # the signatures and templates (D-359)
    texts_not_imported: tuple[str, ...] = ()  # "name: why"
    sent_from_line: bool = False  # the tick 'Attach "Sent from eM Client" signature to every email' (general settings AttachEmSignature)


def read_settings(path: Path) -> SettingsExport:
    """Accounts, passwords, rules, categories, signatures and templates from the settings file (Menu > File > Export > Settings, with passwords)."""
    try:
        if path.stat().st_size > MAXIMUM_SETTINGS_BYTES:
            raise ImportSourceError("The settings file is far too large")
        root = ElementTree.parse(path).getroot()
    except OSError as error:
        raise ImportSourceError(f"The settings file cannot be read: {error.strerror}") from None
    except ElementTree.ParseError:
        raise ImportSourceError("The settings file is not a settings export (it is not valid XML)") from None
    if _local(root.tag) != "settings":
        raise ImportSourceError("The file is not a settings export")
    accounts_element = _child(root, "accounts")
    crypted = _text(accounts_element, "crypted").lower() == "yes"
    items: list[ElementTree.Element] = [] if accounts_element is None else [item for item in accounts_element if _local(item.tag) == "account"][:MAXIMUM_ACCOUNTS]
    accounts = tuple(account for account in (_account(item, crypted) for item in items) if account is not None)
    rules_element = _child(root, "rules")
    uids = {account.uid for account in accounts}
    rules = () if rules_element is None else tuple(_rule(item, uids) for item in list(rules_element)[:MAXIMUM_RULES] if _local(item.tag) == "rule")
    texts, texts_not_imported = _library_texts(root)
    sent_from_line = _text(_child(root, "general-settings"), "AttachEmSignature").lower() == "true"
    return SettingsExport(accounts, rules, crypted, _categories(root), texts, texts_not_imported, sent_from_line)


# --- the mail export ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MessageFile:
    relative: str  # the path below the export folder, with / between the parts
    folder: tuple[str, ...]


def message_files(root: Path) -> Iterator[MessageFile]:
    """Every .eml file below the export folder, always in the same order (an import that was stopped continues by this order)."""
    if not root.is_dir():
        raise ImportSourceError("The mail export folder does not exist")
    for directory, folders, files in os.walk(root):
        folders.sort()
        here = Path(directory).relative_to(root)
        for name in sorted(files):
            if name.lower().endswith(".eml"):
                relative = (here / name).as_posix()
                yield MessageFile(relative, here.parts)


LOCAL_FOLDERS: str = "Local Folders"  # the folder eM Client's mail export gives the mail kept on this computer


@dataclass(frozen=True, slots=True)
class ExportStore:
    """A place where eM Client kept an account's mail, as a folder of the mail export next to Local Folders."""

    path: tuple[str, ...]  # its folder, below the export's base folder
    account: SourceAccount | None  # the account of the settings export with its name or address; None: none


@dataclass(frozen=True, slots=True)
class ExportLayout:
    """How the mail export the person chose is laid out: where Local Folders is, which folders next to it are other accounts' stores,
    and which folders are read for messages. Every message file's path is below base."""

    base: Path
    local: tuple[str, ...] | None  # Local Folders' folder below base; None: not found (every folder goes into Local Folders by its name)
    inside: tuple[str, ...] = ()  # the chosen folder lies inside Local Folders: its place there (its messages land below it)
    stores: tuple[ExportStore, ...] = ()
    read: tuple[tuple[str, ...], ...] = ((),)  # the folders below base whose messages are read
    imap_addresses: frozenset[str] = frozenset()  # server_addresses: such a folder outside Local Folders is the server's mail
    server_only: bool = False  # the chosen folder is (inside) an IMAP account's store: all of it is the server's mail

    def store_of(self, folder: tuple[str, ...]) -> ExportStore | None:
        """The other account's store a folder of the export lies in, if any."""
        return next((store for store in self.stores if folder[: len(store.path)] == store.path), None)

    def from_server(self, folder: tuple[str, ...]) -> bool:
        """A folder of an IMAP account's store, also one outside Local Folders that is no store next to it (two exports in the chosen
        folder): its mail comes from the server (D-193)."""
        if self.server_only:
            return True
        store = self.store_of(folder)
        if store is not None:
            if store.account is not None:
                return store.account.kind == "imap"
            return bool(store.path) and store.path[-1].strip().casefold() in self.imap_addresses  # an address two accounts share: still the server's
        if self.local is not None and folder[: len(self.local)] == self.local:
            return False  # Local Folders' own folders may be named after an address: they are the person's
        for index, part in enumerate(folder):  # an IMAP account's address where a store sits: the export's top, or next to a Local Folders
            if part.strip().casefold() == LOCAL_FOLDERS.casefold():
                return False  # another export's Local Folders: what is below it is the person's own
            if part.strip().casefold() in self.imap_addresses:
                beside = self.base.joinpath(*folder[:index])
                if (index == 0 and self.local is None) or any(_is_local_folders(path) for path in _directories(beside)):
                    return True
        return False


def _directories(folder: Path) -> list[Path]:
    try:
        return sorted(path for path in folder.iterdir() if path.is_dir() and not path.is_symlink())
    except OSError:
        return []


def _is_local_folders(folder: Path) -> bool:
    return folder.name.strip().casefold() == LOCAL_FOLDERS.casefold()


def _holds_inbox(folder: Path) -> bool:
    """It holds a folder that is an Inbox by its name (in the language of all its folders' names)."""
    return FolderRole.INBOX in roles_by_name([path.name.strip() for path in _directories(folder)]).values()


def _account_named(name: str, accounts: Sequence[SourceAccount], by_address: bool = False) -> SourceAccount | None:
    """The mail account (POP3 or IMAP: a calendar account keeps no mail) whose store a folder of this name is: by the account's name or
    address, or by_address only (a folder outside the chosen one, where a name such as Work may be anything)."""
    wanted = name.strip().casefold()
    mail = [account for account in accounts if account.kind in ("pop3", "imap")]
    by_mail = [account for account in mail if wanted and account.email_address.strip().casefold() == wanted]
    if by_mail or by_address:
        return by_mail[0] if len(by_mail) == 1 else None  # two accounts of one address: unclear, no store
    named = [account for account in mail if wanted and account.name.strip().casefold() == wanted]
    return named[0] if len(named) == 1 else None  # a name two accounts share is unclear: no store


def _topmost_local_folders(root: Path) -> Path | None:
    """The highest folder named Local Folders below root (one holding an Inbox first, at that level), or None."""
    level = _directories(root)
    while level:
        found = [path for path in level if _is_local_folders(path)]
        if found:
            return next((path for path in found if _holds_inbox(path)), found[0])
        level = [child for path in level for child in _directories(path)]
    return None


def export_layout(chosen: Path, accounts: Sequence[SourceAccount] = ()) -> ExportLayout:
    """The layout of the mail export the person chose (_found_layout), with the IMAP accounts' addresses: their folders are never imported."""
    return replace(_found_layout(chosen, accounts), imap_addresses=server_addresses(accounts))


def server_addresses(accounts: Sequence[SourceAccount]) -> frozenset[str]:
    """The addresses (casefolded) whose folders are an IMAP account's mail: an address a POP3 account has too is unclear and left out (its
    folder may be the only copy of POP3 mail: imported, never skipped)."""
    def addresses(kind: str) -> set[str]:
        return {account.email_address.strip().casefold() for account in accounts if account.kind == kind and account.email_address.strip()}

    return frozenset(addresses("imap") - addresses("pop3"))


def store_id(uid: str) -> str:
    """An account's id as the backup names its store folder by it, compared ignoring case and braces."""
    return uid.strip().strip("{}").casefold()


def pop3_stores(accounts: Sequence[SourceAccount]) -> dict[str, str]:
    """The POP3 accounts of the settings export whose store the backup may hold: store_id -> the account's name (for the report)."""
    return {store_id(account.uid): account.name or account.email_address or "A POP3 account" for account in accounts if account.kind == "pop3" and store_id(account.uid)}


def _found_layout(chosen: Path, accounts: Sequence[SourceAccount]) -> ExportLayout:
    """Where Local Folders is in the folder the person chose, as the owner set it: first the chosen folder itself (it is Local Folders, or
    holds it), then one level up (the chosen folder lies inside Local Folders), then further down (the highest Local Folders). The other
    folders next to Local Folders are other accounts' stores (one outside the chosen folder only when it is named after a mail account's
    address in the settings export: the folders around a chosen one may be anything). No Local Folders: every folder goes into Local Folders
    by its name, as before; only a chosen folder named after an IMAP account's address is that account's store (its mail is the server's)."""
    if not chosen.is_dir():
        raise ImportSourceError("The mail export folder does not exist")
    if _is_local_folders(chosen):
        stores = tuple(
            ExportStore((path.name,), account) for path in _directories(chosen.parent)
            if path != chosen and (account := _account_named(path.name, accounts, by_address=True)) is not None
        )
        if not stores:
            return ExportLayout(chosen, ())
        return ExportLayout(chosen.parent, (chosen.name,), (), stores, ((chosen.name,), *(store.path for store in stores)))
    child = next((path for path in _directories(chosen) if _is_local_folders(path)), None)
    if child is None and _is_local_folders(chosen.parent) and chosen.parent != chosen:
        return ExportLayout(chosen, (), (chosen.name,))
    if child is None:
        child = _topmost_local_folders(chosen)
    if child is None:
        if any(_is_local_folders(above) for above in chosen.parents):
            return ExportLayout(chosen, None)  # deep inside Local Folders: the person's own folders, whatever their names (as before)
        server = server_addresses(accounts)
        for folder in (chosen, chosen.parent):  # the chosen folder is an IMAP account's store, or one of its top folders: its mail is the server's
            if folder.name.strip().casefold() in server:
                return ExportLayout(chosen, None, (), (ExportStore((), _account_named(folder.name, accounts, by_address=True)),), server_only=True)
        return ExportLayout(chosen, None)
    local = child.relative_to(chosen).parts
    stores = tuple(ExportStore(local[:-1] + (path.name,), _account_named(path.name, accounts)) for path in _directories(child.parent) if path != child)
    return ExportLayout(chosen, local, (), stores)


def store_roots(layout: ExportLayout) -> dict[tuple[str, ...], list[str]]:
    """Each store's folder (Local Folders' too) -> the names of its top folders, from which its standard folders are known (one language)."""
    roots: dict[tuple[str, ...], list[str]] = {store.path: [path.name.strip() for path in _directories(layout.base.joinpath(*store.path))] for store in layout.stores}
    home = layout.base.parent if layout.inside else layout.base.joinpath(*(layout.local or ()))  # no Local Folders: the chosen folder's, as before
    roots[layout.local or ()] = [path.name.strip() for path in _directories(home)]
    return roots


def layout_files(layout: ExportLayout) -> Iterator[MessageFile]:
    """Every .eml file of the folders the layout reads, always in the same order, with its path below the layout's base."""
    for start in layout.read:
        for item in message_files(layout.base.joinpath(*start)):
            relative = "/".join((*start, item.relative)) if start else item.relative
            yield MessageFile(relative, (*start, *item.folder))


def folder_key(path: tuple[str, ...]) -> str:
    return "/".join(part.strip().lower() for part in path)


def message_keys(raw: bytes) -> tuple[str | None, int | None]:
    """The Message-ID (lower case, without < >) and the Date (UTC seconds) of a raw message, from its header only."""
    header = raw[:MAXIMUM_HEADER_BYTES]
    header = re.split(rb"\r?\n\r?\n", header, maxsplit=1)[0]
    header = re.sub(rb"\r?\n[ \t]+", b" ", header)
    found = re.search(rb"(?im)^message-id:[ \t]*<?([^>\r\n]*)>?", header)
    message_id = found.group(1).decode("latin-1").strip().lower() if found else ""
    found = re.search(rb"(?im)^date:[ \t]*([^\r\n]*)", header)
    moment: int | None = None
    if found:
        try:
            moment = int(parsedate_to_datetime(found.group(1).decode("latin-1")).timestamp())
        except (ValueError, TypeError, OverflowError):
            moment = None
    return message_id or None, moment


# --- the backup -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SourceContact:
    name: str
    given: str
    additional: str
    family: str
    nickname: str
    organization: str
    department: str
    title: str
    note: str
    emails: tuple[str, ...]
    phones: tuple[str, ...]
    birthday: str  # 1980-04-15, or empty


@dataclass(frozen=True, slots=True)
class SourceItem:
    """An appointment or task of Local Folders: its calendar or task list (the folder's name) and its iCalendar text, as eM Client keeps it,
    with the changed occurrences of a series put back into it."""

    folder: str
    ical: str


Marks = dict[tuple[str, str], list[tuple[frozenset[MessageFlag], tuple[str, ...]]]]  # (folder key, id:… or date:…) -> marks and tags
Tagged = tuple[tuple[str | None, int | None, tuple[str, ...]], ...]  # (Message-ID, date, tags) of every message with categories


@dataclass
class BackupData:
    """What the backup adds to the mail export: the marks of each message, the contacts, and Local Folders' appointments and tasks."""

    marks: Marks = field(default_factory=dict)  # Local Folders' mail
    contacts: tuple[SourceContact, ...] = ()
    tagged: tuple[tuple[str | None, int | None, tuple[str, ...]], ...] = ()  # (Message-ID, date, tags) of every message with categories
    events: tuple[SourceItem, ...] = ()
    tasks: tuple[SourceItem, ...] = ()
    notes: int = 0  # Chrono Mail has no notes: only counted, for the import's report
    problems: tuple[str, ...] = ()  # parts of Local Folders' calendars, tasks or notes that could not be read (the rest of the backup still comes in)
    store_marks: dict[str, Marks] = field(default_factory=dict)  # store_id of a POP3 account -> the marks of its own store's mail (UR-09)
    store_tagged: dict[str, Tagged] = field(default_factory=dict)  # store_id -> its store's tagged messages
    store_problems: tuple[str, ...] = ()  # POP3 accounts whose store's marks could not be read (their mail still comes in)

    def take(self, folder: tuple[str, ...], message_id: str | None, moment: int | None, store: str = "") -> tuple[frozenset[MessageFlag], tuple[str, ...]] | None:
        """The marks and tags of this message in the backup (each found entry is used once), or None when it is not there. folder: its place
        in its store; store: "" Local Folders, else the store_id of the POP3 account whose store it is."""
        marks = self.marks if not store else self.store_marks.get(store, {})
        keys = ([f"id:{message_id}"] if message_id else []) + ([f"date:{moment}"] if moment is not None else [])
        for key in keys:
            waiting = marks.get((folder_key(folder), key))
            if waiting:
                return waiting.pop(0)
        return None

    def take_marks(self, folder: tuple[str, ...], message_id: str | None, moment: int | None) -> frozenset[MessageFlag] | None:
        found = self.take(folder, message_id, moment)
        return found[0] if found is not None else None

    def counted_marks(self) -> int:
        """Messages with marks in the backup: Local Folders' and the POP3 accounts' stores'."""
        return sum(len(found) for marks in (self.marks, *self.store_marks.values()) for found in marks.values())

    def all_tagged(self) -> Tagged:
        """Every tagged message: Local Folders' and the POP3 accounts' stores'."""
        return (*self.tagged, *(entry for tagged in self.store_tagged.values() for entry in tagged))


def _seconds(ticks: object) -> int | None:
    return (ticks - _TICKS_AT_1970) // 10_000_000 if isinstance(ticks, int) and ticks > _TICKS_AT_1970 else None


def _message_tags(connection: sqlite3.Connection) -> dict[int, tuple[str, ...]]:
    """message id in the backup -> the names of its categories (none when the backup has no such table)."""
    found: dict[int, list[str]] = {}
    try:
        rows = connection.execute("SELECT id, categoryName FROM MailCategoryNames ORDER BY rowid").fetchall()
    except sqlite3.Error:
        return {}
    for identifier, name in rows:
        if isinstance(identifier, int) and isinstance(name, str) and " ".join(name.split()):
            found.setdefault(identifier, []).append(" ".join(name.split())[:100])
    return {identifier: tuple(dict.fromkeys(names)) for identifier, names in found.items()}


def _marks(connection: sqlite3.Connection, folders: dict[int, str]) -> tuple[Marks, Tagged]:
    found: Marks = {}
    tags_of = _message_tags(connection)
    tagged: list[tuple[str | None, int | None, tuple[str, ...]]] = []
    rows = connection.execute("SELECT id, folder, messageId, date, flags, replyDate FROM MailItems ORDER BY id")
    for row_id, folder, message_id, date, flags, replied in rows:
        path = folders.get(folder) if isinstance(folder, int) else None
        if path is None or not isinstance(flags, int):
            continue
        marks = {MessageFlag.SEEN} if flags & _READ_BIT else set()
        if flags & _FLAGGED_BIT:
            marks.add(MessageFlag.FLAGGED)
        if isinstance(replied, int) and replied > 0:
            marks.add(MessageFlag.REPLIED)
        identifier = message_id.strip().strip("<>").lower() if isinstance(message_id, str) else ""
        moment = _seconds(date)
        key = f"id:{identifier}" if identifier else (f"date:{moment}" if moment is not None else None)  # without a Message-ID: by its date
        tags = tags_of.get(row_id, ()) if isinstance(row_id, int) else ()
        if tags:
            tagged.append((identifier or None, moment, tags))
        if key is not None:
            found.setdefault((path, key), []).append((frozenset(marks), tags))
    return found, tuple(tagged)


def _texts(connection: sqlite3.Connection, sql: str) -> dict[int, list[str]]:
    found: dict[int, list[str]] = {}
    for parent, value in connection.execute(sql):
        if isinstance(parent, int) and isinstance(value, str) and value.strip():
            found.setdefault(parent, []).append(value.strip())
    return found


def _contacts(connection: sqlite3.Connection) -> tuple[SourceContact, ...]:
    emails = _texts(connection, "SELECT parentId, email FROM ContactEmails ORDER BY isPrimary DESC, id")
    phones = _texts(connection, "SELECT parentId, telephone FROM ContactTelephones ORDER BY isPrimary DESC, id")
    columns = "id, displayName, firstName, middleName, lastName, nickName, organization, department, title, comment, birthday"
    found: list[SourceContact] = []
    for row in connection.execute(f"SELECT {columns} FROM ContactItems ORDER BY id LIMIT {MAXIMUM_CONTACTS}"):
        identifier = row[0]
        name, given, additional, family, nickname, organization, department, title, note = (value.strip() if isinstance(value, str) else "" for value in row[1:10])
        seconds = _seconds(row[10])
        birthday = (datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=seconds)).strftime("%Y-%m-%d") if seconds is not None else ""
        contact = SourceContact(
            name, given, additional, family, nickname, organization, department, title, note,
            tuple(emails.get(identifier, ())), tuple(phones.get(identifier, ())), birthday,
        )
        if contact.name or contact.given or contact.family or contact.organization or contact.emails:
            found.append(contact)
    return tuple(found)


def _vevents(text: str, component: str) -> str:
    """The component blocks (VEVENT or VTODO) of an iCalendar text, for adding them to another."""
    start, end = f"BEGIN:{component}", f"END:{component}"
    blocks: list[str] = []
    position = 0
    while (begin := text.find(start, position)) != -1:
        stop = text.find(end, begin)
        if stop == -1:
            break
        blocks.append(text[begin:stop + len(end)])
        position = stop + len(end)
    return "\r\n".join(blocks)


def _items(index: sqlite3.Connection, data: sqlite3.Connection, table: str, folders: dict[int, str], component: str) -> tuple[SourceItem, ...]:
    """Each item's iCalendar text (property "calendar"), a series with its changed occurrences (kept as items of their own, with the series
    as parent) in one text, in its folder."""
    rows = {
        identifier: (folder, parent) for identifier, folder, parent in index.execute(f'SELECT id, folder, parent FROM "{table}" ORDER BY id LIMIT {MAXIMUM_ITEMS}')
        if isinstance(identifier, int)
    }
    texts: dict[int, str] = {}
    for identifier, value in data.execute(f'SELECT id, properties FROM "{table.replace("Items", "ItemContents")}" WHERE propertyName = \'calendar\''):
        if isinstance(identifier, int) and identifier in rows and isinstance(value, (bytes, str)):
            text = value.decode("utf-8", "replace") if isinstance(value, bytes) else value
            if f"BEGIN:{component}" in text:
                texts[identifier] = text
    children: dict[int, list[str]] = {}
    for identifier, (_, parent) in rows.items():
        if isinstance(parent, int) and parent and identifier in texts:
            children.setdefault(parent, []).append(_vevents(texts[identifier], component))
    found: list[SourceItem] = []
    for identifier, (folder, parent) in rows.items():
        if (isinstance(parent, int) and parent) or identifier not in texts:
            continue
        text = texts[identifier]
        extra = [block for block in children.get(identifier, []) if block]
        if extra:
            closing = text.rfind("END:VCALENDAR")
            if closing != -1:
                text = text[:closing] + "\r\n".join(extra) + "\r\n" + text[closing:]
        found.append(SourceItem(folders.get(folder, "") if isinstance(folder, int) else "", text))
    return tuple(found)


def _count(path: Path, table: str) -> int:
    connection = _open_database(path)
    try:
        row = connection.execute(f'SELECT count(*) FROM "{table}"').fetchone()
        return row[0] if row is not None and isinstance(row[0], int) else 0
    finally:
        connection.close()


@dataclass(frozen=True, slots=True)
class _Unpacked:
    folder: Path  # Local Folders' databases as 0.dat, 1.dat … (_BACKUP_FILES)
    stores: dict[str, list[tuple[Path, Path]]]  # store_id -> each store of that account: its folders and mail_index databases
    unreadable: frozenset[str]  # store_ids whose databases are too large or incomplete: their marks are left out


_STORE_FILES: tuple[str, str] = ("folders.dat", "mail_index.dat")


def _store_parts(names: Iterable[str], wanted: Mapping[str, str]) -> dict[str, dict[tuple[str, str], dict[str, str]]]:
    """The POP3 accounts' stores in the backup: a folder named by the account's id, with a folder per store holding _STORE_FILES
    (<id>/<store>/folders.dat). store_id -> (account folder, store folder) as written -> file name -> the name in the backup; the two files
    of one store always come from one folder as written, never from two spellings of it."""
    found: dict[str, dict[tuple[str, str], dict[str, str]]] = {}
    for name in names:
        parts = name.split("/")
        if len(parts) == 3 and parts[2] in _STORE_FILES and store_id(parts[0]) in wanted:
            found.setdefault(store_id(parts[0]), {}).setdefault((parts[0], parts[1]), {})[parts[2]] = name
    return found


@contextmanager
def _unpacked(backup: Path, work: Path, wanted: Mapping[str, str]) -> Generator[_Unpacked]:
    """The small database files of the backup (Local Folders', and the stores of the POP3 accounts in wanted), unpacked into a folder of
    their own that is always removed afterwards."""
    work.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="import-", dir=work))
    stores: dict[str, list[tuple[Path, Path]]] = {}
    unreadable: set[str] = set()
    try:
        try:
            with zipfile.ZipFile(backup) as archive:
                names = {item.filename: item for item in archive.infolist()}
                for number, name in enumerate(_BACKUP_FILES):  # each small, also in a backup of a large mailbox
                    item = names.get(name)
                    if item is None:
                        if number < 2:
                            raise ImportSourceError(f"The backup has no {name}; it is not a backup of eM Client")
                        continue
                    if item.file_size > MAXIMUM_DATABASE_BYTES:
                        if number >= 3:
                            continue  # calendars, tasks or notes: left out and told (read_backup), the mail and contacts still come
                        raise ImportSourceError(f"{name} in the backup is far too large")
                    with archive.open(item) as source, open(folder / f"{number}.dat", "wb") as target:
                        shutil.copyfileobj(source, target, 1024 * 1024)
                unpacked = 0  # bytes of the stores together: at most MAXIMUM_DATABASE_BYTES, however many stores a backup names
                for number, (account, found) in enumerate(sorted(_store_parts(names, wanted).items())):
                    for part, (_, files) in enumerate(sorted(found.items())):
                        if "mail_index.dat" not in files:
                            continue  # a store without mail (a calendar account's): nothing to read
                        size = sum(names[name].file_size for name in files.values())
                        if len(files) < len(_STORE_FILES) or unpacked + size > MAXIMUM_DATABASE_BYTES:
                            unreadable.add(account)  # mail without its folders (its marks cannot be placed), or too large
                            continue
                        unpacked += size
                        paths = (folder / f"store-{number}-{part}-folders.dat", folder / f"store-{number}-{part}-mail.dat")
                        try:  # each store on its own: a damaged entry leaves out only that account's marks
                            for name, path in zip(_STORE_FILES, paths, strict=True):
                                with archive.open(names[files[name]]) as source, open(path, "wb") as target:
                                    shutil.copyfileobj(source, target, 1024 * 1024)
                        except UNPACK_ERRORS:
                            unreadable.add(account)
                            continue
                        stores.setdefault(account, []).append(paths)
        except UNPACK_ERRORS as error:
            raise ImportSourceError(f"The backup cannot be read: {error}") from None
        yield _Unpacked(folder, stores, frozenset(unreadable))
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _open_database(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True)


def _folders(path: Path) -> tuple[dict[int, str], dict[int, str]]:
    """A store's folders: id -> folder key (its path in the store), and id -> its own name."""
    connection = _open_database(path)
    try:
        listed = [(identifier, path) for identifier, path in connection.execute("SELECT id, path FROM Folders") if isinstance(identifier, int) and isinstance(path, str)]
    finally:
        connection.close()
    return {identifier: folder_key(tuple(path.strip("/").split("/"))) for identifier, path in listed}, {identifier: path.strip("/").split("/")[-1].strip() for identifier, path in listed}


def _store_marks(stores: Sequence[tuple[Path, Path]]) -> tuple[Marks, Tagged]:
    """The marks and tagged messages of one account's stores (one or more), together."""
    marks: Marks = {}
    tagged: list[tuple[str | None, int | None, tuple[str, ...]]] = []
    for folders_path, mail_path in stores:
        folders, _ = _folders(folders_path)
        connection = _open_database(mail_path)
        try:
            found, found_tagged = _marks(connection, folders)
        finally:
            connection.close()
        for key, entries in found.items():
            marks.setdefault(key, []).extend(entries)
        tagged.extend(found_tagged)
    return marks, tuple(tagged)


def read_backup(backup: Path, work: Path, pop3: Mapping[str, str] | None = None) -> BackupData:
    """The marks of the messages and the contacts of Local Folders from a backup (Menu > Backup); work is where it is unpacked for a moment.
    pop3 (pop3_stores): the POP3 accounts whose own store's marks are read too (UR-09); an IMAP or calendar account's store never is."""
    wanted: Mapping[str, str] = pop3 if pop3 is not None else {}
    with _unpacked(backup, work, wanted) as unpacked:
        folder = unpacked.folder
        try:
            folders, names = _folders(folder / "0.dat")
            connection = _open_database(folder / "1.dat")
            try:
                marks, tagged = _marks(connection, folders)
            finally:
                connection.close()
            contacts: tuple[SourceContact, ...] = ()
            if (folder / "2.dat").exists():
                connection = _open_database(folder / "2.dat")
                try:
                    contacts = _contacts(connection)
                finally:
                    connection.close()
        except sqlite3.Error as error:
            raise ImportSourceError(f"The backup's database cannot be read: {error}") from None
        store_marks: dict[str, Marks] = {}
        store_tagged: dict[str, Tagged] = {}
        unread = set(unpacked.unreadable)
        for account, stores in unpacked.stores.items():
            if account in unread:
                continue  # one of its stores could not be read: none of its marks, as the report says
            try:  # each account's stores on their own: a damaged one leaves out only that account's marks, its mail still comes in
                store_marks[account], store_tagged[account] = _store_marks(stores)
            except sqlite3.Error:
                unread.add(account)
        store_problems = tuple(
            f"{wanted[account]}: the read, flagged and replied marks and the tags of its mail could not be read from the backup; its mail itself is not affected" for account in sorted(unread)
        )
        found: dict[str, tuple[SourceItem, ...]] = {}
        problems: list[str] = []
        for kind, words, index_file, data_file, table, component in (
            ("events", "appointments", "3.dat", "4.dat", "EventItems", "VEVENT"), ("tasks", "tasks", "5.dat", "6.dat", "TaskItems", "VTODO"),
        ):
            if not (folder / index_file).exists() or not (folder / data_file).exists():
                if (folder / index_file).exists() != (folder / data_file).exists():
                    problems.append(f"Local Folders' {words} could not be read (part of them is not in the backup, or too large)")
                continue
            try:
                index, data = _open_database(folder / index_file), _open_database(folder / data_file)
                try:
                    found[kind] = _items(index, data, table, names, component)
                finally:
                    index.close()
                    data.close()
            except sqlite3.Error as error:  # each part on its own: the mail's marks and the contacts still come in
                problems.append(f"Local Folders' {words} could not be read: {error}")
        notes = 0
        if (folder / "7.dat").exists():
            try:
                notes = _count(folder / "7.dat", "NoteContent")
            except sqlite3.Error:
                notes = 0  # only counted for the report: nothing is lost
    return BackupData(marks, contacts, tagged, found.get("events", ()), found.get("tasks", ()), notes, tuple(problems), store_marks, store_tagged, store_problems)
