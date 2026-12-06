"""The Secret Service wallet (KDE Wallet, GNOME Keyring) read and written so that a password is never read or saved wrongly (D-374).

Every call agrees a new key with the wallet (Diffie-Hellman). The KDE wallet (ksecretd) works that key out wrongly in two cases, measured
on 2026-12-06: when the shared secret starts with a zero byte (it drops that byte; every such read was wrong) and when our public key
starts with the byte 0xFF (27 of 40 wrong). SecretStorage decrypts with its own key without any check, so a wrong key gave a wrong
password without an error: the server refused it ("Authentication failed") or it was no text at all ("UnicodeDecodeError"). Both cases are
known before the wallet is asked for anything, so a session is never used in them; an answer that still does not decrypt cleanly is a
failure, never a password. Finding, unlocking and removing entries stay keyring's own. Loaded only where the wallet is the Secret Service
(Linux)."""

from collections.abc import Callable, Sequence
from contextlib import closing

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from jeepney.io.blocking import DBusConnection
from jeepney.wrappers import DBusErrorResponse
from keyring.backends.SecretService import Keyring as SecretServiceKeyring
from keyring.errors import PasswordDeleteError
from secretstorage.collection import Collection
from secretstorage.defines import ALGORITHM_DH, ALGORITHM_PLAIN, DBUS_NOT_SUPPORTED, SS_PATH, SS_PREFIX
from secretstorage.dhcrypto import DH_PRIME_1024, Session
from secretstorage.item import Item
from secretstorage.util import DBusAddressWrapper

from chrono_mail.core.credentials import CredentialBackend, CredentialFailure

# --- Version ------------------------------------------------------------
__version__ = "secretservice.py 4.8.669"

# --- Version history ----------------------------------------------------
# v4.8.669: Initial (D-374): sessions the wallet works out wrongly are never used; every answer is checked; a saved password is read back

KEY_BYTES: int = 128  # the length of the keys of the Secret Service's Diffie-Hellman exchange (dh-ietf1024)
BLOCK_BYTES: int = 16  # an AES block: the padding of an answer is 1 to 16 bytes
SESSION_ATTEMPTS: int = 64  # one session in about 150 is set aside: 64 in a row never happens with a wallet that answers
UNREADABLE: str = "The password store gave back an unreadable answer"
NOT_KEPT: str = "The password store did not keep the password as it was given"
OpenCall = Callable[[str, bytes], tuple[bytes | None, str]]  # algorithm, our public key -> the wallet's public key (None: plain), session path
CloseCall = Callable[[str], None]  # session path


def misread_by_the_wallet(ours: int, shared: int) -> bool:
    """Does the wallet work this session's key out wrongly? Our public key starting with 0xFF, or the shared secret with a zero byte."""
    return ours.to_bytes(KEY_BYTES, "big")[0] == 0xFF or shared.to_bytes(KEY_BYTES, "big")[0] == 0


def open_safe_session(open_call: OpenCall, close_call: CloseCall, new_session: Callable[[], Session] = Session) -> Session:
    """A session whose key the wallet works out as we do. A key of ours the wallet would misread is never sent; a session whose shared
    secret it would misread is closed and another one opened. A wallet without encryption gives a plain session."""
    for _ in range(SESSION_ATTEMPTS):
        session = new_session()
        if session.my_public_key.to_bytes(KEY_BYTES, "big")[0] == 0xFF:
            continue  # never sent: a new key costs nothing
        theirs, path = open_call(ALGORITHM_DH, session.my_public_key.to_bytes(KEY_BYTES, "big"))
        if theirs is None:
            session.encrypted = False
            session.object_path = path
            return session
        server_key = int.from_bytes(theirs, "big")
        if misread_by_the_wallet(session.my_public_key, pow(server_key, session.my_private_key, DH_PRIME_1024)):
            close_call(path)
            continue
        session.set_server_public_key(server_key)
        session.object_path = path
        return session
    raise CredentialFailure("The password store could not agree a key")


def decrypt_checked(key: bytes, iv: bytes, data: bytes) -> bytes:
    """The answer decrypted, or a CredentialFailure when it does not decrypt cleanly (its padding is wrong: a wrong key)."""
    if not data or len(data) % BLOCK_BYTES or len(iv) != BLOCK_BYTES:
        raise CredentialFailure(UNREADABLE)
    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    padded = decryptor.update(data) + decryptor.finalize()
    size = padded[-1]
    if not 1 <= size <= BLOCK_BYTES or padded[-size:] != bytes([size]) * size:
        raise CredentialFailure(UNREADABLE)
    return padded[:-size]


def as_text(secret: bytes) -> str:
    try:
        return secret.decode("utf-8")
    except UnicodeDecodeError:
        raise CredentialFailure(UNREADABLE) from None


def _session(connection: DBusConnection) -> Session:
    service = DBusAddressWrapper(SS_PATH, SS_PREFIX + "Service", connection)

    def open_call(algorithm: str, public_key: bytes) -> tuple[bytes | None, str]:
        try:
            output, path = service.call("OpenSession", "sv", algorithm, ("ay", public_key))
        except DBusErrorResponse as response:
            if response.name != DBUS_NOT_SUPPORTED:
                raise
            _, path = service.call("OpenSession", "sv", ALGORITHM_PLAIN, ("s", ""))
            return None, str(path)
        return bytes(output[1]), str(path)

    def close_call(path: str) -> None:
        DBusAddressWrapper(path, SS_PREFIX + "Session", connection).call("Close", "")

    return open_safe_session(open_call, close_call)


def _secret_of(connection: DBusConnection, item: Item) -> bytes:
    session = _session(connection)
    secret, = item._item.call("GetSecret", "o", session.object_path)  # noqa: SLF001 - the raw answer, to check it ourselves
    if not session.encrypted:
        return bytes(secret[2])
    assert session.aes_key is not None
    return decrypt_checked(session.aes_key, bytes(secret[1]), bytes(secret[2]))


class SafeSecretService:
    """keyring's Secret Service store, with sessions the wallet never works out wrongly and every answer checked (D-374)."""

    def __init__(self, keyring_backend: SecretServiceKeyring) -> None:
        self.keyring_backend: SecretServiceKeyring = keyring_backend  # finds, unlocks and removes entries; labels them (credentials._labeller)

    def _collection(self) -> Collection:
        collection: Collection = self.keyring_backend.get_preferred_collection()
        return collection

    def get_password(self, service: str, username: str) -> str | None:
        collection = self._collection()
        with closing(collection.connection):
            for item in collection.search_items(self.keyring_backend._query(service, username)):  # noqa: SLF001 - keyring's own attributes
                self.keyring_backend.unlock(item)
                return as_text(_secret_of(collection.connection, item))
        return None

    def set_password(self, service: str, username: str, password: str) -> None:
        """Saved through a safe session, then read back through another one: a password the wallet did not keep as given is a failure."""
        collection = self._collection()
        with closing(collection.connection):
            collection.session = _session(collection.connection)
            attributes = self.keyring_backend._query(service, username, application=self.keyring_backend.appid)  # noqa: SLF001
            item = collection.create_item(f"Password for '{username}' on '{service}'", attributes, password.encode("utf-8"), replace=True)
            if _secret_of(collection.connection, item) != password.encode("utf-8"):
                raise CredentialFailure(NOT_KEPT)

    def delete_password(self, service: str, username: str) -> None:
        self.keyring_backend.delete_password(service, username)


class SafeChain:
    """Several stores at once, as keyring chains them, each Secret Service one made safe: read from the first that holds the entry, saved
    in the first that takes it, removed from the first that holds it."""

    def __init__(self, backends: Sequence[CredentialBackend]) -> None:
        self.backends: tuple[CredentialBackend, ...] = tuple(backends)

    def get_password(self, service: str, username: str) -> str | None:
        for backend in self.backends:
            value = backend.get_password(service, username)
            if value is not None:
                return value
        return None

    def set_password(self, service: str, username: str, password: str) -> None:
        failure: Exception | None = None
        for backend in self.backends:
            try:
                backend.set_password(service, username, password)
            except Exception as error:  # noqa: BLE001 - the next store is tried, as keyring's chain does
                failure = error
            else:
                return
        if failure is not None:
            raise failure

    def delete_password(self, service: str, username: str) -> None:
        for backend in self.backends:
            try:
                backend.delete_password(service, username)
            except PasswordDeleteError:
                continue
            return
        raise PasswordDeleteError("No such password!")


def made_safe(backend: CredentialBackend) -> CredentialBackend:
    if isinstance(backend, SecretServiceKeyring):
        return SafeSecretService(backend)
    return backend
