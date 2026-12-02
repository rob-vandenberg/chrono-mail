import pytest
from PySide6.QtWidgets import QDialog, QMessageBox, QWidget
from pytestqt.qtbot import QtBot

from chrono_mail.core import CertificateTrouble
from chrono_mail.engine.commands_accounts import ACCOUNT_LIST, AccountSummary
from chrono_mail.ui.accountdialog import AccountDialog
from chrono_mail.ui.accountedit import AccountEditDialog
from chrono_mail.ui.backend import Backend
from chrono_mail.ui.certificatedialog import VerifyCertificateDialog
from chrono_mail.ui.certificatequestions import questions_for
from tests.ui.test_ui_certificates import Setup, answer, fill, secure  # noqa: F401 - secure is a fixture
from tests.ui.world import REGISTRY, wait

__all__ = ["secure"]

# --- Version ------------------------------------------------------------
__version__ = "test_ui_refused_certificate.py 4.8.665"

# --- Version history ----------------------------------------------------
# v4.8.665: Initial (the owner, Q155, D-299): Do not connect with Don't ask me again refuses that certificate for good: never asked again, kept
#           with the account, counted in Edit account, forgotten with Forget certificates


def accounts(backend: Backend) -> tuple[AccountSummary, ...]:
    listed = REGISTRY.run(backend.engine, ACCOUNT_LIST.id, {})
    assert isinstance(listed, tuple)
    return tuple(item for item in listed if isinstance(item, AccountSummary) and item.kind != "local")


def add_account(setup: Setup) -> AccountSummary:
    REGISTRY.run(setup.backend.engine, "account.add", {
        "display_name": "Me", "email_address": "me@example.com", "username": "user", "password": "secret", "incoming_host": "127.0.0.1",
        "incoming_port": setup.pop.port, "incoming_security": "tls", "outgoing_host": "127.0.0.1", "outgoing_port": setup.smtp.port, "outgoing_security": "tls",
    })
    (account,) = accounts(setup.backend)
    return account


def test_a_new_account_never_asks_again_and_takes_the_refusal_with_it(secure: Setup, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch) -> None:
    shown: list[VerifyCertificateDialog] = []
    answer(monkeypatch, shown, connect=False, remember=True)
    dialog = AccountDialog(secure.backend)
    qtbot.addWidget(dialog)
    dialog.show()
    fill(dialog, secure)
    dialog.test_button.click()
    wait(qtbot, lambda: len(shown) == 2 and all(f"127.0.0.1:{port}={item.info.fingerprint}" in dialog.refused for item in shown for port in (secure.pop.port, secure.smtp.port)))
    # the incoming and the outgoing server each show a certificate of their own; each answer holds at both ports of that server
    dialog.test_button.click()  # a test the person starts: a certificate refused for good is not asked about again
    qtbot.wait(500)
    assert len(shown) == 2
    dialog.add_button.click()
    wait(qtbot, lambda: dialog.result() == QDialog.DialogCode.Accepted)
    (account,) = accounts(secure.backend)
    assert set(account.refused_certificates) == set(dialog.refused) and account.trusted_certificates == ()


def test_edit_account_counts_the_refused_and_forget_certificates_forgets_them(secure: Setup, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch) -> None:
    account = add_account(secure)
    shown: list[VerifyCertificateDialog] = []
    answer(monkeypatch, shown, connect=False, remember=True)
    edit = AccountEditDialog(secure.backend, account)
    qtbot.addWidget(edit)
    edit.show()
    assert "No server certificate was accepted or refused" in edit.certificates_label.text()
    edit.test_button.click()
    wait(qtbot, lambda: len(shown) == 2 and "2 server certificates refused" in edit.certificates_label.text())
    wait(qtbot, lambda: len(accounts(secure.backend)[0].refused_certificates) == 4)  # each certificate at both ports of the server
    assert edit.forget_certificates_button.isEnabled() and edit.forget_certificates_button.text() == "Forget certificates"
    edit.test_button.click()
    qtbot.wait(500)
    assert len(shown) == 2  # not asked again

    def yes(*args: object, **kwargs: object) -> QMessageBox.StandardButton:
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", staticmethod(yes))
    edit.forget_certificates_button.click()
    wait(qtbot, lambda: "No server certificate" in edit.certificates_label.text() and not edit.forget_certificates_button.isEnabled())
    assert accounts(secure.backend)[0].refused_certificates == ()


def test_a_refresh_never_asks_about_a_refused_certificate(secure: Setup, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch) -> None:
    account = add_account(secure)
    shown: list[VerifyCertificateDialog] = []
    answer(monkeypatch, shown, connect=False, remember=True)
    window = QWidget()
    qtbot.addWidget(window)
    window.show()
    questions = questions_for(secure.backend)
    questions.watch(window, lambda: True)
    trouble = CertificateTrouble("127.0.0.1", secure.pop.port, "tls", "pop3", changed=False, account=account.account_id)
    questions.ask(trouble, lambda: None)
    wait(qtbot, lambda: len(shown) == 1 and len(accounts(secure.backend)[0].refused_certificates) == 2)  # kept at both ports of that server
    questions.ask(CertificateTrouble("127.0.0.1", secure.pop.port, "tls", "pop3", changed=False, account=account.account_id, refused=True), lambda: None)
    questions.ask(trouble, lambda: None, parent=window)  # even when the engine did not say so: the look at the certificate tells
    qtbot.wait(500)
    assert len(shown) == 1
