import hmac
import os
from collections.abc import Iterator
from hashlib import sha256
from typing import override

import keyring.errors
import pytest
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from keyring.backends.SecretService import Keyring as SecretServiceKeyring
from secretstorage.dhcrypto import DH_PRIME_1024, Session

from chrono_mail.config.passwords import KeyringPasswordStore, ServerRole
from chrono_mail.core import ConfigurationError, CredentialFailure
from chrono_mail.core.credentials import _labeller, _safe
from chrono_mail.core.secretservice import (
    KEY_BYTES,
    UNREADABLE,
    SafeChain,
    SafeSecretService,
    as_text,
    decrypt_checked,
    misread_by_the_wallet,
    open_safe_session,
)
from tests.doubles import BrokenBackend, MemoryBackend

# --- Version ------------------------------------------------------------
__version__ = "test_core_secretservice.py 4.8.669"

# --- Version history ----------------------------------------------------
# v4.8.669: Initial (D-374): a wallet that works the key of some sessions out wrongly never gives a wrong password; each password is read
#           from the wallet once per run (the owner, Q170)

ANSWER: bytes = b"Made-up-test-value-123"


def key_of(shared: bytes) -> bytes:
    """The Secret Service's key from a shared secret (HKDF with SHA-256, 128 bits)."""
    pseudo_random = hmac.new(b"\x00" * 32, shared, sha256).digest()
    return hmac.new(pseudo_random, b"\x01", sha256).digest()[:16]


def encrypted(key: bytes, iv: bytes, secret: bytes) -> bytes:
    size = 16 - len(secret) % 16
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return encryptor.update(secret + bytes([size]) * size) + encryptor.finalize()


class FaultyWallet:
    """A wallet with both faults measured in the KDE wallet: it drops a zero byte at the start of the shared secret, and works the key out
    wrongly when the other side's public key starts with 0xFF."""

    def __init__(self) -> None:
        self.private_key: int = int.from_bytes(os.urandom(KEY_BYTES), "big")
        self.keys: dict[str, bytes] = {}  # session path -> the key the wallet uses
        self.sent: list[bytes] = []  # the public keys it was given
        self.closed: list[str] = []

    def open(self, algorithm: str, public_key: bytes) -> tuple[bytes | None, str]:
        self.sent.append(public_key)
        shared = pow(int.from_bytes(public_key, "big"), self.private_key, DH_PRIME_1024).to_bytes(KEY_BYTES, "big").lstrip(b"\x00")
        path = f"/session/{len(self.keys)}"
        self.keys[path] = key_of(shared[1:] if public_key[0] == 0xFF else shared)
        return pow(2, self.private_key, DH_PRIME_1024).to_bytes(KEY_BYTES, "big"), path

    def close(self, path: str) -> None:
        self.closed.append(path)

    def answer(self, path: str) -> tuple[bytes, bytes]:
        iv = os.urandom(16)
        return iv, encrypted(self.keys[path], iv, ANSWER)


def shared_of(session: Session, wallet: FaultyWallet) -> int:
    return pow(pow(2, wallet.private_key, DH_PRIME_1024), session.my_private_key, DH_PRIME_1024)


def sessions_starting_with(wallet: FaultyWallet) -> Iterator[Session]:
    """First a session whose public key starts with 0xFF, then one whose shared secret starts with a zero byte, then ordinary ones."""
    ours = Session()
    while ours.my_public_key.to_bytes(KEY_BYTES, "big")[0] != 0xFF:
        ours = Session()
    yield ours
    shared = Session()
    while shared_of(shared, wallet).to_bytes(KEY_BYTES, "big")[0] != 0 or shared.my_public_key.to_bytes(KEY_BYTES, "big")[0] == 0xFF:
        shared = Session()
    yield shared
    while True:
        session = Session()
        if not misread_by_the_wallet(session.my_public_key, shared_of(session, wallet)):
            yield session


def test_a_session_the_wallet_would_work_out_wrongly_is_never_used_so_its_answer_is_right() -> None:
    wallet = FaultyWallet()
    upcoming = sessions_starting_with(wallet)
    session = open_safe_session(wallet.open, wallet.close, lambda: next(upcoming))
    assert all(public_key[0] != 0xFF for public_key in wallet.sent)  # the key the wallet would misread was never sent
    assert wallet.closed == ["/session/0"]  # the session whose shared secret starts with a zero byte was closed, not used
    assert session.object_path == "/session/1" and session.aes_key == wallet.keys["/session/1"]
    assert session.aes_key is not None
    assert decrypt_checked(session.aes_key, *wallet.answer("/session/1")) == ANSWER


def test_many_sessions_with_the_faulty_wallet_all_give_the_right_answer() -> None:
    wallet = FaultyWallet()
    for _ in range(600):
        session = open_safe_session(wallet.open, wallet.close)
        assert session.aes_key is not None and session.object_path is not None
        assert decrypt_checked(session.aes_key, *wallet.answer(session.object_path)) == ANSWER


def test_the_two_cases_are_recognised_and_nothing_else() -> None:
    ordinary = 0x5A << (8 * (KEY_BYTES - 1))
    assert misread_by_the_wallet(0xFF << (8 * (KEY_BYTES - 1)), ordinary)
    assert misread_by_the_wallet(ordinary, 0x5A << (8 * (KEY_BYTES - 2)))  # the shared secret starts with a zero byte
    assert not misread_by_the_wallet(ordinary, ordinary)
    assert not misread_by_the_wallet(0x00FF << (8 * (KEY_BYTES - 2)), ordinary)  # our key starting with a zero byte: the wallet reads it right


def test_a_wallet_that_never_agrees_a_good_key_is_a_failure_not_an_endless_wait() -> None:
    wallet = FaultyWallet()

    def bad_session() -> Session:
        session = Session()
        while session.my_public_key.to_bytes(KEY_BYTES, "big")[0] != 0xFF:
            session = Session()
        return session

    first = bad_session()
    with pytest.raises(CredentialFailure, match="^The password store could not agree a key$"):
        open_safe_session(wallet.open, wallet.close, lambda: first)
    assert wallet.sent == []


def test_a_wallet_without_encryption_gives_a_plain_session() -> None:
    session = open_safe_session(lambda algorithm, public_key: (None, "/session/plain"), lambda path: None)
    assert not session.encrypted and session.object_path == "/session/plain"


def test_an_answer_encrypted_with_another_key_is_unreadable_never_a_password() -> None:
    iv = bytes(range(16))
    right, wrong = key_of(b"\x01" * KEY_BYTES), key_of(b"\x02" * KEY_BYTES)
    data = encrypted(right, iv, ANSWER)
    assert decrypt_checked(right, iv, data) == ANSWER
    with pytest.raises(CredentialFailure, match=f"^{UNREADABLE}$"):
        decrypt_checked(wrong, iv, data)
    for broken_iv, broken_data in ((iv, b""), (iv, data[:-1]), (iv[:8], data)):
        with pytest.raises(CredentialFailure, match=f"^{UNREADABLE}$"):
            decrypt_checked(right, broken_iv, broken_data)


def test_an_answer_that_is_no_text_is_unreadable_never_a_password() -> None:
    assert as_text(ANSWER) == ANSWER.decode()
    with pytest.raises(CredentialFailure, match=f"^{UNREADABLE}$"):
        as_text(b"\xa9\xa9")


def test_the_secret_service_wallet_is_made_safe_and_still_labelled_and_other_stores_stay_as_they_are() -> None:
    wallet = SecretServiceKeyring()
    safe = _safe(wallet)
    assert isinstance(safe, SafeSecretService) and safe.keyring_backend is wallet
    assert _labeller(safe) is not None
    memory = MemoryBackend()
    assert _safe(memory) is memory


def test_a_chain_reads_from_the_first_that_holds_saves_in_the_first_that_takes_and_removes_from_the_first_that_holds() -> None:
    first, second = MemoryBackend(), MemoryBackend()
    second.set_password("s", "one", "from the second")
    chain = SafeChain([first, second])
    assert chain.get_password("s", "one") == "from the second" and chain.get_password("s", "two") is None
    chain.set_password("s", "two", "new")
    assert first.entries == {("s", "two"): "new"}
    chain.delete_password("s", "one")
    assert second.entries == {}
    with pytest.raises(keyring.errors.PasswordDeleteError):
        chain.delete_password("s", "one")
    with pytest.raises(keyring.errors.PasswordSetError):
        SafeChain([BrokenBackend()]).set_password("s", "one", "x")


class CountingBackend(MemoryBackend):
    def __init__(self) -> None:
        super().__init__()
        self.reads: int = 0

    @override
    def get_password(self, service: str, username: str) -> str | None:
        self.reads += 1
        return super().get_password(service, username)


def test_a_password_is_read_from_the_wallet_once_per_run() -> None:
    backend = CountingBackend()
    backend.set_password("chrono-mail-test", KeyringPasswordStore.entry_name("a" * 32, ServerRole.INCOMING), "secret one")
    store = KeyringPasswordStore("chrono-mail-test", backend)
    for _ in range(5):
        assert store.get("a" * 32, ServerRole.INCOMING) == "secret one"
    assert backend.reads == 1


def test_a_saved_or_removed_password_is_seen_at_once_and_a_missing_one_is_asked_again() -> None:
    backend = CountingBackend()
    store = KeyringPasswordStore("chrono-mail-test", backend)
    assert store.get("a" * 32, ServerRole.INCOMING) is None
    assert store.get("a" * 32, ServerRole.INCOMING) is None
    assert backend.reads == 2  # none stored: asked again, so one saved elsewhere is found
    store.set("a" * 32, ServerRole.INCOMING, "secret one")
    assert store.get("a" * 32, ServerRole.INCOMING) == "secret one"
    store.set("a" * 32, ServerRole.INCOMING, "secret two")
    assert store.get("a" * 32, ServerRole.INCOMING) == "secret two"
    assert backend.reads == 2
    store.delete("a" * 32, ServerRole.INCOMING)
    assert store.get("a" * 32, ServerRole.INCOMING) is None


def test_a_password_the_wallet_refused_is_not_kept_in_memory() -> None:
    backend = CountingBackend()
    store = KeyringPasswordStore("chrono-mail-test", backend)
    store.set("a" * 32, ServerRole.INCOMING, "secret one")
    store._entries = KeyringPasswordStore("chrono-mail-test", BrokenBackend())._entries  # noqa: SLF001 - the wallet refuses from now on
    with pytest.raises(ConfigurationError):
        store.set("a" * 32, ServerRole.INCOMING, "secret two")
    with pytest.raises(ConfigurationError):
        store.get("a" * 32, ServerRole.INCOMING)  # asked again, never the refused one
