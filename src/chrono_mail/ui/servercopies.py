"""What happens to POP3 mail on the server: three tick boxes, the same in Settings > Accounts > Add and in Edit account > Server copies
(the owner, D-373). The two removals stand indented under "Leave a copy" and are greyed while it is off; the days while their box is off."""

from PySide6.QtWidgets import QCheckBox, QLabel, QLayout, QSpinBox, QWidget

from chrono_mail.config.model import MAXIMUM_DELETE_AFTER_DAYS, Pop3Options
from chrono_mail.ui import forms
from chrono_mail.ui.forms import part
from chrono_mail.ui.scale import wpx

# --- Version ------------------------------------------------------------
__version__ = "servercopies.py 4.8.668"

# --- Version history ----------------------------------------------------
# v4.8.668: Initial (the owner, D-373): the one choice of four became three tick boxes

INDENT: int = 24  # the removals under "Leave a copy", at the standard size


class ServerCopies:
    def __init__(self, parent: QWidget, start: Pop3Options = Pop3Options()) -> None:
        self.widget: QWidget = QWidget(parent)  # at the "serverCopies" place of a window's form
        form = forms.fill(self.widget, "server_copies")  # D-276
        self.leave: QCheckBox = part(form, QCheckBox, "leave")
        self._removals: QWidget = part(form, QWidget, "removals")
        removals_layout = part(form, QLayout, "removalsLayout")
        removals_layout.setContentsMargins(wpx(INDENT), 0, 0, 0)
        self.after_days: QCheckBox = part(form, QCheckBox, "afterDays")
        self.days: QSpinBox = part(form, QSpinBox, "days")
        self.days.setRange(1, MAXIMUM_DELETE_AFTER_DAYS)
        self._days_label: QLabel = part(form, QLabel, "daysLabel")
        self.when_deleted: QCheckBox = part(form, QCheckBox, "whenDeleted")
        self.leave.setChecked(start.leave_on_server)
        self.after_days.setChecked(start.remove_after_days)
        self.days.setValue(start.days)
        self.when_deleted.setChecked(start.remove_when_deleted)
        self.leave.toggled.connect(self._grey)
        self.after_days.toggled.connect(self._grey)
        self._grey()

    def _grey(self) -> None:
        self._removals.setEnabled(self.leave.isChecked())
        self.days.setEnabled(self.after_days.isChecked())
        self._days_label.setEnabled(self.after_days.isChecked())

    def set_enabled(self, enabled: bool) -> None:
        """Only for POP3: greyed for IMAP, the ticks kept."""
        self.widget.setEnabled(enabled)

    def chosen(self) -> Pop3Options:
        return Pop3Options(self.leave.isChecked(), self.after_days.isChecked(), self.days.value(), self.when_deleted.isChecked())
