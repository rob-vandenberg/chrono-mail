from collections.abc import Callable
from dataclasses import replace as changed
from typing import Literal

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMessageBox, QWidget

from chrono_mail.core import CertificateError, CertificateTrouble, ChronoMailError
from chrono_mail.engine.commands_accounts import WALLET_LABEL, WALLET_MOVE, AccountParameters, NoParameters, WalletLabelResult, WalletMoveResult
from chrono_mail.engine.commands_dav import DAV_SYNC, DavSyncSummary, SyncParameters
from chrono_mail.engine.commands_mail import MAIL_FETCH, MAIL_FIRST_FILL, MAIL_SETTLE, BlockedFolder, FetchResult, SettleParameters
from chrono_mail.engine.commands_outbox import MAIL_SEND_OUTBOX, SendOutboxParameters, SendOutboxResult
from chrono_mail.engine.commands_schedule import MAIL_SEND_DUE, MESSAGE_WAKE, SendDueParameters, SendDueResult, WakeParameters, WakeResult
from chrono_mail.engine.commands_watch import MAIL_WAIT, WaitParameters, WaitResult
from chrono_mail.engine.junkfilter import JUNK_LEARN_EXISTING, JunkLearnResult
from chrono_mail.ui.backend import Backend
from chrono_mail.ui.certificatequestions import questions_for, with_account
from chrono_mail.ui.mailstate import MailState
from chrono_mail.ui.messagelistpane import MessageListPane
from chrono_mail.ui.operations import ERRORS_TAB, OperationsWindow
from chrono_mail.ui.pimpages import PimPage
from chrono_mail.ui.prefs import InUse
from chrono_mail.ui.statusreport import StatusReport
from chrono_mail.core.words import counted

# --- Version ------------------------------------------------------------
__version__ = "mailchecking.py 4.8.666"

# --- Version history ----------------------------------------------------
# v4.8.666: a server whose certificate the person refused for good is skipped: its row ends as skipped, the Log says why; never in Errors,
#           never a red status line (receiving, sending, scheduled sends, the calendar sync, a message window's Send; D-299)
# v4.6.649: the status line after a mail check names the one account that failed, or gives each error once with the number of accounts;
#           a click on it opens the Operations window at the Errors tab (D-366)
# v4.4.608: a calendars row is named by the account's own name and what it holds: "Rob (Google Calendar)" (D-346)
# v4.4.605: Refresh is Send and Receive in every section; each calendar account has a row in the Operations window; a Refresh while one runs is ignored (D-344)
# v4.4.598: Event colours changed by a synchronisation (Google's, D-337) show at once; their problem in the status line when nothing else went wrong
# v4.2.460: Refresh in Calendar, Contacts and Tasks with nothing to synchronise reads nothing again: its line is no longer covered at once by
#           the section's count (the owner's report)
# v4.2.459: move_profile_wallet: a profile's passwords and key move to its own wallet name before anything reads them (D-274)
# v4.2.451: an account not included in Send and Receive takes part in nothing but its own refresh (refresh_account: Send and Receive,
#           Send, Receive; a calendars-only account synchronises): not in the refresh at start, the timer, the push, the All actions, the
#           Calendar Refresh or Send All; the per-account check timers are gone (D-059)
# v4.2.449: first_fill: a new account only receives (mail.first-fill, dav.sync receive_only), then the automatic refresh's clocks start again
#           from zero; its push waits for the next full check; check_mail removed: nothing checks by itself after a rebuild, a restore or an
#           import; no automatic calendar sync during an import; the server's new-mail signal leaves the fresh accounts out and,
#           during an import or a rebuild, is checked when that ends, never after a restore (D-300)
# v4.2.442: ask_after_send: a message window's Send stopped by a certificate asks once that window has closed; Connect sends that message (D-299)
# v4.2.441: a Refresh that meets a server whose certificate could not be verified (receiving, sending, the calendar sync) asks: Verify
#           certificate over the main window; Connect does that account's work again (UR-05, D-299)
# v4.2.419: went_online: a mail check, a send that reached a server or a calendar sync tried the internet; the check for updates goes along (D-293)
# v3.6.371: label_wallet at start: readable labels in the wallet (B-23, D-275)
# v3.5.348: A question with buttons of its own shows plain text (RV-167, without a filter on the whole program)
# v2.4.334: the last "(s)" texts counted one way (F1b)
# v2.4.333: every count is written one way, "1 message", "2 messages", "1,041" (core/words.py counted)
# v2.4.327: check_mail (after a rebuild, an import, a restore, a first account) only receives; a refresh a rebuild held back runs after it
#           with its own choice (D-245, the Windows computer's W6)
# v2.3.316: start_refresh: the refresh at start does its own choice of Settings > General (the owner)
# v2.3.315: Send only: a scheduled refresh only sends the Outbox (the calendars stay in step), and the server's "new mail" fetches nothing (the owner)
# v2.2.314: a refresh the person did not click (the timers, the check at start and after a rebuild) sends the Outbox first, as Refresh does,
#           unless Settings > General says Receive only; the server's "new mail" only fetches; send_outbox can send one message (B-21)
# v2.1.311: the busy bar names the learning by itself (the general rule): no hint of its own
# v2.1.310: learn_existing_junk tells when it is done (and the bar's hover text says what it does meanwhile)
# v2.1.308: the status line says how many new messages went to Junk; learn_existing_junk at start (D-238)
# v2.0.281: no automatic mail check while an index is rebuilt or filled in; one when it ends (D-229)
# v1.9.274: R-19 round 4: the accounts and change notices are their real types (MessageRow, AccountSummary, FolderInfo, TagInfo, Change); the fields are read by name, checked by Pyrefly
# v1.9.270: R-19: every engine call typed; the answers read by their fields
# v1.9.264: R-17: checking and sending mail as a part of its own (out of ui/mainwindow.py): Refresh, Send All, the general timer and the
#           timers of accounts with an interval of their own, the push of IMAP servers (IDLE), scheduled sending and snoozed mail coming
#           back, the Operations window, the questions about folders held back by a safety rule, the calendar synchronisation

DUE_CHECK_MS: int = 60_000
WATCH_SECONDS: int = 300
WATCH_RETRY_MS: int = 60_000
CALENDARS_WORDS: str = "Calendars, contacts and tasks"  # how the status line names what a calendar and contacts server keeps in step


def mail_check_line(problems: list[tuple[str, str]], account_name: Callable[[str], str]) -> str:
    """The status line of a mail check that went wrong (D-366): one account names that account; more accounts give each error once,
    in the order it came, with the number of accounts it happened to and no names."""
    accounts = list(dict.fromkeys(account_id for account_id, _ in problems))
    texts: dict[str, set[str]] = {}
    for account_id, text in problems:
        texts.setdefault(text, set()).add(account_id)
    if len(accounts) == 1:
        return f"Mail check: {account_name(accounts[0])}: " + "; ".join(texts)
    return "Mail check: " + "; ".join(f"{counted(len(ids), 'account')}: {text}" for text, ids in texts.items())


SettleChoice = Literal["delete_on_server", "restore_here", "remove_here", "keep_here"]
BLOCKED_QUESTIONS: dict[str, tuple[str, tuple[tuple[str, SettleChoice, str], ...]]] = {  # kind -> question, (button, choice, what was done)
    "missing_here": (
        "{count} messages that you deleted in Chrono Mail are still in {folder} on the server of {account}. What should happen?",
        (("Delete them on the server too", "delete_on_server", "deleted on the server"), ("Bring them back here", "restore_here", "brought back")),
    ),
    "gone_from_server": (
        "{count} messages in {folder} of {account} are gone from the server, but are still here. What should happen?",
        (("Remove them here too", "remove_here", "removed here"), ("Keep them here", "keep_here", "kept and uploaded again")),
    ),
}


def ask_choice(parent: QWidget, title: str, text: str, buttons: list[str]) -> int | None:
    """A question with buttons of its own: the position of the button that was clicked, None when the window was closed."""
    box = QMessageBox(QMessageBox.Icon.Question, title, text, QMessageBox.StandardButton.NoButton, parent)
    box.setTextFormat(Qt.TextFormat.PlainText)  # the text may hold server and mail words: never markup (RV-167)
    made = [box.addButton(label, QMessageBox.ButtonRole.AcceptRole) for label in buttons]
    box.exec()
    clicked = box.clickedButton()
    return next((position for position, button in enumerate(made) if button is clicked), None)


class MailChecking(QObject):
    """Sending and receiving: the owner of the timers, the waits for new mail, the Operations window's rounds and the calendar sync."""

    new_mail = Signal(object)  # a check brought new mail: {account id: count}
    went_online = Signal()  # a Refresh tried to reach a server (a mail check, a send that reached one, a calendar sync): updates may be looked for (D-293)

    def __init__(
        self, backend: Backend, state: MailState, status: StatusReport, prefs_in_use: InUse, messages: MessageListPane, refresh: QAction, auto: QAction,
        pages: dict[str, PimPage], section: Callable[[], str], parent: QWidget,
    ) -> None:
        super().__init__(parent)
        self._backend: Backend = backend
        self._state: MailState = state
        self._status: StatusReport = status
        self._prefs: InUse = prefs_in_use
        self._messages: MessageListPane = messages
        self._refresh: QAction = refresh  # greyed while a check runs
        self._auto: QAction = auto  # Refresh automatically
        self._pages: dict[str, PimPage] = pages
        self._section: Callable[[], str] = section
        self._parent: QWidget = parent
        self.operations: OperationsWindow = OperationsWindow(self._operation_name, prefs_in_use.settings, parent)
        self.checking: bool = False
        self.sending: bool = False  # Send All is running
        self.importing: bool = False  # an import runs: mail checks wait (a check meanwhile could store a message the import stores again)
        self.rebuilding: bool = False  # an index is rebuilt or filled in: the automatic checks wait (D-229)
        self._held_refresh: str | None = None  # the choice of a refresh the rebuild held back (send_receive or receive): it runs afterwards
        self.dav_syncing: bool = False
        self._mail_fills: set[str] = set()  # new accounts whose first fill waits for a running check (D-300)
        self._news_held: bool = False  # a server told of new mail while an import or a rebuild held the checks back: checked after it
        self._calendar_fills: set[str] = set()  # ... for a running calendar sync
        self.fresh: set[str] = set()  # new accounts not yet taken in by a full refresh: no new-mail signal checks them, nor waits for theirs (D-300)
        self._known_accounts: set[str] | None = None  # the accounts of the last load (None before the first)
        self.watching: set[str] = set()  # accounts with a wait for new mail in progress
        self.no_push: set[str] = set()  # accounts whose server cannot tell about new mail
        self.quitting: bool = False
        self._asking_blocked: bool = False  # a question about a folder held back by a safety rule is open
        self._sync_summary: str = ""  # what Refresh in a section brought in, said with that section's count once it has read its list again
        self.due_timer: QTimer = QTimer(self)
        self.due_timer.timeout.connect(self.run_due)
        self.due_timer.start(DUE_CHECK_MS)
        self.timer: QTimer = QTimer(self)
        self.timer.timeout.connect(self.check_on_general_interval)
        if prefs_in_use.read().auto_check:
            self.timer.start(self.auto_minutes() * 60 * 1000)
        auto.toggled.connect(self._toggle_auto_check)

    def stop(self) -> None:
        """The program ends: no more checks and no more waits for new mail."""
        self.quitting = True
        self.due_timer.stop()

    def auto_minutes(self) -> int:
        return self._prefs.read().auto_check_minutes  # 1 to 240, checked where it is read

    # --- timers and waits ------------------------------------------------------------------------------------------

    def accounts_loaded(self) -> None:
        """The accounts were loaded: the waits for new mail follow them. An account that came since the last
        load (added, imported, restored) is fresh until the next full refresh takes it in (D-300)."""
        current = {account.account_id for account in self._state.all_accounts}
        if self._known_accounts is not None:
            self.fresh |= current - self._known_accounts
        self._known_accounts = current
        self.start_watchers()

    def _may_wait(self, account_id: str) -> bool:
        """An IMAP account included in Send and Receive, not new: its server's news of new mail is waited for (D-059, D-300). An account
        unticked, removed or new since stops its wait the next time it answers."""
        account = next((item for item in self._state.all_accounts if item.account_id == account_id), None)
        return account is not None and account.kind == "imap" and account.in_send_receive and account_id not in self.fresh

    def _included(self) -> set[str]:
        """The accounts that take part in Send and Receive (every refresh but an account's own, D-059)."""
        return {account.account_id for account in self._state.all_accounts if account.in_send_receive}

    def start_watchers(self) -> None:
        """For every IMAP account: wait for the server to report new mail (IDLE) and check at once when it does."""
        if not self._auto.isChecked():
            return
        for account in self._state.mail_accounts():
            if account.kind == "imap" and account.in_send_receive and account.account_id not in self.fresh:
                self._watch(account.account_id)

    def _watch(self, account_id: str) -> None:
        if account_id in self.watching or self.quitting or account_id in self.no_push or not self._may_wait(account_id):
            return
        self.watching.add(account_id)

        def waited(result: WaitResult) -> None:
            self.watching.discard(account_id)
            if not result.supported:
                self.no_push.add(account_id)  # this server cannot tell: the timer checks
                return
            if self._auto.isChecked() and not self.quitting:
                if result.changed and self._prefs.read().scheduled_refresh != "send":
                    self._news_of_mail()  # news of incoming mail: fetched (never when the person chose to send only)
                self._watch(account_id)

        def failed(error: ChronoMailError) -> None:
            self.watching.discard(account_id)
            if not self.quitting and self._auto.isChecked():
                QTimer.singleShot(WATCH_RETRY_MS, lambda: self._watch(account_id))  # a lost connection is tried again after a pause

        self._backend.ask(MAIL_WAIT, WaitParameters(account_id, WATCH_SECONDS), waited, failed, owner=self, waiting=True)

    def _toggle_auto_check(self, on: bool) -> None:
        self._prefs.keep(changed(self._prefs.read(), auto_check=on))
        if on:
            self.start_watchers()
            self.timer.start(self.auto_minutes() * 60 * 1000)
        else:
            self.timer.stop()

    def take_in_auto_check(self, on: bool) -> None:
        """Settings OK changed the automatic check or its interval."""
        if on and self._auto.isChecked():
            self.timer.start(self.auto_minutes() * 60 * 1000)  # a new interval
        self._auto.setChecked(on)

    def run_due(self) -> None:
        """Every minute: send the scheduled messages whose time has come and bring snoozed messages back."""
        if not self._state.accounts or self.quitting:
            return
        changes = {"sent": 0, "woken": 0}

        def finish() -> None:
            if changes["sent"] or changes["woken"]:
                self._status.finished(f"{counted(changes['sent'], 'scheduled message')} sent, {counted(changes['woken'], 'snoozed message')} back")

        def sent(result: SendDueResult) -> None:
            changes["sent"] = result.sent
            for text in result.failed:
                self._status.show(f"Scheduled message: {text}", error=True)
            for trouble in result.certificates:  # Connect sends that account's Outbox (a one-off waits there; a repeating one goes at its next try)
                self._ask_about(trouble, lambda account=trouble.account: self.send_outbox(account=account or None))
            self._backend.ask(MESSAGE_WAKE, WakeParameters(), woke, lambda error: finish(), owner=self)

        def woke(result: WakeResult) -> None:
            changes["woken"] = result.woken
            finish()

        self._backend.ask(MAIL_SEND_DUE, SendDueParameters(), sent, lambda error: self._status.report("Scheduled messages", error), owner=self)

    def rebuild_running(self, running: bool) -> None:
        """An index is rebuilt or filled in: the timers and the push skip their turn (Refresh still works); when it ends, the refresh it held back
        runs with its own choice (the one at start, a timer's); nothing else: a rebuild never checks by itself (D-229, D-300)."""
        was, self.rebuilding = self.rebuilding, running
        if was and not running:
            held, self._held_refresh = self._held_refresh, None
            news, self._news_held = self._news_held, False
            if held is not None:
                self.scheduled_refresh(None, how=held)  # it fetches what the news was about too
            elif news:
                self._news_of_mail()  # a server told of new mail meanwhile, and tells it only once

    def restore_running(self, running: bool) -> None:
        """A restore starts or ends: no mail checks meanwhile, as during an import; news of new mail that came meanwhile is not checked after
        it, since the restore changed the accounts it was about and nothing checks by itself after a restore (D-300)."""
        if not running:
            self._news_held = False  # before the end of the hold: nothing is checked after it
        self.import_running(running)

    def import_running(self, running: bool) -> None:
        """An import starts or ends: no mail checks meanwhile, and Refresh is off."""
        self.importing = running
        self._refresh.setEnabled(not running and not self.checking)
        if not running and self._news_held:
            self._news_held = False
            self._news_of_mail()  # a server told of new mail meanwhile, and tells it only once

    # --- send and receive ----------------------------------------------------------------------------------------------

    def _news_of_mail(self) -> None:
        """An IMAP server told of new mail: every account is checked, except the fresh ones, which keep their whole interval after their first
        fill (D-300). During an import or a rebuild it is remembered and checked when that ends, since the server tells it only once."""
        if self.quitting:
            return
        if self.importing or self.rebuilding:
            self._news_held = True
            return
        mail = (set(self._state.mail_account_ids()) & self._included()) - self.fresh
        calendars_only = {account.account_id for account in self._state.all_accounts if account.kind == "dav"} & self._included() - self.fresh
        self.check_accounts(mail, also_calendars=calendars_only)

    def first_fill(self, mail: set[str], calendars: set[str]) -> None:
        """The first fill of new accounts (D-300): only what their servers have comes here, nothing is sent, deleted or changed there, the
        Outbox is never touched. When it is done the automatic refresh's clocks start again from zero, so the first full refresh comes a
        whole interval later; until that full refresh they are fresh. mail: the accounts whose mail comes; calendars: whose calendars."""
        self.fresh |= mail | {account.account_id for account in self._state.all_accounts if account.kind == "dav" and account.account_id in calendars}
        if mail:
            self.check_accounts(mail, first_fill=True)
        if calendars:
            self.sync_calendars(calendars, receive_only=True)

    def _restart_clocks(self) -> None:
        """After a first fill: the automatic refresh counts again from now (D-300)."""
        if self.quitting:
            return
        if self._auto.isChecked():
            self.timer.start(self.auto_minutes() * 60 * 1000)

    def _calendars_only(self) -> set[str]:
        return {account.account_id for account in self._state.all_accounts if account.kind == "dav"}

    def refresh_account(self, account_id: str, how: str) -> None:
        """The Refresh menu's entry of one account, whether it is included in Send and Receive or not (D-059): send_receive (its Outbox, then
        its mail and calendars), send (its Outbox), receive (its mail and calendars); a calendars-only account synchronises."""
        if account_id in self._calendars_only():
            self.sync_calendars({account_id}, manual=True)
            return
        if how == "receive":
            self.check_accounts({account_id}, manual=True)
            return
        if how == "send":
            self.send_outbox(manual=True, account=account_id)
            return
        self.send_outbox(then=lambda: self.check_accounts({account_id}, manual=True, new_round=False), manual=True, account=account_id)

    def start_refresh(self) -> None:
        """The refresh when the program starts: what Settings > General chose for it."""
        self.scheduled_refresh(None, how=self._prefs.read().start_refresh)

    def scheduled_refresh(self, only: set[str] | None, also_calendars: set[str] | None = None, how: str | None = None) -> None:
        """A refresh the person did not click: Send and Receive, exactly as Refresh (the Outbox of these accounts first, then their mail),
        or only receive, or only send, as Settings > General says (B-21; Send only keeps the calendars in step, they are no mail). It never brings
        the Operations window forward."""
        how = how or self._prefs.read().scheduled_refresh
        if how == "send":
            calendars = None if only is None else only | (also_calendars or set())
            if not (self.importing or self.checking or self.sending or self.dav_syncing) and self._state.calendar_accounts(self._included() if calendars is None else calendars):
                self._begin_operations(False)  # the calendars' rows belong to this round as well (D-344)
            self.sync_calendars(calendars)
            if not (self.importing or self.sending):
                self.send_outbox(account=next(iter(only)) if only is not None and len(only) == 1 else None)
            return
        if self.rebuilding and not self.importing:  # it runs, with its own choice, when the rebuild is done
            self._held_refresh = "send_receive" if "send_receive" in (how, self._held_refresh) else how
            return
        if how != "send_receive" or self.importing or (self.checking or self.sending):
            self.check_accounts(only, also_calendars=also_calendars)
            return

        def receive() -> None:
            self.check_accounts(only, new_round=False, also_calendars=also_calendars)
            self._settle_operations()  # nothing to check: the round ends with the send

        self.send_outbox(then=receive, account=next(iter(only)) if only is not None and len(only) == 1 else None)

    def send_and_receive(self) -> None:
        """Refresh, in every section: first send what waits in the Outbox, then check every account and synchronise its calendars, task lists
        and address books (D-344). Refresh stays greyed out meanwhile; pressed while a send and receive runs, it does nothing."""
        if self.checking or self.sending or self.dav_syncing:
            return  # one runs already: the busy bar shows it
        self._refresh.setEnabled(False)

        if self.importing:
            return
        self._begin_operations(True)  # the window opens for calendars too, also with no mail account

        def receive() -> None:
            if not self.checking:
                self._refresh.setEnabled(not self.importing)
            self.check_accounts(None, manual=True, new_round=False)
            self._settle_operations()  # nothing to check: the round ends with the send

        self.send_outbox(then=receive, manual=True)

    def send_outbox(
        self, then: Callable[[], None] | None = None, manual: bool = False, account: str | None = None, message: str | None = None, now: bool = False,
    ) -> None:
        """Send All: the messages that wait in the Outbox (scheduled ones, and delayed ones whose countdown runs, wait for their time). Manual:
        the person asked for it (the Operations window may open). account: only its Outbox; message: only that one, now (B-21). Nothing is
        sent while an import runs (then still follows). now: also the delayed ones whose countdown runs (Quit)."""
        senders: tuple[str, ...] = ()  # one message chosen, or the Outbox at Quit: as the person asked
        if account is not None and message is None and not now:
            senders = (account,)  # that account's own messages, also from a shared Local Folders Outbox
        elif message is None and not now:
            senders = tuple(sorted(self._included() - self._calendars_only()))  # Send All: the accounts included in Send and Receive (D-059)
        if self.importing or (message is None and not now and not senders):
            if then is not None:
                then()
            return
        self._begin_operations(manual)
        self.sending = True

        def done(result: SendOutboxResult) -> None:
            self.sending = False
            sent, failed, accounts = result.sent, result.failed, result.failed_accounts
            for position, text in enumerate(failed):
                self._finish_operation(accounts[position] if position < len(accounts) else "", "send", text)
            for position, text in enumerate(result.skipped):  # the person's own choice: never an error (D-299)
                self.operations.skip(result.skipped_accounts[position] if position < len(result.skipped_accounts) else "", "send", text)
            for trouble in result.certificates:  # Connect sends that account's Outbox again (D-299)
                self._ask_about(trouble, lambda account=trouble.account: self.send_outbox(account=account or None))
            self.operations.finish_all("send")
            if failed:
                self._status.show("Sending: " + "; ".join(failed), error=True)
            elif sent:
                self._status.show(f"Sent {counted(sent, 'message')} from the Outbox")
            if sent:
                self.went_online.emit()  # only a send that reached a server: an empty Outbox connects nowhere
            if then is not None:
                then()
            else:
                self._settle_operations()

        def failed(error: ChronoMailError) -> None:
            self.sending = False
            self._status.report("Could not send the Outbox", error)
            self._finish_operation("", "send", str(error))
            self.operations.finish_all("send")
            if then is not None:
                then()
            else:
                self._settle_operations()

        self._backend.ask(MAIL_SEND_OUTBOX, SendOutboxParameters(account, message, now, senders), done, failed, owner=self)

    def ask_after_send(self, trouble: CertificateTrouble, message_id: str) -> None:
        """A message window's Send stopped by the outgoing server's certificate: the message waits in the Outbox, and the Verify certificate
        window asks now the message window has closed; Connect sends exactly that message (D-299). A certificate the person refused for good
        is their own choice: said plainly, never as an error, and never asked about."""
        if trouble.refused:
            self._status.show(f"The message waits in your Outbox: you chose Do not connect for the certificate of {trouble.host}")
            return
        self._status.show(f"The message waits in your Outbox: the certificate of {trouble.host} could not be verified", error=True)
        questions_for(self._backend).ask(trouble, lambda: self.send_outbox(manual=True, account=trouble.account or None, message=message_id), by_person=True)

    def _ask_about(self, trouble: CertificateTrouble, again: Callable[[], None]) -> None:
        """A Refresh met a server whose certificate could not be verified: Verify certificate asks over the main window as soon as it is on
        screen (never twice for one server, never again after Do not connect in this run); Connect does that work again (UR-05, D-299)."""
        questions_for(self._backend).ask(trouble, again)

    def check_on_general_interval(self) -> None:
        """The automatic refresh: every account included in Send and Receive (D-059)."""
        self.scheduled_refresh(None)

    def check_accounts(
        self, only: set[str] | None, manual: bool = False, new_round: bool = True, also_calendars: set[str] | None = None, first_fill: bool = False,
    ) -> None:
        """Check these accounts (all when None) for new mail, and bring their calendars, task lists and address books in step (also_calendars: the
        accounts of calendars only that the general timer adds). Manual: the person asked for it (the Operations window may open); new_round False:
        it goes on from a send (Refresh), whose rows stay. first_fill: new accounts, which only receive (D-300); their calendars are not touched
        here. Nothing is checked while an import runs."""
        if self.importing or (self.rebuilding and not (manual or first_fill)):
            return  # the timers and the push skip their turn; the refresh a rebuild held back runs after it
        self._messages.load_contact_addresses()  # Refresh also brings contacts that came from a server
        if only is None:
            only = self._included()  # all: those included in Send and Receive (D-059)
        mail_ids = set(self._state.mail_account_ids())
        wanted = only & mail_ids
        if not first_fill:
            if new_round and not self.checking and (wanted or self._state.calendar_accounts(only | (also_calendars or set()))):
                self._begin_operations(manual)  # the calendars' rows belong to this round (D-344); nothing to do: no window
            self.sync_calendars(only | (also_calendars or set()), manual=manual)  # a Refresh says what came of the calendars too
        if self.checking and first_fill:
            self._mail_fills |= wanted  # it runs when the check under way is done
            return
        if self.checking or not wanted:
            return
        if new_round:
            self._begin_operations(manual)
        for account_id in sorted(wanted, key=self._state.account_name):
            self.operations.add(account_id, "receive")
        if not first_fill:
            self.fresh -= wanted  # a full check of these accounts starts: they are fresh no more (D-300)
        self.checking = True
        self._refresh.setEnabled(False)
        remaining = set(wanted)
        totals = {"new": 0, "junk": 0}
        new_by_account: dict[str, int] = {}
        problems: list[tuple[str, str]] = []  # (account, what went wrong)
        blocked: list[tuple[str, BlockedFolder]] = []  # (account, folder held back by a safety rule)

        def finish() -> None:
            self.checking = False
            self._refresh.setEnabled(not self.importing)
            if first_fill:
                self._restart_clocks()
            else:  # a full check: the new accounts it took in may now wait for new mail, and need no first fill any more
                self._mail_fills -= wanted
                self.start_watchers()
            if problems:
                self._status.show(mail_check_line(problems, self._state.account_name), error=True, to_errors=True)
            else:
                junk = f", {totals['junk']} moved to Junk" if totals["junk"] else ""
                self._status.show(f"Mail checked: {counted(totals['new'], 'new message')}{junk}" if totals["new"] else "Mail checked: nothing new")
            self.new_mail.emit(new_by_account)
            if not self._asking_blocked:  # a check during an open question (the timer) does not ask a second time
                self._asking_blocked = True
                try:
                    for account_id, item in blocked:
                        self.ask_about_blocked(account_id, item)
                finally:
                    self._asking_blocked = False
            self._settle_operations()  # new mail came as "mailbox changed": the list and the numbers of that mailbox follow (D-146)
            waiting, self._mail_fills = self._mail_fills, set()
            if waiting:
                self.check_accounts(waiting, first_fill=True)

        def make_done(account_id: str) -> Callable[[FetchResult], None]:
            def done(result: FetchResult) -> None:
                totals["new"] += result.downloaded
                totals["junk"] += result.junked
                new_by_account[account_id] = result.downloaded
                own = list(result.failed)
                blocked.extend((account_id, item) for item in result.blocked)
                if result.aborted:
                    own.append(result.aborted)
                problems.extend((account_id, text) for text in own)
                self._finish_operation(account_id, "receive", "; ".join(own) if own else None)
                remaining.discard(account_id)
                if not remaining:
                    finish()

            return done

        def make_failed(account_id: str) -> Callable[[ChronoMailError], None]:
            def failed(error: ChronoMailError) -> None:
                if isinstance(error, CertificateError) and error.trouble.refused:  # the person's own choice: skipped, never an error (D-299)
                    self.operations.skip(account_id, "receive", str(error))
                    remaining.discard(account_id)
                    if not remaining:
                        finish()
                    return
                if isinstance(error, CertificateError):  # Connect checks that account again (D-299)
                    self._ask_about(with_account(error.trouble, account_id), lambda: self.check_accounts({account_id}, first_fill=first_fill))
                problems.append((account_id, str(error)))
                self._finish_operation(account_id, "receive", str(error))
                remaining.discard(account_id)
                if not remaining:
                    finish()

            return failed

        self._status.show("Checking for mail…")
        command = MAIL_FIRST_FILL if first_fill else MAIL_FETCH
        for account_id in list(remaining):
            self._backend.ask(command, AccountParameters(account_id), make_done(account_id), make_failed(account_id), owner=self, checking=True)
        self.went_online.emit()

    def learn_existing_junk(self) -> None:
        """At start: the junk filter learns once from the mail already kept in each place (D-238); the status line follows how far it is."""

        def done(result: JunkLearnResult) -> None:
            if result.places:
                self._status.show(f"Junk filter: learned from {result.places} mailbox{'es' if result.places != 1 else ''}")

        def failed(error: ChronoMailError) -> None:
            self._status.report("Junk filter: learning from your mail", error)

        self._backend.ask(JUNK_LEARN_EXISTING, NoParameters(), done, failed, owner=self)

    def move_profile_wallet(self, then: Callable[[], None]) -> None:
        """At start, before the key is read: a profile made before 4.2.459 has its passwords and key moved to its own wallet name (D-274);
        what could not be moved is said in the status line. Then the start goes on, also after a failure."""

        def done(result: WalletMoveResult) -> None:
            if result.left:
                self._status.show(f"Damaged in the wallet, left under this profile's old name: {'; '.join(result.left)}.", error=True)
            then()

        def failed(error: ChronoMailError) -> None:
            self._status.report("Could not move this profile's passwords in the wallet", error)
            then()

        self._backend.ask(WALLET_MOVE, NoParameters(), done, failed, owner=self)

    def label_wallet(self) -> None:
        """At start: Chrono Mail's entries in the wallet get labels a person can read (B-23). Silent: only labels change, and one that
        could not be written is tried again at the next start."""

        def done(result: WalletLabelResult) -> None:
            pass

        def failed(error: ChronoMailError) -> None:
            pass

        self._backend.ask(WALLET_LABEL, NoParameters(), done, failed, owner=self)

    def ask_about_blocked(self, account_id: str, item: BlockedFolder) -> None:
        """A safety rule held an IMAP folder back: the person decides, and the account is synchronised with that answer."""
        kind, folder, count = item.kind, item.folder, item.count
        if kind not in BLOCKED_QUESTIONS:
            return
        name = self._state.account_name(account_id)
        question, answers = BLOCKED_QUESTIONS[kind]
        chosen = ask_choice(self._parent, "Messages out of step", question.format(count=f"{count:,}", folder=folder, account=name), [label for label, _, _ in answers])
        if chosen is None:
            return  # asked again at the next check
        _, choice, done_text = answers[chosen]

        def done(result: FetchResult) -> None:
            self._status.finished(f"{folder} of {name}: {counted(count, 'message')} {done_text}")  # its "mailbox changed" fetches again

        self._status.show(f"{folder} of {name}: synchronising…")
        self._backend.ask(MAIL_SETTLE, SettleParameters(account_id, folder, choice), done, lambda error: self._status.report(f"Could not settle {folder}", error), owner=self)

    # --- the Operations window -------------------------------------------------------------------------------------------------

    def show_operations(self) -> None:
        self.operations.show()
        self.operations.raise_()
        self.operations.activateWindow()

    def show_errors(self) -> None:
        """A click on the error line of a mail check: the Operations window at its Errors tab (D-366)."""
        self.operations.tabs.setCurrentIndex(ERRORS_TAB)
        self.show_operations()

    def _operation_name(self, account_id: str, direction: str) -> str:
        """The name of a row: the address and the protocol, as "rob@example.com (POP3)"."""
        if direction == "calendars":  # its own name and what it holds: "Rob (Google Calendar)", "Rob (Google Contacts)" (D-346)
            found = next((item for item in self._state.all_accounts if item.account_id == account_id), None)
            return f"{found.own_name} ({found.calendar_kind})" if found is not None else account_id
        account = self._state.account(account_id)
        protocol = "SMTP" if direction == "send" else account.kind.upper() if account is not None else ""
        return f"{self._state.account_name(account_id)} ({protocol})" if protocol else self._state.account_name(account_id)

    def _show_operations_quietly(self) -> None:
        """Open the Operations window without taking the keyboard from what the person is doing."""
        if self.operations.isVisible():
            return
        self.operations.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.operations.show()
        self.operations.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)

    def _begin_operations(self, manual: bool) -> None:
        """A send and receive starts: the rows of the last one go and the window opens when that is wanted; only one the
        person started (manual: Refresh) brings it to the front with the keyboard focus."""
        if self.checking or self.sending:
            return
        self.operations.begin_round()
        if not self._prefs.read().operations_show_on_send_receive:
            return
        if manual:
            self.show_operations()
        else:
            self._show_operations_quietly()

    def activity(self, account_id: str, direction: str, step: str, done: object, total: object) -> None:
        self.operations.step(account_id, direction, step, done if isinstance(done, int) else None, total if isinstance(total, int) else None)

    def _finish_operation(self, account_id: str, direction: str, error: str | None) -> None:
        self.operations.finish(account_id, direction, error)
        if error is not None and self._prefs.read().operations_show_on_error:
            self._show_operations_quietly()

    def _settle_operations(self) -> None:
        """Everything is done: the window closes itself when that is wanted, but stays after an error when errors show it."""
        if self.checking or self.sending or self.dav_syncing or self.operations.running() or not self.operations.isVisible():
            return
        if self.operations.round_errors and self._prefs.read().operations_show_on_error:
            return
        if self._prefs.read().operations_hide_when_done:
            self.operations.hide()

    # --- calendars, contacts and tasks ----------------------------------------------------------------------------------------

    def page_status(self, page: PimPage, text: str) -> None:
        """A section says how many items it shows: only the section on the screen writes the status line (a hidden one that re-read its list
        must not cover what the shown one says), and right after Refresh brought something in, what came of it goes in front."""
        if self._pages.get(self._section()) is not page:
            return
        if self._sync_summary:
            text, self._sync_summary = f"{self._sync_summary}. {text}", ""
        self._status.show(text)

    def refresh_calendars(self) -> None:
        """Refresh in Calendar, Contacts and Tasks: bring every calendar, task list and address book in step with its server, and say so."""
        if not self._state.calendar_accounts():  # nothing to synchronise: nothing is read again (D-146), so the section's count never covers the line
            self._status.show("No account has a calendar and contacts server; what is on this computer is shown")
            return
        if not self._state.calendar_accounts(self._included()):
            self._status.show("Every account with calendars is left out of Send and Receive; Mail's Refresh menu refreshes one by itself")
            return
        if self.dav_syncing:
            self._status.show(f"{CALENDARS_WORDS}: synchronising…")  # one synchronisation at a time: the one under way will tell
            return
        self.sync_calendars(None, manual=True)

    def _calendar_buttons(self, enabled: bool) -> None:
        for page in self._pages.values():
            page.act_refresh.setEnabled(enabled)

    def sync_calendars(self, only: set[str] | None = None, manual: bool = False, receive_only: bool = False) -> None:
        """Bring the calendars, task lists and address books of the accounts that have a server (all, or only these) in step with it, in the
        background, one synchronisation at a time. Manual (Refresh in a section): the status line says it runs and what came of it. receive_only:
        the first fill of new accounts (D-300), which waits for a synchronisation under way. Never by itself while an import runs."""
        if self.importing and not manual:
            return
        accounts = self._state.calendar_accounts(self._included() if only is None else only)  # all: those included in Send and Receive (D-059)
        if self.dav_syncing and receive_only:
            self._calendar_fills |= set(accounts)
            return
        if self.dav_syncing or not accounts:
            return
        self.dav_syncing = True
        for account in accounts:
            self.operations.add(account, "calendars")  # each account its own row (D-344)
        if not receive_only:  # a full synchronisation of these accounts starts: one of calendars only is fresh no more (D-300)
            self.fresh -= {account.account_id for account in self._state.all_accounts if account.kind == "dav" and account.account_id in accounts}
        self._calendar_buttons(False)  # greyed while it runs, never hidden
        if manual:
            self._status.show(f"{CALENDARS_WORDS}: synchronising…")

        def done(result: tuple[DavSyncSummary, ...]) -> None:
            self.dav_syncing = False
            self._calendar_buttons(True)
            self._messages.load_contact_addresses()  # contacts that came from a server get their icon in the message list at once
            rows = list(result)
            for row in rows:
                if row.certificate is not None:  # Connect synchronises that account again (D-299)
                    self._ask_about(row.certificate, lambda account=row.account: self.sync_calendars({account}, manual, receive_only))
            problems = [text for row in rows for text in row.errors] or [text for row in rows for text in row.colour_errors]  # the colours' only when nothing else went wrong (D-337)
            pulled = sum(row.pulled for row in rows)
            removed = sum(row.deleted_here for row in rows)
            sent = sum(row.pushed + row.deleted_on_server + row.made_on_server for row in rows)
            gone = sum(row.removed for row in rows)  # whole collections the server confirmed deleted (R-25)
            recoloured = sum(row.recoloured for row in rows)  # Google's event colours (D-337)
            changed_here = pulled + removed + gone + sum(row.created for row in rows) + recoloured
            parts = [text for count, text in (
                (pulled, f"{pulled} added or changed here"), (removed, f"{removed} removed here"), (gone, f"{counted(gone, 'calendar or list', 'calendars or lists')} gone from the server, removed here"),
                (sent, f"{sent} sent to the server"), (recoloured, f"{counted(recoloured, 'colour')} changed"),
            ) if count]
            summary = f"{CALENDARS_WORDS}: " + ", ".join(parts) if parts else f"{CALENDARS_WORDS} are up to date"
            for row in rows:  # each account's row: done, skipped by the person's choice (D-299), or its error in the Errors tab (D-344)
                if row.skipped:
                    self.operations.skip(row.account, "calendars", row.skipped)
                    continue
                trouble = list(row.errors) or list(row.colour_errors)
                self._finish_operation(row.account, "calendars", "; ".join(trouble) if trouble else None)
            for account in accounts:
                if not any(row.account == account for row in rows):
                    self._finish_operation(account, "calendars", None)
            if problems:
                pass  # in the Operations window, never a red status line (D-344)
            elif manual and changed_here and self._section() in self._pages:
                self._sync_summary = summary  # said with the count of the shown section once it has read its list again
            elif manual:
                self._status.show(summary)
            if changed_here:
                for page in self._pages.values():
                    page.refresh()
            ended()

        def failed(error: ChronoMailError) -> None:
            self.dav_syncing = False
            self._calendar_buttons(True)
            for account in accounts:
                if isinstance(error, CertificateError) and error.trouble.refused:  # the person's own choice: never an error (D-299)
                    self.operations.skip(account, "calendars", str(error))
                else:
                    self._finish_operation(account, "calendars", str(error))  # in the Operations window (D-344)
            if isinstance(error, CertificateError):
                self._ask_about(error.trouble, lambda: self.sync_calendars(only, manual, receive_only))
            ended()

        def ended() -> None:
            self._settle_operations()  # the window closes when everything is done, calendars included
            if receive_only:
                self._restart_clocks()
            waiting, self._calendar_fills = self._calendar_fills, set()
            if waiting:
                self.sync_calendars(waiting, receive_only=True)

        parameters = SyncParameters(accounts=tuple(accounts), receive_only=receive_only)  # always named: the engine's "all" would take accounts left out too
        self._backend.ask(DAV_SYNC, parameters, done, failed, owner=self)
        self.went_online.emit()
