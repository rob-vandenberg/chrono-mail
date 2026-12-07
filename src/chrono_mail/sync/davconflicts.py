"""The sync conflicts of one account's calendars, task lists and address books, and the agreed versions of items changed here (D-194). Both are
kept beside the items, encrypted like them, on this computer only (a conflict belongs to the computer that has it). A conflict is known by its
collection and its place on the server, so a new change on either side updates it, never makes a second one."""

import json
import os
import time
from dataclasses import dataclass, replace

from chrono_mail.core import StorageError
from chrono_mail.pim.merge import Clash
from chrono_mail.pimstore import PimStore
from chrono_mail.core.jsontext import load_json

# --- Version ------------------------------------------------------------
__version__ = "davconflicts.py 5.1.674"

# --- Version history ----------------------------------------------------
# v5.1.674: the comments name the owner's rule (OR-2, OR-3, OR-6), no longer a private document
# v4.3.498: a conflict kept as two (Keep both, B-30) keeps where its Keep both is (the copy's id here and uid, whether the original is being
#           given the server's version, and from which text) from the first try on, also when it is recorded again; a Keep both not finished is
#           never forgotten by itself (OR-2); whether its copy was made and told (copy_made), else it goes with another choice
# v4.2.496: a damaged agreed version is no agreed version (every difference the person's choice), never an error that stops the sync or the
#           Sync conflicts list
# v3.6.350: JSON is read with core.jsontext.load_json: nested without end it is damaged, never a crash
# v2.0.286: The name or colour of a collection changed here and on the server, or a name the server refused for good (D-192, the Windows
#           computer's F3)
# v1.1.236: A collection made here (offline) that the server refused to make (R-29)
# v1.1.235: A collection deleted here (offline) that the server changed meanwhile, or whose delete the server refused (R-28)
# v1.1.234: A whole calendar, task list or address book deleted on the server with changes here not yet sent (COLLECTION_DELETED_ON_SERVER);
#           a conflict keeps the collection's tie to the server it had (tie), so Use Chrono Mail can make it there again (R-25)
# v1.1.225: Initial: sync conflicts and agreed versions kept per account (R-23, R-24, D-194)

CONFLICTS_FILE: str = "sync-conflicts"
MAXIMUM_CONFLICTS: int = 10_000

# Why the two sides differ:
CLASH: str = "clash"  # the same field changed on both sides
REFUSED: str = "refused"  # a change made here (offline) that the server refused for good
DELETED_ON_SERVER: str = "deleted_on_server"  # changed here, deleted on the server
CHANGED_ON_SERVER: str = "changed_on_server"  # deleted here, changed on the server
DELETE_REFUSED: str = "delete_refused"  # deleted here (offline), the server refused the delete
COLLECTION_DELETED_ON_SERVER: str = "collection_deleted_on_server"  # a whole collection the server confirmed deleted, with changes here not yet sent
COLLECTION_CHANGED_ON_SERVER: str = "collection_changed_on_server"  # a whole collection deleted here (offline) that the server changed meanwhile
COLLECTION_DELETE_REFUSED: str = "collection_delete_refused"  # a whole collection deleted here (offline), the server refused the delete
COLLECTION_CREATE_REFUSED: str = "collection_create_refused"  # a whole collection made here (offline), the server refused to make it
COLLECTION_REASONS: frozenset[str] = frozenset({COLLECTION_DELETED_ON_SERVER, COLLECTION_CHANGED_ON_SERVER, COLLECTION_DELETE_REFUSED, COLLECTION_CREATE_REFUSED})
COLLECTION_LOOK_CLASH: str = "collection_look_clash"  # a collection's name or colour changed here and on the server (D-192)
COLLECTION_LOOK_REFUSED: str = "collection_look_refused"  # a collection's name changed here that the server refused for good (D-192)
LOOK_REASONS: frozenset[str] = frozenset({COLLECTION_LOOK_CLASH, COLLECTION_LOOK_REFUSED})
COPY_FIELDS: tuple[str, ...] = ("copy", "copy_uid", "copy_stage", "copy_source", "copy_written", "copy_taken", "copy_pending", "copy_made")  # where a Keep both is
MADE: str = "made"  # SyncConflict.copy_made: the copy of Keep both is done and the person was told
TAKING: str = "taking"  # SyncConflict.copy_stage: the copy of Keep both is done, the original takes the server's version
REASONS: frozenset[str] = frozenset({CLASH, REFUSED, DELETED_ON_SERVER, CHANGED_ON_SERVER, DELETE_REFUSED}) | COLLECTION_REASONS | LOOK_REASONS


@dataclass(frozen=True, slots=True)
class SyncConflict:
    """One item that differs between Chrono Mail and the server and waits for the person (D-194). While it is open the item keeps Chrono Mail's
    version and is not sent."""

    conflict_id: str
    collection: str  # the collection here
    href: str  # where the item is (or was) on the server
    item: str  # the item here; "" when it was deleted here
    kind: str  # events, tasks or contacts
    reason: str
    name: str  # what the person knows it by (its title or name)
    detail: str  # the server's own words for a refusal
    server_etag: str  # the server's version the conflict is about ("" when deleted there)
    server_text: str  # that version ("" when deleted there)
    clashes: tuple[Clash, ...]
    whole: bool  # no agreed version was known: only a whole side can be chosen
    when: float
    tie: tuple[tuple[str, str], ...] = ()  # a collection's conflict: the tie to the server it had (its server values), for making it there again
    copy: str = ""  # Keep both under way (B-30): the id here of Chrono Mail's version as an item of its own, and its uid
    copy_uid: str = ""
    copy_stage: str = ""  # TAKING: the copy and its groups are done, the original is being given the server's version
    copy_source: str = ""  # the digest of the original's text the copy was last written from
    copy_written: str = ""  # the digest of the copy as Keep both last wrote it (two, comma between, while a write is under way): changed since,
    # the copy is the person's and never overwritten
    copy_taken: str = ""  # with TAKING: the digest of the server's version the original is given
    copy_pending: str = ""  # while the copy is being written: the digest of the original's text it is written from
    copy_made: str = ""  # MADE: Keep both made the copy and told the person so (the original changed meanwhile and stays open): the copy is
    # theirs; else a Keep both that was interrupted, whose copy goes when the conflict is settled another way


def base_name(collection: str, item: str) -> str:
    return f"base-{collection}-{item}"


def keep_base(store: PimStore, collection: str, item: str, agreed: str) -> None:
    """Keep the version both sides last agreed on before the item is changed here, once (a second change keeps the first agreed version)."""
    if store.read_private(base_name(collection, item)) is None:
        store.write_private(base_name(collection, item), agreed)


def base_of(store: PimStore, collection: str, item: str) -> str | None:
    """The version both sides last agreed on; None when there is none, or when its file is damaged: then nothing is known since when, so every
    difference is the person's choice (it is never taken for empty)."""
    if not item:
        return None
    try:
        return store.read_private(base_name(collection, item))
    except StorageError:
        return None


def drop_base(store: PimStore, collection: str, item: str) -> None:
    if item:
        store.drop_private(base_name(collection, item))


def load_conflicts(store: PimStore) -> list[SyncConflict]:
    text = store.read_private(CONFLICTS_FILE)
    if text is None:
        return []
    try:
        found: list[SyncConflict] = []
        for entry in load_json(text)["conflicts"]:
            clashes = tuple(Clash(str(c[0]), str(c[1]), str(c[2]), str(c[3])) for c in entry["clashes"])
            found.append(SyncConflict(
                str(entry["id"]), str(entry["collection"]), str(entry["href"]), str(entry["item"]), str(entry["kind"]), str(entry["reason"]),
                str(entry["name"]), str(entry["detail"]), str(entry["server_etag"]), str(entry["server_text"]), clashes, bool(entry["whole"]),
                float(entry["when"]), tuple((str(pair[0]), str(pair[1])) for pair in entry.get("tie", [])),
                **{name: str(entry.get(name, "")) for name in COPY_FIELDS},  # by name: never one read into another
            ))
        return found
    except (ValueError, KeyError, TypeError, IndexError) as error:
        raise StorageError(f"The list of sync conflicts is damaged: {error}") from None


def save_conflicts(store: PimStore, conflicts: list[SyncConflict]) -> None:
    if not conflicts:
        store.drop_private(CONFLICTS_FILE)
        return
    data = {
        "conflicts": [
            {
                "id": item.conflict_id, "collection": item.collection, "href": item.href, "item": item.item, "kind": item.kind, "reason": item.reason,
                "name": item.name, "detail": item.detail, "server_etag": item.server_etag, "server_text": item.server_text,
                "clashes": [[c.key, c.label, c.local, c.server] for c in item.clashes], "whole": item.whole, "when": item.when,
                "tie": [list(pair) for pair in item.tie], "copy": item.copy, "copy_uid": item.copy_uid, "copy_stage": item.copy_stage,
                "copy_source": item.copy_source, "copy_taken": item.copy_taken, "copy_written": item.copy_written, "copy_pending": item.copy_pending,
                "copy_made": item.copy_made,
            }
            for item in conflicts[-MAXIMUM_CONFLICTS:]
        ]
    }
    store.write_private(CONFLICTS_FILE, json.dumps(data))


def open_conflict(store: PimStore, collection: str, href: str = "", item: str = "") -> SyncConflict | None:
    """The open conflict of an item, by its place on the server or its id here."""
    return next(
        (c for c in load_conflicts(store) if c.collection == collection and ((href and c.href == href) or (item and c.item == item))), None,
    )


def record(store: PimStore, conflict: SyncConflict, carried: bool = True) -> SyncConflict:
    """Keep a conflict: one that is already open for the same item is updated (it keeps its id, and a Keep both under way), never doubled.
    Returns what was kept."""
    conflicts = load_conflicts(store)
    for number, known in enumerate(conflicts):
        if known.collection == conflict.collection and known.href == conflict.href:
            kept = replace(conflict, conflict_id=known.conflict_id)
            if carried and known.copy_uid and not conflict.copy_uid:  # recorded again (a synchronisation, a change here): its Keep both goes on
                kept = replace(kept, copy=known.copy, copy_uid=known.copy_uid, copy_stage=known.copy_stage, copy_source=known.copy_source,
                               copy_taken=known.copy_taken, copy_written=known.copy_written, copy_pending=known.copy_pending,
                               copy_made=known.copy_made)
            conflicts[number] = kept
            save_conflicts(store, conflicts)
            return kept
    conflicts.append(conflict)
    save_conflicts(store, conflicts)
    return conflict


def unfinished(conflict: SyncConflict) -> bool:
    """Whether a Keep both of this conflict began and its copy or groups may not be done: never forgotten by itself, only the person's next
    choice settles it (OR-2)."""
    return bool(conflict.copy_uid) and conflict.copy_stage != TAKING


def forget(store: PimStore, conflict_id: str) -> None:
    save_conflicts(store, [c for c in load_conflicts(store) if c.conflict_id != conflict_id])


def new_conflict(
    collection: str, href: str, item: str, kind: str, reason: str, name: str, server_etag: str, server_text: str, clashes: tuple[Clash, ...] = (),
    detail: str = "", whole: bool = False, tie: tuple[tuple[str, str], ...] = (),
) -> SyncConflict:
    return SyncConflict(os.urandom(8).hex(), collection, href, item, kind, reason, name, detail, server_etag, server_text, clashes, whole, time.time(), tie)
