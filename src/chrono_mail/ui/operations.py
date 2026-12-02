from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import override

from PySide6.QtCore import QEvent, QPointF, QRectF, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QColor, QGuiApplication, QHideEvent, QMouseEvent, QPainter, QPainterPath, QPaintEvent, QPalette, QPixmap, QPolygonF, QShowEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QStyle,
    QStyleOptionProgressBar,
    QTabBar,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from chrono_mail.ui import forms
from chrono_mail.ui.forms import part
from chrono_mail.ui.prefs import Preferences, read_preferences, save_preferences
from chrono_mail.ui.colours import theme
from chrono_mail.ui.icons import bundled_icon
from chrono_mail.ui.scale import wpx
from chrono_mail.ui.windowstate import restore_geometry, save_geometry

# --- Version ------------------------------------------------------------
__version__ = "operations.py 4.8.667"

# --- Version history ----------------------------------------------------
# v4.8.667: show_quietly and show_in_front tell the system at every show whether the window may take the keyboard: Qt reads its mark
#           only when the window is first made, so after a Refresh had opened it, every later "quiet" show took the keyboard (the owner)
# v4.8.666: skip: a row ends as skipped by the person's own choice (a certificate refused for good): no error, the Log says why (D-299)
# v4.4.615: the Operations tab says "Nothing has run yet. Refresh sends and receives your mail." while it has no rows, like the Errors tab
# v4.2.466: a moving bar looks like Qt's own again: the style's framed blue bar with light stripes sliding through it, drawn by the
#           program at 20 steps a second (draw_moving_bar); a window's bar keeps its shape when it starts counting
# v4.2.465: SteadyProgressBar: the bar of a window that counts as Qt's and, while the end is not known, moves on its own timer at 20 steps a
#           second, only while it is on screen (Import, Backup, Restore, the update download; Qt's own moved 60 times a second, D-266)
# v4.2.464: the busy bar of the status line draws itself and steps on its own timer, which runs only while work runs and the bar is on
#           screen: Qt's own busy animation of a progress bar went on unseen after every piece of work, about 60 redraws a second; every
#           moving bar steps 20 times a second (BUSY_STEP_MS 50), one pass still 1.5 s (D-266)
# v4.2.448: the first error of a send and receive switches to the Errors tab, once per round (B-25)
# v4.0.375: the window, an account's row and an error's row are built from their Qt Designer forms (ui/forms/operations.ui, operation_row.ui,
#           error_row.ui, D-276); the sizes, the bar and the tabs' look stay the program's
# v3.6.352: the busy bar keeps its place and is empty while nothing runs (shown and hidden, it laid the whole window out again at every action, D-266)
# v1.2.253: Its tick "Hide when all operations are complete" reads and saves the one settings object (R-12)
# v1.1.172: The symbol on the blue badge takes the theme's colour for marks on the blue (D-158)
# v0.5.148: The bar of a row is drawn by the program (OperationBar): blue on every platform; Windows' own style drew it grey
# v0.5.145: Initial version: the Operations window (Operations, Errors and Log) of send and receive

TABS: tuple[str, ...] = ("Operations", "Errors", "Log")
ERRORS_TAB: int = TABS.index("Errors")
MAXIMUM_LOG_LINES: int = 5000  # the log is kept only while the program runs
WAITING: str = "Waiting"
DONE: str = "Done"
FAILED: str = "Failed"
SKIPPED: str = "Skipped"
BUSY_PIECE: float = 0.3  # the share of the bar the moving piece takes while the end is not known
BUSY_STEP_MS: int = 50  # 20 steps a second: fluent enough for a busy bar, and every step redraws (the owner, 4.2.464)
BUSY_STEPS: int = 30  # steps from one end to the other: one pass takes 1.5 s
STRIPE_PERIOD: int = 20  # pixels from one stripe of a moving bar to the next
STRIPE_WIDTH: int = 8
STRIPE_STEP: int = 2  # pixels a stripe slides per step: 2 * BUSY_STEPS steps slide them a whole number of periods, so the round is seamless
STRIPE_ALPHA: int = 40  # the stripes are the highlighted text's colour, this opaque (of 255)
Names = Callable[[str, str], str]  # account id, "receive" or "send" -> "address (POP3)"


def _now() -> str:
    return datetime.now().strftime("%H:%M:%S")


def account_picture(size: int, palette: QPalette) -> QPixmap:
    """The account icon with a small blue badge that holds the refresh icon in white, at the bottom right."""
    picture = QPixmap(size, size)
    picture.fill(Qt.GlobalColor.transparent)
    painter = QPainter(picture)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    bundled_icon("user-identity").paint(painter, 0, 0, size, size)
    badge = max(8, size * 9 // 20)
    left, top = size - badge, size - badge
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(palette.color(QPalette.ColorRole.Highlight))
    painter.drawEllipse(left, top, badge, badge)
    inner = badge * 2 // 3
    symbol = QPixmap(inner, inner)
    symbol.fill(Qt.GlobalColor.transparent)
    symbol_painter = QPainter(symbol)
    bundled_icon("view-refresh").paint(symbol_painter, 0, 0, inner, inner)
    symbol_painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    symbol_painter.fillRect(0, 0, inner, inner, QColor(theme(palette).on_blue))
    symbol_painter.end()
    painter.drawPixmap(left + (badge - inner) // 2, top + (badge - inner) // 2, symbol)
    painter.end()
    return picture


def moving_piece(width: int, position: int) -> tuple[int, int]:
    """Where the moving piece of a busy bar starts and how wide it is, in pixels, at a step from 0 to 2 * BUSY_STEPS (there and back)."""
    piece = max(1, round(width * BUSY_PIECE))
    step = position if position <= BUSY_STEPS else 2 * BUSY_STEPS - position
    return round((width - piece) * step / BUSY_STEPS), piece


def draw_moving_bar(bar: QProgressBar, position: int) -> None:
    """A moving bar as Qt's own looks: the style's framed bar, full, with light stripes sliding through it; drawn by the program at
    the step given, so no animation of the style ever runs (D-266)."""
    option = QStyleOptionProgressBar()
    bar.initStyleOption(option)
    for field, value in (("minimum", 0), ("maximum", 1), ("progress", 1), ("textVisible", False), ("styleObject", None)):
        setattr(option, field, value)  # full and without its widget: the style draws it still, nothing to animate (setattr: the stubs type these fields wrongly)
    painter = QPainter(bar)
    bar.style().drawControl(QStyle.ControlElement.CE_ProgressBar, option, painter, bar)
    inside = QRectF(bar.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
    clip = QPainterPath()
    clip.addRoundedRect(inside, 2, 2)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setClipPath(clip)
    stripe = QColor(bar.palette().color(QPalette.ColorRole.HighlightedText))
    stripe.setAlpha(STRIPE_ALPHA)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(stripe)
    height = inside.height()
    left = -STRIPE_PERIOD - height + (position * STRIPE_STEP) % STRIPE_PERIOD
    while left < inside.right() + height:
        painter.drawPolygon(QPolygonF([QPointF(left, inside.bottom()), QPointF(left + STRIPE_WIDTH, inside.bottom()),
                                       QPointF(left + STRIPE_WIDTH + height, inside.top()), QPointF(left + height, inside.top())]))
        left += STRIPE_PERIOD
    painter.end()


class ClickableBar(QProgressBar):
    """The busy bar of the status line: a click on it opens the Operations window. It keeps its place whether something runs or
    not and is simply empty while nothing does, without a hover text or a click (D-266): shown and hidden at every action, it laid
    the whole window out again each time, and a held Delete key fell behind. It draws itself and steps on its own timer, which runs
    only while work runs and the bar is on screen: Qt's own busy animation stops only when the style paints the bar, which an empty
    bar never lets it do, so it went on redrawing unseen after every piece of work (4.2.464)."""

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.busy: bool = False
        self.position: int = 0  # the step of the sliding stripes, 0 to 2 * BUSY_STEPS - 1 (draw_moving_bar)
        self.setRange(0, 1)  # never Qt's busy mode (0, 0): its animation is the style's, and only a paint of the style stops it
        self.setTextVisible(False)
        self._timer: QTimer = QTimer(self)
        self._timer.setInterval(BUSY_STEP_MS)
        self._timer.timeout.connect(self._advance)

    def set_busy(self, busy: bool) -> None:
        if busy == self.busy:
            return
        self.busy, self.position = busy, 0
        if busy and self.isVisible():
            self._timer.start()
        elif not busy:
            self._timer.stop()
        self.update()
        if not busy and QToolTip.isVisible() and self.underMouse():
            QToolTip.hideText()  # the work ended while its hover text was read: an empty place says nothing

    def _advance(self) -> None:
        self.position = (self.position + 1) % (2 * BUSY_STEPS)
        self.update()

    @override
    def showEvent(self, event: QShowEvent) -> None:
        if self.busy:
            self._timer.start()
        super().showEvent(event)

    @override
    def hideEvent(self, event: QHideEvent) -> None:
        self._timer.stop()  # nothing to see: no step either
        super().hideEvent(event)

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        if self.busy:  # nothing runs: an empty place
            draw_moving_bar(self, self.position)

    @override
    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ToolTip and not self.busy:
            event.ignore()  # nothing runs: an empty place says nothing
            return True
        return super().event(event)

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.busy:
            self.clicked.emit()
        super().mousePressEvent(event)


class SteadyProgressBar(QProgressBar):
    """A window's progress bar: it counts as Qt's own, and while the end is not known (the range 0 to 0) it draws its moving piece
    itself, as every busy bar of the program, on its own timer that runs only while it moves and is on screen: Qt's own moving bar
    redraws 60 times a second (D-266, 4.2.465)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.position: int = 0  # the step of the sliding stripes, 0 to 2 * BUSY_STEPS - 1 (draw_moving_bar)
        self._timer: QTimer = QTimer(self)
        self._timer.setInterval(BUSY_STEP_MS)
        self._timer.timeout.connect(self._advance)

    def moving(self) -> bool:
        """The end is not known: the piece moves."""
        return self.minimum() == 0 and self.maximum() == 0

    @override
    def setRange(self, minimum: int, maximum: int) -> None:  # noqa: N802 - Qt's name
        super().setRange(minimum, maximum)
        self._follow()

    def _follow(self) -> None:
        if self.moving() and self.isVisible():
            if not self._timer.isActive():
                self.position = 0
                self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def _advance(self) -> None:
        self.position = (self.position + 1) % (2 * BUSY_STEPS)
        self.update()

    @override
    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._follow()

    @override
    def hideEvent(self, event: QHideEvent) -> None:
        self._timer.stop()  # nothing to see: no step either
        super().hideEvent(event)

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        if not self.moving():
            super().paintEvent(event)  # a count: Qt's own bar, which never moves by itself
            return
        draw_moving_bar(self, self.position)


class OperationBar(QWidget):
    """The bar of a row, drawn by the program itself so that every platform shows it alike (a style of the platform may
    draw a progress bar in its own colours): a grey track with the blue part of what is done, or a blue piece moving
    from end to end while the end is not known."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.done: int = 0
        self.total: int = 1
        self.busy: bool = False
        self.position: int = 0  # the step of the moving piece, 0 to 2 * BUSY_STEPS (there and back)
        self.setFixedHeight(wpx(5))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._timer = QTimer(self)
        self._timer.setInterval(BUSY_STEP_MS)
        self._timer.timeout.connect(self._advance)

    def show_count(self, done: int, total: int) -> None:
        self.busy, self.total, self.done = False, max(1, total), max(0, min(done, total))
        self._timer.stop()
        self.update()

    def show_empty(self) -> None:
        self.show_count(0, 1)

    def show_full(self) -> None:
        self.show_count(1, 1)

    def show_busy(self) -> None:
        if not self.busy:
            self.busy, self.position = True, 0
            if self.isVisible():
                self._timer.start()
        self.update()

    def filled(self) -> tuple[int, int]:
        """Where the blue part starts and how wide it is, in pixels."""
        width = self.width()
        if not self.busy:
            return 0, round(width * self.done / self.total)
        return moving_piece(width, self.position)

    def _advance(self) -> None:
        self.position = (self.position + 1) % (2 * BUSY_STEPS)
        self.update()

    @override
    def showEvent(self, event: QShowEvent) -> None:
        if self.busy:
            self._timer.start()
        super().showEvent(event)

    @override
    def hideEvent(self, event: QHideEvent) -> None:
        self._timer.stop()
        super().hideEvent(event)

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().color(QPalette.ColorRole.Mid))
        start, width = self.filled()
        if width > 0:
            painter.fillRect(start, 0, width, self.height(), self.palette().color(QPalette.ColorRole.Highlight))
        painter.end()


class OperationRow(QFrame):
    """One account at work: its picture, its name in bold, the step it is at and a bar."""

    def __init__(self, name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("operationRow")
        self.setStyleSheet("#operationRow { border-bottom: 1px solid palette(mid); }")
        self.finished: bool = False
        self.failed: bool = False
        self.step: str = WAITING
        form = forms.fill(self, "operation_row", {"bar": OperationBar})  # the picture, the name, the step and the bar (D-276)
        layout = part(form, QHBoxLayout, "layout")
        layout.setContentsMargins(wpx(10), wpx(8), wpx(10), wpx(8))
        layout.setSpacing(wpx(12))
        self.picture: QLabel = part(form, QLabel, "picture")
        size = wpx(40)
        self.picture.setPixmap(account_picture(size, self.palette()))
        self.picture.setFixedSize(QSize(size, size))
        part(form, QVBoxLayout, "texts").setSpacing(wpx(3))
        self.name_label: QLabel = part(form, QLabel, "name")
        self.name_label.setTextFormat(Qt.TextFormat.PlainText)
        self.name_label.setText(name)
        self.step_label: QLabel = part(form, QLabel, "step")
        self.step_label.setTextFormat(Qt.TextFormat.PlainText)
        self.step_label.setText(WAITING)
        self.bar: OperationBar = part(form, OperationBar, "bar")

    def show_step(self, step: str, done: int | None, total: int | None) -> None:
        self.step = step
        if total:
            self.step_label.setText(f"{step} {done or 0:,} of {total:,}")
            self.bar.show_count(done or 0, total)
        else:
            self.step_label.setText(step)
            self.bar.show_busy()  # the end is not known

    def finish(self, error: str | None) -> None:
        self.finished, self.failed = True, error is not None
        self.step = FAILED if error is not None else DONE
        self.step_label.setText(f"{FAILED}: {error}" if error is not None else DONE)
        self.bar.show_full()

    def skip(self, why: str) -> None:
        """Not done by the person's own choice: done, never failed (D-299)."""
        self.finished, self.failed = True, False
        self.step = SKIPPED
        self.step_label.setText(f"{SKIPPED}: {why}")
        self.bar.show_full()


class ErrorRow(QFrame):
    """One error: the account in bold, the error under it and the time."""

    def __init__(self, name: str, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("errorRow")
        self.setStyleSheet("#errorRow { border-bottom: 1px solid palette(mid); }")
        form = forms.fill(self, "error_row")  # the account and the time above, the error under them (D-276)
        layout = part(form, QVBoxLayout, "layout")
        layout.setContentsMargins(wpx(10), wpx(8), wpx(10), wpx(8))
        layout.setSpacing(wpx(3))
        self.name_label: QLabel = part(form, QLabel, "name")
        self.name_label.setTextFormat(Qt.TextFormat.PlainText)
        self.name_label.setText(name)
        self.time_label: QLabel = part(form, QLabel, "time")
        self.time_label.setText(_now())
        self.text_label: QLabel = part(form, QLabel, "text")
        self.text_label.setTextFormat(Qt.TextFormat.PlainText)  # an error can hold text from a server: never markup
        self.text_label.setText(text)


class OperationsWindow(QDialog):
    """What send and receive is doing, account by account (Operations), what went wrong (Errors) and every step (Log).
    It only shows what the main window and the engine's step reports tell it; it starts nothing itself."""

    def __init__(self, names: Names, settings: QSettings | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setModal(False)
        self._names = names
        self._settings = settings
        self._rows: dict[tuple[str, str], OperationRow] = {}
        self._errors: list[ErrorRow] = []
        self.round_errors: int = 0  # errors since the last send and receive started
        form = forms.fill(self, "operations", {"tabs": QTabBar})  # the tabs, their pages and the row at the bottom (D-276)
        self.tabs: QTabBar = part(form, QTabBar, "tabs")
        for label in TABS:
            self.tabs.addTab(label)
        self.tabs.setDrawBase(False)
        self.tabs.setExpanding(False)
        self.tabs.setStyleSheet(
            "QTabBar::tab { padding: 8px 16px; border: none; border-bottom: 3px solid transparent; }"
            " QTabBar::tab:selected { border-bottom: 3px solid palette(highlight); }"
        )
        self.pages: QStackedWidget = part(form, QStackedWidget, "pages")
        self._operations_layout: QVBoxLayout = part(form, QVBoxLayout, "operationsRows")
        self.no_operations: QLabel = part(form, QLabel, "noOperations")
        self._operations_stack: QStackedWidget = part(form, QStackedWidget, "operations")
        self.no_errors: QLabel = part(form, QLabel, "noErrors")
        self._errors_layout: QVBoxLayout = part(form, QVBoxLayout, "errorsRows")
        self._errors_stack: QStackedWidget = part(form, QStackedWidget, "errors")
        self.log: QPlainTextEdit = part(form, QPlainTextEdit, "log")
        self.log.setMaximumBlockCount(MAXIMUM_LOG_LINES)
        part(form, QHBoxLayout, "bottom").setContentsMargins(wpx(10), wpx(8), wpx(10), wpx(8))
        self.hide_when_done: QCheckBox = part(form, QCheckBox, "hideWhenDone")
        self.hide_when_done.setChecked((read_preferences(settings) if settings is not None else Preferences()).operations_hide_when_done)
        self.ignore_all: QPushButton = part(form, QPushButton, "ignoreAll")
        self.copy_log: QPushButton = part(form, QPushButton, "copyLog")
        self.clear_log: QPushButton = part(form, QPushButton, "clearLog")
        self.tabs.currentChanged.connect(self._tab_changed)
        self.hide_when_done.toggled.connect(self._hide_toggled)
        self.ignore_all.clicked.connect(self.clear_errors)
        self.copy_log.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.log.toPlainText()))
        self.clear_log.clicked.connect(self.log.clear)
        self._tab_changed(0)
        self._show_operations_page()
        self._show_errors_page()
        self.resize(wpx(500), wpx(600))
        if settings is not None:
            restore_geometry(self, settings, "operations_geometry")

    # --- what the main window and the engine tell it ----------------------------------------------------------------

    def show_quietly(self) -> None:
        """Open without taking the keyboard from what the person is doing (an automatic check, an error)."""
        self._may_take_keyboard(False)
        self.show()

    def show_in_front(self) -> None:
        """Open in front with the keyboard: the person asked for it (Refresh, Ctrl+Shift+O, a click on the error line)."""
        self._may_take_keyboard(True)
        self.show()
        self.raise_()
        self.activateWindow()

    def _may_take_keyboard(self, may: bool) -> None:
        """Qt copies Qt::WA_ShowWithoutActivating to the window's own mark only when the window is first made; the system reads that mark
        at every show (X11: a user time of 0, Windows: show without activating). So the mark itself is set before every show: once a
        Refresh had made the window, every later quiet show took the keyboard from another program (the owner, 4.8.667)."""
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, not may)
        self.winId()  # the window is made now when it was not yet: its mark can be set
        handle = self.windowHandle()
        if handle is not None:
            handle.setProperty("_q_showWithoutActivating", not may)

    def begin_round(self) -> None:
        """A send and receive starts: the rows of the last one go (the errors stay until they are ignored)."""
        if self.running():
            return
        for row in self._rows.values():
            self._operations_layout.removeWidget(row)
            row.deleteLater()
        self._rows.clear()
        self.round_errors = 0
        self._show_operations_page()

    def add(self, account_id: str, direction: str) -> None:
        """An account starts: a row that waits."""
        key = (account_id, direction)
        row = self._rows.get(key)
        if row is not None and not row.finished:
            return
        if row is not None:
            self._operations_layout.removeWidget(row)
            row.deleteLater()
        row = OperationRow(self._names(account_id, direction), self)
        self._operations_layout.insertWidget(self._operations_layout.count() - 1, row)
        self._rows[key] = row
        self._show_operations_page()
        self._log(row, WAITING)

    def step(self, account_id: str, direction: str, step: str, done: int | None, total: int | None) -> None:
        """A step reported by the engine. A send has no row before its first step (only accounts with mail to send get one)."""
        key = (account_id, direction)
        if key not in self._rows or (direction == "send" and self._rows[key].finished):
            if direction != "send":
                return  # a receive the window was not told about (an answer for a held-back folder)
            self.add(account_id, direction)
        row = self._rows[key]
        if row.finished:
            return
        if step != row.step:
            self._log(row, step)
        row.show_step(step, done, total)

    def finish(self, account_id: str, direction: str, error: str | None = None) -> None:
        """An account is done, or failed with this error."""
        row = self._rows.get((account_id, direction))
        if error is not None:
            self.add_error(self._names(account_id, direction) if account_id else "Outbox", error)
        if row is None or row.finished:
            return
        row.finish(error)
        self._log(row, f"{FAILED}: {error}" if error is not None else DONE)

    def skip(self, account_id: str, direction: str, why: str) -> None:
        """An account was not connected by the person's own choice (a certificate refused for good): no error, the Log says why (D-299)."""
        key = (account_id, direction)
        row = self._rows.get(key)
        if row is None and direction == "send" and account_id:  # a send has no row before its first step
            self.add(account_id, direction)
            row = self._rows.get(key)
        if row is None or row.finished:
            return
        row.skip(why)
        self._log(row, f"{SKIPPED}: {why}")

    def finish_all(self, direction: str) -> None:
        """Every row of this kind that is still at work is done (a send ends for every account at once)."""
        for (account_id, kind), row in list(self._rows.items()):
            if kind == direction and not row.finished:
                self.finish(account_id, kind)

    def add_error(self, name: str, text: str) -> None:
        row = ErrorRow(name, text, self)
        self._errors_layout.insertWidget(self._errors_layout.count() - 1, row)
        self._errors.append(row)
        self.round_errors += 1
        self._show_errors_page()
        if self.round_errors == 1:  # the first error of a send and receive shows the Errors tab, once (B-25); going back to Operations stays
            self.tabs.setCurrentIndex(ERRORS_TAB)

    def clear_errors(self) -> None:
        """Ignore All."""
        for row in self._errors:
            self._errors_layout.removeWidget(row)
            row.deleteLater()
        self._errors.clear()
        self._show_errors_page()

    # --- state ------------------------------------------------------------------------------------------------------

    def running(self) -> bool:
        return any(not row.finished for row in self._rows.values())

    def rows(self) -> dict[tuple[str, str], OperationRow]:
        return dict(self._rows)

    def error_texts(self) -> list[str]:
        return [row.text_label.text() for row in self._errors]

    def _log(self, row: OperationRow, step: str) -> None:
        self.log.appendPlainText(f"{_now()}  {row.name_label.text()} {step}")

    def _show_operations_page(self) -> None:
        self._operations_stack.setCurrentIndex(1 if self._rows else 0)

    def _show_errors_page(self) -> None:
        self._errors_stack.setCurrentIndex(1 if self._errors else 0)
        self.ignore_all.setEnabled(bool(self._errors))

    def _tab_changed(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
        self.ignore_all.setVisible(index == 1)
        self.copy_log.setVisible(index == 2)
        self.clear_log.setVisible(index == 2)

    def _hide_toggled(self, on: bool) -> None:
        if self._settings is not None:
            save_preferences(self._settings, replace(read_preferences(self._settings), operations_hide_when_done=on))

    def sync_hide_setting(self) -> None:
        """Settings changed the same setting: the tick box follows."""
        if self._settings is not None:
            self.hide_when_done.blockSignals(True)
            self.hide_when_done.setChecked(read_preferences(self._settings).operations_hide_when_done)
            self.hide_when_done.blockSignals(False)

    @override
    def hideEvent(self, event: QHideEvent) -> None:
        if self._settings is not None:
            save_geometry(self, self._settings, "operations_geometry")
        super().hideEvent(event)

    @override
    def closeEvent(self, event: QCloseEvent) -> None:
        self.hide()
        event.ignore()  # the window is kept: its rows, errors and log stay for the next time it is opened
