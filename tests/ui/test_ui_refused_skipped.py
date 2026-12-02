from collections.abc import Generator
from contextlib import ExitStack
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from pytestqt.qtbot import QtBot

from chrono_mail.core import CertificateTrouble
from chrono_mail.engine.commands_schedule import SendDueResult
from chrono_mail.protocols.tls import fingerprint
from chrono_mail.ui.backend import Backend
from chrono_mail.ui.certificatedialog import VerifyCertificateDialog
from chrono_mail.ui.mainwindow import MainWindow
from chrono_mail.ui.operations import SKIPPED
from chrono_mail.ui.scheduledpanel import ScheduledPanel
from tests.certs import make_certificate
from tests.enginefactory import make_engine
from tests.fakedav import FakeDav
from tests.fakepop3 import FakePop3Server
from tests.fakesmtp import FakeSmtpServer
from tests.mailfactory import raw_message
from tests.ui.test_ui_certificates import answer
from tests.ui.world import REGISTRY, wait

# --- Version ------------------------------------------------------------
__version__ = "test_ui_refused_skipped.py 4.8.666"

# --- Version history ----------------------------------------------------
# v4.8.666: Initial (the owner, Q156, D-299): a server whose certificate the person refused for good is skipped: never in Errors, never a red
#           status line, the Log says why; a certificate not refused is still an error

MESSAGE = raw_message(subject="Over TLS", body="x\r\n", message_id="<skipped1@x>")


class Place:
    def __init__(self, window: MainWindow, backend: Backend, account: str, shown: list[VerifyCertificateDialog]) -> None:
        self.window, self.backend, self.account, self.shown = window, backend, account, shown


def build(tmp_path: Path, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, refuse: bool, dav: bool = False) -> Generator[Place]:
    (tmp_path / "c").mkdir()
    server_context, _ = make_certificate(tmp_path / "c")
    engine = make_engine(tmp_path / "e")
    shown: list[VerifyCertificateDialog] = []
    answer(monkeypatch, shown, connect=False, remember=False)  # a window that opens all the same is answered, and counted
    with FakePop3Server({"u1": MESSAGE}, implicit_tls=server_context) as pop, FakeSmtpServer(implicit_tls=server_context) as smtp, ExitStack() as more:
        account = str(getattr(REGISTRY.run(engine, "account.add", {
            "display_name": "Me", "email_address": "me@example.com", "username": "user", "password": "secret", "incoming_host": "127.0.0.1",
            "incoming_port": pop.port, "incoming_security": "tls", "outgoing_host": "127.0.0.1", "outgoing_port": smtp.port, "outgoing_security": "tls",
        }), "account_id"))
        REGISTRY.run(engine, "key.code-stored", {})
        if refuse:  # Do not connect with Don't ask me again, at both ports of the server
            shown_print = str(getattr(REGISTRY.run(engine, "certificate.inspect", {"host": "127.0.0.1", "port": pop.port, "security": "tls", "kind": "pop3"}), "fingerprint"))
            REGISTRY.run(engine, "account.refuse-certificate", {"account": account, "host": "127.0.0.1", "port": pop.port, "fingerprint": shown_print})
        if dav:  # a calendar server of its own, its certificate refused for good
            server = more.enter_context(FakeDav(tls=True))
            REGISTRY.run(engine, "account.set-dav", {"account": account, "url": server.url})
            REGISTRY.run(engine, "account.refuse-certificate", {"account": account, "host": "127.0.0.1", "port": server.port, "fingerprint": fingerprint(server.certificate)})
        REGISTRY.run(engine, "mail.send", {"account": account, "to": "you@example.com", "subject": "Waiting", "body": "x"})  # it waits in the Outbox
        backend = Backend(engine)
        settings = QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat)
        settings.setValue("check_on_start", False)
        settings.setValue("warn_outbox_on_quit", False)
        window = MainWindow(backend, settings)
        qtbot.addWidget(window)
        window.show()
        window.start()
        wait(qtbot, lambda: bool(window.mail_state.accounts))  # noqa: SLF001
        yield Place(window, backend, account, shown)
        backend.wait_for_done(5000)
        window.close()


@pytest.fixture
def refused(tmp_path: Path, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch) -> Generator[Place]:
    yield from build(tmp_path, qtbot, monkeypatch, refuse=True)


@pytest.fixture
def calendars(tmp_path: Path, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch) -> Generator[Place]:
    yield from build(tmp_path, qtbot, monkeypatch, refuse=True, dav=True)


@pytest.fixture
def unverified(tmp_path: Path, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch) -> Generator[Place]:
    yield from build(tmp_path, qtbot, monkeypatch, refuse=False)


def idle(qtbot: QtBot, place: Place) -> None:
    checking = place.window.checking
    wait(qtbot, lambda: not checking.checking and not checking.sending and not checking.dav_syncing and place.backend._pending == {})  # noqa: SLF001


def test_a_refresh_skips_a_refused_server_without_an_error(refused: Place, qtbot: QtBot) -> None:
    refused.window.checking.send_and_receive()
    idle(qtbot, refused)
    operations = refused.window.operations
    rows = operations.rows()
    assert set(rows) == {(refused.account, "receive"), (refused.account, "send")}
    for row in rows.values():
        assert row.finished and not row.failed and row.step_label.text().startswith(f"{SKIPPED}: ") and "Not connected to 127.0.0.1" in row.step_label.text()
    assert operations.error_texts() == [] and operations.round_errors == 0
    log = operations.log.toPlainText()
    assert "me@example.com (POP3) Skipped: Not connected to 127.0.0.1: you chose Do not connect" in log
    assert "me@example.com (SMTP) Skipped: Waiting: Not connected to 127.0.0.1: you chose Do not connect" in log  # the message by its subject
    assert not refused.window.report._is_error and refused.shown == []  # noqa: SLF001


def test_a_certificate_that_was_not_refused_is_still_an_error(unverified: Place, qtbot: QtBot) -> None:
    unverified.window.checking.check_accounts({unverified.account})
    idle(qtbot, unverified)
    wait(qtbot, lambda: len(unverified.shown) == 1)  # asked, and answered with Do not connect without the tick
    row = unverified.window.operations.rows()[(unverified.account, "receive")]
    assert row.failed and len(unverified.window.operations.error_texts()) == 1


def test_a_send_from_a_message_window_says_it_waits_without_an_error(refused: Place, qtbot: QtBot) -> None:
    trouble = CertificateTrouble("127.0.0.1", 465, "tls", "smtp", changed=False, account=refused.account, refused=True)
    idle(qtbot, refused)  # the start's own work (the junk filter learning) has said its line
    refused.window.checking.ask_after_send(trouble, "x")
    qtbot.wait(300)
    report = refused.window.report
    assert report.label.text() == "The message waits in your Outbox: you chose Do not connect for the certificate of 127.0.0.1"
    assert not report._is_error and refused.shown == []  # noqa: SLF001


def test_the_calendar_sync_skips_a_refused_server_without_an_error(calendars: Place, qtbot: QtBot) -> None:
    refused = calendars
    refused.window.checking.sync_calendars({refused.account}, manual=True)
    idle(qtbot, refused)
    operations = refused.window.operations
    row = operations.rows()[(refused.account, "calendars")]
    assert row.finished and not row.failed and row.step_label.text().startswith(f"{SKIPPED}: Not connected to 127.0.0.1")
    assert operations.error_texts() == [] and refused.shown == [] and not refused.window.report._is_error  # noqa: SLF001


def test_send_now_in_the_scheduled_panel_says_why_it_was_not_sent_without_an_error(refused: Place, qtbot: QtBot) -> None:
    panel = ScheduledPanel(refused.backend)
    qtbot.addWidget(panel)
    why = "Later: Not connected to 127.0.0.1: you chose Do not connect for its certificate (it stays in the Outbox)"
    panel._sent("x", SendDueResult(0, (), 0, None, (), (why,)))  # noqa: SLF001 - the answer of mail.send-due to Send now
    assert panel.status.text() == f"Not sent: {why}"  # plain text, never "Sent", never red
