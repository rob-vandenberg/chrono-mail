from enum import Enum
from typing import Protocol

from chrono_mail.core import SERVICE_NAME, ConfigurationError, CredentialBackend, CredentialEntries, CredentialFailure

# --- Version ------------------------------------------------------------
__version__ = "passwords.py 5.1.674"

# --- Version history ----------------------------------------------------
# v5.1.674: the comments name the owner's rule (OR-2, OR-3, OR-6), no longer a private document
# v4.8.669: KeyringPasswordStore: each password is read from the wallet once per run and kept in memory, never on disk; saving and removing
#           change it at once (the owner, Q170, D-374)
# v4.6.646: ServerRole.GOOGLE_SECRET: the client secret of the Google project a Google account signs in through (B-34, D-364)
# v4.2.459: KeyringPasswordStore.entries and entry_name: a profile's entries move to its wallet name without "/" (D-274)
# v3.6.371: label: a password's entry gets a label a person can read in the wallet; a label that cannot be written never fails anything (B-23, D-275)
# v1.8.263: R-16: the credential store is reached through core's one copy (CredentialEntries); the texts are unchanged
# v0.5.133: Every failure of the credential store is a normal error with its reason (KDE Wallet's own errors were "unexpected")
# v0.0.66: password role for the calendar and contacts server
# v0.0.9: Initial password stores


class ServerRole(Enum):
    INCOMING = "incoming"
    OUTGOING = "outgoing"
    DAV = "dav"  # the calendar and contacts server, when its password is not the one for incoming mail
    GOOGLE_SECRET = "google-secret"  # a Google account: the client secret of the Google project it signs in through (D-364)


class PasswordStore(Protocol):
    """Where server passwords are kept. Never a plain-text file (OR-6)."""

    def get(self, account_id: str, role: ServerRole) -> str | None: ...

    def set(self, account_id: str, role: ServerRole, password: str) -> None: ...

    def delete(self, account_id: str, role: ServerRole) -> None: ...

    def label(self, account_id: str, role: ServerRole, text: str) -> bool:
        """Give the entry a label a person can read in the wallet. Never raises: a label is a courtesy, tried again at the next start. False when the store
        could not be asked (locked, refused), so a caller asks no more."""
        ...


class InMemoryPasswordStore:
    """For tests."""

    def __init__(self) -> None:
        self._passwords: dict[tuple[str, ServerRole], str] = {}
        self.labels: dict[tuple[str, ServerRole], str] = {}  # the label of each entry, for tests

    def get(self, account_id: str, role: ServerRole) -> str | None:
        return self._passwords.get((account_id, role))

    def set(self, account_id: str, role: ServerRole, password: str) -> None:
        self._passwords[(account_id, role)] = password

    def delete(self, account_id: str, role: ServerRole) -> None:
        self._passwords.pop((account_id, role), None)
        self.labels.pop((account_id, role), None)

    def label(self, account_id: str, role: ServerRole, text: str) -> bool:
        if (account_id, role) in self._passwords:
            self.labels[(account_id, role)] = text
        return True


class KeyringPasswordStore:
    """Keeps passwords in the operating system's credential store. Each one is read from it once per run and kept in memory, never on disk;
    a password changed in the wallet itself is seen at the next start (the owner, Q170, D-374)."""

    def __init__(self, service: str = SERVICE_NAME, backend: CredentialBackend | None = None, former: str = "") -> None:
        self._entries: CredentialEntries = CredentialEntries(service, backend, former=former)  # former: a profile's name before 4.2.459 (D-274)
        self._known: dict[tuple[str, ServerRole], str] = {}  # the passwords read or saved in this run (D-374); one not stored is asked again

    @staticmethod
    def entry_name(account_id: str, role: ServerRole) -> str:
        return f"password-{account_id}-{role.value}"

    _name = entry_name

    @property
    def entries(self) -> CredentialEntries:
        """Its entries in the wallet (to move them to another wallet name)."""
        return self._entries

    def get(self, account_id: str, role: ServerRole) -> str | None:
        known = self._known.get((account_id, role))
        if known is not None:
            return known
        try:
            value = self._entries.read(self._name(account_id, role))
        except CredentialFailure as failure:
            raise ConfigurationError(f"The credential store could not be read: {failure.reason}") from None
        if value is not None:
            self._known[(account_id, role)] = value
        return value

    def set(self, account_id: str, role: ServerRole, password: str) -> None:
        try:
            self._entries.write(self._name(account_id, role), password)
        except CredentialFailure as failure:
            self._known.pop((account_id, role), None)  # what the wallet holds now is not known: read again
            raise ConfigurationError(f"The credential store refused the password: {failure.reason}") from None
        self._known[(account_id, role)] = password

    def delete(self, account_id: str, role: ServerRole) -> None:
        try:
            self._entries.remove(self._name(account_id, role))
        except CredentialFailure as failure:
            self._known.pop((account_id, role), None)
            raise ConfigurationError(f"The credential store could not delete the password: {failure.reason}") from None
        self._known.pop((account_id, role), None)

    def label(self, account_id: str, role: ServerRole, text: str) -> bool:
        try:
            self._entries.label(self._name(account_id, role), text)
        except CredentialFailure:
            return False  # only the label: the password is stored and found as before; the next start tries again
        return True
