"""Settings > Keyboard shortcuts (D-378): every action with its keys, [x] and [+] on the first line, [x] on each further key, and the
Press the new key window that takes one key. One key is never given to two actions, except to the two actions of a pair, which move a
message to a folder and back (PAIRS): then the folder the message is in decides which of the two runs."""

from collections.abc import Callable, Mapping
from typing import override

from PySide6.QtCore import QEvent, QKeyCombination, Qt
from PySide6.QtGui import QKeyEvent, QKeySequence
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QGridLayout, QLabel, QMessageBox, QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from chrono_mail.ui.scale import wpx

# --- Version ------------------------------------------------------------
__version__ = "keycapture.py 5.1.679"

# --- Version history ----------------------------------------------------
# v5.1.679: a gap of KEY_GAP between the keys and their [x] and [+] buttons (the owner's mockup)
# v5.1.678: Initial: the Keyboard shortcuts list, its pairs and the Press the new key window (the owner, D-378)

PAIRS: tuple[tuple[str, str], ...] = (("junk", "not_junk"), ("archive", "unarchive"), ("snooze", "cancel_snooze"))  # to a folder, and back (the owner)
ESCAPE_TEXT: str = "Cancel, close a window"  # the first line, greyed: Esc is never a key of an action, it ends the Press the new key window
NO_KEY: str = "no key"
KEY_GAP: int = 30  # from the widest key to the [x] and [+] buttons, at the standard size (the owner's mockup)
MODIFIER_KEYS: frozenset[Qt.Key] = frozenset({
    Qt.Key.Key_Shift, Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_AltGr, Qt.Key.Key_Meta, Qt.Key.Key_Super_L, Qt.Key.Key_Super_R,
    Qt.Key.Key_Hyper_L, Qt.Key.Key_Hyper_R, Qt.Key.Key_CapsLock, Qt.Key.Key_NumLock, Qt.Key.Key_ScrollLock, Qt.Key.Key_unknown,
})  # never a key by themselves: only together with a real key


def partner(name: str) -> str | None:
    """The other action of the pair this action is in; None when it is in none."""
    for first, second in PAIRS:
        if name == first:
            return second
        if name == second:
            return first
    return None


def normal(key: str) -> str:
    """One way of writing a key, so the same key always compares equal ("ctrl+j" and "Ctrl+J")."""
    return QKeySequence(key).toString()


def shown(key: str) -> str:
    """A key as the person reads it."""
    return QKeySequence(key).toString(QKeySequence.SequenceFormat.NativeText)


class KeyCaptureDialog(QDialog):
    """Press the new key: the next key pressed, with its Shift, Ctrl, Alt or Meta, is the answer. Esc is Cancel; a modifier by itself
    waits for the real key."""

    def __init__(self, action: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Press the new key")
        self.key: str = ""
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"Press a key for “{action}”", self))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel, self)
        for button in buttons.buttons():
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # every key comes to the window, Enter and Space too
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    @override
    def event(self, event: QEvent) -> bool:
        if isinstance(event, QKeyEvent) and event.type() in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress):
            if event.type() == QEvent.Type.KeyPress:
                self.take(event)
            event.accept()  # no shortcut and no Tab or Enter of the window acts while a key is asked for
            return True
        return super().event(event)

    def take(self, event: QKeyEvent) -> None:
        key = Qt.Key(event.key())
        if key == Qt.Key.Key_Escape:
            self.reject()
            return
        if key in MODIFIER_KEYS or event.isAutoRepeat():
            return
        modifiers = event.modifiers() & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier
                                         | Qt.KeyboardModifier.MetaModifier | Qt.KeyboardModifier.KeypadModifier)
        if key == Qt.Key.Key_Backtab:
            key, modifiers = Qt.Key.Key_Tab, modifiers | Qt.KeyboardModifier.ShiftModifier  # Shift+Tab comes as a key of its own
        self.key = QKeySequence(QKeyCombination(modifiers, key)).toString()
        self.accept()


def capture_key(parent: QWidget, action: str) -> str:
    """The key the person pressed for this action; empty when they cancelled."""
    dialog = KeyCaptureDialog(action, parent)
    try:
        return dialog.key if dialog.exec() == QDialog.DialogCode.Accepted else ""
    finally:
        dialog.deleteLater()


def reassign(parent: QWidget, key: str, owners: list[str], action: str) -> bool:
    """The key belongs to another action: whether the person gives it to this one instead."""
    names = " and ".join(f"“{owner}”" for owner in owners)
    text = f"This key has already been assigned\n\n{shown(key)} is assigned to {names}.\nReassign it to “{action}”?"
    buttons = QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel
    return QMessageBox.question(parent, "Keyboard shortcuts", text, buttons, QMessageBox.StandardButton.Ok) == QMessageBox.StandardButton.Ok


class ShortcutList(QScrollArea):
    """Every action with its keys: the greyed Esc line first; then each action on its line (its first key, [x] and [+]; "no key" and
    only [+] when it has none) and each further key on a line of its own with [x]. Sorted by name, the second action of a pair right
    under the first."""

    def __init__(self, actions: Mapping[str, tuple[str, tuple[str, ...]]], chosen: Mapping[str, tuple[str, ...]], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # Tab goes straight down the buttons; the area scrolls to the one that has the focus
        self._actions: dict[str, tuple[str, tuple[str, ...]]] = dict(actions)  # name -> (the name shown, the standard keys)
        self.keys: dict[str, list[str]] = {name: [normal(key) for key in chosen.get(name, default)] for name, (_, default) in self._actions.items()}
        self.add_buttons: dict[str, QToolButton] = {}
        self.remove_buttons: dict[str, list[QToolButton]] = {}
        self._build()

    def order(self) -> list[str]:
        seconds = {second for first, second in PAIRS if first in self._actions}
        ordered: list[str] = []
        for name in sorted((name for name in self._actions if name not in seconds), key=lambda name: self._actions[name][0].lower()):
            ordered.append(name)
            following = partner(name)
            if following in seconds:
                ordered.append(following)
        return ordered

    def label(self, name: str) -> str:
        return self._actions[name][0]

    def values(self) -> dict[str, tuple[str, ...]]:
        return {name: tuple(keys) for name, keys in self.keys.items()}

    def changed_values(self) -> dict[str, tuple[str, ...]]:
        """Only the actions whose keys differ from their standard keys: those are kept in the settings."""
        return {name: tuple(keys) for name, keys in self.keys.items() if keys != [normal(key) for key in self._actions[name][1]]}

    def restore_defaults(self) -> None:
        self.keys = {name: [normal(key) for key in default] for name, (_, default) in self._actions.items()}
        self._build()

    def owners(self, key: str) -> list[str]:
        return [name for name in self.order() if key in self.keys[name]]

    def remove_key(self, name: str, position: int) -> None:
        del self.keys[name][position]
        self._build(focus=name)

    def add_key(self, name: str) -> None:
        key = capture_key(self, self.label(name))
        if not key or key in self.keys[name]:
            return
        others = [owner for owner in self.owners(key) if owner not in (name, partner(name))]  # the other action of a pair may share it
        if others:
            if not reassign(self, key, [self.label(owner) for owner in others], self.label(name)):
                return
            for owner in others:
                self.keys[owner].remove(key)
        self.keys[name].append(key)
        self._build(focus=name)

    def _build(self, focus: str = "") -> None:
        place = self.verticalScrollBar().value()  # the list stays where the person was: a change never sends it back to the top
        content = QWidget(self)
        grid = QGridLayout(content)
        grid.setColumnStretch(0, 1)
        gap = max(0, wpx(KEY_GAP) - max(0, grid.horizontalSpacing()))  # the key to its [x] or [+]: KEY_GAP in all, with the layout's own spacing
        self.add_buttons = {}
        self.remove_buttons = {}
        escape = (QLabel(ESCAPE_TEXT, content), QLabel(shown("Esc"), content))
        escape[1].setContentsMargins(0, 0, gap, 0)
        for column, part in enumerate(escape):
            part.setEnabled(False)  # greyed: it cannot be changed
            grid.addWidget(part, 0, column)
        line = 1
        for name in self.order():
            grid.addWidget(QLabel(self.label(name), content), line, 0)
            keys = self.keys[name]
            if not keys:
                empty = QLabel(NO_KEY, content)
                empty.setContentsMargins(0, 0, gap, 0)
                empty.setEnabled(False)
                grid.addWidget(empty, line, 1)
            self.remove_buttons[name] = []
            for position, key in enumerate(keys):
                shown_key = QLabel(shown(key), content)
                shown_key.setContentsMargins(0, 0, gap, 0)
                grid.addWidget(shown_key, line + position, 1)
                remove = self._button("×", "Remove this key", content, lambda checked=False, name=name, position=position: self.remove_key(name, position))
                grid.addWidget(remove, line + position, 2)
                self.remove_buttons[name].append(remove)
            add = self._button("+", "Add a key", content, lambda checked=False, name=name: self.add_key(name))
            grid.addWidget(add, line, 3)
            self.add_buttons[name] = add
            line += max(1, len(keys))
        grid.setRowStretch(line, 1)
        old = self.takeWidget()
        if old is not None:
            old.deleteLater()  # later: the button that was clicked is in it, and its click is still under way
        self.setWidget(content)
        content.adjustSize()  # its height now, so the old place can be scrolled to at once
        self.verticalScrollBar().setValue(place)
        if focus in self.add_buttons:
            self.add_buttons[focus].setFocus()
            self.ensureWidgetVisible(self.add_buttons[focus])

    @staticmethod
    def _button(text: str, tip: str, parent: QWidget, clicked: Callable[[bool], None]) -> QToolButton:
        button = QToolButton(parent)
        button.setText(text)
        button.setToolTip(tip)
        button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        button.clicked.connect(clicked)
        return button

