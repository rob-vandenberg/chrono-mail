import ssl
from dataclasses import dataclass
from types import TracebackType
from typing import Self

from chrono_mail.core import AuthenticationError, ConnectionSecurity, ProtocolError, ServerSettings
from chrono_mail.protocols.lineconnection import LineConnection
from chrono_mail.protocols.tls import client_context, connection_failed, failure

# --- Version ------------------------------------------------------------
__version__ = "pop3.py 5.1.681"

# --- Version history ----------------------------------------------------
# v5.1.681: a line inside a message may be as long as the message limit; retr_at_most keeps what fits of a larger message (D-380)
# v4.6.649: a server name that could not be looked up (often no internet) is said in plain words (connection_failed, D-366)
# v4.4.542: the connection can be hung up at the end of the program
# v4.2.441: a certificate that could not be verified is a CertificateError naming the server; the weak security encrypts without the check (D-299)
# v1.8.263: R-16: sending and reading lines go through LineConnection (protocols/lineconnection.py), shared with IMAP
# v0.0.10: Initial POP3 client

# The standard library's poplib refuses every line longer than 2,048 bytes, message bodies included,
# which real mail exceeds. This client has its own, generous and explicit, caps (D-027).


LISTED_SIZE_SPARE_BYTES: int = 1024 * 1024  # a server's LIST size may differ a little from what it sends (line endings, dots)


class Pop3Refused(ProtocolError):
    """The server answered a command with -ERR."""


@dataclass(frozen=True, slots=True)
class Pop3Limits:
    maximum_line_bytes: int = 1024 * 1024
    maximum_message_bytes: int = 256 * 1024 * 1024
    maximum_messages: int = 1_000_000
    connect_timeout_seconds: float = 20.0
    read_timeout_seconds: float = 60.0


def _printable(text: bytes, limit: int = 200) -> str:
    """Server text made safe to show: ASCII only, no control characters, cut short."""
    return "".join(chr(byte) if 32 <= byte < 127 else "?" for byte in text[:limit])


class Pop3Client:
    """A POP3 client over plain, STLS or implicit TLS. Certificates are always verified."""

    def __init__(
        self,
        settings: ServerSettings,
        password: str,
        limits: Pop3Limits = Pop3Limits(),
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        self._settings: ServerSettings = settings
        self._password: str = password
        self._limits: Pop3Limits = limits
        self._context: ssl.SSLContext = client_context(settings.security, ssl_context)
        self._connection: LineConnection = LineConnection(limits.maximum_line_bytes, limits.read_timeout_seconds)
        self.capabilities: frozenset[str] = frozenset()

    # --- connection ----------------------------------------------------------------------------

    def __enter__(self) -> Self:
        self.connect()
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        self.close()  # without QUIT: deletions that were never committed are dropped by the server

    def connect(self) -> None:
        """Connect, secure the connection and log in."""
        settings = self._settings
        try:
            raw = self._connection.dial(settings.host, settings.port, self._limits.connect_timeout_seconds)
            raw.settimeout(self._limits.read_timeout_seconds)
            if settings.security.from_start:
                raw = self._context.wrap_socket(raw, server_hostname=settings.host)
            self._connection.socket = raw
            self._expect_ok(self._connection.read_line(), "greeting")
            self.capabilities = self._read_capabilities()
            if settings.security is ConnectionSecurity.STARTTLS:
                if "STLS" not in self.capabilities:
                    raise ProtocolError("The server does not offer STLS")
                self._command("STLS")
                if self._connection.waiting():
                    raise ProtocolError("The server sent data before the secure connection was set up")
                self._connection.socket = self._context.wrap_socket(raw, server_hostname=settings.host)
                self.capabilities = self._read_capabilities()
            self._login()
        except ProtocolError:
            self.close()
            raise
        except ssl.SSLCertVerificationError as error:
            self.close()
            raise failure(error, settings.host, settings.port, settings.security, "pop3") from None
        except (OSError, ssl.SSLError) as error:
            self.close()
            raise connection_failed(error) from None

    def close(self) -> None:
        self._connection.close()

    def _login(self) -> None:
        try:
            self._command(f"USER {self._settings.username}")
            self._command(f"PASS {self._password}")
        except Pop3Refused as error:
            raise AuthenticationError(f"The server refused the login: {error}") from None

    # --- low level -----------------------------------------------------------------------------

    def _send(self, line: str) -> None:
        if any(character in line for character in "\r\n\x00"):
            raise ProtocolError("A command may not contain a line break")  # no command injection from a user name or a password
        self._connection.send(line.encode("utf-8") + b"\r\n")

    def _expect_ok(self, line: bytes, what: str) -> str:
        if line.startswith(b"+OK"):
            return _printable(line[3:]).strip()
        if line.startswith(b"-ERR"):
            raise Pop3Refused(f"The server refused {what}: {_printable(line[4:]).strip()}")
        raise ProtocolError(f"The server sent an invalid response to {what}")

    def _command(self, line: str) -> str:
        self._send(line)
        return self._expect_ok(self._connection.read_line(), line.split(" ", 1)[0])

    def _read_multiline(self, maximum_bytes: int) -> list[bytes]:
        """The lines of a multi-line response, with dot-stuffing removed, up to the final '.'."""
        lines: list[bytes] = []
        total = 0
        while True:
            line = self._connection.read_line()
            if line == b".":
                return lines
            if line.startswith(b".."):
                line = line[1:]
            total += len(line) + 2
            if total > maximum_bytes:
                raise ProtocolError("The server's response is larger than allowed")
            lines.append(line)

    def _read_capabilities(self) -> frozenset[str]:
        try:
            self._send("CAPA")
            self._expect_ok(self._connection.read_line(), "CAPA")
            return frozenset(_printable(item).split(" ", 1)[0].upper() for item in self._read_multiline(64 * 1024))
        except Pop3Refused:
            return frozenset()

    # --- commands --------------------------------------------------------------------------------

    def _number(self, text: bytes, what: str, minimum: int = 0, maximum: int | None = None) -> int:
        if not text.isdigit() or len(text) > 12:
            raise ProtocolError(f"The server sent an invalid {what}")
        value = int(text)
        if value < minimum or (maximum is not None and value > maximum):
            raise ProtocolError(f"The server sent an out-of-range {what}")
        return value

    def stat(self) -> tuple[int, int]:
        """(number of messages, total size in bytes)."""
        self._send("STAT")
        line = self._connection.read_line()
        self._expect_ok(line, "STAT")
        parts = line.split()
        if len(parts) < 3:
            raise ProtocolError("The server sent an invalid response to STAT")
        return self._number(parts[1], "message count", maximum=self._limits.maximum_messages), self._number(parts[2], "mailbox size")

    def list_sizes(self) -> dict[int, int]:
        """message number -> size in bytes."""
        self._command("LIST")
        sizes: dict[int, int] = {}
        for line in self._read_multiline(self._limits.maximum_messages * 40):
            parts = line.split()
            if len(parts) < 2:
                raise ProtocolError("The server sent an invalid LIST line")
            sizes[self._number(parts[0], "message number", 1, self._limits.maximum_messages)] = self._number(parts[1], "message size")
            if len(sizes) > self._limits.maximum_messages:
                raise ProtocolError("The server lists too many messages")
        return sizes

    def uidl(self) -> list[tuple[int, str]]:
        """(message number, unique id) for every message, in the server's order."""
        self._command("UIDL")
        found: list[tuple[int, str]] = []
        for line in self._read_multiline(self._limits.maximum_messages * 100):
            parts = line.split()
            if len(parts) != 2 or not 1 <= len(parts[1]) <= 70 or any(not 33 <= byte <= 126 for byte in parts[1]):
                raise ProtocolError("The server sent an invalid UIDL line")
            found.append((self._number(parts[0], "message number", 1, self._limits.maximum_messages), parts[1].decode("ascii")))
            if len(found) > self._limits.maximum_messages:
                raise ProtocolError("The server lists too many messages")
        return found

    def _read_message(self, read_up_to: int) -> tuple[bytes, int]:
        """A message sent as a multi-line response: what fits in the message limit, and the size the server sent. A line inside a message
        may be as long as the message limit; past the limit the rest is read and dropped, so the connection stays in step (D-380). A server
        that sends more than read_up_to is an error: a response that never ends is never read for ever."""
        maximum_bytes = self._limits.maximum_message_bytes
        kept = bytearray()
        size = 0
        cut = False
        while True:
            room = max(maximum_bytes - len(kept) - 2, 0)  # what one more line may hold, with its line ending
            line, length = self._connection.read_line_part(room + 2)  # two bytes more: a dot that stuffs the line is seen also after the cut
            if length == 1 and line == b".":
                return bytes(kept), size
            if line.startswith(b".."):
                line = line[1:]
                length -= 1
            size += length + 2
            if size > read_up_to:
                raise ProtocolError("The server's response is larger than allowed")
            if cut:
                continue  # after the cut nothing more is kept: the copy ends where the limit was reached
            if length <= room:
                kept += line + b"\r\n"
            else:
                kept += line[:room]
                cut = True

    def retr(self, number: int) -> bytes:
        """The complete raw message. A message larger than the limit is an error, not an allocation."""
        self._command(f"RETR {number}")
        return self._read_message(self._limits.maximum_message_bytes)[0]

    def retr_at_most(self, number: int, listed_size: int | None) -> tuple[bytes, int]:
        """The raw message, at most the message limit of it, and the size the server sent: larger than the bytes when it was cut off (D-380).
        What is past the limit is read and dropped up to the size LIST gave for the message, with a megabyte to spare."""
        self._command(f"RETR {number}")
        return self._read_message(max(self._limits.maximum_message_bytes, listed_size or 0) + LISTED_SIZE_SPARE_BYTES)

    def top(self, number: int, body_lines: int = 0) -> bytes:
        self._command(f"TOP {number} {body_lines}")
        return self._read_message(self._limits.maximum_message_bytes)[0]

    def dele(self, number: int) -> None:
        """Mark a message for deletion. The server removes it when quit() succeeds."""
        self._command(f"DELE {number}")

    def noop(self) -> None:
        self._command("NOOP")

    def reset(self) -> None:
        self._command("RSET")

    def quit(self) -> None:
        """End the session; the server now removes the messages marked with dele()."""
        try:
            self._command("QUIT")
        finally:
            self.close()
