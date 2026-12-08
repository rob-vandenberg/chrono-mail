from collections.abc import Callable, Sequence
from datetime import datetime

from PySide6.QtCore import QObject, QTimer
from PySide6.QtGui import QAction, QCursor
from PySide6.QtWidgets import QMenu, QMessageBox, QWidget

from chrono_mail.core import ChronoMailError
from chrono_mail.engine.changes import Change, MessageRow
from chrono_mail.engine.commands_actions import FOLDER_EMPTY, FOLDER_MARK_READ, EmptyResult, FolderActionParameters, MarkReadResult
from chrono_mail.engine.commands_mail import MessageParameters
from chrono_mail.engine.commands_schedule import MAIL_UNSCHEDULE, MESSAGE_WAKE, WakeParameters
from chrono_mail.engine.commands_across import MESSAGE_MOVE_ACROSS, AcrossParameters
from chrono_mail.engine.commands_many import (
    MESSAGE_ARCHIVE_MANY, MESSAGE_COPY_MANY, MESSAGE_DELETE_MANY, MESSAGE_FLAG_MANY, MESSAGE_JUNK_MANY, MESSAGE_MOVE_MANY, MESSAGE_NOT_JUNK_MANY,
    MESSAGE_SNOOZE_MANY, MESSAGE_UNARCHIVE_MANY, ManyDeleteParameters, ManyFlagParameters, ManyParameters, ManyResult, ManySnoozeParameters,
    ManyTargetParameters, NotDone,
)
from chrono_mail.engine.registry import TypedCommand
from chrono_mail.engine.schedule import snooze_presets
from chrono_mail.store import MessageNotFoundError
from chrono_mail.ui.backend import Backend
from chrono_mail.ui.columns import SCHEDULED_FOLDER_PATH
from chrono_mail.ui.mailstate import MailState, Placed
from chrono_mail.ui.messagelist import LOST_PLACES
from chrono_mail.ui.messagelistpane import MessageListPane, SelectedMessage
from chrono_mail.ui.models import HERE_ONLY_ROLES, SCHEDULED_TARGET_ROLES
from chrono_mail.ui.statusreport import StatusReport
from chrono_mail.ui.undoing import Undoing
from chrono_mail.ui.whendialog import WhenDialog
from chrono_mail.core.words import counted

# --- Version ------------------------------------------------------------
__version__ = "messageactions.py 5.1.678"

# --- Version history ----------------------------------------------------
# v5.1.678: Archive and Unarchive are two actions: Archive only archives, Unarchive only brings back archived messages; the junk key
#           does only Move to Junk (Not junk has its own key, the same by standard: the owner, D-378)
# v4.4.560: mark_by_icon: a click in the Flag or Unread column turns that mark of that one message the other way (D-319)
# v4.2.415: a selection is moved as single messages in principle (the owner, D-178, D-287): each is checked as if moved alone (in memory),
#           those that may go are moved together, one command per folder; the rest stay and the status line says why; a drop no longer
#           refuses all for one scheduled message; Junk and Not junk take only the messages they apply to
# v4.2.414: in a search of several folders each message acts as in its own folder: the junk key, Cancel snooze and Move to (D-287)
# v4.2.396: with Remove messages from Unread when I mark them as read, Mark as read (and Toggle read to read) in a list of unread mail
#           takes the messages out of it as Junk does: the next message is selected, a held key stops when let go (D-282)
# v4.2.394: a held mark key (R, Insert, Ctrl+Q, Ctrl+U) stops the moment it is let go: its repeats while an action is under way are thrown away (D-266)
# v3.6.367: a drop may hold messages of several accounts, each with its account (D-272)
# v3.6.366: Move to has a submenu for each other account and a drop may come from another account: those messages are moved message by message (move_to, D-272)
# v3.6.364: "Preparing to …" and the count are lines about work still running: they never time out
# v3.6.362: act_many: after its commands are given, the held key's piled-up repeats are thrown away (drop_repeats, D-266)
# v3.6.361: an action on many messages not done after a second says so: "Preparing to …" until the first message is done, then how many of how many (_Progress, D-266)
# v3.6.360: every action that takes messages out of the list first asks paused_at_edge: Delete, Archive, Junk and the Delete icon are forgotten while the next rows load; the others wait for them (D-266)
# v3.6.354: Chrono Mail's own folders (Outbox, Scheduled, Snoozed, Recovered) known by their role, no longer by their name (CR-36)
# v3.6.353: act_many: an action that needs no server's word takes its rows out at the key press; a failed one brings its messages back and stops the same actions waiting behind it (D-266)
# v3.6.350: a drop made while the list did not know every selected message yet moves them all: the rest is read from the view's whole
#           order at the drop (RV-206); Mark all as read and Empty folder made while an action waits act on the folder they were made in,
#           and a drop waiting in turn leaves out messages that are under way by then; every action of the person takes a number (also those
#           that cannot be undone), so an Undo after it acts the same whether it waited or not; an answer always counts its command as
#           ended, also when what it shows fails (an Undo held behind it never waits for ever);
#           a mark with no message left takes no action number; "&" in a folder name shows in the Move to and Copy to menus; a click on
#           the Delete icon goes in turn with what waits and never acts on a message under way, of another mailbox or in another view (delete_by_icon); the
#           answers of Mark all as read and Empty folder always end their command
# v3.6.349: Delete asks first and says Deleted when the account has no Trash folder: the messages go for good (RV-173)
# v3.0.339: Delete asks whenever a selected message is in Trash already (it is deleted for good), in every view, not only in the Trash folder (RV-76)
# v2.4.334: every action on the selection waits for the places of messages still on their way, then takes them all (W12b)
# v2.4.333: every count is written one way, "1 message", "2 messages", "1,041" (core/words.py counted)
# v2.4.329: every action takes every selected message, also those not loaded yet (W12); Toggle read and Toggle flag count them all
# v2.2.313: every action of the person has its number for Undo (one key press, however many commands); Undo waits for the commands under way (B-18)
# v2.0.306: Archive or Unarchive follows the selected messages, not the folder on the left: all archived is Unarchive, else the others are archived (D-101)
# v1.9.274: R-19 round 4: the rows are their real types (MessageRow, AccountSummary, FolderInfo, TagInfo, Change); the fields are read by name, checked by Pyrefly
# v1.9.270: R-19: every engine call typed; a scheduled message moved to Drafts is unscheduled by a typed call (_unschedules)
# v1.9.265: A message not done because its file is gone gives the one warning of the action again (D-109; silent since 1.1.247)
# v1.9.264: R-17: the actions on messages as a part of their own (out of ui/mainwindow.py): the marks, Delete (also for good), Move (also
#           a drag) and Copy, Archive and Unarchive, Junk and Not junk, Snooze and Cancel snooze, Mark all as read, Empty folder; one
#           command per account and folder (R-08), greyed at the key press, one line for what could not be done

_WEEKDAYS: tuple[str, ...] = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")  # in the snooze menu, English like the rest of the interface


PROGRESS_AFTER_MS: int = 1000  # an action not done by then says what it does in the status line (shorter ones show only their last line)


_THERE: str = "the messages are in "  # "… {target} already": not an error, nothing to do for that message

class _Progress(QObject):
    """What an action on many messages is doing, in the status line, once it takes longer than a moment: first what it prepares (the undo
    record, the server's work: nothing is done yet), then, from the first message done, how many of how many. The count follows the engine's
    fact for each message done, the same fact that changes the folder numbers. parts: how many routines end it (the last one ends it)."""

    def __init__(self, backend: Backend, status: StatusReport, message_ids: Sequence[str], preparing: str, counting: str, parent: QObject, parts: int = 1) -> None:
        super().__init__(parent)
        self._backend, self._status = backend, status
        self._ids, self._done = set(message_ids), set[str]()
        self._preparing, self._counting, self._parts = preparing, counting, parts
        self._shown, self._ended = False, False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._show)
        self._timer.start(PROGRESS_AFTER_MS)
        backend.changed.connect(self._fact)

    def _fact(self, change: object) -> None:
        if isinstance(change, Change) and change.message_id in self._ids and change.message_id not in self._done:
            self._done.add(change.message_id)
            if self._shown:
                self._show()

    def _show(self) -> None:
        self._shown = True
        if self._done:
            self._status.show(f"{self._counting}: {len(self._done):,} of {len(self._ids):,}", running=True)
        else:
            self._status.show(self._preparing, running=True)

    def end(self) -> None:
        """One routine of the action is done; after the last its own final line follows (the summary or the error)."""
        self._parts -= 1
        if self._parts > 0 or self._ended:
            return
        self._ended = True
        self._timer.stop()
        self._backend.changed.disconnect(self._fact)
        self.deleteLater()


class MessageActions(QObject):
    """What can be done with the selected messages. Every action is a command of the engine; the rows follow its facts (D-146)."""

    def __init__(self, backend: Backend, state: MailState, status: StatusReport, messages: MessageListPane, undoing: Undoing, parent: QWidget) -> None:
        super().__init__(parent)
        self._backend: Backend = backend
        self._undoing: Undoing = undoing
        self._state: MailState = state
        self._status: StatusReport = status
        self._messages: MessageListPane = messages
        self._parent: QWidget = parent
        self.move_menu: QMenu = QMenu(parent)
        self.move_menu.aboutToShow.connect(self.fill_move_menu)
        self.folder_popup: QMenu | None = None

    # --- marks --------------------------------------------------------------------------------------------------

    def set_flags(self, targets: list[tuple[str, str]], values: dict[str, bool], account: str | None = None, undo: int = 0) -> None:
        """Marks for many messages: one command per folder (on an IMAP server in groups, R-08); each row takes its marks from the answer.
        undo: the number of the person's action (0: not undone, as the mark of a message opened in the reading pane)."""
        account_id = account or self._state.view.account
        if account_id is None or not targets:
            return
        self._act_flags([(account_id, folder, message_id) for folder, message_id in targets], values, undo, take_away=False)

    def _act_flags(self, targets: list[tuple[str, str, str]], values: dict[str, bool], undo: int, take_away: bool, selection_stays: bool = False) -> None:
        """The marks of these messages (account, folder, message); take_away: they leave the list, as with Junk (D-282)."""

        def answered(result: ManyResult) -> None:
            for message_id, flags in result.flags:
                self._messages.model.replace_flags(message_id, flags)  # the folder list's numbers follow the facts (D-146)

        self.act_many(
            MESSAGE_FLAG_MANY, lambda account, folder, messages: ManyFlagParameters(account, folder, messages, seen=values.get("seen"), flagged=values.get("flagged"), undo=undo, leaves=take_away),
            targets, "", "Could not change", take_away=take_away, each=answered, selection_stays=selection_stays,
        )

    def mark_selected(self, seen: bool | None = None, flagged: bool | None = None) -> None:
        if self._undoing.held_while_busy():
            return  # a held key's repeat while an action is under way: thrown away, so it stops when let go (D-266)
        if seen and flagged is None and self._messages.reads_away():
            self._mark_read_away()
            return
        if self._messages.deferred(lambda: self.mark_selected(seen, flagged)):
            return
        self.mark_messages(self._messages.selected_rows(), seen, flagged)

    def mark_messages(self, rows: Sequence[Placed], seen: bool | None = None, flagged: bool | None = None, selection_stays: bool = False) -> None:
        values: dict[str, bool] = {}
        if seen is not None:
            values["seen"] = seen
        if flagged is not None:
            values["flagged"] = flagged
        if not rows:  # nothing left to mark (all under way, or gone): no action, so an Undo pressed after it undoes nothing older
            return
        account_of = self._state.account_of
        number = self._undoing.new_action()  # one key press, however many accounts: one step of Undo
        if seen is True and self._messages.reads_away():  # they leave the list of unread mail, all in one action (D-282)
            self._messages.model.leave_when_read([row.message_id for row in rows])
            self._act_flags(self._state.targets(rows), values, number, take_away=True, selection_stays=selection_stays)
            return
        for account in dict.fromkeys(account_of(row) for row in rows):  # the combined views mix accounts
            self.set_flags([(row.folder, row.message_id) for row in rows if account_of(row) == account], values, account, number)

    def _mark_read_away(self) -> None:
        """Mark as read in a list of unread mail, with Remove messages from Unread when I mark them as read (D-282): the messages leave it,
        as with Junk; the next message below is selected only once it is loaded and painted (D-266). Their rows are asked first, so each
        one can come back at its place on Undo."""
        if self._messages.paused_at_edge(keyed=True, again=self._mark_read_away):
            return
        if self._messages.deferred(self._mark_read_away):
            return
        chosen = self._messages.selected_rows()
        if chosen:
            self._messages.with_rows(chosen, lambda still, rows: self.mark_messages(still, seen=True))

    def toggle_read(self) -> None:
        """All read: unread, else read; counted over every selected message (their rows are asked first when they are not loaded)."""
        if self._undoing.held_while_busy():
            return  # a held key's repeat while an action is under way: thrown away, so it stops when let go (D-266)
        if self._messages.reads_away() and self._messages.paused_at_edge(keyed=True, again=self.toggle_read):
            return  # it may take them out of the list of unread mail (D-282)
        if self._messages.deferred(lambda: self.toggle_read()):
            return
        chosen = self._messages.selected_rows()
        if chosen:
            self._messages.with_rows(chosen, lambda still, rows: self.mark_messages(still, seen=any("seen" not in row.flags for row in rows)))

    def toggle_flag(self) -> None:
        if self._undoing.held_while_busy():
            return  # a held key's repeat while an action is under way: thrown away, so it stops when let go (D-266)
        if self._messages.deferred(lambda: self.toggle_flag()):
            return
        chosen = self._messages.selected_rows()
        if chosen:
            self._messages.with_rows(chosen, lambda still, rows: self.mark_messages(still, flagged=any("flagged" not in row.flags for row in rows)))

    # --- delete, archive, junk ---------------------------------------------------------------------------------------

    def delete_selected(self) -> None:
        if self._messages.paused_at_edge(keyed=True, again=lambda: self.delete_selected()):
            return
        if self._messages.deferred(lambda: self.delete_selected()):
            return
        self.delete_rows(self._messages.selected_rows())

    def delete_rows(self, rows: Sequence[Placed]) -> None:
        if not rows or self._state.view.account is None:
            return
        targets = self._state.targets(rows)
        # a message already in Trash is deleted for good, whatever view shows it (a search of all folders too): the question follows the
        # messages, never the folder on the left (RV-76)
        in_trash = sum(1 for account, folder, _ in targets if self._state.deleted_for_good(account, folder))  # also with no Trash folder (RV-173)
        if in_trash == len(rows):
            question, done = f"Delete {counted(len(rows), 'message')} for good? This cannot be undone.", f"Deleted {counted(len(rows), 'message')}"
        elif in_trash:
            question = (f"{counted(in_trash, 'message')} of the {len(rows):,} {'is' if in_trash == 1 else 'are'} in Trash already, or in an account "
                        "without a Trash folder, and will be deleted for good; the others go to Trash. This cannot be undone.")
            done = f"Moved {counted(len(rows) - in_trash, 'message')} to Trash and deleted {counted(in_trash, 'message')}"
        else:
            question, done = "", f"Moved {counted(len(rows), 'message')} to Trash"
        if question and QMessageBox.question(self._parent, "Delete", question) != QMessageBox.StandardButton.Yes:
            return
        number = self._undoing.new_action()
        self.act_many(
            MESSAGE_DELETE_MANY, lambda account, folder, messages: ManyDeleteParameters(account, folder, messages, undo=number), targets, done, "Could not delete",
            doing=(f"Preparing to delete {counted(len(rows), 'message')}…", "Deleting"),
        )

    def delete_by_icon(self, clicked: MessageRow) -> None:
        """A click on the Delete icon of one message: in turn with what waits, as a key press, and only while that message (of its own
        mailbox: ids are unique only within one) is still in the list and no action on it is under way (no second action, D-146)."""

        at = self._messages.model.find(clicked.message_id)
        if self._messages.paused_at_edge(keyed=True, rows=[at] if at >= 0 else []):
            return
        self._on_clicked(clicked, lambda message: self.delete_rows([message]))

    def mark_by_icon(self, clicked: MessageRow, column_id: str) -> None:
        """A click in the Flag or Unread column of one message turns that mark the other way, in turn with what waits, as a key press (D-319).
        Marked as read in a list of unread mail with Remove messages from Unread when I mark them as read, it leaves the list (D-282)."""
        unread = column_id == "status"
        if unread and "seen" not in clicked.flags and self._messages.reads_away():
            at = self._messages.model.find(clicked.message_id)
            if self._messages.paused_at_edge(keyed=True, rows=[at] if at >= 0 else []):
                return

        def mark(message: MessageRow) -> None:
            self._messages.model.mark_pending([message.message_id])  # until the answer: a second click would read the mark as it was (D-146)
            if unread:
                self.mark_messages([message], seen="seen" not in message.flags, selection_stays=True)
            else:
                self.mark_messages([message], flagged="flagged" not in message.flags)

        self._on_clicked(clicked, mark)

    def _on_clicked(self, clicked: MessageRow, act: Callable[[MessageRow], None]) -> None:
        """What a click on an icon of one message does, in its turn, on the message as it is then."""
        view = self._messages.model.view_number  # the view it was clicked in (a sort keeps it): ids are unique only within one mailbox

        def in_turn() -> None:
            model = self._messages.model
            row = model.find(clicked.message_id) if model.view_number == view else -1
            message = model.row_at(row) if row >= 0 else None
            if message is None or (message.account or "") != (clicked.account or ""):
                self._status.show("Nothing was done: the message it was for is no longer in the list", error=True)
            elif message.message_id in model.pending:
                self._status.show("Nothing was done: an action on the message is under way", error=True)
            else:
                act(message)

        self._messages.after_waiting(in_turn)

    def delete_permanently(self) -> None:
        """Shift+Delete: remove the selected messages for good, without a stop in Trash, after asking."""
        if self._messages.paused_at_edge(keyed=False, again=lambda: self.delete_permanently()):
            return
        if self._messages.deferred(lambda: self.delete_permanently()):
            return
        rows = self._messages.selected_rows()
        if not rows or self._state.view.account is None:
            return
        if QMessageBox.question(self._parent, "Delete permanently", f"Delete {counted(len(rows), 'message')} for good, without moving them to Trash? This cannot be undone.") != QMessageBox.StandardButton.Yes:
            return
        self._undoing.new_action()  # an action of the person, though it cannot be undone: an Undo after it acts as it would at once
        self.act_many(
            MESSAGE_DELETE_MANY, lambda account, folder, messages: ManyDeleteParameters(account, folder, messages, permanent=True), self._state.targets(rows),
            f"Deleted {counted(len(rows), 'message')} for good", "Could not delete",
            doing=(f"Preparing to delete {counted(len(rows), 'message')} for good…", "Deleting for good"),
        )

    def unarchive_selected(self) -> None:
        """Back to the folder each message was archived from (the Inbox when that is not known)."""
        if self._messages.paused_at_edge(keyed=False, again=lambda: self.unarchive_selected()):
            return
        if self._messages.deferred(lambda: self.unarchive_selected()):
            return
        selected = self._messages.selected_rows()
        if not selected or self._state.view.account is None:
            return
        rows = [row for row in selected if self._state.archived(row)]  # only an archived message goes back
        if not rows:
            self._status.show("Nothing was moved: only an archived message goes back")
            return
        number = self._undoing.new_action()
        self.act_many(
            MESSAGE_UNARCHIVE_MANY, lambda account, folder, messages: ManyParameters(account, folder, messages, undo=number), self._state.targets(rows),
            f"Unarchived {counted(len(rows), 'message')}", "Could not unarchive", doing=(f"Preparing to unarchive {counted(len(rows), 'message')}…", "Unarchiving"),
        )

    def archive_selected(self) -> None:
        """Archive the selected messages that are not archived yet (Unarchive is an action of its own, D-378)."""
        if self._messages.paused_at_edge(keyed=True, again=lambda: self.archive_selected()):
            return
        if self._messages.deferred(lambda: self.archive_selected()):
            return
        selected = self._messages.selected_rows()
        rows = [row for row in selected if not self._state.archived(row)]  # already there
        if not self._messages.selected_rows() or self._state.view.account is None:
            return
        if not rows:
            self._status.show("Everything selected is in the archive already")
            return
        number = self._undoing.new_action()
        self.act_many(
            MESSAGE_ARCHIVE_MANY, lambda account, folder, messages: ManyParameters(account, folder, messages, undo=number), self._state.targets(rows),
            f"Archived {counted(len(rows), 'message')}", "Could not archive", doing=(f"Preparing to archive {counted(len(rows), 'message')}…", "Archiving"),
        )

    def junk_selected(self, junk: bool) -> None:
        """Move the selected messages to the Junk folder, or (in Junk) back to the Inbox."""
        if self._messages.paused_at_edge(keyed=True, again=lambda: self.junk_selected(junk)):
            return
        if self._messages.deferred(lambda: self.junk_selected(junk)):
            return
        selected = self._messages.selected_rows()
        if not selected or self._state.view.account is None:
            return
        roles: dict[tuple[str, str], bool] = {}  # (account, folder): in Junk, looked up once per folder (a selection may hold 100,000 messages)
        rows: list[SelectedMessage] = []
        if self._state.view.several_folders:  # each message as if it were moved alone: to Junk if not there, back if there (D-287)
            rows = [row for row in selected if self._in_junk(row, roles) != junk]
        elif self._state.in_junk() != junk:  # one folder or a Favorites view: the view says it for all of them, as before
            rows = selected
        if not rows:
            self._status.show("Nothing was moved: the messages are in Junk already" if junk else "Nothing was moved: only a message in Junk goes back to the Inbox")
            return
        stayed = len(selected) - len(rows)
        kept = f". {counted(stayed, 'message')} stayed: " + ("in Junk already" if junk else "not in Junk") if stayed else ""
        finished = (f"Moved {counted(len(rows), 'message')} to Junk" if junk else f"Moved {counted(len(rows), 'message')} back to the Inbox") + kept
        number = self._undoing.new_action()
        self.act_many(
            MESSAGE_JUNK_MANY if junk else MESSAGE_NOT_JUNK_MANY, lambda account, folder, messages: ManyParameters(account, folder, messages, undo=number),
            self._state.targets(rows), finished, "Could not move",
            doing=(f"Preparing to move {counted(len(rows), 'message')} to Junk…", "Moving to Junk") if junk
            else (f"Preparing to move {counted(len(rows), 'message')} back to the Inbox…", "Moving back to the Inbox"),
        )

    def _in_junk(self, row: SelectedMessage, known: dict[tuple[str, str], bool]) -> bool:
        place = (self._state.account_of(row), row.folder)
        if place not in known:
            known[place] = self._state.folder_role_of(*place) == "junk"
        return known[place]

    # --- snooze ----------------------------------------------------------------------------------------------------------

    def fill_snooze_menu(self, menu: QMenu, cancel: QAction) -> None:
        """The ready-made times, counted from now, and a choice of one's own."""
        menu.clear()
        if self._state.in_snoozed(self._messages.current_row()):
            menu.addAction(cancel)
            menu.addSeparator()
        for name, moment in snooze_presets(datetime.now()):
            label = f"{name} ({_WEEKDAYS[moment.weekday()]} {moment:%H:%M})"
            menu.addAction(label, lambda until=moment.strftime("%Y-%m-%dT%H:%M"): self.snooze_until(until))
        menu.addSeparator()
        menu.addAction("Custom date and time…", self.snooze_selected)

    def snooze_selected(self) -> None:
        rows = self._messages.selected_rows()
        if not rows or self._state.view.account is None:
            return
        dialog = WhenDialog("Snooze", "Bring the message back, unread, at:", "Snooze", self._parent)
        if dialog.exec() != WhenDialog.DialogCode.Accepted:
            return
        self.snooze_until(dialog.chosen())

    def snooze_until(self, until: str) -> None:
        """Put the selected messages away until this local time (2026-10-13T09:00)."""
        if self._messages.paused_at_edge(keyed=False, again=lambda: self.snooze_until(until)):
            return
        if self._messages.deferred(lambda: self.snooze_until(until)):
            return
        rows = self._messages.selected_rows()
        if not rows or self._state.view.account is None:
            return
        number = self._undoing.new_action()
        self.act_many(
            MESSAGE_SNOOZE_MANY, lambda account, folder, messages: ManySnoozeParameters(account, folder, until, messages, undo=number), self._state.targets(rows),
            f"Snoozed {counted(len(rows), 'message')} until {until.replace('T', ' ')}", "Could not snooze",
            doing=(f"Preparing to snooze {counted(len(rows), 'message')}…", "Snoozing"),
        )

    def cancel_snooze_selected(self) -> None:
        """In the Snoozed folder: the selected messages go back now to the folder they came from (unread, as when their time comes)."""
        if self._messages.paused_at_edge(keyed=False, again=lambda: self.cancel_snooze_selected()):
            return
        if self._messages.deferred(lambda: self.cancel_snooze_selected()):
            return
        rows = [row for row in self._messages.selected_rows() if self._state.in_snoozed(row)]  # in a search of several folders: the snoozed ones
        if not rows or self._state.view.account is None:
            return
        account = self._state.view.account
        remaining = len(rows)
        number = self._undoing.new_action()
        self._messages.take_away([row.message_id for row in rows])
        progress = _Progress(self._backend, self._status, [row.message_id for row in rows], f"Preparing to bring back {counted(len(rows), 'message')}…", "Bringing back", self)

        def done(result: object) -> None:
            nonlocal remaining
            remaining -= 1
            if remaining == 0:
                progress.end()
                self._status.finished(f"Brought back {counted(len(rows), 'message')}")

        def failed(error: ChronoMailError) -> None:
            nonlocal remaining
            remaining -= 1
            if remaining == 0:
                progress.end()
            self._status.report("Could not cancel the snooze", error)

        for row in rows:
            message_id = row.message_id
            on_success, on_error = self._each(message_id, done, failed)
            self._undoing.started()
            self._backend.ask(MESSAGE_WAKE, WakeParameters(self._state.account_of(row) or account, message_id, undo=number), on_success, on_error, owner=self, in_order=True)

    # --- move and copy -----------------------------------------------------------------------------------------------------

    def popup_folders(self, how: str) -> None:
        """Move or copy the selected messages: the folders of their account, as a menu at the pointer."""
        rows = self._messages.selected_rows()
        if not rows:
            return
        account = self._state.account_of(rows[0])
        menu = QMenu(self._parent)
        for info in self._state.folders.get(account, []):
            path = info.path
            if path == rows[0].folder or info.role in HERE_ONLY_ROLES:
                continue
            menu.addAction(path.replace("&", "&&")).triggered.connect(lambda checked=False, target=path: self.copy_selected(target) if how == "copy" else self.move_selected(target))
        self.folder_popup = menu  # kept: a menu shown with popup() is gone when its last reference is
        menu.popup(QCursor.pos())

    def copy_selected(self, target: str) -> None:
        if self._messages.deferred(lambda: self.copy_selected(target)):
            return
        rows = self._messages.selected_rows()
        if not rows:
            return
        number = self._undoing.new_action()
        self.act_many(
            MESSAGE_COPY_MANY, lambda account, folder, messages: ManyTargetParameters(account, folder, target, messages, undo=number), self._state.targets(rows),
            f"Copied {counted(len(rows), 'message')} to {target}", "Could not copy", take_away=False,
        )

    def fill_move_menu(self) -> None:
        self.move_menu.clear()
        view = self._state.view
        if view.account is None:
            return
        row = self._messages.current_row()
        scheduled = self._state.in_scheduled_view(row)
        own, home = view.folder, view.account
        if row is not None and view.several_folders:  # in a search of several folders: as in the message's own folder and account (D-287)
            own, home = row.folder, self._state.account_of(row)
        across = None if home == view.account else home  # a folder of the account shown, or of the message's own account
        for info in self._state.folders.get(home, []):
            path = info.path
            if path == own or info.role in HERE_ONLY_ROLES or (scheduled and info.role not in SCHEDULED_TARGET_ROLES):
                continue  # a scheduled message goes back to Drafts or to Trash, nowhere else
            self.move_menu.addAction(path.replace("&", "&&")).triggered.connect(lambda checked=False, target=path: self.move_selected(target, across))  # "R&D", never "RD"
        if scheduled:
            return  # a scheduled message stays in its own account
        others = [place for place in self._state.folders if place != home]
        if others:
            self.move_menu.addSeparator()
        for place in others:  # the other accounts' folders, one submenu each (D-272)
            submenu = self.move_menu.addMenu(self._state.account_name(place).replace("&", "&&"))
            for info in self._state.folders.get(place, []):
                if info.role in HERE_ONLY_ROLES:
                    continue
                submenu.addAction(info.path.replace("&", "&&")).triggered.connect(
                    lambda checked=False, target=info.path, account=place: self.move_selected(target, account),
                )

    def move_selected(self, target: str, account: str | None = None) -> None:
        """Move the selected messages to this folder of the account shown (account None) or of another account (D-272)."""
        if self._messages.paused_at_edge(keyed=False, again=lambda: self.move_selected(target, account)):
            return
        if self._messages.deferred(lambda: self.move_selected(target, account)):
            return
        rows = self._messages.selected_rows()
        if not rows or self._state.view.account is None:
            return
        self.move_allowed(account, target, self._state.targets(rows))

    def move_allowed(self, account: str | None, target: str, targets: list[tuple[str, str, str]]) -> None:
        """Each message is checked as if the person moved it alone (in memory); those that may go are moved together, one command per
        folder, the others stay and the status line says why (the owner, D-178, D-287). account None: the folder of each message's own account."""
        going: list[tuple[str, str, str]] = []
        stayed: dict[str, int] = {}
        roles: dict[str, str] = {}  # the target's kind per account, looked up once (a selection may hold 100,000 messages)
        for item in dict.fromkeys(targets):
            place = item[0] if account is None else account
            if place not in roles:
                roles[place] = self._state.folder_role_of(place, target)
            why = self._may_not_go(item, place, target, roles[place])
            if why is None:
                going.append(item)
            else:
                stayed[why] = stayed.get(why, 0) + 1
        if not going:
            self._status.show(f"Nothing was moved: {next(iter(stayed), 'nothing was selected')}", error=any(not why.startswith(_THERE) for why in stayed))
            return
        kept = "".join(f". {counted(number, 'message')} stayed: {why}" for why, number in stayed.items())
        if account is None:
            self.move_many(target, going, kept)
        else:
            self.move_to(account, target, going, kept)

    @staticmethod
    def _may_not_go(item: tuple[str, str, str], account: str, target: str, role: str) -> str | None:
        """Why this message may not go to this folder (of this account, of this kind) when moved alone; None when it may."""
        source, folder, _message_id = item
        if (source, folder) == (account, target):
            return f"{_THERE}{target} already"
        if role == "outbox":
            return "a message is never moved into the Outbox"
        if role == "scheduled" and source != account:
            return "Scheduled takes only its own account's messages"  # as the folder list's drop allows (D-272)
        if folder == SCHEDULED_FOLDER_PATH and (source != account or role not in SCHEDULED_TARGET_ROLES):
            return "a scheduled message goes only to Drafts or Trash of its own account"
        return None

    def messages_dropped(self, account: str, target: str, messages: Sequence[Sequence[str]], rest: int = -1, source: str = "") -> None:
        """Messages were dragged to a folder of the folder list. rest (not -1): the drag was made while the list did not know every
        selected message yet; what was selected is taken once it does, in turn with the actions that wait for it, and all of it moves
        together (RV-206). When the list could not keep those places since the drag began, which messages they held cannot be told:
        nothing is moved, and that is said. account: where they go; messages: (folder, id) of the account source (default: account), or
        (account, folder, id) each, as a drag of several accounts gives them (D-272)."""
        source = source or account
        dropped = [(item[0], item[1], item[2]) if len(item) == 3 else (source, item[0], item[1]) for item in messages]
        self._messages.paused_at_edge(keyed=False)  # the next message is loaded and painted before the selection moves to it (D-266)
        if rest < 0:  # in its turn behind anything that waits (in order, D-146)

            def known() -> None:  # without those an action made before it has under way by then (no second action, D-146)
                pending = self._messages.model.pending
                targets = [item for item in dropped if item[2] not in pending]
                if targets:
                    self.move_allowed(account, target, targets)
                else:
                    self._status.show("Nothing was moved: an action on the messages is under way")

            self._messages.after_waiting(known)
            return
        if rest != self._messages.model.places_epoch:
            self._status.show(LOST_PLACES, error=True)
            return

        def go(chosen: list[SelectedMessage]) -> None:
            targets = self._state.targets(chosen)  # pending ones are left out already
            if not targets:
                self._status.show("Nothing was moved: an action on the messages is under way")
            else:
                self.move_allowed(account, target, targets)  # each message as if dropped alone (D-178, D-287)

        self._messages.hold_selected_places(go)

    def move_to(self, account: str, target: str, targets: list[tuple[str, str, str]], kept: str = "") -> None:
        """Messages that may go (move_allowed) to a folder of this account: those of the account itself with an ordinary move, those of
        other accounts message by message to it (D-272). kept: what stayed, for the status line."""
        here = [item for item in targets if item[0] == account]
        across = [item for item in targets if item[0] != account]
        if here:
            self.move_many(target, here, kept)
        if across:
            number = self._undoing.new_action()
            name = self._state.account_name(account)
            self.act_many(
                MESSAGE_MOVE_ACROSS, lambda source, folder, messages: AcrossParameters(source, folder, account, target, messages, undo=number), across,
                f"Moved {counted(len(across), 'message')} to {target} of {name}{kept}", "Could not move",  # whichever line comes last says what stayed
                doing=(f"Preparing to move {counted(len(across), 'message')} to {target} of {name}…", f"Moving to {target} of {name}"),
            )

    def move_many(self, target: str, targets: list[tuple[str, str, str]], kept: str = "") -> None:
        """A move of messages (by the menu or a drag): a scheduled message moved to Drafts goes back to being a draft (D-178), one by one;
        the others in one command per folder (R-08)."""
        unschedule = [item for item in targets if self._unschedules(item[0], item[1], target)]
        moves = [item for item in targets if item not in unschedule]
        finished = f"Moved {counted(len(targets), 'message')} to {target}{kept}"
        progress = _Progress(self._backend, self._status, [message_id for _, _, message_id in targets], f"Preparing to move {counted(len(targets), 'message')} to {target}…",
                             f"Moving to {target}", self, parts=int(bool(unschedule)) + int(bool(moves)))
        if unschedule:
            if not moves:
                self._undoing.new_action()  # an action of the person, though it is not undone: an Undo after it acts as it would at once
            self._messages.take_away([message_id for _, _, message_id in unschedule])
            done, failed = self._answers(len(unschedule), finished, "Could not move", progress)
            for account, folder, message_id in unschedule:
                on_success, on_error = self._each(message_id, done, failed)
                self._undoing.started()
                self._backend.ask(MAIL_UNSCHEDULE, MessageParameters(account, folder, message_id), on_success, on_error, owner=self, in_order=True)
        if moves:
            number = self._undoing.new_action()  # a scheduled message moved to Drafts is not undone (its schedule is gone from the message)
            self.act_many(MESSAGE_MOVE_MANY, lambda account, folder, messages: ManyTargetParameters(account, folder, target, messages, undo=number), moves, finished, "Could not move", progress=progress)

    def _unschedules(self, account: str, folder: str, target: str) -> bool:
        """Whether a move is the engine's unschedule: a scheduled message moved to Drafts goes back to being a draft (its schedule
        removed); everything else is a plain move (D-178)."""
        return folder == SCHEDULED_FOLDER_PATH and self._state.folder_role_of(account, target) == "drafts"

    # --- the whole folder -------------------------------------------------------------------------------------------------

    def mark_folder_read(self) -> None:
        """Mark every message of the folder being shown as read: at once, or in its turn behind what waits (in order, D-146), on this folder
        also when another is shown by then."""
        view = self._state.view
        if view.account is None or view.folder is None:
            return
        account, folder = view.account, view.folder
        self._messages.after_waiting(lambda: self._mark_read(account, folder))

    def _mark_read(self, account: str, folder: str) -> None:

        def done(result: MarkReadResult) -> None:
            try:
                changed = result.changed
                self._status.finished(f"Marked {counted(changed, 'message')} in {folder} as read" if changed else f"Nothing to mark in {folder}")
            finally:
                self._undoing.ended()

        def failed(error: ChronoMailError) -> None:
            try:
                self._status.report("Could not mark the messages", error)
            finally:
                self._undoing.ended()

        self._undoing.started()
        self._backend.ask(FOLDER_MARK_READ, FolderActionParameters(account, folder, undo=self._undoing.new_action()), done, failed, owner=self)

    def empty_folder(self) -> None:
        """Delete everything in Trash or Junk for good, after asking: at once, or in its turn behind what waits (in order, D-146), on this
        folder also when another is shown by then."""
        view = self._state.view
        if view.account is None or view.folder is None or view.folder_role not in ("trash", "junk"):
            return
        account, folder = view.account, view.folder
        self._messages.after_waiting(lambda: self._empty(account, folder))

    def _empty(self, account: str, folder: str) -> None:
        answer = QMessageBox.question(self._parent, "Empty folder", f"Delete all messages in {folder} for good? This cannot be undone.")
        if answer != QMessageBox.StandardButton.Yes:
            return

        def done(result: EmptyResult) -> None:
            try:
                self._status.finished(f"Deleted {counted(result.removed, 'message')} from {folder}")
            finally:
                self._undoing.ended()

        def failed(error: ChronoMailError) -> None:
            try:
                self._status.report("Could not empty the folder", error)
            finally:
                self._undoing.ended()

        self._undoing.new_action()  # an action of the person, given (it cannot be undone itself: an Undo after it acts as it would at once)
        self._undoing.started()  # an Undo pressed after it waits for it, as for every action
        self._backend.ask(FOLDER_EMPTY, FolderActionParameters(account, folder), done, failed, owner=self)

    # --- many messages at once ----------------------------------------------------------------------------------------------

    def act_many[P](
        self, command: TypedCommand[P, ManyResult], parameters: Callable[[str, str, tuple[str, ...]], P], targets: list[tuple[str, str, str]], finished: str,
        title: str, take_away: bool = True, each: Callable[[ManyResult], None] | None = None, doing: tuple[str, str] | None = None,
        progress: _Progress | None = None, selection_stays: bool = False,
    ) -> None:
        """An action on many messages (R-08): greyed at the key press (take_away), one command per account and folder, each message's row
        follows its fact; when every answer is in, one line: the summary, or how many could not be done and why (one reason, not one line each)."""
        groups: dict[tuple[str, str], list[str]] = {}
        for account, folder, message_id in targets:
            groups.setdefault((account, folder), []).append(message_id)
        if not groups:
            if progress is not None:
                progress.end()
            return
        if progress is None and doing is not None:
            progress = _Progress(self._backend, self._status, [message_id for _, _, message_id in targets], doing[0], doing[1], self)
        at_once = take_away and not any(self._state.confirmed_by_server(account) for account, _ in groups)  # POP3, Local Folders: no server's word to wait for
        if take_away:
            self._messages.take_away([message_id for _, _, message_id in targets], at_once=at_once, selection_stays=selection_stays)
        remaining, failures, total = len(groups), list[NotDone](), len(targets)
        model = self._messages.model

        def settle(done: list[str], failed: list[str], account: str) -> None:
            """The rows taken out at the key press: the done ones stay away, the others come back. A failure stops the same actions
            that wait their turn behind it (a held Delete key): they come back too, and say why (D-266)."""
            for message_id in done:
                model.done_early(message_id)
            for message_id in failed:
                model.come_back(message_id)
            if failed and at_once:
                self._backend.cancel_waiting(command.id, account, "Not done: an action before it could not be done")

        def finish() -> None:
            nonlocal remaining
            remaining -= 1
            if remaining:
                return
            if progress is not None:
                progress.end()  # before the last line: it never covers it
            if failures:
                reason = failures[0].reason if all(item.reason == failures[0].reason for item in failures) else f"{failures[0].reason} (and other reasons)"
                back = " and back in the list" if at_once else ""  # taken out at the key press: they came back (D-266)
                self._status.report(title, ChronoMailError(f"{len(failures):,} of {counted(total, 'message')}{back}: {reason}"))
            if finished:
                self._status.finished(finished, keep_error=bool(failures))

        for (account, folder), messages in groups.items():

            def answered(result: ManyResult, messages: list[str] = messages, account: str = account) -> None:
                try:
                    for message_id in messages:
                        model.clear_pending(message_id)  # done ones left with their fact; failed ones are back
                    not_done = {item.message for item in result.failed}
                    settle([message_id for message_id in messages if message_id not in not_done], [message_id for message_id in messages if message_id in not_done], account)
                    failures.extend(result.failed)
                    if result.gone or any(item.missing for item in result.failed):
                        self._status.warn_missing()  # a file gone here: one warning for the action, with the advice to repair the index (D-109)
                    if each is not None:
                        each(result)
                    finish()
                finally:
                    self._undoing.ended()  # always: an Undo waiting for it, and what waits behind that Undo, go on

            def refused(error: ChronoMailError, messages: list[str] = messages, account: str = account) -> None:
                try:
                    for message_id in messages:
                        model.clear_pending(message_id)
                    settle([], messages, account)
                    failures.extend(NotDone(message_id, str(error)) for message_id in messages)
                    if isinstance(error, MessageNotFoundError):
                        self._status.warn_missing()
                    finish()
                finally:
                    self._undoing.ended()

            self._undoing.started()
            self._backend.ask(command, parameters(account, folder, tuple(messages)), answered, refused, owner=self, in_order=True)
        if take_away:
            self._messages.drop_repeats()  # its commands are given: a held key's repeats that piled up meanwhile are thrown away (D-266)

    def _answers(self, count: int, finished: str, title: str, progress: _Progress | None = None) -> tuple[Callable[[object], None], Callable[[ChronoMailError], None]]:
        """The answers of an action on several messages, one per message: when all are in, failed ones too, the summary only when
        none failed, else the error stays in the red line."""
        remaining, failures = count, 0

        def finish() -> None:
            if remaining == 0:
                if progress is not None:
                    progress.end()
                self._status.finished(finished, keep_error=failures > 0)

        def done(result: object) -> None:
            nonlocal remaining
            remaining -= 1
            finish()

        def failed(error: ChronoMailError) -> None:
            nonlocal remaining, failures
            remaining -= 1
            failures += 1
            self._status.report(title, error)
            finish()

        return done, failed

    def _each(self, message_id: str, done: Callable[[object], None], failed: Callable[[ChronoMailError], None]) -> tuple[Callable[[object], None], Callable[[ChronoMailError], None]]:
        """The answers of one message's action: its action ended, so it is no longer greyed (when it went out of the view
        its fact took the row out before this answer came)."""

        def ended(result: object) -> None:
            try:
                self._messages.model.clear_pending(message_id)
                done(result)
            finally:
                self._undoing.ended()  # always: an Undo waiting for it, and what waits behind that Undo, go on

        def refused(error: ChronoMailError) -> None:
            try:
                self._messages.model.clear_pending(message_id)
                failed(error)
            finally:
                self._undoing.ended()

        return ended, refused
