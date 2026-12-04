"""Import from eM Client: accounts with their passwords, rules, contacts and all mail, from its three exports.

The mail goes into Local Folders in batches; a list of the files done (the journal) lets a stopped import continue
where it stopped. A message that was already in Local Folders before the import is not stored twice, and the first
check of an imported account records mail that is already here instead of downloading it again (skip_known_mail)."""

import json
import threading
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from chrono_mail.config import Rule, ServerRole, load_rules, load_tags, new_rule_id, save_rules, save_tags
from chrono_mail.config.model import MAXIMUM_DELETE_AFTER_DAYS
from chrono_mail.core import LOCAL_ACCOUNT_ID, AccountKind, ChronoMailError, ConfigurationError, CollectionKind, FolderRole, MessageFlag, MessageRef, StorageError
from chrono_mail.engine.commands_accounts import AccountAddParameters, account_add
from chrono_mail.engine.commands_calendar import ImportParameters as EventImportParameters, event_import
from chrono_mail.engine.commands_dav import AddDavParameters, SetDavParameters, account_add_dav, dav_set
from chrono_mail.engine.commands_pim import CreateParameters, collection_create
from chrono_mail.engine.commands_tasklist import ImportParameters as TaskImportParameters, task_import
from chrono_mail.pim.ical import parse_events, parse_tasks
from chrono_mail.engine.commands_tags import give_colours
from chrono_mail.engine.commands_addressbook import AddParameters, AddressesParameters, contact_add, contact_addresses
from chrono_mail.engine.commands_signatures import add_texts
from chrono_mail.engine.emclient_source import (
    MAXIMUM_MESSAGE_BYTES,
    BackupData,
    ExportLayout,
    ExportStore,
    MessageFile,
    SourceCategory,
    SettingsExport,
    SourceAccount,
    export_layout,
    layout_files,
    message_keys,
    pop3_stores,
    read_backup,
    read_settings,
    standard_roles,
    store_id,
    store_roots,
)
from chrono_mail.engine.import_common import EVERYTHING, MAXIMUM_REPORTED, PROGRESS_STEP, Journal, contents_fingerprint, fingerprint, fingerprint_of_raw, known_messages, still_here  # EVERYTHING and fingerprint: their names here stay
from chrono_mail.engine.local import ensure_local_folders
from chrono_mail.engine.mailbox import Mailbox, open_mailbox
from chrono_mail.core.words import counted
from chrono_mail.engine.pimaccess import ensure_local_pim, open_pim
from chrono_mail.engine.registry import CommandRegistry, TypedCommand, UsageError, option
from chrono_mail.engine.session import Engine, quiet_command
from chrono_mail.engine.walletlabels import label_account
from chrono_mail.store import clean_tags
from chrono_mail.core.jsontext import load_json

# --- Version ------------------------------------------------------------
__version__ = "commands_emclient.py 4.8.668"

# --- Version history ----------------------------------------------------
# v4.8.668: a POP3 account's three server-copy settings come over as they are, days and deleted together (OR-22, D-373)
# v4.6.630: Templates and signatures is a choice and a part of its own (texts): also without Accounts and Rules; the scan counts them (D-359)
# v4.5.629: the signatures and templates of the settings export into the library, each account's choices from them, and the "Sent from"
#           tick; a name already in the library is skipped and its text left as it is (D-359)
# v4.2.461: a POP3 account's store in the backup gives its mail its read, flagged and replied marks and its tags, wherever the import puts
#           that mail (its own folders, or Local Folders > its name), as Local Folders' mail gets them (UR-09); the scan counts them; mail of
#           such a store already here gets its tags; a store whose marks cannot be read is said once per import
# v4.2.458: the mail export is read by where Local Folders is in it (emclient_source.export_layout): its mail goes into Local Folders with its
#           standard folders on their roles; an IMAP account's store next to it is not imported (its mail comes from the server, D-193); a
#           POP3 account's own store goes into that account's own folders (the account is made with them); any other store into Local Folders
#           under its name; a folder chosen inside Local Folders lands at its place there; the scan says what was found
# v4.2.453: the imported rules are added under engine.rules_lock (D-302)
# v4.2.452: IMAP accounts are made (their mail comes from the server, D-193); calendar accounts become the calendar server of the mail
#           account with their address, else an account of calendars and contacts (a CalDAV and a CardDAV account of one login are one);
#           every account takes eM Client's "include in global operations" as its Send and Receive tick (UR-01, D-059, D-301)
# v4.2.395: the count of the mail goes to the window every 100 messages and at the last of each batch (the owner)
# v4.2.391: the contents fingerprint of the exports is computed once per import run and kept with the run (not again for every batch);
#           a scan that finds newer exports in the same place forgets the run of the older ones
# v4.2.388: the journal belongs to the exports by their contents (names, sizes and times of their files), not by the folder alone: a newer
#           export in the same place is a new import; the scan says which parts an earlier import of these very exports finished; again:
#           start over (the journal is discarded; what is here already is not added twice, what was deleted since comes back)
# v4.2.387: the export's standard folders are known by the language of all its folder names (emclient_source.standard_roles)
# v4.2.385: the journal is written only when the batch was made safe on disk (an error there no longer records the messages as done), and
#           a failed batch forgets the run, so Import again finds the messages it stored as duplicates; a message whose tags could not be
#           given stays imported (not failed) and gets its tags with a later import with Tags (tried once per import, not per batch);
#           the fingerprint, the mail already here, the journal and the check of a copy on disk moved to import_common (shared with the
#           import from a data file); their names here stay as they were
# v3.6.371: the passwords stored again get readable labels in the wallet (B-23, D-275)
# v3.6.350: JSON is read with core.jsontext.load_json: nested without end it is damaged, never a crash
# v2.1.311: every command says what it is doing (doing=): the busy bar names what runs
# v1.9.271: R-19: typed import.emclient-scan, import.emclient
# v1.2.254: The names of the export's standard folders come from one table (emclient_source.STANDARD_FOLDERS), shared with the rules
# v0.5.155: the import is a big job: one "mailbox changed" at the end of each batch instead of a fact per message (D-146)
# v0.5.144: The imported-account flag is set on a fresh read of the settings, one command at a time (change_config)
# v0.5.143: The progress of the mail counts over the whole import (earlier batches and imports included), not per batch
# v0.5.141: import.emclient-passwords: the passwords of accounts that are here already, from the settings export
# v0.5.137: Tags: the categories become tags (colour, what they are for), imported mail gets its categories as tags, and mail imported before gets them too (once)
# v0.5.133: An account the password store refused is reported and made by the next run, the rest goes on; twice as fast: the duplicate check reads the header only, a batch is made safe on disk at once, the export's lists stay in memory between batches; a duplicate counts only when its copy here can be read
# v0.5.132: Initial version: import.emclient-scan and import.emclient


JOURNAL_FILE: str = "import-emclient.log"
_Journal = Journal  # the journal, the fingerprint and the check of a copy on disk are shared by every importer (import_common)
_still_here = still_here
FINISHED: str = "finished:"  # journal phase: a part (PARTS) an import of these exports went through to the end
PARTS: tuple[str, ...] = ("accounts", "rules", "texts", "mail", "contacts", "calendars", "tags")


# --- parameters and results -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ScanParameters:
    settings_file: str | None = field(default=None, metadata=option("The settings export (.xml, exported with passwords)"))
    mail_folder: str | None = field(default=None, metadata=option("The folder of the mail export (.eml files)"))
    backup_file: str | None = field(default=None, metadata=option("The backup (.zip): read, flagged and replied marks and the contacts"))


@dataclass(frozen=True, slots=True)
class ImportParameters:
    settings_file: str | None = field(default=None, metadata=option("The settings export (.xml, exported with passwords)"))
    mail_folder: str | None = field(default=None, metadata=option("The folder of the mail export (.eml files)"))
    backup_file: str | None = field(default=None, metadata=option("The backup (.zip): read, flagged and replied marks and the contacts"))
    accounts: bool = field(default=True, metadata=option("Import the accounts and their passwords (needs the settings export)"))
    rules: bool = field(default=True, metadata=option("Import the rules (needs the settings export)"))
    texts: bool = field(default=True, metadata=option("Import the templates and signatures, and the accounts' choice of them (from the settings export; without it nothing)"))
    mail: bool = field(default=True, metadata=option("Import the mail into Local Folders (needs the mail export)"))
    contacts: bool = field(default=True, metadata=option("Import the contacts (needs the backup)"))
    tags: bool = field(default=True, metadata=option("Import the categories as tags, and the tags of the mail (the settings export and the backup)"))
    calendars: bool = field(default=True, metadata=option("Import the calendars and tasks of Local Folders (needs the backup)"))
    batch: int = field(default=0, metadata=option("Messages per run (0: all); run again to continue"))
    again: bool = field(default=False, metadata=option("Start over: go through everything again (what is here already is not added twice)"))


@dataclass(frozen=True, slots=True)
class StoreFound:
    """A store of another account next to Local Folders in the mail export, and what the import does with it."""

    name: str  # its folder's name
    kind: str  # "imap": not imported (its mail comes from its server); "pop3": into that account's own folders; "pop3-new": the same when the
    #            account is made (Accounts), else as other; "other": into Local Folders > name
    messages: int


@dataclass(frozen=True, slots=True)
class ScanResult:
    accounts: int  # mail accounts that can be imported (POP3 and IMAP)
    accounts_existing: int
    accounts_not_imported: int  # of a kind Chrono Mail cannot make
    passwords_missing: tuple[str, ...]  # accounts whose password cannot be read from the settings file
    rules: int
    rules_not_imported: tuple[str, ...]  # "name: reason"
    folders: int
    messages: int
    messages_done: int  # by an earlier run of this import
    marks: int  # messages with read, flagged and replied marks in the backup
    contacts: int
    tags: int = 0  # categories in the settings export
    tagged: int = 0  # messages with categories in the backup
    finished: tuple[str, ...] = ()  # the parts (PARTS) an earlier import of these very exports went through to the end
    imap: int = 0  # of accounts: IMAP accounts
    calendar_servers: int = 0  # calendar and contacts servers (one per address and login; CalDAV and CardDAV together)
    events: int = 0  # appointments of Local Folders in the backup
    tasks: int = 0
    notes: int = 0  # notes in the backup: Chrono Mail has none, they are not imported
    local_folders: str = ""  # where Local Folders was found in the mail export ("" the chosen folder itself; see layout)
    layout: str = ""  # "stores": Local Folders found, with or without stores next to it; "inside": the chosen folder is inside Local Folders;
    #                    "none": no Local Folders (every folder into Local Folders by its name); "": no mail export chosen
    stores: tuple[StoreFound, ...] = ()  # the other accounts' stores next to Local Folders
    top_folders: tuple[str, ...] = ()  # layout "none": the folders that go into Local Folders (at most MAXIMUM_REPORTED)
    eml_files: int = 0  # every .eml file found, also those of IMAP accounts that are not imported
    without_settings: bool = False  # no settings export: the stores next to Local Folders cannot be told apart from IMAP accounts
    texts: int = 0  # templates and signatures in the settings export (D-359)


@dataclass(frozen=True, slots=True)
class ImportResult:
    accounts_added: int = 0
    accounts_existing: int = 0
    accounts_without_password: tuple[str, ...] = ()
    rules_added: int = 0
    rules_existing: int = 0
    rules_not_imported: tuple[str, ...] = ()
    contacts_added: int = 0
    contacts_existing: int = 0
    messages_imported: int = 0
    messages_duplicate: int = 0
    messages_failed: tuple[str, ...] = ()
    messages_left: int = 0
    tags_added: int = 0
    messages_tagged: int = 0
    notes: tuple[str, ...] = ()
    calendars_given: int = 0  # calendar servers given to the mail account of their address (no account of their own)
    events_added: int = 0
    events_existing: int = 0
    tasks_added: int = 0
    tasks_existing: int = 0
    texts_added: int = 0  # signatures and templates added to the library (D-359)
    texts_existing: int = 0  # their name was in the library already: that text was left as it is
    texts_given: int = 0  # choices of an account (a template or signature for new mail, replies or forwards) set from them
    sent_from_line: bool = False  # the export had 'Attach "Sent from eM Client"' on: the window ticks its own "Sent from Chrono Mail"


def _path(text: str | None, what: str) -> Path | None:
    if text is None or not text.strip():
        return None
    path = Path(text.strip()).expanduser()
    if not path.exists():
        raise UsageError(f"The {what} does not exist")
    return path


KINDS: dict[str, AccountKind] = {"pop3": AccountKind.POP3, "imap": AccountKind.IMAP}


def _same_account(engine: Engine, source: SourceAccount) -> str | None:
    """The id of the Chrono Mail account for the same mailbox (D-081: the same login, server and protocol)."""
    kind = KINDS.get(source.kind)
    for settings in engine.config().accounts:
        account = settings.account
        if account.kind is kind and account.incoming.username.lower() == source.incoming.username.lower() and account.incoming.host.lower() == source.incoming.host.lower():
            return account.account_id
    return None


def _calendar_servers(export: SettingsExport) -> dict[tuple[str, str], list[SourceAccount]]:
    """The calendar accounts of the export by server address and login: eM Client's CalDAV and CardDAV accounts of one login are one here (D-185)."""
    servers: dict[tuple[str, str], list[SourceAccount]] = {}
    for source in export.accounts:
        if source.kind == "dav":
            servers.setdefault((source.dav_url.strip().rstrip("/").lower(), source.incoming.username.lower()), []).append(source)
    return servers


def _same_calendar_server(engine: Engine, url: str, username: str) -> str | None:
    """The account here that already keeps this calendar server with this login."""
    for settings in engine.config().accounts:
        login = settings.dav_username or settings.account.incoming.username
        if settings.dav_url.strip().rstrip("/").lower() == url and login.lower() == username:
            return settings.account.account_id
    return None


def _store_kind(account: SourceAccount | None, server: bool = False) -> str:
    """What the import does with a store of this account (server: its mail is an IMAP account's, ExportLayout.from_server): see StoreFound.kind."""
    if server:
        return "imap"
    return account.kind if account is not None and account.kind in KINDS else "other"


def _scan_kind(engine: Engine, layout: ExportLayout, store: ExportStore, journal: _Journal | None) -> str:
    """StoreFound.kind of a store: a POP3 account's goes into its own folders only when its account here keeps its own (or is made so), and
    the import of these exports did not already decide otherwise (_decided_own)."""
    account = store.account
    kind = _store_kind(account, layout.from_server(store.path))
    if kind != "pop3" or account is None:
        return kind
    if journal is not None and OWN + account.uid in journal.values:
        decided = journal.values[OWN + account.uid]
        return "pop3" if decided and decided in _own_accounts(engine, layout).values() else "other"  # as _decided_own: a gone account, Local Folders
    here = _same_account(engine, account)
    if here is None:
        return "other" if journal is not None and "settings" in journal.phases else "pop3-new"  # the accounts are done: none is made any more
    return "pop3" if engine.config().find(here).storage == "own" else "other"


def _from_server(layout: ExportLayout, item: MessageFile, asked: dict[tuple[str, ...], bool] | None = None) -> bool:
    """A message of an IMAP account's store (next to Local Folders or anywhere outside it): never imported, its mail comes from its server (D-193).
    asked: the answers so far, per folder (a folder outside the stores may list the folders next to it: once, not once per message)."""
    if asked is None:
        return layout.from_server(item.folder)
    if item.folder not in asked:
        asked[item.folder] = layout.from_server(item.folder)
    return asked[item.folder]


@dataclass(frozen=True, slots=True)
class _Place:
    """Where a message of the export goes."""

    account: str  # the account whose mailbox takes it (LOCAL_ACCOUNT_ID: Local Folders)
    root: tuple[str, ...] | None  # the store whose standard folders apply to its first folder (store_roots' key); None: its names as they are
    folder: tuple[str, ...]  # its folder below that mailbox, before the standard folders are applied
    marks_from: str | None  # the backup's store with its read, flagged and replied marks and its tags: "" Local Folders, else the store_id
    #                         of the POP3 account whose own store it is (UR-09); None: none
    marks_folder: tuple[str, ...] = ()  # its folder in that store


def _place(layout: ExportLayout, item: MessageFile, own: dict[str, str]) -> _Place:
    """Local Folders' mail into Local Folders, a POP3 account's own store into that account (own: uid -> its account here that keeps its own
    folders), any other store and anything else outside Local Folders into Local Folders by its own names."""
    store = layout.store_of(item.folder)
    if store is not None:
        rest = item.folder[len(store.path):]
        pop3 = store.account is not None and store.account.kind == "pop3"
        marks_from = (store_id(store.account.uid) or None) if pop3 and store.account is not None else None  # its marks wherever its mail goes (UR-09); no id: none
        account = own.get(store.account.uid) if pop3 and store.account is not None else None
        if account is not None:
            return _Place(account, store.path, rest, marks_from, rest)
        return _Place(LOCAL_ACCOUNT_ID, None, (store.path[-1] if store.path else layout.base.name, *rest), marks_from, rest)
    local = layout.local
    if local is None:
        return _Place(LOCAL_ACCOUNT_ID, (), item.folder, "", item.folder)  # no Local Folders found: the chosen folder is taken as it, as before
    if item.folder[: len(local)] == local:
        folder = layout.inside + item.folder[len(local):]
        return _Place(LOCAL_ACCOUNT_ID, local, folder, "", folder)
    return _Place(LOCAL_ACCOUNT_ID, None, item.folder, None)  # above or beside Local Folders, in no store: by its own names


def _own_accounts(engine: Engine, layout: ExportLayout) -> dict[str, str]:
    """POP3 accounts of the export with a store of their own whose account here keeps its own folders: uid -> account id."""
    found: dict[str, str] = {}
    for store in layout.stores:
        if store.account is None or store.account.kind != "pop3":
            continue
        account_id = _same_account(engine, store.account)
        if account_id is not None and engine.config().find(account_id).storage == "own":
            found[store.account.uid] = account_id
    return found


STORES_TOLD: str = "stores-told"  # journal value: the POP3 stores whose marks could not be read were said in this import
OWN: str = "own:"  # journal value per POP3 store: the account id its mail goes into, "" for Local Folders; decided once for these exports


def _decided_own(engine: Engine, layout: ExportLayout, journal: _Journal) -> dict[str, str]:
    """Which POP3 stores go into their own account: decided by the first batch that imports mail and kept in the journal, so a resumed
    import (after a failed batch or a restart) never splits a store between two places."""
    found = _own_accounts(engine, layout)
    own: dict[str, str] = {}
    for store in layout.stores:
        if store.account is None or store.account.kind != "pop3":
            continue
        uid = store.account.uid
        decided = _store_target(found, journal, uid)
        if OWN + uid not in journal.values:
            journal.remember(OWN + uid, decided)
        if decided:
            own[uid] = decided
    return own


def _store_target(found: dict[str, str], journal: _Journal, uid: str) -> str:
    """Where a POP3 store's mail goes (found: _own_accounts): the account id, or "" for Local Folders > its name; as the journal decided it
    for these exports, else as it would be decided now."""
    if OWN + uid in journal.values:
        decided = journal.values[OWN + uid]
        return decided if not decided or decided in found.values() else ""  # that account is gone or keeps its mail in Local Folders now
    return found.get(uid, "")


def _cached_layout(engine: Engine, settings_path: Path | None, mail_path: Path | None, backup_path: Path | None) -> ExportLayout | None:
    """The layout of the import that runs for these exports (its next batches), if any."""
    places = _places(engine, settings_path, mail_path, backup_path)
    with _RUN_LOCK:
        return _RUN[0].layout if _RUN and _RUN[0].places == places else None


def _layout(mail_path: Path | None, export: SettingsExport) -> ExportLayout | None:
    return export_layout(mail_path, export.accounts) if mail_path is not None else None


def _pop3_in(layout: ExportLayout | None) -> dict[str, str]:
    """The POP3 accounts whose own store is in the mail export: only their stores' marks are read from the backup (pop3_stores)."""
    return pop3_stores([store.account for store in layout.stores if store.account is not None]) if layout is not None else {}


def scan(engine: Engine, parameters: ScanParameters) -> ScanResult:
    """What an import of these exports would do; changes nothing."""
    settings_path = _path(parameters.settings_file, "settings export")
    mail_path = _path(parameters.mail_folder, "mail export folder")
    backup_path = _path(parameters.backup_file, "backup")
    if settings_path is None and mail_path is None and backup_path is None:
        raise UsageError("Choose at least one export to import from")
    export = read_settings(settings_path) if settings_path is not None else SettingsExport((), (), False)
    mail = [account for account in export.accounts if account.kind in KINDS]
    existing = sum(1 for account in mail if _same_account(engine, account) is not None)
    missing = tuple(account.email_address for account in mail if account.incoming.password is None and _same_account(engine, account) is None)
    servers = _calendar_servers(export)
    not_imported = tuple(f"{rule.name}: {rule.problem}" for rule in export.rules if rule.problem is not None)
    folders: set[tuple[str, ...]] = set()
    messages = done = 0
    source = _journal_source(settings_path, mail_path, backup_path)
    places = _places(engine, settings_path, mail_path, backup_path)
    with _RUN_LOCK:
        if _RUN and _RUN[0].places == places and _RUN[0].key[1] != source:  # newer exports in the same place: the run of the older ones is gone
            _RUN.clear()
    journal = _Journal(engine.directories.data_directory / JOURNAL_FILE, source) if _journal_matches(engine, source) else None
    layout = _layout(mail_path, export)
    in_stores: dict[tuple[str, ...], int] = {}
    eml_files = 0
    if layout is not None:
        in_stores = {store.path: 0 for store in layout.stores}
        asked: dict[tuple[str, ...], bool] = {}
        for item in layout_files(layout):
            eml_files += 1
            store = layout.store_of(item.folder)
            if store is not None:
                in_stores[store.path] += 1
            if _from_server(layout, item, asked):
                continue
            messages += 1
            folders.add(item.folder)
            if journal is not None and item.relative in journal.done:
                done += 1
    stores = tuple(
        StoreFound(store.path[-1] if store.path else layout.base.name, _scan_kind(engine, layout, store, journal), in_stores[store.path]) for store in layout.stores
    ) if layout is not None else ()
    shape = "" if layout is None else "none" if layout.local is None else "inside" if layout.inside else "stores"
    top = tuple(dict.fromkeys(name for name in (folder[0] for folder in sorted(folders) if folder)))[:MAXIMUM_REPORTED] if shape == "none" else ()
    backup = read_backup(backup_path, engine.directories.data_directory, _pop3_in(layout)) if backup_path is not None else BackupData()
    return ScanResult(
        len(mail), existing, len(export.accounts) - len(mail) - sum(len(found) for found in servers.values()), missing, len(export.rules) - len(not_imported), not_imported,
        len(folders), messages, done, backup.counted_marks(), len(backup.contacts), len(export.categories), len(backup.all_tagged()),
        tuple(part for part in PARTS if journal is not None and FINISHED + part in journal.phases),
        sum(1 for account in mail if account.kind == "imap"), len(servers), len(backup.events), len(backup.tasks), backup.notes,
        "/".join(layout.local) if layout is not None and layout.local is not None else "", shape, stores, top, eml_files, settings_path is None,
        len(export.texts),
    )


def _journal_source(settings_path: Path | None, mail_path: Path | None, backup_path: Path | None) -> str:
    """What the journal belongs to: these exports as they are now (a newer export written into the same place is another source)."""
    return "exports:" + contents_fingerprint((settings_path, mail_path, backup_path))


def _places(engine: Engine, settings_path: Path | None, mail_path: Path | None, backup_path: Path | None) -> tuple[str, ...]:
    """Where the exports are (not what they hold): finds the run of an import of these places."""
    return (str(engine.directories.data_directory), *(str(path.resolve()) if path is not None else "" for path in (settings_path, mail_path, backup_path)))


def _source_of_run(engine: Engine, settings_path: Path | None, mail_path: Path | None, backup_path: Path | None) -> str:
    """The contents fingerprint of the exports, computed once per import run: the batches after the first reuse it."""
    places = _places(engine, settings_path, mail_path, backup_path)
    with _RUN_LOCK:
        if _RUN and _RUN[0].places == places:
            return _RUN[0].key[1]
    return _journal_source(settings_path, mail_path, backup_path)


def _journal_matches(engine: Engine, source: str) -> bool:
    """Is there a journal of an earlier import of these exports? (Only then is it opened, so a scan never starts a new one.)"""
    try:
        first = (engine.directories.data_directory / JOURNAL_FILE).read_text("utf-8").split("\n", 1)[0]
        return bool(load_json(first) == ["source", source])
    except (OSError, UnicodeDecodeError, ValueError):
        return False


# --- the import -----------------------------------------------------------------------------------


def _server_copies(account: SourceAccount) -> tuple[bool, bool, int, bool]:
    """Its three tick boxes as they are (D-373, OR-22): leave a copy, remove after the days (with the days), remove when deleted."""
    days = min(account.delete_after_days, MAXIMUM_DELETE_AFTER_DAYS) if account.delete_after_days > 0 else 30
    return account.leave_on_server, account.leave_on_server and account.delete_after_days > 0, days, account.leave_on_server and account.remove_when_deleted


def _import_accounts(
    engine: Engine, export: SettingsExport, add: bool, notes: list[str], own_stores: frozenset[str] = frozenset(),
) -> tuple[dict[str, str], int, int, list[str], int]:
    """Make the accounts that are not here yet: POP3 (their mail in Local Folders, or in folders of their own when the mail export has a store
    of theirs: own_stores, their uids), IMAP (their mail comes from the server, D-193), then the calendar servers (UR-01). Returns uid ->
    account id, added, existing, without password, calendar servers given to a mail account."""
    found: dict[str, str] = {}
    added = existing = 0
    without_password: list[str] = []
    for source in export.accounts:
        if source.kind == "dav":
            continue  # after the mail accounts: one may be the mail account it belongs to
        if source.kind not in KINDS:
            notes.append(f"{source.email_address or source.name}: a {source.kind.upper() or 'kind of'} account cannot be made in Chrono Mail")
            continue
        same = _same_account(engine, source)
        if same is not None:
            found[source.uid] = same
            existing += 1
            continue
        if not add:
            continue
        email = source.email_address or (source.incoming.username if "@" in source.incoming.username else "")
        pop3 = source.kind == "pop3"
        leave, after_days, days, when_deleted = _server_copies(source) if pop3 else (True, False, 30, False)
        incoming, outgoing = source.incoming, source.outgoing
        different_login = outgoing.username and outgoing.username != incoming.username
        try:
            result = account_add(
                engine,
                AccountAddParameters(
                    display_name=source.person_name or source.name, email_address=email, username=incoming.username,
                    password=incoming.password or "", incoming_host=incoming.host, outgoing_host=outgoing.host,
                    incoming_port=incoming.port or (110 if pop3 else 143), incoming_security=incoming.security, outgoing_port=outgoing.port or 25,
                    outgoing_security=outgoing.security, outgoing_username=outgoing.username if different_login else None,
                    outgoing_password=outgoing.password if outgoing.password != incoming.password else None,
                    leave_on_server=leave, remove_after_days=after_days, delete_days=days, remove_when_deleted=when_deleted,
                    kind="pop3" if pop3 else "imap", storage="local" if pop3 and source.uid not in own_stores else "own",
                ),
            )
        except ChronoMailError as error:
            notes.append(f"{email or source.name}: the account was not made (Import again makes it): {error}")
            continue
        account_id = result.account_id
        included = source.included
        engine.change_config(lambda config: config.with_account(replace(config.find(account_id), skip_known_mail=pop3, in_send_receive=included)))
        found[source.uid] = result.account_id
        added += 1
        if incoming.password is None or outgoing.password is None:
            without_password.append(email)
    calendars_added, calendars_existing, given = _import_calendar_servers(engine, export, found, add, notes, without_password)
    return found, added + calendars_added, existing + calendars_existing, without_password, given


def _import_calendar_servers(
    engine: Engine, export: SettingsExport, found: dict[str, str], add: bool, notes: list[str], without_password: list[str],
) -> tuple[int, int, int]:
    """Each calendar server of the export (D-301): given to the mail account with its address that has none, as Add an account's For does;
    else an account of calendars and contacts of its own. Nothing is asked of the server: the first fill after the import reaches it (D-300).
    Returns accounts added, existing, and servers given to a mail account."""
    added = existing = given = 0
    for (url, username), sources in _calendar_servers(export).items():
        first = sources[0]
        here = _same_calendar_server(engine, url, username)
        if here is not None:
            for source in sources:
                found[source.uid] = here
            existing += 1
            continue
        if not add:
            continue
        address = first.email_address.lower()
        config = engine.config()
        mail = next((
            settings for settings in config.accounts
            if settings.account.kind in (AccountKind.POP3, AccountKind.IMAP) and not settings.dav_url and settings.account.email_address.lower() == address
        ), None) if address else None
        password = first.incoming.password
        try:
            if mail is not None:
                account_id = mail.account.account_id
                dav_set(engine, SetDavParameters(account_id, first.dav_url.strip(), first.incoming.username, password))
            else:
                made = account_add_dav(engine, AddDavParameters(
                    first.dav_url.strip(), first.incoming.username, password or "", account_name=first.name, unchecked=True,
                ))
                account_id = made.account_id
                included = all(source.included for source in sources)
                engine.change_config(lambda fresh: fresh.with_account(replace(fresh.find(account_id), in_send_receive=included)))
        except ChronoMailError as error:
            notes.append(f"{first.email_address or first.name}: the calendars and contacts were not added (Import again adds them): {error}")
            continue
        for source in sources:
            found[source.uid] = account_id
        if mail is not None:
            given += 1
        else:
            added += 1
        if password is None:
            without_password.append(first.email_address or first.name)
    return added, existing, given


def _same_rule(first: Rule, second: Rule) -> bool:
    return (first.name, first.conditions, first.actions, first.match, first.accounts) == (second.name, second.conditions, second.actions, second.match, second.accounts)


_CHOICE: dict[tuple[str, str], str] = {
    ("signature", "new"): "signature_new", ("signature", "reply"): "signature_reply", ("signature", "forward"): "signature_forward",
    ("template", "new"): "template_new", ("template", "reply"): "template_reply", ("template", "forward"): "template_forward",
}


def _import_texts(engine: Engine, export: SettingsExport, notes: list[str]) -> tuple[int, int, int]:
    """The signatures and templates into the library, and each mail account here of an address they are used for gets them as its
    choice for new mail, replies or forwards (D-359). A choice the account already has stays; a name already in the library is
    skipped and its text left as it is, the account then gets that text. Added, already there, choices set."""
    notes.extend(export.texts_not_imported)
    if not export.texts:
        return 0, 0, 0
    try:
        found = add_texts(engine, [(text.name, text.html) for text in export.texts])
    except ConfigurationError as error:
        notes.append(f"Templates and signatures: {error}")
        return 0, 0, 0
    notes.extend(found.problems)
    wanted: dict[str, dict[str, str]] = {}  # address, folded -> field of AccountTexts -> text id
    below: dict[str, bool] = {}  # address, folded -> the signature's place, from a reply or forward use (where it matters), else a new one
    shown: dict[str, str] = {}  # address, folded -> as written
    for text in export.texts:
        item_id = found.ids.get(" ".join(text.name.split()).casefold())
        if item_id is None:
            continue
        for use in text.uses:
            address = use.address.casefold()
            shown.setdefault(address, use.address)
            wanted.setdefault(address, {}).setdefault(_CHOICE[(text.kind, use.use)], item_id)
            if text.kind == "signature" and (use.use != "new" or address not in below):
                below[address] = use.below
    given = 0
    kept: list[str] = []
    missing: list[str] = []
    for address, choices in wanted.items():
        accounts = [
            settings for settings in engine.config().accounts
            if settings.account.kind in (AccountKind.POP3, AccountKind.IMAP) and settings.account.email_address.casefold() == address
        ]
        if not accounts:
            missing.append(shown[address])
            continue
        for settings in accounts:
            current = asdict(settings.texts)
            changed: dict[str, str] = {}
            for name, item_id in choices.items():
                if not current[name]:
                    changed[name] = item_id
                elif current[name] != item_id:
                    kept.append(shown[address])
            old = settings.texts
            texts = replace(
                old, template_new=changed.get("template_new", old.template_new), template_reply=changed.get("template_reply", old.template_reply),
                template_forward=changed.get("template_forward", old.template_forward), signature_new=changed.get("signature_new", old.signature_new),
                signature_reply=changed.get("signature_reply", old.signature_reply), signature_forward=changed.get("signature_forward", old.signature_forward),
            )
            given += len(changed)
            if address in below and any(name.startswith("signature") for name in changed):
                texts = replace(texts, signature_below=below[address])
            if texts != settings.texts:
                engine.change_config(lambda config, chosen=settings.account.account_id, new=texts: config.with_account(replace(config.find(chosen), texts=new)))
    if kept:
        notes.append(f"These accounts keep the templates and signatures already chosen for them: {', '.join(dict.fromkeys(kept))}")
    if missing:
        notes.append(f"Templates and signatures are in Settings > Templates and Signatures; no account here has the address {', '.join(missing)}, so they are not chosen for it")
    return found.added, found.existing, given


def _import_rules(engine: Engine, export: SettingsExport, accounts: dict[str, str], notes: list[str]) -> tuple[int, int, list[str]]:
    with engine.rules_lock:  # one read-change-save at a time: a folder rename may move rules meanwhile (D-302)
        rules = load_rules(engine.directories.rules_file)
        added = existing = 0
        not_imported: list[str] = []
        for source in export.rules:
            if source.problem is not None:
                not_imported.append(f"{source.name}: {source.problem}")
                continue
            for_accounts: tuple[str, ...] = ()
            if source.account_uid is not None:
                account = accounts.get(source.account_uid)
                if account is None:
                    not_imported.append(f"{source.name}: its account was not imported")
                    continue
                for_accounts = (account,)
            try:
                rule = Rule(new_rule_id(), source.name, source.conditions, source.actions, source.match, source.enabled, for_accounts)
                if any(_same_rule(rule, known) for known in rules.rules):
                    existing += 1
                    continue
                rules = rules.with_rule(rule)
            except ChronoMailError as error:
                not_imported.append(f"{source.name}: {error}")
                continue
            added += 1
            if source.left_out:
                notes.append(f"Rule {source.name}: not imported: {', '.join(source.left_out)}")
        save_rules(engine.directories.rules_file, rules)
    return added, existing, not_imported


def _import_categories(engine: Engine, categories: tuple[SourceCategory, ...], names_in_mail: tuple[str, ...]) -> int:
    """The categories become tags with their colour and what they are for; a tag of the same name keeps what it has.
    Names the mail carries that are no category get the default colour. Returns how many tags were made."""
    try:
        tags = load_tags(engine.directories.tags_file)
        made = 0
        for category in categories:
            if tags.entry(category.name) is not None:
                continue
            tags = tags.with_colour(category.name, category.colour).with_details(category.name, "", category.kinds)
            made += 1
        save_tags(engine.directories.tags_file, tags)
    except ChronoMailError as error:
        raise UsageError(f"The categories could not be made into tags: {error}") from None
    before = len(load_tags(engine.directories.tags_file).entries)
    give_colours(engine, names_in_mail)
    return made + len(load_tags(engine.directories.tags_file).entries) - before


def _tag_present_mail(engine: Engine, backup: BackupData, journal: _Journal | None = None, layout: ExportLayout | None = None) -> tuple[int, int]:
    """Mail imported before tags existed (or by an earlier run) gets the categories it had: found by its Message-ID in Local Folders, and a
    POP3 store's in the mailbox its mail goes to (_store_target, as the mail import decides it). Returns (tagged, not found)."""
    ensure_local_folders(engine)
    waiting: dict[str, list[tuple[str | None, int | None, tuple[str, ...]]]] = {LOCAL_ACCOUNT_ID: list(backup.tagged)}
    missing = 0
    if layout is not None and journal is not None:
        found_own = _own_accounts(engine, layout)
        targets = {store_id(store.account.uid): store.account.uid for store in layout.stores if store.account is not None and store.account.kind == "pop3"}
        for key, uid in targets.items():  # once per account, also when two folders of the export are its store (its name and its address)
            found = backup.store_tagged.get(key, ())
            if found:
                waiting.setdefault(_store_target(found_own, journal, uid) or LOCAL_ACCOUNT_ID, []).extend(found)
    tagged = 0
    for account, entries in waiting.items():
        if not entries:
            continue
        found_tagged, found_missing = _tag_in(engine, account, entries)
        tagged += found_tagged
        missing += found_missing
    return tagged, missing


def _tag_in(engine: Engine, account: str, entries: Sequence[tuple[str | None, int | None, tuple[str, ...]]]) -> tuple[int, int]:
    """The tagged messages found in one account's mailbox by their Message-ID get their tags. Returns (tagged, not found)."""
    tagged = missing = 0
    with open_mailbox(engine, account) as mailbox:
        known = known_messages(mailbox)
        for message_id, _, tags in entries:
            found_id = known.get(f"id:{message_id}") if message_id else None
            if found_id is None:
                missing += 1
                continue
            current = mailbox.tags_of(found_id)
            wanted = clean_tags([*current, *tags])
            if wanted != current:
                row = mailbox.index.get(found_id)
                if row is None:
                    missing += 1
                    continue
                mailbox.set_tags(MessageRef(mailbox.store.account_id, row.folder, found_id), wanted)
            tagged += 1
    return tagged, missing


def _add_tags(mailbox: Mailbox, found_id: str, tags: Sequence[str]) -> bool:
    """A message here gets these tags besides its own; True when that changed its tags."""
    current = mailbox.tags_of(found_id)
    wanted = clean_tags([*current, *tags])
    row = mailbox.index.get(found_id)
    if wanted == current or row is None:
        return False
    mailbox.set_tags(MessageRef(mailbox.store.account_id, row.folder, found_id), wanted)
    return True


def _local_collection(engine: Engine, kind: CollectionKind, name: str, made: dict[tuple[CollectionKind, str], str]) -> str | None:
    """Local Folders' calendar or task list of that name, made once when there is none; no name: its first one."""
    key = (kind, name.casefold())
    if key in made:
        return made[key]
    with open_pim(engine, LOCAL_ACCOUNT_ID) as store:
        present = [info for info in store.collections(kind) if not info.read_only]
    found = next((info.collection_id for info in present if name and info.name.casefold() == name.casefold()), None)
    if found is None and not name:
        found = present[0].collection_id if present else None
    if found is None:
        found = collection_create(engine, CreateParameters(kind="events" if kind is CollectionKind.EVENTS else "tasks", name=name or "Calendar")).collection
    made[key] = found
    return found


def _import_local_items(engine: Engine, backup: BackupData, notes: list[str]) -> tuple[int, int, int, int]:
    """Local Folders' appointments and tasks of the backup into Chrono Mail's Local Folders, each in a calendar or task list of its own name,
    as they are; one whose UID is there already is left (UR-01). Returns events added and existing, tasks added and existing."""
    ensure_local_pim(engine)
    notes.extend(backup.problems)  # a part of the backup that could not be read: the rest comes in
    made: dict[tuple[CollectionKind, str], str] = {}
    counts = [0, 0, 0, 0]
    for kind, items, offset in ((CollectionKind.EVENTS, backup.events, 0), (CollectionKind.TASKS, backup.tasks, 2)):
        for item in items:
            uids = [series.master.uid for series in parse_events(item.ical)] if kind is CollectionKind.EVENTS else [task.uid for task in parse_tasks(item.ical)]
            if not uids:
                notes.append(f"{item.folder or 'Local Folders'}: {'an appointment' if kind is CollectionKind.EVENTS else 'a task'} that could not be read was left out")
                continue
            try:
                collection = _local_collection(engine, kind, item.folder, made)
                if collection is None:
                    continue
                with open_pim(engine, LOCAL_ACCOUNT_ID) as store:
                    if all(uid and store.index.find_uid(collection, uid) is not None for uid in uids):
                        counts[offset + 1] += 1
                        continue
                if kind is CollectionKind.EVENTS:
                    event_import(engine, EventImportParameters(collection, item.ical))
                else:
                    task_import(engine, TaskImportParameters(collection, item.ical))
            except ChronoMailError as error:
                notes.append(f"{item.folder or 'Local Folders'}: an item was not imported: {error}")
                continue
            counts[offset] += 1
    if backup.notes:
        notes.append(f"Notes: {counted(backup.notes, 'note')} not imported (Chrono Mail has no notes)")
    return counts[0], counts[1], counts[2], counts[3]


def _import_contacts(engine: Engine, backup: BackupData, notes: list[str]) -> tuple[int, int]:
    ensure_local_pim(engine)
    with open_pim(engine, LOCAL_ACCOUNT_ID) as store:
        books = store.collections(CollectionKind.CONTACTS)
    if not books:
        notes.append("Contacts: Local Folders has no address book")
        return 0, 0
    known = {item.address for item in contact_addresses(engine, AddressesParameters())}
    added = existing = 0
    for source in backup.contacts:
        emails = tuple(email.lower() for email in source.emails)
        if any(email in known for email in emails):
            existing += 1
            continue
        try:
            contact_add(
                engine,
                AddParameters(
                    collection=books[0].collection_id, name=source.name or None, given=source.given or None, additional=source.additional or None,
                    family=source.family or None, nickname=(source.nickname,) if source.nickname else (), email=source.emails, phone=source.phones,
                    organization=source.organization or None, department=source.department or None, title=source.title or None,
                    note=source.note or None, birthday=source.birthday or None,
                ),
            )
        except ChronoMailError as error:
            notes.append(f"A contact was not imported: {error}")
            continue
        known.update(emails)
        added += 1
    return added, existing


class _Folders:
    """Where a folder of the export goes in a mailbox: the standard folders of its store onto their roles, the rest by name."""

    def __init__(self, mailbox: Mailbox, names: Sequence[str]) -> None:
        self.mailbox = mailbox
        self.made: set[tuple[str, ...]] = set()
        tops = list(dict.fromkeys(name.strip() for name in names))  # the store's top folders, once each, in order: one language for all
        self.roles: dict[str, FolderRole] = {tops[index]: role for index, role in standard_roles(tops).items()}

    def target(self, folder: tuple[str, ...], standard: bool = True) -> tuple[str, ...]:
        """standard: the first folder may be one of the store's standard folders (else its name is kept as it is)."""
        if not folder:
            path = self.mailbox.role_folder(FolderRole.INBOX)
        else:
            role = self.roles.get(folder[0].strip()) if standard else None
            base = (folder[0].strip(),)
            if role is not None:
                try:
                    base = self.mailbox.role_folder(role)
                except StorageError:
                    pass  # no folder with that role (Archive): a folder of its own name
            path = base + tuple(part.strip() for part in folder[1:])
        if path not in self.made:
            self.mailbox.ensure_folder(path)
            self.made.add(path)
        return path


@dataclass
class _Run:
    """What one import keeps between its batches, so that each batch does not read the export, the backup and the
    mail that is already here again: the files of the export, the marks of the backup (each used once) and the
    fingerprints of the mail that was here before the import."""

    key: tuple[str, ...]
    files: list[MessageFile]  # not those of IMAP accounts' stores: their mail comes from the server
    backup: BackupData | None
    places: tuple[str, ...] = ()  # where the exports are (_places): the batches find this run, and its fingerprint (key[1]), by them
    known: dict[str, dict[str, str]] = field(default_factory=dict)  # per account whose mailbox takes mail: fingerprint -> store id
    layout: ExportLayout | None = None
    own: dict[str, str] | None = None  # _own_accounts, decided once per import: a store never split between two places by a later batch
    with_tags: bool = True  # Tags is chosen: imported mail gets its categories as tags
    tags_given: bool = False  # the tags waiting from earlier imports were tried by this import (once per import, not per batch)


_RUN: list[_Run] = []  # the one import that runs (at most one entry)
_RUN_LOCK = threading.Lock()


def _file_key(path: Path | None) -> str:
    if path is None:
        return ""
    status = path.stat()
    return f"{path.resolve()}|{status.st_size}|{status.st_mtime_ns}"


def _run_for(engine: Engine, layout: ExportLayout, backup_path: Path | None, journal_source: str, places: tuple[str, ...] = (), pop3: dict[str, str] | None = None) -> _Run:
    key = (str(engine.directories.data_directory), journal_source, str(layout.base.resolve()), _file_key(backup_path))
    with _RUN_LOCK:
        if _RUN and _RUN[0].key == key:
            return _RUN[0]
        asked: dict[tuple[str, ...], bool] = {}
        files = [item for item in layout_files(layout) if not _from_server(layout, item, asked)]
        backup = read_backup(backup_path, engine.directories.data_directory, pop3) if backup_path is not None else None
        run = _Run(key, files, backup, places, layout=layout)
        _RUN[:] = [run]
        return run


def _finished_run() -> None:
    with _RUN_LOCK:
        _RUN.clear()


UNTAGGED: str = "untagged:"  # journal value: a message imported whose tags could not be given; a later run with Tags gives them


def _give_waiting_tags(engine: Engine, journal: _Journal) -> tuple[int, int]:
    """Messages imported whose tags could not be given then get them now (once), in the mailbox they went to (a record without one is
    Local Folders', as before 4.2.461). Returns (given, still waiting)."""
    waiting: dict[str, list[tuple[str, str, list[str]]]] = {}
    failed = 0
    for key, value in journal.values.items():
        if not key.startswith(UNTAGGED) or not value:
            continue
        try:
            found = load_json(value)
        except ChronoMailError:
            found = None
        if isinstance(found, list) and len(found) in (2, 3) and isinstance(found[0], str) and isinstance(found[1], list):
            account = found[2] if len(found) == 3 and isinstance(found[2], str) and found[2] else LOCAL_ACCOUNT_ID
            waiting.setdefault(account, []).append((key, found[0], [str(tag) for tag in found[1]]))
        else:
            journal.remember(key, "")  # not a record this program wrote: nothing to give
    if not waiting:
        return 0, 0
    given = 0
    present = {LOCAL_ACCOUNT_ID, *(settings.account.account_id for settings in engine.config().accounts)}  # Local Folders is never gone (D-255)
    for account, entries in waiting.items():
        if account not in present:
            for key, _, _ in entries:
                journal.remember(key, "")  # that account is gone, with its mail
            continue
        with open_mailbox(engine, account) as mailbox:
            for key, found_id, tags in entries:
                try:
                    if mailbox.index.get(found_id) is not None:  # deleted since: nothing to give
                        _add_tags(mailbox, found_id, tags)
                        given += 1
                except Exception:  # noqa: BLE001 - tried again by the next import
                    failed += 1
                    continue
                journal.remember(key, "")
    return given, failed


def _import_mail(engine: Engine, run: _Run, journal: _Journal, batch: int) -> tuple[int, int, list[str], int, int, int]:
    """Up to batch messages (0: all) that are not done yet. Returns imported, duplicates, failures, how many are left and how many messages
    are imported whose tags could not be given (they get them with a later run). Each mailbox's part is made safe on disk at its end, and
    the batch is only then written in the journal as done."""
    ensure_local_folders(engine)
    layout = run.layout
    if layout is None:
        raise UsageError("The mail export folder was not read")  # a run of the mail is always made with its layout
    files = [item for item in run.files if item.relative not in journal.done]
    imported = duplicates = 0
    failed: list[str] = []
    outcomes: list[tuple[str, str]] = []
    untagged: list[tuple[str, str]] = []
    tagged_here = 0
    work = files if batch <= 0 else files[:batch]
    done_before = len(run.files) - len(files)  # by earlier batches and earlier imports: the count runs on over the whole import
    if run.own is None:
        run.own = _decided_own(engine, layout, journal)
    own = run.own
    places = [(item, _place(layout, item, own)) for item in work]
    roots = store_roots(layout)
    number = 0
    for account in dict.fromkeys(place.account for _, place in places):  # one mailbox at a time, in the export's order within it
        with open_mailbox(engine, account) as mailbox, mailbox.store.written_together():
            if account not in run.known:
                run.known[account] = known_messages(mailbox, journal.imported_ids())
            known = run.known[account]
            folders = {root: _Folders(mailbox, roots.get(root, [])) for root in dict.fromkeys(place.root for _, place in places if place.account == account and place.root is not None)}
            plain = _Folders(mailbox, [])
            for item, place in places:
                if place.account != account:
                    continue
                number += 1
                if (done_before + number) % PROGRESS_STEP == 0 or number == len(work):
                    engine.progress("Importing mail", done_before + number, len(run.files))
                try:
                    path = layout.base / item.relative
                    if path.stat().st_size > MAXIMUM_MESSAGE_BYTES:
                        raise UsageError("the message is larger than the limit")
                    raw = path.read_bytes()
                    message_id, moment = message_keys(raw)
                    found = run.backup.take(place.marks_folder, message_id, moment, place.marks_from) if run.backup is not None and place.marks_from is not None else None
                    marks, tags = found if found is not None else (None, ())
                    key = fingerprint_of_raw(raw)
                    present = known.get(key) if key is not None else None
                    if present is not None and _still_here(mailbox, present):
                        outcomes.append((item.relative, "duplicate"))
                        duplicates += 1
                        if tags and run.with_tags:  # here already (imported before without them): it gets the tags it had, wherever its store went
                            try:
                                if _add_tags(mailbox, present, tags):
                                    tagged_here += 1
                            except Exception:  # noqa: BLE001 - the message is safely here: only its tags wait, for a later run
                                untagged.append((UNTAGGED + item.relative, json.dumps([present, list(tags), account])))
                        continue
                    target = folders[place.root].target(place.folder) if place.root is not None else plain.target(place.folder, standard=False)
                    reference = mailbox.deliver(target, raw, marks if marks is not None else frozenset({MessageFlag.SEEN}))
                    if tags and run.with_tags:
                        try:
                            mailbox.set_tags(reference, tags)
                        except Exception:  # noqa: BLE001 - the message is stored: it stays imported, its tags come with a later run
                            untagged.append((UNTAGGED + item.relative, json.dumps([reference.store_id, list(tags), account])))
                except (ChronoMailError, OSError) as error:
                    outcomes.append((item.relative, "failed"))
                    if len(failed) < MAXIMUM_REPORTED:
                        failed.append(f"{item.relative}: {error}")
                    continue
                outcomes.append((item.relative, reference.store_id))
                imported += 1
    # only here, once written_together made each mailbox's part safe on disk without an error: an error there leaves the journal as it was
    # (those messages are found again as duplicates, never recorded as done while not safe)
    journal.messages(outcomes)
    for key, value in untagged:
        journal.remember(key, value)
    journal.finish()
    left = len(files) - len(work)
    if left == 0:
        _finished_run()
    return imported, duplicates, failed, left, len(untagged), tagged_here


def run_import(engine: Engine, parameters: ImportParameters) -> ImportResult:
    """Import from the exports. The accounts, rules and contacts are done once; the mail in batches (run again until nothing is left)."""
    settings_path = _path(parameters.settings_file, "settings export")
    mail_path = _path(parameters.mail_folder, "mail export folder")
    backup_path = _path(parameters.backup_file, "backup")
    if (parameters.accounts or parameters.rules) and settings_path is None:
        raise UsageError("Accounts and rules come from the settings export: choose it, or leave them out")
    if parameters.mail and mail_path is None:
        raise UsageError("The mail comes from the mail export folder: choose it, or leave the mail out")
    if parameters.contacts and backup_path is None:
        raise UsageError("The contacts come from the backup: choose it, or leave them out")
    if parameters.calendars and backup_path is None:
        raise UsageError("The calendars and tasks come from the backup: choose it, or leave them out")
    if not (parameters.accounts or parameters.rules or parameters.texts or parameters.mail or parameters.contacts or parameters.calendars or parameters.tags):  # tags without their exports: nothing to do
        raise UsageError("Choose what to import")
    journal_path = engine.directories.data_directory / JOURNAL_FILE
    if parameters.again:  # start over: everything is gone through again (the duplicate checks keep what is here from being added twice)
        _finished_run()
        journal_path.unlink(missing_ok=True)
    source = _source_of_run(engine, settings_path, mail_path, backup_path)  # once per run: the batches after the first reuse it
    journal = _Journal(journal_path, source)
    notes: list[str] = []
    result = ImportResult()
    export = read_settings(settings_path) if settings_path is not None else SettingsExport((), (), False)
    layout = _cached_layout(engine, settings_path, mail_path, backup_path) or _layout(mail_path, export)  # read once per import, not per batch
    settings_new = "settings" not in journal.phases  # the settings export not gone through yet by this import
    if (parameters.accounts or parameters.rules) and "settings" not in journal.phases:
        before = len(notes)
        own_stores = frozenset(  # a POP3 store whose mail an earlier batch of these exports put into Local Folders keeps it there: its account too
            store.account.uid for store in layout.stores if store.account is not None and journal.values.get(OWN + store.account.uid) != ""
        ) if layout is not None else frozenset()
        accounts, added, existing, without, given = _import_accounts(engine, export, parameters.accounts, notes, own_stores)
        not_made = any("the account was not made" in note for note in notes[before:])
        result = replace(result, accounts_added=added, accounts_existing=existing, accounts_without_password=tuple(without), calendars_given=given)
        if parameters.rules:
            rules_added, rules_existing, not_imported = _import_rules(engine, export, accounts, notes)
            result = replace(result, rules_added=rules_added, rules_existing=rules_existing, rules_not_imported=tuple(not_imported))
        if not not_made:  # an account that could not be made (the password store did not answer) is tried again by the next run
            journal.phase("settings")
    if parameters.texts and export.sent_from_line and "texts" not in journal.phases and (export.texts or settings_new):
        result = replace(result, sent_from_line=True)  # the export's "Sent from" tick, also without any text: once per import, with its settings
    if parameters.texts and (export.texts or export.texts_not_imported) and ("texts" not in journal.phases or (settings_new and parameters.accounts)):
        # after the accounts made just now, so they get their choices; again when accounts are made by a later run (D-359)
        texts_added, texts_existing, texts_given = _import_texts(engine, export, notes)
        result = replace(result, texts_added=texts_added, texts_existing=texts_existing, texts_given=texts_given)
        if "settings" in journal.phases or not (parameters.accounts or parameters.rules):  # an account not made yet: its choices come with the next run
            journal.phase("texts")
    pop3 = _pop3_in(layout)
    run = _run_for(engine, layout, backup_path, source, _places(engine, settings_path, mail_path, backup_path), pop3) if layout is not None else None
    backup = run.backup if run is not None else (read_backup(backup_path, engine.directories.data_directory, pop3) if backup_path is not None else None)
    if parameters.contacts and backup is not None and "contacts" not in journal.phases:
        contacts_added, contacts_existing = _import_contacts(engine, backup, notes)
        result = replace(result, contacts_added=contacts_added, contacts_existing=contacts_existing)
        journal.phase("contacts")
    if parameters.calendars and backup is not None and "calendars" not in journal.phases:
        events_added, events_existing, tasks_added, tasks_existing = _import_local_items(engine, backup, notes)
        result = replace(result, events_added=events_added, events_existing=events_existing, tasks_added=tasks_added, tasks_existing=tasks_existing)
        journal.phase("calendars")
    tell_stores = (parameters.mail or parameters.tags) and backup is not None and bool(backup.store_problems) and STORES_TOLD not in journal.values
    if tell_stores and backup is not None:
        notes.extend(backup.store_problems)
    if parameters.tags and "tags" not in journal.phases and (export.categories or (backup is not None and backup.all_tagged())):
        names_in_mail = tuple(dict.fromkeys(tag for _, _, tags in (backup.all_tagged() if backup is not None else ()) for tag in tags))
        added = _import_categories(engine, export.categories, names_in_mail)
        tagged = missing = 0
        if backup is not None and backup.all_tagged():
            tagged, missing = _tag_present_mail(engine, backup, journal, layout)
        if missing and parameters.mail:
            notes.append(f"Tags: {missing} tagged messages are not here yet; they get their tags when they are imported")
        result = replace(result, tags_added=added, messages_tagged=tagged)
        journal.phase("tags")
    if parameters.tags and (run is None or not run.tags_given):
        if run is not None:
            run.tags_given = True  # a record that fails is tried again by a later import, not by the next batch
        given, waiting = _give_waiting_tags(engine, journal)
        result = replace(result, messages_tagged=result.messages_tagged + given)
        if waiting:
            notes.append(f"Tags: {waiting} imported messages could not get their tags yet; the next import tries again")
    if run is not None:
        run.with_tags = parameters.tags
    if parameters.mail and run is not None:
        try:
            imported, duplicates, failed, left, tags_later, tagged_here = _import_mail(engine, run, journal, parameters.batch)
        except BaseException:
            _finished_run()  # a batch that failed (it may not be safe on disk): Import again finds the mail here again from the index
            raise
        result = replace(
            result, messages_imported=imported, messages_duplicate=duplicates, messages_failed=tuple(failed), messages_left=left,
            messages_tagged=result.messages_tagged + tagged_here,
        )
        if tags_later:
            notes.append(f"Tags: {tags_later} messages are here; their tags come with the next import")
    if result.messages_left == 0:  # the parts chosen went through to the end (an account not made yet is tried again: not finished)
        chosen = {
            "accounts": parameters.accounts, "rules": parameters.rules, "texts": parameters.texts, "mail": parameters.mail, "contacts": parameters.contacts, "calendars": parameters.calendars,
            "tags": parameters.tags,
        }
        for part in PARTS:
            if chosen[part] and (part not in ("accounts", "rules") or "settings" in journal.phases) and (part != "texts" or "texts" in journal.phases or not export.texts) and FINISHED + part not in journal.phases:
                journal.phase(FINISHED + part)
    if tell_stores:
        journal.remember(STORES_TOLD, "yes")  # said once per import, also over failed batches and a restart: only now the report is given
    return replace(result, notes=tuple(notes))


@dataclass(frozen=True, slots=True)
class PasswordsParameters:
    settings_file: str = field(metadata=option("The settings export (.xml, exported with passwords)"))


@dataclass(frozen=True, slots=True)
class PasswordsResult:
    updated: tuple[str, ...]  # the accounts whose passwords were stored again
    not_decodable: tuple[str, ...]  # accounts here whose password in the export cannot be read: left as they are
    not_here: int  # accounts of the export that are not here: nothing done


def update_passwords(engine: Engine, parameters: PasswordsParameters) -> PasswordsResult:
    """Store again, from the settings export, the passwords of the accounts that are here already (the same login and
    server). A repair after the key of the export was corrected; never shows a password."""
    path = _path(parameters.settings_file, "settings export")
    if path is None:
        raise UsageError("Choose the settings export")
    export = read_settings(path)
    updated: list[str] = []
    not_decodable: list[str] = []
    not_here = 0
    for source in export.accounts:
        account_id = _same_account(engine, source)
        if account_id is None:
            not_here += 1
            continue
        name = source.email_address or source.name
        if source.incoming.password is None:
            not_decodable.append(name)
            continue
        engine.passwords.set(account_id, ServerRole.INCOMING, source.incoming.password)
        engine.passwords.set(account_id, ServerRole.OUTGOING, source.outgoing.password or source.incoming.password)
        label_account(engine, account_id)  # B-23
        updated.append(name)
    return PasswordsResult(tuple(updated), tuple(not_decodable), not_here)


IMPORT_EMCLIENT_SCAN: TypedCommand[ScanParameters, ScanResult] = TypedCommand("import.emclient-scan", ScanParameters, ScanResult)
IMPORT_EMCLIENT: TypedCommand[ImportParameters, ImportResult] = TypedCommand("import.emclient", ImportParameters, ImportResult)


def register(registry: CommandRegistry) -> None:
    registry.register(IMPORT_EMCLIENT_SCAN.id, "What an import from eM Client's exports would bring in (changes nothing)", ScanParameters, scan, doing="Reading the exports to import")
    registry.register("import.emclient-passwords", "Store again the passwords of accounts that are here already, from eM Client's settings export", PasswordsParameters, update_passwords, doing="Importing passwords")
    registry.register(IMPORT_EMCLIENT.id, "Import accounts, passwords, rules, contacts and mail from eM Client's exports", ImportParameters, quiet_command(run_import), doing="Importing mail and settings")
