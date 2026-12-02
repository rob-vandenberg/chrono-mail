from chrono_mail.core import MessageFlag
from chrono_mail.engine.mailbox import open_mailbox
from tests.test_engine_commands import Setup, call
from tests.test_engine_junk import arrive, deliver, good_mail, setup, subjects  # noqa: F401 - setup is a fixture

__all__ = ["setup"]

# --- Version ------------------------------------------------------------
__version__ = "test_engine_not_junk_rules.py 4.8.664"

# --- Version history ----------------------------------------------------
# v4.8.664: Initial (the owner, Q154, D-238): after Not junk no rule puts the message back in Junk; its other actions run; new mail as before

MARKED: str = "header.X-Classified:starts_with:bulk"  # a header the junk filter itself does not read: only the rule acts on it


def classified(number: int) -> bytes:
    return b"X-Classified: bulk\r\n" + good_mail(number)


def not_junk(setup: Setup, message: str) -> str:
    return str(call(setup.engine, "message.not-junk", account=setup.account_id, folder="Junk", message=message).folder)


def test_a_mark_as_junk_rule_leaves_the_message_in_the_inbox_after_not_junk(setup: Setup) -> None:
    call(setup.engine, "rule.add", name="Spam filter", condition=[MARKED], action=["mark_junk"])
    message = deliver(setup, classified(1), folder="Junk")
    assert not_junk(setup, message) == "Inbox"
    assert subjects(setup, "Inbox") == {"The meeting of tomorrow"} and subjects(setup, "Junk") == set()


def test_a_rule_moving_to_the_junk_folder_leaves_it_in_the_inbox_after_not_junk(setup: Setup) -> None:
    call(setup.engine, "rule.add", name="To Junk", condition=[MARKED], action=["move_to:Junk"])
    message = deliver(setup, classified(1), folder="Junk")
    assert not_junk(setup, message) == "Inbox"
    assert subjects(setup, "Junk") == set()


def test_the_other_actions_of_that_rule_still_run(setup: Setup) -> None:
    call(setup.engine, "rule.add", name="Spam filter", condition=[MARKED], action=["mark_junk", "mark_read", "move_to:Bulk"])
    message = deliver(setup, classified(1), folder="Junk")
    assert not_junk(setup, message) == "Bulk"
    with open_mailbox(setup.engine, setup.account_id) as mailbox:
        (row,) = call(setup.engine, "message.list", account=setup.account_id, folder="Bulk").messages
        assert MessageFlag.SEEN in mailbox.current_flags(mailbox.reference(mailbox.folder("Bulk"), row.message_id))


def test_new_mail_still_goes_to_junk_by_the_rule(setup: Setup) -> None:
    call(setup.engine, "rule.add", name="Spam filter", condition=[MARKED], action=["mark_junk"])
    arrive(setup, classified(2))
    assert subjects(setup, "Junk") == {"The project of tomorrow"} and subjects(setup, "Inbox") == set()
