import base64
import hashlib
import http.client
import http.server
import json
import secrets
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import override

from chrono_mail.core import AuthenticationError, ProtocolError

# --- Version ------------------------------------------------------------
__version__ = "google.py 5.1.674"

# --- Version history ----------------------------------------------------
# v5.1.674: the comments name the owner's rule (OR-2, OR-3, OR-6), no longer a private document
# v4.7.658: the sign-in also asks for the tasks permission, for Google Tasks (B-14, D-370)
# v4.6.650: Google whose name could not be looked up (often no internet) says "Google could not be found (no internet connection?)" (D-366)
# v4.6.646: Google refusing the client ID or client secret says so, and where they are changed (B-34, D-364)
# v4.4.608: the profile permission: the person's name on Google, from the sign-in and read again with profile_name (D-346)
# v4.4.604: set_own_name: one's own name for a calendar, never the calendar's own name (D-343)
# v4.4.599: The labels of a Google calendar (the colours a person made and named there): read per calendar, set on an event (D-338)
# v4.4.598: Google's Calendar API for the colours of events: read a calendar's colours (only the changes after the first time), set one event's colour (D-337)
# v4.4.593: Initial Google sign-in (each connection to the answer address served on its own, an idle one closed after 10 s) (OAuth with PKCE, the answer on this computer's own address) and its access codes (D-335)

AUTHORIZE_URL: str = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL: str = "https://oauth2.googleapis.com/token"
SCOPES: str = "openid email profile https://www.googleapis.com/auth/calendar https://www.googleapis.com/auth/carddav https://www.googleapis.com/auth/tasks"  # never the mail scope (D-335); tasks for Google Tasks (D-370)
CALDAV_START: str = "https://apidata.googleusercontent.com/caldav/v2/{address}/user"  # Google's calendars, per Google address
CARDDAV_START: str = "https://www.googleapis.com/.well-known/carddav"  # Google's contacts
MAXIMUM_ANSWER_BYTES: int = 64 * 1024
CALENDAR_API: str = "https://www.googleapis.com/calendar/v3"  # Google's Calendar API, for what CalDAV does not carry: the colours of events (D-337)
MAXIMUM_LIST_BYTES: int = 16 * 1024 * 1024  # one page of a calendar's events (2,500 at most, a few hundred bytes each)
MAXIMUM_PAGES: int = 400  # a million events at most, read in one go
PAGE_SIZE: int = 2500
LABEL_VERSION: str = "1"  # Google answers and takes the labels of a calendar only when a request says this (D-338)
MAXIMUM_LABELS: int = 500  # a calendar holds 200 of them at Google; more than this is not read
MAXIMUM_LABEL_ID: int = 200
MAXIMUM_LABEL_NAME: int = 100  # as a tag's name here (config.tags MAXIMUM_NAME)
SIGN_IN_AGAIN: str = "Google asks you to sign in again (in Testing mode every 7 days): Settings > Accounts, the Google account, Sign in with Google."
CODES_REFUSED: str = ("Google does not accept the client ID or client secret of this account: check them on the General tab of the account "
                      "(Settings > Accounts, the account, Edit…)")


@dataclass(frozen=True, slots=True)
class GoogleClient:
    """The Google project Chrono Mail signs in through: its client ID and secret (a desktop program's secret is not secret, Google says)."""

    client_id: str
    client_secret: str


@dataclass(frozen=True, slots=True)
class SignedIn:
    refresh_token: str
    access_token: str
    expires_in: int
    address: str  # the Google account that signed in, from its ID token
    name: str = ""  # the person's name on Google, from the same token (the profile permission, D-346)


class SignInWaiter:
    """The answer of Google's sign-in page, on this computer's own address (127.0.0.1) at a free port. Open `url` in the person's browser,
    then `wait`. Closed after one answer or when the time is up."""

    def __init__(self, client: GoogleClient, hint: str = "") -> None:
        self._client = client
        self._verifier = secrets.token_urlsafe(64)
        self._state = secrets.token_urlsafe(16)
        self._answer: dict[str, str] = {}
        self._arrived = threading.Event()
        self._cancelled: bool = False
        self._closed: bool = False
        waiter = self

        class Handler(http.server.BaseHTTPRequestHandler):
            timeout = 10  # a connection that sends nothing (a browser's spare one) is closed, never waited for

            def do_GET(self) -> None:
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                if query.get("state", [""])[0] == waiter._state:
                    waiter._answer.update({key: values[0] for key, values in query.items()})
                    waiter._arrived.set()
                    text = "You are signed in to Google for Chrono Mail. You can close this tab."
                else:
                    text = "This is not an answer Chrono Mail is waiting for."
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.end_headers()
                self.wfile.write(text.encode())

            @override
            def log_message(self, format: str, *args: object) -> None:
                pass  # never log: the answer holds the code

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)  # each connection on its own: an idle one blocks no other
        self._server.daemon_threads = True
        self.redirect_uri = f"http://127.0.0.1:{self._server.server_port}"
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self._verifier.encode()).digest()).rstrip(b"=").decode()
        query = {
            "client_id": client.client_id, "redirect_uri": self.redirect_uri, "response_type": "code", "scope": SCOPES, "code_challenge": challenge,
            "code_challenge_method": "S256", "state": self._state, "access_type": "offline", "prompt": "consent",
        }
        if hint:
            query["login_hint"] = hint
        self.url = f"{AUTHORIZE_URL}?{urllib.parse.urlencode(query)}"
        self._thread = threading.Thread(target=self._server.serve_forever, name="google-sign-in", daemon=True)
        self._thread.start()

    def wait(self, seconds: float, stop: threading.Event | None = None) -> SignedIn:
        """Wait for the browser's answer, then exchange its code. Raises AuthenticationError when the person said no, stopped it (cancel, or
        stop set: the program ends) or the time ran out."""
        deadline = time.monotonic() + seconds
        try:
            while not self._arrived.wait(min(0.2, max(0.0, deadline - time.monotonic()))):
                if stop is not None and stop.is_set():
                    self.cancel()
                elif time.monotonic() >= deadline:
                    raise AuthenticationError("No answer came from Google's sign-in page in time: try Sign in with Google again")
        finally:
            self.close()
        self.check()
        if "error" in self._answer or "code" not in self._answer:
            raise AuthenticationError("Google did not give Chrono Mail access" + (" (access was not allowed)" if self._answer.get("error") == "access_denied" else ""))
        tokens = _token_request(self._client, {
            "code": self._answer["code"], "redirect_uri": self.redirect_uri, "grant_type": "authorization_code", "code_verifier": self._verifier,
        })
        refresh = str(tokens.get("refresh_token", ""))
        if not refresh:
            raise ProtocolError("Google answered the sign-in without the code that keeps it signed in")
        claims = _claims_of(str(tokens.get("id_token", "")))
        return SignedIn(refresh, str(tokens.get("access_token", "")), int(str(tokens.get("expires_in", "0")) or 0), _text_claim(claims, "email").lower(),
                        _text_claim(claims, "name"))

    def cancel(self) -> None:
        """The person stopped waiting (Cancel), or the program ends: wait ends at once, and check refuses from then on, so nothing is added."""
        self._cancelled = True
        self._arrived.set()

    def check(self) -> None:
        """Raises AuthenticationError when the sign-in was stopped: called again right before anything is kept."""
        if self._cancelled:
            raise AuthenticationError("The sign-in with Google was stopped")

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._server.shutdown()
        self._server.server_close()


def refresh_access(client: GoogleClient, refresh_token: str) -> tuple[str, int]:
    """A fresh access code and its life in seconds. Raises AuthenticationError when Google ended the sign-in (SIGN_IN_AGAIN)."""
    tokens = _token_request(client, {"refresh_token": refresh_token, "grant_type": "refresh_token"})
    access = str(tokens.get("access_token", ""))
    if not access:
        raise ProtocolError("Google answered without an access code")
    return access, int(str(tokens.get("expires_in", "0")) or 0)


GOOGLE_NOT_FOUND: str = "Google could not be found (no internet connection?)"


def _unreachable(error: OSError | http.client.HTTPException) -> ProtocolError:
    """Google could not be reached: a name lookup that failed (often no internet) in plain words, the same on Linux and Windows (D-366);
    anything else as the system says it."""
    reason = getattr(error, "reason", error)
    if isinstance(error, socket.gaierror) or isinstance(reason, socket.gaierror):
        return ProtocolError(GOOGLE_NOT_FOUND)
    return ProtocolError(f"Google could not be reached: {reason}")


def _token_request(client: GoogleClient, fields: dict[str, str]) -> dict[str, object]:
    body = urllib.parse.urlencode({"client_id": client.client_id, "client_secret": client.client_secret, **fields}).encode()
    request = urllib.request.Request(TOKEN_URL, data=body, method="POST", headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read(MAXIMUM_ANSWER_BYTES + 1)
    except urllib.error.HTTPError as error:
        reason = _error_of(error.read(MAXIMUM_ANSWER_BYTES))
        if reason in ("invalid_grant", "unauthorized_client"):
            raise AuthenticationError(SIGN_IN_AGAIN) from None
        if reason == "invalid_client":
            raise AuthenticationError(CODES_REFUSED) from None
        raise ProtocolError(f"Google refused: {reason or error.code}") from None
    except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as error:
        raise _unreachable(error) from None
    if len(raw) > MAXIMUM_ANSWER_BYTES:
        raise ProtocolError("Google's answer is far too large")
    try:
        answer = json.loads(raw)
    except ValueError:
        raise ProtocolError("Google's answer could not be read") from None
    if not isinstance(answer, dict):
        raise ProtocolError("Google's answer could not be read")
    return {str(key): value for key, value in answer.items()}


def _error_of(raw: bytes) -> str:
    try:
        answer = json.loads(raw)
    except ValueError:
        return ""
    return str(answer.get("error", "")) if isinstance(answer, dict) else ""


def _claims_of(id_token: str) -> dict[str, object]:
    """The claims of Google's ID token (it came straight from Google over TLS, so its signature needs no check here); empty when unreadable."""
    parts = id_token.split(".")
    if len(parts) != 3:
        return {}
    try:
        claims = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except ValueError:
        return {}
    return {str(key): value for key, value in claims.items()} if isinstance(claims, dict) else {}


def _text_claim(claims: dict[str, object], key: str) -> str:
    value = claims.get(key, "")
    return value.strip()[:NAME_LIMIT] if isinstance(value, str) else ""


NAME_LIMIT: int = 200  # a name from Google is shown in a list row: longer is cut (OR-3)
USERINFO_URL: str = "https://openidconnect.googleapis.com/v1/userinfo"


def profile_name(access: str) -> str:
    """The name of the signed-in person on Google (D-346); empty when Google gives none (a sign-in from before the profile permission).
    Raises ProtocolError or AuthenticationError like every call to Google."""
    return _text_claim(_api(access, "GET", USERINFO_URL), "name")


class SyncTokenGone(ProtocolError):
    """Google forgot where the last read of a calendar ended (410 Gone): the next read reads everything."""


class EventGone(ProtocolError):
    """The event is not on Google (404 Not Found, 410 Gone): deleted there, or never there."""


class GoogleRefused(ProtocolError):
    """Google answered no (4xx, other than an ended sign-in or a gone event): asking again gives the same answer."""


class CalendarUnknown(GoogleRefused):
    """The Calendar API does not know the calendar by its CalDAV id: Google's holiday calendars ("…@virtual" in CalDAV, seen live)."""


@dataclass(frozen=True, slots=True)
class GoogleEvent:
    """What the Calendar API says of one event: its id there, the UID CalDAV knows it by, its colour (Google's number, empty: the calendar's),
    and, for one changed date of a series, the date it had (UTC, "YYYYMMDDTHHMMSSZ", or "YYYYMMDD" for a whole day). label_id: the label of the
    calendar it carries (a colour the person made there, D-338), empty for none."""

    event_id: str
    uid: str
    colour_id: str
    cancelled: bool
    original_start: str = ""
    label_id: str = ""


@dataclass(frozen=True, slots=True)
class GoogleLabel:
    """One label of a Google calendar: a colour the person made there, with a name when they gave it one (D-338)."""

    label_id: str
    name: str
    colour: str  # "#rrggbb"


@dataclass(frozen=True, slots=True)
class ColourRead:
    events: tuple[GoogleEvent, ...]
    sync_token: str  # where this read ended: the next read asks only what changed since
    whole: bool  # every event of the calendar (no sync token was given): what is not in it is not there


def calendar_id_of(href: str) -> str:
    """The calendar's id in the Calendar API, from its CalDAV address ("/caldav/v2/<id>/events/", as Google lists it, or with Google's host); empty
    when it is not Google's."""
    path = href
    if "://" in href:  # read as text: an id may hold "#" (Google's holiday calendars), which a URL parser takes for the end of the path
        place, _, rest = href.split("://", 1)[1].partition("/")
        if place.rsplit("@", 1)[-1].split(":")[0].lower() != urllib.parse.urlsplit(CALDAV_START).hostname:
            return ""
        path = "/" + rest
    pieces = [piece for piece in path.split("/") if piece]
    if len(pieces) < 3 or pieces[:2] != ["caldav", "v2"]:
        return ""
    return urllib.parse.unquote(pieces[2])


def read_colours(access: str, calendar: str, sync_token: str = "") -> ColourRead:
    """The colours of a calendar's events; with a sync token only the events changed since (a deleted one cancelled). Raises SyncTokenGone when
    Google forgot the token, AuthenticationError when the sign-in ended, ProtocolError when Google cannot be reached or answers nonsense."""
    events: list[GoogleEvent] = []
    page = ""
    for _ in range(MAXIMUM_PAGES):
        query = {"maxResults": str(PAGE_SIZE), "showDeleted": "true", "eventLabelVersion": LABEL_VERSION,  # without it Google answers the old colours only (D-338)
                 "fields": "items(id,iCalUID,colorId,eventLabelId,status,recurringEventId,originalStartTime),nextPageToken,nextSyncToken"}
        if sync_token:
            query["syncToken"] = sync_token
        if page:
            query["pageToken"] = page
        try:
            answer = _api(access, "GET", f"{_events_url(calendar)}?{urllib.parse.urlencode(query)}")
        except EventGone:
            if sync_token:
                raise SyncTokenGone("Google forgot where the last read ended") from None
            raise CalendarUnknown("Google's Calendar API does not know this calendar") from None
        items = answer.get("items", [])
        for raw in items if isinstance(items, list) else []:
            if isinstance(raw, dict):
                found = _event_of(raw)
                if found is not None:
                    events.append(found)
        page = str(answer.get("nextPageToken", "") or "")
        if not page:
            token = str(answer.get("nextSyncToken", "") or "")
            if not token:
                raise ProtocolError("Google answered the calendar's events without a sync token")
            return ColourRead(tuple(events), token, not sync_token)
    raise ProtocolError("Google's calendar has far too many events")


def set_colour(access: str, calendar: str, event_id: str, colour_id: str) -> None:
    """Give one event Google's colour with this number; empty: the calendar's own colour again. Google itself gives the event the label of that
    colour, or takes its label away with the colour (seen live). Raises EventGone when it is not on Google, GoogleRefused when Google says no."""
    _api(access, "PATCH", f"{_events_url(calendar)}/{urllib.parse.quote(event_id, safe='')}?fields=id", {"colorId": colour_id or None})


def set_label(access: str, calendar: str, event_id: str, label_id: str) -> None:
    """Give one event a label of its calendar (a colour the person made there, D-338); empty: no label and no colour, so the calendar's own colour
    again. Google reads the label only when the request says so, and then it reads no colour at all (seen live)."""
    url = f"{_events_url(calendar)}/{urllib.parse.quote(event_id, safe='')}?eventLabelVersion={LABEL_VERSION}&fields=id"
    _api(access, "PATCH", url, {"colorId": None, "eventLabelId": label_id})


def set_own_name(access: str, calendar: str, name: str) -> str:
    """One's own name for a calendar on Google (its entry in one's calendar list, summaryOverride): it changes the name only for this person, never
    the calendar's own name, which a CalDAV rename changes for everyone (seen live, D-343). An empty name takes it away. Returns the name Google
    shows for the calendar now: one's own, else the calendar's."""
    url = f"{CALENDAR_API}/users/me/calendarList/{urllib.parse.quote(calendar, safe='')}?fields=summary,summaryOverride"
    answer = _api(access, "PATCH", url, {"summaryOverride": name or None})
    own, shown = answer.get("summaryOverride"), answer.get("summary")
    return own if isinstance(own, str) and own else shown if isinstance(shown, str) else name


def read_labels(access: str, calendar: str) -> tuple[GoogleLabel, ...]:
    """The labels of a calendar: the colours the person made there, with the names they gave them. Raises CalendarUnknown when the Calendar API
    does not know the calendar, AuthenticationError when the sign-in ended, ProtocolError when Google cannot be reached."""
    url = f"{CALENDAR_API}/calendars/{urllib.parse.quote(calendar, safe='')}?eventLabelVersion={LABEL_VERSION}&fields=labelProperties"
    try:
        answer = _api(access, "GET", url)
    except EventGone:
        raise CalendarUnknown("Google's Calendar API does not know this calendar") from None
    properties = answer.get("labelProperties")
    raw = properties.get("eventLabels") if isinstance(properties, dict) else None
    labels: list[GoogleLabel] = []
    for each in raw if isinstance(raw, list) else []:
        if not isinstance(each, dict):
            continue
        label_id = str(each.get("id", "") or "")[:MAXIMUM_LABEL_ID]
        colour = str(each.get("backgroundColor", "") or "").strip().lower()
        if not label_id or not _is_colour(colour):
            continue
        labels.append(GoogleLabel(label_id, " ".join(str(each.get("name", "") or "").split())[:MAXIMUM_LABEL_NAME], colour))
        if len(labels) >= MAXIMUM_LABELS:
            break
    return tuple(labels)


def _is_colour(text: str) -> bool:
    return len(text) == 7 and text[0] == "#" and all(character in "0123456789abcdef" for character in text[1:])


def _events_url(calendar: str) -> str:
    return f"{CALENDAR_API}/calendars/{urllib.parse.quote(calendar, safe='')}/events"


def _event_of(raw: dict[str, object]) -> GoogleEvent | None:
    event_id, uid = str(raw.get("id", "") or ""), str(raw.get("iCalUID", "") or "")
    cancelled = raw.get("status") == "cancelled"
    if not event_id or (not uid and not cancelled):
        return None
    if cancelled:
        return GoogleEvent(event_id, uid, "", True)  # deleted on Google: its id is enough
    original = ""
    start = raw.get("originalStartTime")
    if raw.get("recurringEventId") and isinstance(start, dict):
        original = utc_key(str(start.get("dateTime", "") or ""), str(start.get("date", "") or ""))
        if not original:
            return None  # a changed date whose date cannot be read: left out, never guessed
    colour = str(raw.get("colorId", "") or "")
    label = str(raw.get("eventLabelId", "") or "")
    return GoogleEvent(event_id, uid, colour if colour.isdigit() and len(colour) <= 2 else "", False, original, label[:MAXIMUM_LABEL_ID])


def utc_key(date_time: str, day: str) -> str:
    """A moment as the key of one changed date: UTC "YYYYMMDDTHHMMSSZ", a whole day "YYYYMMDD"; empty when it cannot be read."""
    try:
        if date_time:
            moment = datetime.fromisoformat(date_time.replace("Z", "+00:00"))
            if moment.tzinfo is None:
                return ""
            return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        if day:
            return date.fromisoformat(day).strftime("%Y%m%d")
    except ValueError:
        return ""
    return ""


def _api(access: str, method: str, url: str, body: dict[str, object] | None = None) -> dict[str, object]:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Authorization": f"Bearer {access}", "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read(MAXIMUM_LIST_BYTES + 1)
    except urllib.error.HTTPError as error:
        if error.code == 401:
            raise AuthenticationError(SIGN_IN_AGAIN) from None
        try:
            raw = error.read(MAXIMUM_ANSWER_BYTES)
        except (OSError, http.client.HTTPException):
            raw = b""  # the explanation broke off: the code alone decides
        reason = _api_error(raw)
        if error.code in (404, 410):
            raise EventGone(reason or f"Google answered {error.code}") from None
        if error.code == 429 or error.code >= 500 or (error.code == 403 and _limited(raw)):
            raise ProtocolError(f"Google is busy: {reason or error.code}") from None  # asking later may work
        raise GoogleRefused(f"Google refused: {reason or error.code}") from None
    except (urllib.error.URLError, TimeoutError, socket.timeout, OSError, http.client.HTTPException) as error:  # also a connection that broke off mid-answer
        raise _unreachable(error) from None
    if len(raw) > MAXIMUM_LIST_BYTES:
        raise ProtocolError("Google's answer is far too large")
    if not raw:
        return {}
    try:
        answer = json.loads(raw)
    except ValueError:
        raise ProtocolError("Google's answer could not be read") from None
    if not isinstance(answer, dict):
        raise ProtocolError("Google's answer could not be read")
    return {str(key): value for key, value in answer.items()}


def _api_error(raw: bytes) -> str:
    try:
        answer = json.loads(raw)
    except ValueError:
        return ""
    if not isinstance(answer, dict):
        return ""
    error = answer.get("error")
    return str(error.get("message", "")) if isinstance(error, dict) else str(error or "")


LIMIT_REASONS: frozenset[str] = frozenset({"rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded", "calendarUsageLimitsExceeded", "dailyLimitExceeded"})  # Google's reasons for "too much at once": asking later works


def _limited(raw: bytes) -> bool:
    """Google refused because too much was asked at once (its reason code, whatever its message says)."""
    try:
        answer = json.loads(raw)
    except ValueError:
        return False
    error = answer.get("error") if isinstance(answer, dict) else None
    details = error.get("errors") if isinstance(error, dict) else None
    return isinstance(details, list) and any(isinstance(each, dict) and each.get("reason") in LIMIT_REASONS for each in details)
