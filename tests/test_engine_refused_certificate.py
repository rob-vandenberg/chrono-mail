from pathlib import Path

import pytest

from chrono_mail.core import CertificateError
from chrono_mail.engine import Engine
from chrono_mail.engine.commands_accounts import (
    AccountAddParameters,
    AccountParameters,
    CertificateParameters,
    TrustParameters,
    account_add,
    account_forget_certificates,
    account_refuse_certificate,
    account_trust_certificate,
    certificate_inspect,
)
from chrono_mail.engine.commands_mail import mail_fetch
from tests.certs import make_certificate
from tests.enginefactory import make_engine
from tests.fakepop3 import FakePop3Server
from tests.fakesmtp import FakeSmtpServer
from tests.mailfactory import raw_message

# --- Version ------------------------------------------------------------
__version__ = "test_engine_refused_certificate.py 4.8.665"

# --- Version history ----------------------------------------------------
# v4.8.665: Initial (the owner, Q155, D-299): Do not connect with Don't ask me again refuses exactly that certificate for good, at every port of
#           that server; another certificate asks again; accepting it takes the refusal back; Forget certificates forgets both

MESSAGE = raw_message(subject="Over TLS", body="x\r\n", message_id="<refused1@x>")


def added(engine: Engine, pop: int, smtp: int) -> str:
    return account_add(engine, AccountAddParameters(
        display_name="Me", email_address="me@example.com", username="user", password="secret", incoming_host="127.0.0.1", outgoing_host="127.0.0.1",
        incoming_port=pop, outgoing_port=smtp, outgoing_security="tls",
    )).account_id


def shown(engine: Engine, port: int) -> str:
    return certificate_inspect(engine, CertificateParameters("127.0.0.1", port, "tls", "pop3")).fingerprint


def test_a_refused_certificate_is_never_connected_to_and_says_so_also_after_a_restart(tmp_path: Path) -> None:
    server_context, _ = make_certificate(tmp_path)
    engine = make_engine(tmp_path / "e")
    with FakePop3Server({"u": MESSAGE}, implicit_tls=server_context) as pop, FakeSmtpServer(implicit_tls=server_context) as smtp:
        account = added(engine, pop.port, smtp.port)
        fingerprint = shown(engine, pop.port)
        account_refuse_certificate(engine, TrustParameters(account, "127.0.0.1", pop.port, fingerprint))
        again = Engine(engine.directories, engine.passwords, engine.keys, durable=False)  # Chrono Mail started again: the refusal was kept in the settings
        assert set(again.config().find(account).refused_certificates) == {f"127.0.0.1:{pop.port}={fingerprint}", f"127.0.0.1:{smtp.port}={fingerprint}"}
        with pytest.raises(CertificateError) as raised:
            mail_fetch(again, AccountParameters(account))
    assert raised.value.trouble.refused and "127.0.0.1" in str(raised.value) and "Do not connect" in str(raised.value)


def test_the_look_at_a_certificate_tells_it_was_refused(tmp_path: Path) -> None:
    server_context, _ = make_certificate(tmp_path)
    engine = make_engine(tmp_path / "e")
    with FakePop3Server({}, implicit_tls=server_context) as pop, FakeSmtpServer(implicit_tls=server_context) as smtp:
        account = added(engine, pop.port, smtp.port)
        fingerprint = shown(engine, pop.port)
        assert not certificate_inspect(engine, CertificateParameters("127.0.0.1", pop.port, "tls", "pop3", account)).refused
        account_refuse_certificate(engine, TrustParameters(account, "127.0.0.1", pop.port, fingerprint))
        assert certificate_inspect(engine, CertificateParameters("127.0.0.1", pop.port, "tls", "pop3", account)).refused


def test_another_certificate_of_that_server_is_asked_about_as_usual(tmp_path: Path) -> None:
    server_context, _ = make_certificate(tmp_path)
    engine = make_engine(tmp_path / "e")
    with FakePop3Server({"u": MESSAGE}, implicit_tls=server_context) as pop, FakeSmtpServer(implicit_tls=server_context) as smtp:
        account = added(engine, pop.port, smtp.port)
        account_refuse_certificate(engine, TrustParameters(account, "127.0.0.1", pop.port, "a" * 64))  # the certificate shown before a renewal
        with pytest.raises(CertificateError) as raised:
            mail_fetch(engine, AccountParameters(account))
    assert not raised.value.trouble.refused and not raised.value.trouble.changed
    assert str(raised.value).startswith("The server's certificate could not be verified") and "accepted" not in str(raised.value)


def test_connect_with_dont_ask_me_again_takes_the_refusal_back_and_connects(tmp_path: Path) -> None:
    server_context, _ = make_certificate(tmp_path)
    engine = make_engine(tmp_path / "e")
    with FakePop3Server({"u": MESSAGE}, implicit_tls=server_context) as pop, FakeSmtpServer(implicit_tls=server_context) as smtp:
        account = added(engine, pop.port, smtp.port)
        fingerprint = shown(engine, pop.port)
        account_refuse_certificate(engine, TrustParameters(account, "127.0.0.1", pop.port, fingerprint))
        summary = account_trust_certificate(engine, TrustParameters(account, "127.0.0.1", pop.port, fingerprint))
        assert f"127.0.0.1:{pop.port}={fingerprint}" not in summary.refused_certificates
        assert f"127.0.0.1:{pop.port}={fingerprint}" in summary.trusted_certificates
        assert mail_fetch(engine, AccountParameters(account)).downloaded == 1


def test_forget_certificates_forgets_the_accepted_and_the_refused(tmp_path: Path) -> None:
    server_context, _ = make_certificate(tmp_path)
    engine = make_engine(tmp_path / "e")
    with FakePop3Server({}, implicit_tls=server_context) as pop, FakeSmtpServer(implicit_tls=server_context) as smtp:
        account = added(engine, pop.port, smtp.port)
        account_trust_certificate(engine, TrustParameters(account, "127.0.0.1", smtp.port, "b" * 64))
        account_refuse_certificate(engine, TrustParameters(account, "127.0.0.1", pop.port, "c" * 64))
        summary = account_forget_certificates(engine, AccountParameters(account))
    assert summary.trusted_certificates == () and summary.refused_certificates == ()
