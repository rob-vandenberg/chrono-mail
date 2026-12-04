import dataclasses
import json

import pytest

from chrono_mail.config import AppConfig, Pop3Options, config_to_text, parse_config
from chrono_mail.core import ConfigurationError
from tests.test_config import make_config

# --- Version ------------------------------------------------------------
__version__ = "test_server_copies.py 4.8.668"

# --- Version history ----------------------------------------------------
# v4.8.668: Initial (the owner, D-373): Server copies is three tick boxes; a settings file with the one old choice is read so the account
#           does exactly what it did

OLD_CHOICES: dict[str, Pop3Options] = {
    "keep": Pop3Options(leave_on_server=True, remove_after_days=False, days=14, remove_when_deleted=False),
    "delete_after_download": Pop3Options(leave_on_server=False, remove_after_days=False, days=14, remove_when_deleted=False),
    "delete_after_days": Pop3Options(leave_on_server=True, remove_after_days=True, days=14, remove_when_deleted=False),
    "delete_when_deleted_locally": Pop3Options(leave_on_server=True, remove_after_days=False, days=14, remove_when_deleted=True),
}


def with_pop3(pop3: object) -> AppConfig:
    data = json.loads(config_to_text(make_config()))
    data["accounts"][0]["pop3"] = pop3
    return parse_config(json.dumps(data))


@pytest.mark.parametrize("old", sorted(OLD_CHOICES))
def test_an_account_saved_with_the_old_choice_does_exactly_what_it_did(old: str) -> None:
    assert with_pop3({"policy": old, "days": 14}).accounts[0].pop3 == OLD_CHOICES[old]


def test_an_account_saved_without_a_choice_kept_everything_and_still_does() -> None:
    assert with_pop3({}).accounts[0].pop3 == Pop3Options(remove_after_days=False)


def test_an_unknown_old_choice_is_a_configuration_error() -> None:
    with pytest.raises(ConfigurationError):
        with_pop3({"policy": "burn", "days": 14})


def test_the_three_tick_boxes_are_saved_and_read_back_as_they_are() -> None:
    chosen = Pop3Options(leave_on_server=True, remove_after_days=True, days=9, remove_when_deleted=True)
    config = make_config()
    first = config.accounts[0]
    saved = dataclasses.replace(config, accounts=(dataclasses.replace(first, pop3=chosen), *config.accounts[1:]))
    text = config_to_text(saved)
    assert json.loads(text)["accounts"][0]["pop3"] == {"leave_on_server": True, "remove_after_days": True, "days": 9, "remove_when_deleted": True}
    assert parse_config(text).accounts[0].pop3 == chosen
