import dataclasses
import html
import uuid
from collections.abc import Callable
from typing import Literal, override

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QWidget,
    QVBoxLayout,
)

from chrono_mail.config import Pop3Options
from chrono_mail.core import AccountKind, CertificateError, CertificateTrouble, ChronoMailError
from chrono_mail.engine.commands_accounts import (
    ACCOUNT_CHECK, ACCOUNT_EDIT, ACCOUNT_FORGET_CERTIFICATE, ACCOUNT_FORGET_CERTIFICATES, ACCOUNT_STORED_SECRETS, ACCOUNT_TRUST_CERTIFICATE, AccountCheckResult,
    AccountEditParameters, AccountParameters, AccountSummary, StoredSecrets, TrustParameters,
)
from chrono_mail.engine.commands_dav import ACCOUNT_SET_DAV, SetDavParameters
from chrono_mail.engine.commands_google import GOOGLE_CANCEL_SIGN_IN, GOOGLE_SIGN_IN, CancelParameters, SignInParameters, SignInResult
from chrono_mail.engine.commands_imap import ACCOUNT_FOLDERS, ACCOUNT_SET_FOLDERS, FolderAccount, FolderChoice, SetFolders
from chrono_mail.engine.commands_local import ACCOUNT_SET_STORAGE, StorageParameters
from chrono_mail.engine.commands_dav import DAV_FIND, DAV_LINK, FindParameters, FoundServer, LinkParameters
from chrono_mail.ui import forms
from chrono_mail.ui.backend import Backend
from chrono_mail.ui.certificatequestions import questions_for
from chrono_mail.ui.colours import green, red_style
from chrono_mail.ui.forms import part
from chrono_mail.ui.foundfolders import FolderTicks
from chrono_mail.ui.passwordfield import EDITED, make_password_field, show_stored, typed
from chrono_mail.ui.servercopies import ServerCopies
from chrono_mail.ui.serverfields import ServerFields, kind_of, security_of, start_values_of, test_result_text
from chrono_mail.core.words import counted

from chrono_mail.ui.infomark import InfoMark, info_marks
# --- Version ------------------------------------------------------------
__version__ = "accountedit.py 4.8.668"

# --- Version history ----------------------------------------------------
# v4.8.668: Server copies is three tick boxes, shared with Add account (the owner, D-373)
# v4.8.665: the certificates line counts the refused ones too; Forget certificates forgets both (the owner, Q155, D-299)
# v4.6.648: a stored password or client secret shows as 16 dots, which are never sent; nothing stored: an empty field (D-365)
# v4.6.646: a Google account: Client ID and Client secret on the General tab, below Google account; Save changes them for every Google
#           account of the same Google address (B-34, D-364)
# v4.5.626: The old signature field is gone: templates and signatures are chosen per account on Settings > Templates and Signatures (B-24, D-358)
# v4.4.603: Shown as, Sign-in name; a calendar account shows its sign-in on the General tab, read-only; a Google account says whom it signed in as, without sign-in name and password fields (D-342)
# v4.4.593: a Google account: its server, user name and password greyed; Find becomes Sign in with Google, for when Google ends the sign-in (D-335)
# v4.4.536: Send reminder emails via Chrono Mail or Server, per account on this computer (D-313)
# v4.4.514: Send confirmation emails via: greyed only when certain beyond doubt; a server that does not announce it can be chosen (D-310)
# v4.4.510: Send confirmation emails via Chrono Mail or Server replaces the two radio buttons (D-310)
# v4.4.505: Calendars and contacts: "Answers to invitations are sent by: the server / Chrono Mail", starting on what the server announces;
#           an (i) when Chrono Mail is chosen for a server that sends them itself (D-310)
# v4.2.451: General has the tick "Include this account in Send and Receive", for every kind of account, instead of "Check this account every" (D-059)
# v4.2.447: Test connection and the calendar server's check always check the certificates themselves; the test after Connect uses the
#           answer; Connect without the tick takes back the account's kept certificate (D-299)
# v4.2.441: a server whose certificate could not be verified asks at once (Verify certificate) after Test connection and the calendar
#           server's check; Connect tests or looks again; the three Look at the … certificate… buttons are gone (UR-05, D-299)
# v4.2.437: the calendar server's password field has the eye (UR-03, D-296)
# v4.0.376: built from its Qt Designer form (ui/forms/account_edit.ui, D-276) with every tab in it; the tabs and rows an account of this kind
#           has not are taken out (before, the unused Server copies page of an IMAP account was drawn over the tabs at the top left); its
#           smallest width follows the size factor and never cuts a text off
# v3.6.350: a server's error text is shown as text, never markup (D-259)
# v2.4.334: the last "(s)" texts counted one way (F1b)
# v2.4.333: every count is written one way, "1 message", "2 messages", "1,041" (core/words.py counted)
# v2.1.308: General: Filter junk mail (D-238)
# v1.9.272: Look at the calendar server's certificate asks with kind https (it pretended to be IMAP)
# v1.9.271: R-19: every engine call typed; the account is an AccountSummary; the changes are typed (AccountEditParameters with only what differs, SetFolders, SetDavParameters)
# v1.1.243: The Servers tab is the shared ServerFields (the same as Add account): the port follows Security as there, a typed port stays; Test
#           connection uses the stored passwords when none was typed (never asked for again); the account kinds by name (R-05)
# v1.1.214: Calendars and contacts lists the folders of the server with a tick each, filled when the editor opens; the ticks are applied on Save (D-187)
# v1.1.213: Outgoing mail: Use the same user name and password as for incoming mail; no help lines (D-186)
# v1.1.212: An account of calendars and contacts only has two tabs: General (its account name) and Calendars and contacts (D-185)
# v1.1.211: Account name above Your name (was Name), as in Add account (D-184)
# v1.1.210: Find calendars, contacts and tasks: checks the address typed, or looks for the server; the ticked folders are kept in step (D-181)
# v0.0.72: Accepted certificates belong to one server (host and port)
# v0.0.66: Tab for the calendar and contacts server
# v0.0.51: Colour scheme and style settings, dark mode, icons that suit both schemes
# v0.0.45: Local Folders: POP3 accounts can keep their mail in a shared mailbox
# v0.0.44: check interval and the folders of an IMAP account
# v0.0.43: accepted certificates
# v0.0.31: IMAP accounts have no server copies tab
# v0.0.20: Initial dialog for changing an account



def differing[T](wanted: T, stored: object) -> T | None:
    """A value for account.edit: what the person chose, or None (left as it is) when it is what is stored."""
    return None if wanted == stored else wanted


class AccountEditDialog(QDialog):
    """Changes an account: name, address, servers, new passwords and what happens to mail on the server.
    The stored mail is not touched. A password field left empty keeps the stored password."""

    def __init__(self, backend: Backend, account: AccountSummary, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._backend: Backend = backend
        self._account: AccountSummary = account
        self.dav_changed: bool = False  # the calendar and contacts server was changed: the caller should synchronise
        self._google_ticket: str = ""  # the Google sign-in under way (D-335)
        kind = kind_of(account)
        calendars_only = kind is AccountKind.DAV  # no mail: only its name and its calendar server can be changed
        self.setWindowTitle(f"Account: {account.email_address or account.shown_name}")
        form = forms.fill(self, "account_edit", {"servers": self._server_fields, "serverCopies": self._server_copies, "davFolders": FolderTicks, **info_marks("answersInfo", "remindersInfo")})  # D-276
        self.tabs: QTabWidget = part(form, QTabWidget, "tabs")

        general = part(form, QFormLayout, "generalForm")
        self.account_name: QLineEdit = part(form, QLineEdit, "accountName")
        self.account_name.setText(account.account_name)
        self.name: QLineEdit = part(form, QLineEdit, "yourName")
        self.name.setText(account.display_name)
        self.email: QLineEdit = part(form, QLineEdit, "email")
        self.email.setText(account.email_address)
        self.in_send_receive: QCheckBox = part(form, QCheckBox, "inSendReceive")
        self.in_send_receive.setChecked(account.in_send_receive)
        self.junk_filter: QCheckBox = part(form, QCheckBox, "junkFilter")
        self.junk_filter.setChecked(account.junk_filter)
        sign_in = account.dav_username or account.incoming_username  # what this calendar account signs in with
        self.sign_in_name: QLineEdit | None = None
        if calendars_only:  # the mail fields keep their stored values (nothing about them is sent) and are never shown
            for field in (self.name, self.email, self.junk_filter):
                general.setRowVisible(field, False)
            self.sign_in_name = QLineEdit(sign_in)  # the account itself, read-only: changed with its password, or by signing in again (D-342)
            self.sign_in_name.setReadOnly(True)
            label = QLabel("Google account" if account.google else "Sign-in name")
            tip = ("The Google account you signed in with; Sign in with Google on the Calendars and contacts tab signs in again" if account.google
                   else "What you sign in to the server with; changed on the Calendars and contacts tab, with its password")
            for widget in (label, self.sign_in_name):
                widget.setToolTip(tip)
            general.insertRow(1, label, self.sign_in_name)
        self.google_client_id: QLineEdit | None = None
        self.google_client_secret: QLineEdit | None = None
        if account.google:  # its own Google project (D-364); one sign-in, so also its other part's (Calendar and Contacts)
            shared = "; Save changes it for every Google account of this Google address, which share one sign-in"
            self.google_client_id = QLineEdit(account.google_client_id)
            self.google_client_id.setToolTip("The client ID of your Google project" + shared)
            self.google_client_secret = QLineEdit()
            self.google_client_secret.setToolTip("The client secret of your Google project; the dots stand for the stored one, which stays unless you type another" + shared)
            make_password_field(self.google_client_secret)
            general.insertRow(2, "Client ID", self.google_client_id)
            general.insertRow(3, "Client secret", self.google_client_secret)
        storage = part(form, QComboBox, "storage")
        self.storage: QComboBox | None = None
        if kind is AccountKind.POP3:  # an IMAP account always has the folders of its server
            self.storage = storage
            self.storage.addItem("A mailbox of its own, with its own folders", "own")
            self.storage.addItem("Local Folders, together with the other accounts that keep their mail there", "local")
            self.storage.setCurrentIndex(max(0, self.storage.findData(account.storage)))
        else:
            general.setRowVisible(storage, False)

        fields = self.servers
        self.username, self.password, self.same_login = fields.username, fields.password, fields.same_login
        self.incoming_host, self.incoming_port, self.incoming_security = fields.incoming_host, fields.incoming_port, fields.incoming_security
        self.outgoing_host, self.outgoing_port, self.outgoing_security = fields.outgoing_host, fields.outgoing_port, fields.outgoing_security
        self.outgoing_username, self.outgoing_password = fields.outgoing_username, fields.outgoing_password
        self.test_button: QPushButton = part(form, QPushButton, "testConnection")
        self.trusted: list[str] = list(account.trusted_certificates)
        self.refused: list[str] = list(account.refused_certificates)  # refused for good: Do not connect with Don't ask me again (D-299)
        self.certificates_label: QLabel = part(form, QLabel, "certificates")
        self.forget_certificates_button: QPushButton = part(form, QPushButton, "forgetCertificates")
        self._show_certificates()

        self.dav_url: QLineEdit = part(form, QLineEdit, "davUrl")
        self.dav_url.setText(account.dav_url)
        self.dav_username: QLineEdit = part(form, QLineEdit, "davUsername")
        self.dav_username.setText(account.dav_username)
        if calendars_only:  # its own sign-in name, the one the General tab shows
            self.dav_username.setPlaceholderText(f"({account.incoming_username})" if account.incoming_username else "")
        elif account.incoming_username:  # the incoming mail's sign-in name, named (D-342)
            self.dav_username.setPlaceholderText(f"(the same as for incoming mail: {account.incoming_username})")
        self.dav_password: QLineEdit = part(form, QLineEdit, "davPassword")
        make_password_field(self.dav_password)
        self.dav_result: QLabel = part(form, QLabel, "davResult")
        self.dav_result.setTextFormat(Qt.TextFormat.RichText)
        self.dav_check_button: QPushButton = part(form, QPushButton, "findDav")
        self.dav_folders: FolderTicks = part(form, FolderTicks, "davFolders")
        self.answers_send: QCheckBox = part(form, QCheckBox, "answersSend")
        self.answers_by: QComboBox = part(form, QComboBox, "answersBy")
        self.answers_info: InfoMark = part(form, InfoMark, "answersInfo")
        self.answers_by.addItem("Chrono Mail", "chrono")
        self.answers_by.addItem("Server", "server")
        self.answers_send.setChecked(account.invitation_answers != "none" or account.dav_always_answers)
        self.answers_by.setCurrentIndex(self.answers_by.findData(self._answers_way()))
        self.answers_send.toggled.connect(self._answers_warning)
        self.dav_url.textChanged.connect(self._answers_warning)
        self._answers_warning()
        self.reminders_send: QCheckBox = part(form, QCheckBox, "remindersSend")
        self.reminders_by: QComboBox = part(form, QComboBox, "remindersBy")
        self.reminders_info: InfoMark = part(form, InfoMark, "remindersInfo")
        self.reminders_by.addItem("Chrono Mail", "chrono")
        self.reminders_by.addItem("Server", "server")
        self.reminders_send.setChecked(account.reminder_emails != "none")
        self.reminders_by.setCurrentIndex(self.reminders_by.findData("server" if account.reminder_emails == "server" else "chrono"))
        self.reminders_send.toggled.connect(self._reminders_follow)
        self.dav_url.textChanged.connect(self._reminders_follow)
        self._reminders_follow()
        self._dav_found: FoundServer | None = None  # the folders shown, as the server gave them
        if account.google:  # Google sign-in, no sign-in name and password: the one thing to do is to sign in again when Google asks (D-335)
            self.dav_url.setEnabled(False)
            dav_form = part(form, QFormLayout, "davForm")
            for field in (self.dav_username, self.dav_password):
                dav_form.setRowVisible(field, False)  # Google's sign-in replaces them (D-342)
            self.signed_in: QLabel = QLabel(f"Signed in with Google as {sign_in}")
            self.signed_in.setTextFormat(Qt.TextFormat.PlainText)
            calendars_layout = part(form, QVBoxLayout, "calendarsLayout")
            calendars_layout.insertWidget(calendars_layout.indexOf(self.dav_check_button), self.signed_in)
            self.dav_check_button.setText("Sign in with Google")
            self.dav_check_button.setToolTip("Opens Google's sign-in page in your web browser; needed again when Google ends the sign-in")
            self.dav_check_button.clicked.connect(self._google_sign_in)
        else:
            self.dav_check_button.clicked.connect(self._check_dav)

        self.folder_table: QTableWidget | None = None
        self._folders_loaded: dict[str, tuple[bool, str]] = {}  # server folder -> (synchronised, chosen role) as they were
        self.folders_label: QLabel = part(form, QLabel, "foldersNote")

        # the tabs this kind of account has; the others are taken out (their fields keep the stored values and send nothing)
        wanted = {
            "serversPage": not calendars_only,  # its server is the calendar server, on the Calendars and contacts tab
            "calendars": kind is not AccountKind.LOCAL,
            "folders": kind is AccountKind.IMAP,
            "copies": kind is AccountKind.POP3,  # copies on the server are a POP3 matter; an IMAP account is the server's mail
        }
        for name, keep in wanted.items():
            if not keep:
                page = part(form, QWidget, name)
                self.tabs.removeTab(self.tabs.indexOf(page))
                page.hide()
        if kind is not AccountKind.LOCAL and account.dav_url:
            self._find_dav_folders(loading=True)
        if kind is AccountKind.IMAP:
            self.folder_table = part(form, QTableWidget, "folderTable")
            self.folder_table.setColumnCount(3)
            self.folder_table.setHorizontalHeaderLabels(["Synchronise", "Folder on the server", "Used as"])
            self.folder_table.verticalHeader().hide()
            self.folder_table.horizontalHeader().setStretchLastSection(True)
            self.folder_table.setColumnWidth(0, 100)
            self.folder_table.setColumnWidth(1, 280)
            self._backend.ask(ACCOUNT_FOLDERS, FolderAccount(self._account.account_id), self._folders_arrived, self._folders_failed, owner=self)

        self.result_label: QLabel = part(form, QLabel, "result")
        self.result_label.setTextFormat(Qt.TextFormat.RichText)
        buttons = part(form, QDialogButtonBox, "buttons")
        self.save_button = buttons.button(QDialogButtonBox.StandardButton.Save)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        forms.smallest(self, 560)  # its texts are never cut off, also at the largest size
        self.test_button.clicked.connect(self._test)
        self.forget_certificates_button.clicked.connect(self._forget_certificates)
        self._backend.ask(ACCOUNT_STORED_SECRETS, AccountParameters(account.account_id), self._show_stored, lambda _error: None, owner=self)  # unknown: the fields stay empty

    def _show_stored(self, stored: StoredSecrets) -> None:
        """16 dots in each field whose password or secret is stored, an empty field where none is (D-365); a field typed in meanwhile is left as it is."""
        pairs = [(self.password, stored.incoming), (self.outgoing_password, stored.outgoing), (self.dav_password, stored.dav)]
        if self.google_client_secret is not None:
            pairs.append((self.google_client_secret, stored.google_secret))
        for field, held in pairs:
            if not field.property(EDITED):
                show_stored(field, held)

    def _server_copies(self, parent: QWidget) -> QWidget:
        """The three tick boxes of Server copies (shared with Add account, D-373), made at their place in the form."""
        account = self._account
        self.copies = ServerCopies(parent, Pop3Options(account.leave_on_server, account.remove_after_days, account.delete_days, account.remove_when_deleted))
        return self.copies.widget

    def _server_fields(self, parent: QWidget) -> QWidget:
        """The incoming and outgoing server boxes (shared with Add account), made at their place in the form."""
        account = self._account
        self.servers = ServerFields(parent, kind_of(account), editing=True, start=start_values_of(account))
        return self.servers.widget

    def _google_sign_in(self) -> None:
        """Google's sign-in page in the browser; once signed in with this account's address, its folders are loaded again (D-335). While it
        waits the button stops it, and so does closing the window."""
        if self._google_ticket:
            self._stop_google()
            return
        self._google_ticket = ticket = uuid.uuid4().hex
        self.dav_check_button.setText("Stop waiting for Google")
        self.dav_result.setText("Waiting for you to sign in to Google in your web browser…")

        def ended() -> None:
            if self._google_ticket == ticket:
                self._google_ticket = ""
                self.dav_check_button.setText("Sign in with Google")

        def done(_: SignInResult) -> None:
            ended()
            self.dav_changed = True  # signed in again: the caller synchronises it
            self._find_dav_folders(loading=True)

        def failed(error: ChronoMailError) -> None:
            ended()
            self.dav_result.setText(f"<span style='{red_style()}'>{str(error).replace('<', '&lt;')}</span>")

        self._backend.ask(GOOGLE_SIGN_IN, SignInParameters(account=self._account.account_id, ticket=ticket), done, failed, owner=self)

    def _stop_google(self) -> None:
        """The sign-in under way stops and keeps nothing; its answer then says so."""
        if self._google_ticket:
            self._backend.ask(GOOGLE_CANCEL_SIGN_IN, CancelParameters(self._google_ticket), lambda _: None, lambda _: None)

    @override
    def done(self, result: int) -> None:
        self._stop_google()  # Save, Cancel or the close button: a sign-in still waiting is stopped (D-335)
        super().done(result)

    def _check_dav(self) -> None:
        self._find_dav_folders(loading=False, fresh=True)  # the person's check: the certificates with the usual checks only (D-299)

    def _find_dav_folders(self, loading: bool, fresh: bool = False) -> None:
        """Ask the server which folders it has and show them with their ticks (kept in step now; all for a new address). Loading: when the editor
        opens, for the stored server. Nothing is saved before Save (D-187)."""
        self.dav_check_button.setEnabled(False)
        self.dav_result.setText("Loading the folders from the server…" if loading else "Looking…")
        account_id = self._account.account_id
        username, password = self.dav_username.text().strip(), typed(self.dav_password) or None

        def again() -> None:
            self._find_dav_folders(loading)

        def found(result: FoundServer) -> None:
            self.dav_check_button.setEnabled(True)
            self._ask_about(result.certificate, again, fresh)
            if not result.folders:
                problem = result.problem or "No calendars, contacts or tasks were found on the incoming mail server or the domain of the address"
                self.dav_result.setText(f"<span style='{red_style()}'>{problem.replace('<', '&lt;')}.</span>")
                return
            self._dav_found = result
            self.dav_folders.show_folders(result.folders)
            self.dav_url.setText(result.url)
            self.dav_result.setText("" if loading else f"<span style='color:{green()}'><b>✓</b> {counted(len(result.folders), 'folder')} found. The ticks take effect with Save.</span>")

        def failed(error: ChronoMailError) -> None:
            self.dav_check_button.setEnabled(True)
            self.dav_result.setText(f"<span style='{red_style()}'>{str(error).replace('<', '&lt;')}</span>")
            if isinstance(error, CertificateError):
                self._ask_about(error.trouble, again, fresh)

        self._backend.ask(DAV_FIND, FindParameters(account_id, self.dav_url.text().strip(), username, password, fresh), found, failed, owner=self)

    def _dav_link(self) -> LinkParameters | None:
        """What Save sends when the folders shown belong to the address in the field and the ticks or the server details changed."""
        found = self._dav_found
        url = self.dav_url.text().strip()
        if found is None or found.url != url:
            return None
        account = self._account
        username = self.dav_username.text().strip()
        same_server = url == account.dav_url and username == account.dav_username and not typed(self.dav_password)
        if same_server and not self.dav_folders.changed():
            return None
        return LinkParameters(account.account_id, url, self.dav_folders.left_out(), found.pin, username, typed(self.dav_password) or None)

    def _dav_values(self) -> SetDavParameters | None:
        """The values for account.set-dav when something about the server changed."""
        account = self._account
        url, username = self.dav_url.text().strip(), self.dav_username.text().strip()
        if url == account.dav_url and username == account.dav_username and not typed(self.dav_password):
            return None
        return SetDavParameters(account.account_id, url, username, typed(self.dav_password) or None)

    # --- layout -------------------------------------------------------------------------------------------

    # --- commands -------------------------------------------------------------------------------------------

    def _answers_way(self) -> str:
        """Who sends the mails with the box ticked, as the account stands (D-310)."""
        account = self._account
        if not self.dav_url.text().strip():
            return "chrono"
        if account.dav_always_answers or account.invitation_answers == "server":
            return "server"
        return "server" if account.dav_auto_schedule and account.invitation_answers != "chrono" else "chrono"

    def _answers_warning(self) -> None:
        """What can be chosen here: greyed only when certain beyond doubt (D-310). A server that always sends these mails leaves no choice; without
        a calendar server only Chrono Mail can send them, and the box stays free; anything else is free. Each greyed part says why in its (i)."""
        account = self._account
        has_server = bool(self.dav_url.text().strip())  # as typed in this window: a server linked just now counts
        always = has_server and account.dav_always_answers
        if always:
            reason = "This server always sends these mails itself; that cannot be turned off."
            self.answers_send.setChecked(True)
        elif not has_server:
            reason = "This account has no calendar server: Chrono Mail sends these mails."
        else:
            reason = ""
        self.answers_send.setEnabled(not always)
        if reason:
            self.answers_by.setCurrentIndex(self.answers_by.findData(self._answers_way()))
        self.answers_by.setEnabled(not reason and self.answers_send.isChecked())
        self.answers_info.explain("Confirmation emails", reason, self.answers_by)

    def _reminders_follow(self) -> None:
        """Greyed only when certain (D-313): without a calendar server only Chrono Mail can send them, and the box stays free."""
        has_server = bool(self.dav_url.text().strip())
        if not has_server:
            self.reminders_by.setCurrentIndex(self.reminders_by.findData("chrono"))
        self.reminders_by.setEnabled(has_server and self.reminders_send.isChecked())
        self.reminders_info.explain("Reminder emails", "" if has_server else "This account has no calendar server: Chrono Mail sends these mails.", self.reminders_by)

    def _reminders_value(self) -> str | None:
        """Who sends the reminder emails, when the person changed it."""
        chosen = str(self.reminders_by.currentData()) if self.reminders_send.isChecked() else "none"
        return None if chosen == self._account.reminder_emails else chosen

    def _answers_value(self) -> str | None:
        """Who mails the answers, when the person changed it from what the account has now (empty: as the server announces)."""
        account = self._account
        if account.dav_always_answers and self.dav_url.text().strip():
            return None  # nothing to choose: the stored choice stays
        if self.answers_send.isChecked() and not self.answers_by.isEnabled():
            return "" if account.invitation_answers == "none" else None  # sent, and nothing to choose who by
        chosen = str(self.answers_by.currentData()) if self.answers_send.isChecked() else "none"
        now = account.invitation_answers or ("server" if account.dav_auto_schedule else "chrono")
        return None if chosen == now else chosen

    def _values(self) -> AccountEditParameters | None:
        """Only what differs from the stored account (and the passwords that were typed); None: nothing changed."""
        account = self._account
        parameters = AccountEditParameters(
            account.account_id,
            display_name=differing(self.name.text().strip(), account.display_name),
            account_name=differing(self.account_name.text().strip(), account.account_name),
            email_address=differing(self.email.text().strip(), account.email_address),
            username=differing(self.username.text().strip(), account.incoming_username),
            password=typed(self.password) or None,
            incoming_host=differing(self.incoming_host.text().strip(), account.incoming_host),
            incoming_port=differing(self.incoming_port.value(), account.incoming_port),
            incoming_security=differing(security_of(self.incoming_security.currentData()), account.incoming_security),
            outgoing_username=differing(self.outgoing_username.text().strip(), account.outgoing_username),
            outgoing_password=typed(self.outgoing_password) or None,
            outgoing_host=differing(self.outgoing_host.text().strip(), account.outgoing_host),
            outgoing_port=differing(self.outgoing_port.value(), account.outgoing_port),
            outgoing_security=differing(security_of(self.outgoing_security.currentData()), account.outgoing_security),
            leave_on_server=differing(self.copies.leave.isChecked(), account.leave_on_server),
            remove_after_days=differing(self.copies.after_days.isChecked(), account.remove_after_days),
            delete_days=differing(self.copies.days.value(), account.delete_days),
            remove_when_deleted=differing(self.copies.when_deleted.isChecked(), account.remove_when_deleted),
            in_send_receive=differing(self.in_send_receive.isChecked(), account.in_send_receive),
            outgoing_same_login=differing(self.same_login.isChecked(), account.outgoing_same_login),
            junk_filter=differing(self.junk_filter.isChecked(), account.junk_filter),
            invitation_answers=self._answers_value(),
            reminder_emails=self._reminders_value(),
            google_client_id=differing(self.google_client_id.text().strip(), account.google_client_id) if self.google_client_id is not None else None,
            google_client_secret=(typed(self.google_client_secret).strip() or None) if self.google_client_secret is not None else None,
        )
        return None if parameters == AccountEditParameters(account.account_id) else parameters

    def _folders_failed(self, error: ChronoMailError) -> None:
        self.folders_label.setText(f"<span style='{red_style()}'>The folders could not be listed: {html.escape(str(error))}</span>")

    def _folders_arrived(self, result: tuple[FolderChoice, ...]) -> None:
        table = self.folder_table
        if table is None:
            return
        choices = list(result)
        self.folders_label.setText("Folders that are not synchronised are not shown here; mail already stored stays. A folder can be told to be the Sent, Drafts, Trash, Junk or Archive folder.")
        table.setRowCount(len(choices))
        for row, choice in enumerate(choices):
            name = choice.server_name
            shown = QTableWidgetItem()
            shown.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            shown.setCheckState(Qt.CheckState.Checked if choice.shown else Qt.CheckState.Unchecked)
            if name.upper() == "INBOX":
                shown.setFlags(Qt.ItemFlag.ItemIsEnabled)  # the Inbox is always synchronised
            table.setItem(row, 0, shown)
            label = QTableWidgetItem(name)
            label.setFlags(Qt.ItemFlag.ItemIsEnabled)
            table.setItem(row, 1, label)
            roles = QComboBox()
            automatic = choice.automatic_role
            roles.addItem(f"Automatic ({automatic})" if automatic != "other" else "Automatic (an ordinary folder)", "")
            for value, text in (("sent", "Sent"), ("drafts", "Drafts"), ("trash", "Trash"), ("junk", "Junk"), ("archive", "Archive")):
                roles.addItem(text, value)
            roles.setCurrentIndex(max(0, roles.findData(choice.chosen_role)))
            roles.setEnabled(name.upper() != "INBOX")
            table.setCellWidget(row, 2, roles)
            self._folders_loaded[name] = (choice.shown, choice.chosen_role)

    def _folder_changes(self) -> SetFolders | None:
        """What the person changed in the table: folders to show, to hide, and roles (None: nothing)."""
        table = self.folder_table
        if table is None or not self._folders_loaded:
            return None
        show: list[str] = []
        hide: list[str] = []
        roles: list[str] = []
        for row in range(table.rowCount()):
            name_item, shown_item, chooser = table.item(row, 1), table.item(row, 0), table.cellWidget(row, 2)
            if name_item is None or shown_item is None:
                continue
            name = name_item.text()
            wanted = shown_item.checkState() == Qt.CheckState.Checked
            role = str(chooser.currentData() or "") if isinstance(chooser, QComboBox) else ""
            was_shown, was_role = self._folders_loaded.get(name, (wanted, role))
            if wanted != was_shown:
                (show if wanted else hide).append(name)
            if role != was_role:
                roles.append(f"{name}={role}")
        if not (show or hide or roles):
            return None
        return SetFolders(self._account.account_id, tuple(show), tuple(hide), tuple(roles))

    def _show_certificates(self) -> None:
        count, refused = len(self.trusted), len({pin.rpartition('=')[2] for pin in self.refused})  # a refusal holds at every port of its server: counted once
        if count and refused:
            text = f"{counted(count, 'server certificate')} accepted and {counted(refused, 'server certificate')} refused for this account."
        elif count:
            text = f"{counted(count, 'server certificate')} accepted for this account."
        elif refused:
            text = f"{counted(refused, 'server certificate')} refused for this account."
        else:
            text = "No server certificate was accepted or refused for this account: the usual checks apply."
        if count or refused:
            text += " Each answer holds only for the server it was given for, and only for exactly that certificate; when that server shows another one, Chrono Mail asks again."
        self.certificates_label.setText(text)
        self.forget_certificates_button.setEnabled(count + refused > 0)

    def _ask_about(self, trouble: CertificateTrouble | None, again: Callable[[], None], fresh: bool = False) -> None:
        """A server whose certificate could not be verified: the Verify certificate window asks at once; Connect does the work again (D-299)."""
        if trouble is not None:
            questions_for(self._backend).ask(
                trouble, again, self, self._keep, kept=lambda: self.trusted, fresh=fresh, refuse=self._refused_now, refused=lambda: self.refused,
            )

    def _refused_now(self, pin: str) -> None:
        """Do not connect with Don't ask me again: the account refuses it (the questions keep it there); the line here follows (D-299)."""
        if pin not in self.refused:
            self.refused.append(pin)
        if pin in self.trusted:
            self.trusted.remove(pin)  # refusing it takes back accepting it
        self._show_certificates()

    def _keep(self, pin: str, keep: bool) -> None:
        """Don't ask me again: the certificate is kept with this account for good (or, Connect without it, taken back), and the list of accepted
        certificates here follows."""
        server, _, fingerprint = pin.rpartition("=")
        host, _, port = server.rpartition(":")

        def done(result: AccountSummary) -> None:
            self.trusted = list(result.trusted_certificates)
            self.refused = list(result.refused_certificates)
            self._show_certificates()

        command = ACCOUNT_TRUST_CERTIFICATE if keep else ACCOUNT_FORGET_CERTIFICATE
        self._backend.ask(command, TrustParameters(self._account.account_id, host, int(port), fingerprint), done, self._certificate_failed, owner=self)

    def _certificate_failed(self, error: ChronoMailError) -> None:
        self.result_label.setText(f"<span style='{red_style()}'>{html.escape(str(error))}</span>")

    def _forget_certificates(self) -> None:
        if QMessageBox.question(self, "Certificates", "Forget every accepted and refused certificate of this account? Servers with such certificates can no longer be reached until you accept them again, and a refused one is asked about again.") != QMessageBox.StandardButton.Yes:
            return

        def done(result: AccountSummary) -> None:
            self.trusted = []
            self.refused = []
            self._show_certificates()
            self.result_label.setText("The certificates were forgotten.")

        self._backend.ask(ACCOUNT_FORGET_CERTIFICATES, AccountParameters(self._account.account_id), done, self._certificate_failed, owner=self)

    def _test(self) -> None:
        """Test connection: it always checks the certificates itself, whatever was answered before (D-299)."""
        self._check(fresh=True)

    def _retest(self) -> None:
        """The test after Connect: with what was answered."""
        self._check(fresh=False)

    def _check(self, fresh: bool) -> None:
        """The servers as they are in the boxes now; a password not typed is the stored one, taken by the engine (never asked for again)."""
        if not self.test_button.isEnabled():
            return  # a test runs (a Connect ends in another one once it is answered)
        self.test_button.setEnabled(False)
        self.result_label.setText("Testing…")
        parameters = dataclasses.replace(self.servers.check_parameters(self._account.account_id, tuple(self.trusted)), fresh=fresh)

        def done(result: AccountCheckResult) -> None:
            self.test_button.setEnabled(True)
            self.result_label.setText(test_result_text(result))
            self._ask_about(result.incoming_certificate, self._retest, fresh)
            self._ask_about(result.outgoing_certificate, self._retest, fresh)

        def failed(error: ChronoMailError) -> None:
            self.test_button.setEnabled(True)
            self.result_label.setText(f"<span style='{red_style()}'>{html.escape(str(error))}</span>")

        self._backend.ask(ACCOUNT_CHECK, parameters, done, failed, owner=self)

    def _storage_change(self) -> Literal["own", "local"] | None:
        """The new place for the mail when the choice was changed."""
        if self.storage is None:
            return None
        chosen: Literal["own", "local"] = "local" if str(self.storage.currentData()) == "local" else "own"
        return chosen if chosen != self._account.storage else None

    def _save(self) -> None:
        values = self._values()
        folders = self._folder_changes()
        storage = self._storage_change()
        link = self._dav_link()
        dav = None if link is not None else self._dav_values()
        if values is None and folders is None and storage is None and dav is None and link is None:
            self.accept()
            return
        self.save_button.setEnabled(False)
        self.result_label.setText("Saving…")
        account_id = self._account.account_id

        def linked(_result: AccountSummary) -> None:
            self.dav_changed = True
            self.accept()

        def finish_dav() -> None:
            if link is not None:
                self._backend.ask(DAV_LINK, link, linked, failed, owner=self)  # a folder that is unticked goes from here; refused while it has unsent changes
                return
            if dav is None:
                self.accept()
                return
            self.dav_changed = True
            self._backend.ask(ACCOUNT_SET_DAV, dav, lambda _result: self.accept(), failed, owner=self)

        def finish() -> None:
            if storage is None:
                finish_dav()
                return
            self.result_label.setText("Moving the mail. This can take a while…")
            self._backend.ask(ACCOUNT_SET_STORAGE, StorageParameters(account_id, storage), lambda _result: finish_dav(), failed, owner=self)

        def done() -> None:
            if folders is not None:
                self._backend.ask(ACCOUNT_SET_FOLDERS, folders, lambda _result: finish(), failed, owner=self)
            else:
                finish()

        def failed(error: ChronoMailError) -> None:
            self.save_button.setEnabled(True)
            self.result_label.setText(f"<span style='{red_style()}'>The account could not be changed: {html.escape(str(error))}</span>")

        if values is not None:
            self._backend.ask(ACCOUNT_EDIT, values, lambda _result: done(), failed, owner=self)
        else:
            done()

