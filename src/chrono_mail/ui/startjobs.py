"""The work done once at every start, apart from the mail (D-221: the main window only builds the screen and starts the parts): the
appointment colours that become tags (D-329) and the erasing of what was deleted over 30 days ago (D-072, D-350)."""

from PySide6.QtCore import QObject

from chrono_mail.core import ChronoMailError
from chrono_mail.core.words import counted
from chrono_mail.engine.commands_accounts import NoParameters
from chrono_mail.engine.commands_colourtags import EVENT_COLOURS_TO_TAGS, ColoursToTags
from chrono_mail.engine.commands_pim import PIM_PURGE_DELETED, PurgeResult
from chrono_mail.ui.backend import Backend
from chrono_mail.ui.statusreport import StatusReport

# --- Version ------------------------------------------------------------
__version__ = "startjobs.py 5.1.679"

# --- Version history ----------------------------------------------------
# v5.1.679: Initial: colours to tags and the erasing of old deleted items, out of the main window (D-221)


class StartJobs(QObject):
    """Starts the jobs of every start that belong to no other part; a word on the status line only when there is something to say."""

    def __init__(self, backend: Backend, status: StatusReport, parent: QObject) -> None:
        super().__init__(parent)
        self._backend: Backend = backend
        self._status: StatusReport = status

    def colours_to_tags(self) -> None:
        """Every appointment colour in use becomes a tag of the same name and colour (D-329); the appointments follow their facts. An appointment
        that could not be changed now is tried again at the next start, without a word: its colour still shows meanwhile."""

        def done(result: ColoursToTags) -> None:
            if result.appointments:
                self._status.show(f"The colours of {counted(result.appointments, 'appointment')} are now tags")

        self._backend.ask(EVENT_COLOURS_TO_TAGS, NoParameters(), done, lambda error: None, owner=self)

    def purge_deleted(self) -> None:
        """Erase the appointments, contacts and tasks deleted more than 30 days ago (D-072), in the background; a word only when it could not."""

        def done(result: PurgeResult) -> None:
            if result.failed:
                self._status.show(f"Items deleted long ago are kept a while longer in {', '.join(result.failed)}; they are erased at a later start")

        def failed(error: ChronoMailError) -> None:
            self._status.show("Items deleted long ago are kept a while longer; they are erased at a later start")

        self._backend.ask(PIM_PURGE_DELETED, NoParameters(), done, failed, owner=self)
