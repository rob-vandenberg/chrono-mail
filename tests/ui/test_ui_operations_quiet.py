from pytestqt.qtbot import QtBot

from tests.ui.test_ui_operations import idle, ready
from tests.ui.world import World

# --- Version ------------------------------------------------------------
__version__ = "test_ui_operations_quiet.py 4.8.667"

# --- Version history ----------------------------------------------------
# v4.8.667: Initial (the owner): once a Refresh had opened the Operations window, an automatic check opened it again with the keyboard,
#           taking it from the program the person typed in; the window's own mark (read by the system at every show) now says so each time

MARK = "_q_showWithoutActivating"  # what X11 and Windows read at a show: True = never take the keyboard


def mark(world: World) -> object:
    handle = world.window.operations.windowHandle()
    assert handle is not None
    return handle.property(MARK)


def test_an_automatic_check_after_a_refresh_never_takes_the_keyboard(qtbot: QtBot, world: World) -> None:
    ready(qtbot, world)
    world.window.settings.setValue("operations_hide_when_done", True)
    world.window.checking.send_and_receive()  # Refresh: the window opens in front, with the keyboard
    idle(qtbot, world)
    assert mark(world) is False and not world.window.operations.isVisible()  # hidden when done
    world.window.checking.check_accounts(None)  # the timer's check: the window opens again by itself
    idle(qtbot, world)
    assert mark(world) is True  # the mark the system read at that show (it stays until the next show)


def test_a_refresh_after_an_automatic_check_takes_the_keyboard_again(qtbot: QtBot, world: World) -> None:
    ready(qtbot, world)
    world.window.checking.check_accounts(None)
    idle(qtbot, world)
    assert mark(world) is True
    world.window.operations.hide()
    world.window.checking.send_and_receive()
    idle(qtbot, world)
    assert mark(world) is False
