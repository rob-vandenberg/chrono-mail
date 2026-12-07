import html
import secrets
import sys
from collections.abc import Callable
from pathlib import Path
from typing import override

from PySide6.QtCore import QEvent, QObject, QPointF, QSettings, QSize, QStandardPaths, Qt, QTimer, QUrl, Signal, SignalInstance
from PySide6.QtGui import QCloseEvent, QColor, QDesktopServices, QFont, QKeyEvent, QPainter, QPaintEvent, QPolygonF, QResizeEvent
from PySide6.QtWidgets import (
    QAbstractSlider, QApplication, QDialog, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollBar, QVBoxLayout,
    QWidget,
)

from chrono_mail.core import ChronoMailError, program_version
from chrono_mail.core.colours import ABOUT_DARK, ABOUT_LIGHT, AboutColours
from chrono_mail.engine.commands_accounts import NoParameters
from chrono_mail.engine.commands_updates import (
    PROGRESS_WHAT,
    UPDATE_CHECK,
    UPDATE_DOWNLOAD,
    UPDATE_INSTALL,
    UPDATE_RESTART,
    UPDATE_SHOW,
    UPDATE_SKIP,
    UPDATE_STOP_DOWNLOAD,
    CheckParameters,
    DownloadParameters,
    StopParameters,
    InstallParameters,
    UpdateCheck,
    UpdateDownloaded,
    UpdateInstalled,
    UpdateSetup,
    VersionParameters,
)
from chrono_mail.protocols.releases import DownloadInterrupted, DownloadStopped, GitHubBusy, GitHubUnreachable
from chrono_mail.ui import forms, scale
from chrono_mail.ui.colours import theme
from chrono_mail.ui.operations import SteadyProgressBar
from chrono_mail.ui.backend import Backend
from chrono_mail.ui.forms import part
from chrono_mail.ui.icons import application_icon
from chrono_mail.ui.mailchecking import ask_choice
from chrono_mail.ui.plainboxes import plain_tip
from chrono_mail.ui.prefs import InUse
from chrono_mail.ui.scale import scale_css, wpx
from chrono_mail.ui.windowstate import restore_geometry, save_geometry

# --- Version ------------------------------------------------------------
__version__ = "updates.py 5.1.676"

# --- Version history ----------------------------------------------------
# v5.1.676: About as the changed section 6 has it: 11 pt (the title 1.4 x), Check for update 150 and Close 100 wide, the answer 16 after
#           the button in an area of 360 that wraps (D-377)
# v5.1.675: About is a window as the requirements, section 6, have it: icon, three lines, the installed license without its hard line
#           breaks and its scroll bar beside it, Check for update and its answer bottom left, Close; its size and place kept (D-377)
# v4.2.465: the download's progress bar moves at 20 steps a second, only while on screen (SteadyProgressBar, D-266)
# v4.2.429: after a Linux install: Restart Chrono Mail or Close Chrono Mail, both close without questions (unsaved messages go to Drafts)
# v4.2.427: Cancel closes the download's window at once (the download stops behind it); Update available waits until the main window is
#           on screen (not minimized, not only in the tray, no question or Settings open); About says what went wrong ("could not reach
#           GitHub" only when it was not reached); the release link only to https on github.com; Linux after an install: Restart Chrono
#           Mail or Close, both close the program
# v4.2.423: About shows Check for updates only in a copy updated through an installer; it keeps its place until the engine said (the owner)
# v4.2.419: Initial: Update available (Download, Skip, Cancel), Update downloaded (Install, Close), the About window with Check for updates,
#           and the check that goes along with a Refresh that went online (D-293)

WINDOW_WIDTH: int = 460  # at the standard size; never narrower than its texts need (forms.smallest)
COULD_NOT_REACH: str = "Chrono Mail could not reach GitHub. Try again later."
GITHUB_BUSY: str = "GitHub could not answer just now. Try again later."
INTERRUPTED: str = "The download was interrupted. Try again later."
RELEASE_PAGES: str = "https://github.com/"  # the page of a release is opened only there, encrypted
RESTART_BUTTON: str = "Restart Chrono Mail"
CLOSE_BUTTON: str = "Close Chrono Mail"  # never just Close: the window before it has a Close that closes only itself (the owner)


def downloads_folder() -> str:
    """The person's Downloads folder (the system's own), else their home folder."""
    return QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation) or str(Path.home())


def _note(label: QLabel, text: str) -> None:
    label.setText(text)
    label.setVisible(bool(text))


def _plain(form: QWidget, name: str) -> QLabel:
    label = part(form, QLabel, name)
    label.setTextFormat(Qt.TextFormat.PlainText)  # text from GitHub, a folder name or an error: never markup (D-259)
    label.setWordWrap(True)
    return label


def _link(form: QWidget, name: str, address: str, text: str) -> QLabel:
    """A link that opens the browser or the file manager; the window stays open."""
    label = part(form, QLabel, name)
    label.setTextFormat(Qt.TextFormat.RichText)
    label.setText(f'<a href="{html.escape(address, quote=True)}">{html.escape(text)}</a>')
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
    label.linkActivated.connect(lambda: QDesktopServices.openUrl(QUrl(address)))  # the address the program gave, never one read back from the text
    label.setToolTip(plain_tip(address))
    return label


class UpdateAvailableWindow(QDialog):
    """A newer version: what it is, its page on GitHub, and Download, Skip or Cancel. Download shows its progress here; Cancel stops it."""

    downloaded = Signal(object)  # UpdateDownloaded

    def __init__(self, backend: Backend, check: UpdateCheck, parent: QWidget) -> None:
        super().__init__(parent)
        self._backend: Backend = backend
        self.check: UpdateCheck = check
        self.downloading: bool = False
        self._closing: bool = False  # Cancel or the close button during a download: the window closes once it stopped
        self._ticket: str = ""  # the number of the download under way
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)  # never takes the keyboard from someone typing
        form = forms.fill(self, "update_available", {"progress": SteadyProgressBar})  # D-276
        _plain(form, "headline").setText(f"Chrono Mail {check.version} is available. You have {check.running}.")
        self.page_link: QLabel = part(form, QLabel, "pageLink")
        if check.page.startswith(RELEASE_PAGES):
            self.page_link = _link(form, "pageLink", check.page, f"What is new in Chrono Mail {check.version} (on GitHub)")
        else:
            self.page_link.hide()  # never a link to anywhere else, whatever the answer held
        self.progress: QProgressBar = part(form, QProgressBar, "progress")
        self.progress.setVisible(False)
        self.note: QLabel = _plain(form, "note")
        _note(self.note, "")
        self.download_button: QPushButton = part(form, QPushButton, "download")
        self.skip_button: QPushButton = part(form, QPushButton, "skip")
        self.cancel_button: QPushButton = part(form, QPushButton, "cancel")
        self.download_button.setDefault(True)
        self.download_button.clicked.connect(self.download)
        self.skip_button.clicked.connect(self.skip)
        self.cancel_button.clicked.connect(self.reject)
        backend.progress.connect(self._progress)
        forms.smallest(self, WINDOW_WIDTH)

    def download(self) -> None:
        """Download and check the installer; the window says how far it is."""
        self.downloading = True
        self.download_button.setEnabled(False)
        self.skip_button.setEnabled(False)
        self.progress.setRange(0, 0)  # moving until the size is known
        self.progress.setVisible(True)
        _note(self.note, "Downloading the update…")
        self._ticket = secrets.token_hex(8)  # Cancel names this download, so it stops even before it began
        self._backend.ask(UPDATE_DOWNLOAD, DownloadParameters(self.check.version, downloads_folder(), self._ticket), self._downloaded, self._failed, owner=self)

    def _progress(self, what: str, done: int, total: object) -> None:
        if self.downloading and what == PROGRESS_WHAT and isinstance(total, int):
            self.progress.setRange(0, total)
            self.progress.setValue(min(done, total))
            _note(self.note, f"Downloading the update… {done:,} of {total:,} MB")

    def _downloaded(self, result: UpdateDownloaded) -> None:
        self.downloading = False
        if self._closing:  # Cancel came too late to stop it: the file is complete and stays where it is
            return
        self.downloaded.emit(result)
        self.accept()

    def _failed(self, error: ChronoMailError) -> None:
        self.downloading = False
        if self._closing or isinstance(error, DownloadStopped):
            return
        self.progress.setVisible(False)
        _note(self.note, _why_not_downloaded(error))
        self.download_button.setEnabled(True)
        self.skip_button.setEnabled(True)

    def skip(self) -> None:
        """Not this version: nothing is offered until a newer one is there."""
        self.skip_button.setEnabled(False)
        self.download_button.setEnabled(False)  # one answer at a time: a Download meanwhile would run on without its window
        self._backend.ask(UPDATE_SKIP, VersionParameters(self.check.version), self._skipped, self._skip_failed, owner=self)

    def _skipped(self, setup: UpdateSetup) -> None:
        self.accept()

    def _skip_failed(self, error: ChronoMailError) -> None:
        _note(self.note, str(error))
        self.skip_button.setEnabled(True)
        self.download_button.setEnabled(True)

    @override
    def reject(self) -> None:
        """Cancel, Escape and the close button: nothing until the next check; the window closes at once, a download that runs stops behind
        it and removes what it saved (the engine)."""
        if self.downloading and not self._closing:
            self._closing = True
            self._backend.ask(UPDATE_STOP_DOWNLOAD, StopParameters(self._ticket), lambda setup: None)  # no owner: it is sent although the window goes
        super().reject()

    @override
    def closeEvent(self, event: QCloseEvent) -> None:
        self.reject()
        event.accept()


class UpdateDownloadedWindow(QDialog):
    """The installer is complete and checked: Install now, or Close and install it by hand from the folder shown."""

    install_on_quit = Signal(str)  # Windows: the setup runs once Chrono Mail has closed
    installed = Signal(str)  # Linux: the version installed; a restart takes it into use

    def __init__(self, backend: Backend, result: UpdateDownloaded, windows: bool, parent: QWidget) -> None:
        super().__init__(parent)
        self._backend: Backend = backend
        self.download: UpdateDownloaded = result
        self._windows: bool = windows
        self.installing: bool = False
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        form = forms.fill(self, "update_downloaded")  # D-276
        _plain(form, "text").setText(f"The update to Chrono Mail {result.version} was downloaded and checked: it is complete and unchanged.")
        folder = str(Path(result.path).parent)
        self.folder_link: QLabel = _link(form, "folderLink", QUrl.fromLocalFile(folder).toString(), f"Saved in {folder}")
        self.note: QLabel = _plain(form, "note")
        _note(self.note, "")
        self.install_button: QPushButton = part(form, QPushButton, "install")
        self.close_button: QPushButton = part(form, QPushButton, "close")
        self.install_button.setDefault(True)
        self.install_button.clicked.connect(self.install)
        self.close_button.clicked.connect(self.reject)
        forms.smallest(self, WINDOW_WIDTH)

    def install(self) -> None:
        if self._windows:
            self.install_on_quit.emit(self.download.path)  # Chrono Mail closes first (its usual questions), then the setup runs
            return
        self.installing = True
        self.install_button.setEnabled(False)
        self.close_button.setEnabled(False)
        _note(self.note, "Installing the update… your system may ask for its password.")
        self._backend.ask(UPDATE_INSTALL, InstallParameters(self.download.path), self._installed, self._failed, owner=self)

    def _installed(self, result: UpdateInstalled) -> None:
        self.installing = False
        self.installed.emit(self.download.version)
        self.accept()

    def _failed(self, error: ChronoMailError) -> None:
        self.installing = False
        _note(self.note, f"{error} The update is still in its folder; you can also open it there to install it.")
        self.install_button.setEnabled(True)
        self.close_button.setEnabled(True)

    @override
    def reject(self) -> None:
        if not self.installing:  # the system's installer is at work: the window waits for its answer
            super().reject()

    @override
    def closeEvent(self, event: QCloseEvent) -> None:
        if self.installing:
            event.ignore()
            return
        super().closeEvent(event)


ABOUT_WIDTH: int = 689  # the About window's first and smallest size at the standard size: the sum of its parts (the requirements, 6.1)
ABOUT_HEIGHT: int = 496
ABOUT_MARGIN: int = 18
ICON_SIZE: int = 80
ICON_GAP: int = 18  # the icon to the text lines, and to the license field
LICENSE_WIDTH: int = 629  # the license field with its border
LICENSE_HEIGHT: int = 302
LICENSE_PADDING: int = 12  # between its border and the text
BAR_GAP: int = 6  # the license field to its scroll bar, which stands outside its border
BAR_WIDTH: int = 18
BUTTONS_GAP: int = 24
BUTTON_HEIGHT: int = 36
CHECK_WIDTH: int = 150  # Check for update
CLOSE_WIDTH: int = 100
NOTE_GAP: int = 16  # Check for update to its answer
NOTE_WIDTH: int = 360  # the answer's area: a longer answer wraps
FONT_POINTS: float = 11.0  # the whole window's font, at the standard size
TITLE_SIZE: float = 1.4  # the first line, to the program's font
ABOUT_GEOMETRY: str = "about_geometry"
REPOSITORY: str = "https://github.com/rob-vandenberg/chrono-mail"
LINUX_LICENSE: Path = Path("/usr/share/doc/chrono-mail/LICENSE")  # where the .deb and the .rpm put it
ARROW_WIDTH: float = 0.45  # a scroll bar arrow, to the width of the bar
ARROW_HEIGHT: float = 0.25
END_STEPS: int = 100  # End goes on to the true end at most this many times
CENTRED: int = 10  # a line of the license this far in or more is a centred heading: it keeps a line of its own


def license_file() -> Path:
    """The license file this copy was installed with, never a copy of it: the .deb and .rpm put it in the documentation folder, the Windows
    setup next to the program; a run from the project folder reads the project's own."""
    if "__compiled__" in globals():
        return Path(sys.executable).resolve().parent / "LICENSE" if sys.platform == "win32" else LINUX_LICENSE
    return Path(__file__).resolve().parents[3] / "LICENSE"


def unwrapped(text: str) -> str:
    """The license without its hard line breaks inside sentences, so it wraps to the field's width: the lines of a paragraph become one;
    a blank line still parts paragraphs, a centred heading keeps a line of its own, every line keeps its indent, and a line that ends in an address between < and >
    (a copyright line of the notice) too."""
    paragraphs: list[str] = []
    lines: list[str] = []
    for line in [*text.splitlines(), ""]:
        if not line.strip():
            if lines:
                paragraphs.append("\n".join(lines))
                lines = []
            continue
        centred = len(line) - len(line.lstrip()) >= CENTRED
        if lines and not centred and not lines[-1].endswith(">") and not lines[-1].endswith("\0"):
            lines[-1] = f"{lines[-1]} {line.strip()}"
        else:
            lines.append(line.rstrip() + ("\0" if centred else ""))  # its own indent stays: a centred heading, a paragraph's first line
    return "\n\n".join(paragraph.replace("\0", "") for paragraph in paragraphs)


def license_text() -> str:
    """The text the license field shows: the installed license file without its hard line breaks; when it cannot be read, where it was sought."""
    path = license_file()
    try:
        return unwrapped(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return f"The license file could not be read: {path}"


class LicenseText(QPlainTextEdit):
    """The license, read only; its keys scroll it: Up and Down a line, Page Up and Page Down a page, Home and End to the start and the end."""

    KEYS: dict[Qt.Key, QAbstractSlider.SliderAction] = {
        Qt.Key.Key_Up: QAbstractSlider.SliderAction.SliderSingleStepSub,
        Qt.Key.Key_Down: QAbstractSlider.SliderAction.SliderSingleStepAdd,
        Qt.Key.Key_PageUp: QAbstractSlider.SliderAction.SliderPageStepSub,
        Qt.Key.Key_PageDown: QAbstractSlider.SliderAction.SliderPageStepAdd,
        Qt.Key.Key_Home: QAbstractSlider.SliderAction.SliderToMinimum,
        Qt.Key.Key_End: QAbstractSlider.SliderAction.SliderToMaximum,
    }

    resized = Signal()  # its page, and so the page of the bar beside it, follows its height

    @override
    def resizeEvent(self, e: QResizeEvent) -> None:  # noqa: N802 - Qt's name
        super().resizeEvent(e)
        self.resized.emit()

    @override
    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt's name
        action = self.KEYS.get(Qt.Key(event.key())) if event.modifiers() == Qt.KeyboardModifier.NoModifier else None
        if action is None:
            super().keyPressEvent(event)
            return
        bar = self.verticalScrollBar()
        bar.triggerAction(action)
        steps = 0
        while action == QAbstractSlider.SliderAction.SliderToMaximum and bar.value() < bar.maximum() and steps < END_STEPS:
            bar.triggerAction(action)  # the text is laid out as it comes into view, so its end lies further on than first known
            steps += 1


class LicenseBar(QScrollBar):
    """The license field's scroll bar, beside the field: its two arrows are drawn here, in the handle's colour (a style sheet cannot)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Vertical, parent)
        self.arrow_colour: QColor = QColor()

    @override
    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802 - Qt's name
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self.arrow_colour)
        side = self.width()  # the arrow buttons are squares at the two ends
        half, high = side * ARROW_WIDTH / 2, side * ARROW_HEIGHT
        middle = side / 2
        top_tip = (side - high) / 2
        painter.drawPolygon(QPolygonF([QPointF(middle, top_tip), QPointF(middle + half, top_tip + high), QPointF(middle - half, top_tip + high)]))
        bottom_tip = self.height() - top_tip
        painter.drawPolygon(QPolygonF([QPointF(middle, bottom_tip), QPointF(middle + half, bottom_tip - high), QPointF(middle - half, bottom_tip - high)]))
        painter.end()


class AboutWindow(QDialog):
    """The About window (the requirements, section 6): the icon, the name and version, the copyright and the link to the repository; the
    license in a field of its own with its scroll bar beside it; Check for update in a copy updated through an installer, which may connect
    by itself and offers a skipped version again (D-293), and Close. A window: it can be resized and keeps its size and place (D-377)."""

    found = Signal(object)  # UpdateCheck: a newer version, offered once this window closed

    def __init__(self, backend: Backend, parent: QWidget, settings: QSettings | None = None) -> None:
        super().__init__(parent)
        self._backend: Backend = backend
        self._settings: QSettings | None = settings
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setObjectName("About")
        font = QFont(self.font())
        font.setPointSizeF(FONT_POINTS * scale.windows())  # 11 pt, scaled with the UI scaling, whatever the program's font
        self.setFont(font)
        form = forms.fill(self, "about", {"license": LicenseText, "licenseBar": LicenseBar})  # D-276
        outer = self.layout()
        assert outer is not None
        outer.setContentsMargins(0, 0, 0, 0)  # the window's margin is the form's own, 18 on every side
        root = form.layout()
        assert isinstance(root, QVBoxLayout)
        margin = wpx(ABOUT_MARGIN)
        root.setContentsMargins(margin, margin, margin, margin)
        root.setSpacing(0)
        root.insertSpacing(1, wpx(ICON_GAP))
        root.insertSpacing(3, wpx(BUTTONS_GAP))
        top = form.findChild(QHBoxLayout, "top")
        assert top is not None
        top.setSpacing(wpx(ICON_GAP))
        icon = part(form, QLabel, "icon")
        icon.setFixedSize(wpx(ICON_SIZE), wpx(ICON_SIZE))
        icon.setPixmap(application_icon().pixmap(QSize(wpx(ICON_SIZE), wpx(ICON_SIZE)), self.devicePixelRatioF()))
        lines = part(form, QWidget, "lines")
        lines.setFixedHeight(wpx(ICON_SIZE))  # the first line at the icon's top, the last at its bottom, the middle one halfway
        lines_layout = lines.layout()
        assert lines_layout is not None
        lines_layout.setContentsMargins(0, 0, 0, 0)
        lines_layout.setSpacing(0)
        self.title: QLabel = part(form, QLabel, "title")
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setText(f"Chrono Mail {program_version()}")
        bold = QFont(self.font())
        bold.setBold(True)
        bold.setPointSizeF(self.font().pointSizeF() * TITLE_SIZE)
        self.title.setFont(bold)
        self.copyright: QLabel = part(form, QLabel, "copyright")
        colours = ABOUT_DARK if theme().dark else ABOUT_LIGHT
        self.link: QLabel = part(form, QLabel, "link")
        self.link.setTextFormat(Qt.TextFormat.RichText)
        self.link.setText(f'<a href="{REPOSITORY}" style="color: {colours.link};">{REPOSITORY}</a>')
        self.link.setOpenExternalLinks(True)
        row = form.findChild(QHBoxLayout, "licenseRow")
        assert row is not None
        row.setSpacing(wpx(BAR_GAP))
        self.license: LicenseText = part(form, LicenseText, "license")
        self.license.setReadOnly(True)
        self.license.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)  # no caret: its keys scroll it (LicenseText)
        self.license.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)  # its own bar stands beside it, outside its border
        self.license.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.license.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.license.document().setDocumentMargin(wpx(LICENSE_PADDING) - 1)  # the text 12 from the border, of 1
        self.license.setMinimumSize(wpx(LICENSE_WIDTH), wpx(LICENSE_HEIGHT))
        self.license.setPlainText(license_text())
        self.bar: LicenseBar = part(form, LicenseBar, "licenseBar")
        self.bar.setFixedWidth(wpx(BAR_WIDTH))
        self.bar.arrow_colour = QColor(colours.handle)
        inner = self.license.verticalScrollBar()
        inner.rangeChanged.connect(self._range)
        inner.valueChanged.connect(self.bar.setValue)
        self.bar.valueChanged.connect(inner.setValue)
        self.license.resized.connect(self._steps)
        self._range(inner.minimum(), inner.maximum())
        buttons = form.findChild(QHBoxLayout, "buttons")
        assert buttons is not None
        buttons.setSpacing(wpx(NOTE_GAP))
        self.update_note: QLabel = _plain(form, "updateNote")
        _note(self.update_note, "")
        self.update_note.setFixedWidth(wpx(NOTE_WIDTH))  # a longer answer wraps
        self.check_button: QPushButton = part(form, QPushButton, "checkUpdates")
        self.check_button.setFixedHeight(wpx(BUTTON_HEIGHT))
        self.check_button.setEnabled(False)
        self.check_button.hide()  # until the engine said whether this copy is updated through an installer; never shown in one that is not (the owner)
        self.answered: bool = False  # the engine said whether this copy is updated through an installer
        self._reason: str = ""  # why this copy is not updated from here, as the engine said
        self.check_button.clicked.connect(self.check_now)
        self.close_button: QPushButton = part(form, QPushButton, "close")
        self.close_button.setFixedHeight(wpx(BUTTON_HEIGHT))
        self.close_button.setDefault(True)
        self.check_button.setFixedWidth(wpx(CHECK_WIDTH))
        self.close_button.setFixedWidth(wpx(CLOSE_WIDTH))
        self.close_button.clicked.connect(self.accept)
        self.setStyleSheet(_about_look(colours))
        for each in (self.copyright, self.link, self.license, self.update_note, self.check_button, self.close_button):
            each.setFont(font)  # a text field has a font of its own in Qt: every part gets the window's 11 pt itself
        self.setMinimumSize(wpx(ABOUT_WIDTH), wpx(ABOUT_HEIGHT))
        self.resize(wpx(ABOUT_WIDTH), wpx(ABOUT_HEIGHT))
        restore_geometry(self, settings, ABOUT_GEOMETRY)  # as it was last closed; the first time centred on the main window
        self.license.setFocus()
        backend.ask(UPDATE_SHOW, NoParameters(), self._shown, owner=self)

    def _range(self, low: int, high: int) -> None:
        self.bar.setRange(low, high)
        self._steps()

    def _steps(self) -> None:
        inner = self.license.verticalScrollBar()
        self.bar.setPageStep(inner.pageStep())
        self.bar.setSingleStep(inner.singleStep())

    @override
    def done(self, arg__1: int) -> None:
        save_geometry(self, self._settings, ABOUT_GEOMETRY)
        super().done(arg__1)

    def _shown(self, setup: UpdateSetup) -> None:
        self._reason = setup.reason
        self.check_button.setEnabled(setup.available)
        self.check_button.setVisible(setup.available)
        self.answered = True

    def check_now(self) -> None:
        self.check_button.setEnabled(False)
        _note(self.update_note, "Checking for updates…")
        self._backend.ask(UPDATE_CHECK, CheckParameters(by_hand=True), self._checked, self._failed, owner=self)

    def _checked(self, result: UpdateCheck) -> None:
        self.check_button.setEnabled(True)
        if result.outcome == "available":
            _note(self.update_note, "")
            self.found.emit(result)
            self.accept()
            return
        if result.outcome == "not_installed":
            _note(self.update_note, self._reason or "This copy of Chrono Mail is not updated from here.")
            return
        _note(self.update_note, f"You have the newest version, {result.running}.")

    def _failed(self, error: ChronoMailError) -> None:
        self.check_button.setEnabled(True)
        _note(self.update_note, _why_not_checked(error))


def _about_look(colours: AboutColours) -> str:
    """The About window in the colours every chrono application gives it, at the size factor of the windows."""
    return scale_css(f"""
QDialog#About {{ background: {colours.window}; }}
QDialog#About QLabel {{ color: {colours.text}; }}
QPlainTextEdit#license {{ background: {colours.field}; color: {colours.text}; border: 1px solid {colours.border}; padding: 0;
    selection-background-color: {colours.selection}; selection-color: {colours.on_selection}; }}
QScrollBar#licenseBar:vertical {{ background: {colours.field}; border: 1px solid {colours.border}; width: {BAR_WIDTH}px; margin: {BAR_WIDTH}px 0 {BAR_WIDTH}px 0; }}
QScrollBar#licenseBar::handle:vertical {{ background: {colours.handle}; min-height: 24px; margin: 2px; border-radius: 3px; }}
QScrollBar#licenseBar::add-page:vertical, QScrollBar#licenseBar::sub-page:vertical {{ background: none; }}
QScrollBar#licenseBar::sub-line:vertical {{ background: {colours.field}; border: 1px solid {colours.border}; height: {BAR_WIDTH}px;
    subcontrol-position: top; subcontrol-origin: margin; }}
QScrollBar#licenseBar::add-line:vertical {{ background: {colours.field}; border: 1px solid {colours.border}; height: {BAR_WIDTH}px;
    subcontrol-position: bottom; subcontrol-origin: margin; }}
QScrollBar#licenseBar::up-arrow:vertical, QScrollBar#licenseBar::down-arrow:vertical {{ image: none; width: 0; height: 0; }}
QDialog#About QPushButton {{ color: {colours.button_text}; border: 1px solid {colours.button_outline}; border-radius: 4px; padding: 0 4px;
    background: qlineargradient(x1: 0, y1: 0, x2: 0, y2: 1, stop: 0 {colours.button_top}, stop: 1 {colours.button_bottom}); }}
""", scale.windows())


def _why_not_checked(error: ChronoMailError) -> str:
    """What went wrong with a check, in calm words: GitHub not reached, GitHub busy, or what the engine said (its list could not be read)."""
    if isinstance(error, GitHubUnreachable):
        return COULD_NOT_REACH
    if isinstance(error, GitHubBusy):
        return GITHUB_BUSY
    return f"Chrono Mail could not check for updates: {error}"


def _why_not_downloaded(error: ChronoMailError) -> str:
    """What went wrong with a download, in calm words: interrupted, GitHub not reached or busy, else what the engine said (where it could not be
    saved, a file that did not match)."""
    if isinstance(error, DownloadInterrupted):
        return INTERRUPTED
    if isinstance(error, GitHubUnreachable):
        return COULD_NOT_REACH
    if isinstance(error, GitHubBusy):
        return GITHUB_BUSY
    return str(error)


class Updates(QObject):
    """The part of the window that looks for updates: along with a Refresh that went online (at most once a day, when Settings > General says so),
    or from About; the windows that offer, download and install a newer version (D-293)."""

    def __init__(
        self, backend: Backend, prefs: InUse, window: QWidget, quit_program: Callable[[], None], closed_for_good: SignalInstance, in_sight: Callable[[], bool],
        quit_for_update: Callable[[], None], settings: QSettings | None = None,
    ) -> None:
        super().__init__(window)
        self._settings: QSettings | None = settings  # where the About window keeps its size and place
        self._about: AboutWindow | None = None  # the About window open now
        self._in_sight: Callable[[], bool] = in_sight  # the main window is on screen: shown, not minimized, not only in the notification area
        self._quit_for_update: Callable[[], None] = quit_for_update  # after a Linux install: closes without questions (the owner)
        self._backend: Backend = backend
        self._prefs: InUse = prefs
        self._window: QWidget = window
        self._quit_program: Callable[[], None] = quit_program
        self._closed_for_good: SignalInstance = closed_for_good
        self._checking: bool = False
        self._waiting: UpdateCheck | None = None  # found while the window was not on screen or a question was open: offered once it is
        self.open_window: QDialog | None = None  # the update window shown now (one at a time)
        self._after_quit: Callable[[], None] | None = None
        window.installEventFilter(self)
        closed_for_good.connect(self._quit_done)

    def went_online(self) -> None:
        """A Refresh tried to reach a server (D-293): look for a newer version too, never as a connection of its own; the engine keeps it to once a day."""
        if self._checking or self.open_window is not None or not self._prefs.read().update_check:
            return
        self._checking = True
        self._backend.ask(UPDATE_CHECK, CheckParameters(), self._checked, self._quiet, owner=self)

    def _checked(self, result: UpdateCheck) -> None:
        self._checking = False
        if result.outcome == "available":
            self.offer(result)

    def _quiet(self, error: ChronoMailError) -> None:
        self._checking = False  # GitHub not reached: tried again with the next Refresh that goes online

    def offer(self, check: UpdateCheck, by_hand: bool = False) -> None:
        """Show the newer version; one found by a check of its own never takes the keyboard, one the person asked for in About does."""
        if self.open_window is not None:
            self.open_window.raise_()
            if by_hand:
                self.open_window.activateWindow()
            return
        if not by_hand and not self._may_offer():
            self._waiting = check
            return
        self._waiting = None
        offered = UpdateAvailableWindow(self._backend, check, self._window)
        offered.downloaded.connect(self._downloaded)
        self._show(offered)
        if by_hand:
            offered.activateWindow()

    def _may_offer(self) -> bool:
        """A newer version found by itself is offered only while the main window is on screen and nothing waits for an answer (Settings, a question)."""
        return self._in_sight() and QApplication.activeModalWidget() is None

    def _show(self, dialog: QDialog) -> None:
        self.open_window = dialog
        dialog.destroyed.connect(lambda: self._closed(dialog))
        dialog.show()

    def _closed(self, dialog: QDialog) -> None:
        if self.open_window is dialog:
            self.open_window = None

    def _downloaded(self, result: UpdateDownloaded) -> None:
        self.open_window = None  # the first window closes as this one opens
        downloaded = UpdateDownloadedWindow(self._backend, result, sys.platform == "win32", self._window)
        downloaded.install_on_quit.connect(self.install_on_quit)
        downloaded.installed.connect(self._installed)
        self._show(downloaded)
        downloaded.activateWindow()  # the person asked for it

    def install_on_quit(self, path: str) -> None:
        """Windows: Chrono Mail closes as Exit does (its questions first); once it closed for good, the setup starts and opens it again when done."""
        def run_setup() -> None:
            try:
                self._backend.registry.ask(self._backend.engine, UPDATE_INSTALL, InstallParameters(path))
            except ChronoMailError as error:
                QMessageBox.warning(None, "Update", f"The update could not be started: {error}")

        self._after_quit = run_setup
        self._quit_program()  # closed for good: the setup ran from _quit_done before this returns
        self._after_quit = None  # kept open (the person said no to a question at Exit): nothing is installed

    def _installed(self, version: str) -> None:
        choice = ask_choice(self._window, "Chrono Mail was updated", f"Chrono Mail was updated to {version}. Restart it to use the new version.", [RESTART_BUTTON, CLOSE_BUTTON])
        # Its files are the new version's now: it closes either way, without a Cancel (the owner), also when the box was closed; only Restart starts it again
        self._after_quit = self._restart if choice == 0 else None
        self._quit_for_update()
        self._after_quit = None

    def _restart(self) -> None:
        """Linux: the new version starts once this program has ended."""
        try:
            self._backend.registry.ask(self._backend.engine, UPDATE_RESTART, NoParameters())
        except ChronoMailError as error:
            QMessageBox.warning(None, "Update", f"Chrono Mail could not be started again: {error}. Start it again yourself.")

    def _quit_done(self) -> None:
        work, self._after_quit = self._after_quit, None
        if work is not None:
            work()

    def _offer_waiting(self, check: UpdateCheck) -> None:
        if self._waiting is check and self.open_window is None:
            self.offer(check)

    def about(self) -> None:
        """The About window, one at a time: F1 again brings the open one to the front."""
        if self._about is not None:
            self._about.raise_()
            self._about.activateWindow()
            return
        about = AboutWindow(self._backend, self._window, self._settings)
        about.found.connect(self._found_by_hand)
        about.destroyed.connect(self._about_closed)
        self._about = about
        about.show()
        about.activateWindow()

    def _about_closed(self) -> None:
        self._about = None

    def _found_by_hand(self, check: UpdateCheck) -> None:
        QTimer.singleShot(0, lambda: self.offer(check, by_hand=True))  # once About has closed

    @override
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        comes = (QEvent.Type.Show, QEvent.Type.WindowStateChange, QEvent.Type.WindowActivate)  # shown, no longer minimized, back after a question
        if watched is self._window and event.type() in comes and self._waiting is not None:
            waiting = self._waiting
            QTimer.singleShot(0, lambda: self._offer_waiting(waiting))
        return False
