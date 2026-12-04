"""Settings, account definitions and credentials."""

import os

from chrono_mail.config.files import config_to_text, load_config, parse_config, save_config
from chrono_mail.config.model import (
    ACCOUNT_ID_PATTERN,
    AccountSettings,
    AppConfig,
    Pop3Options,
    fingerprints_for,
    server_pin,
    valid_pin,
)
from chrono_mail.config.passwords import (
    InMemoryPasswordStore,
    KeyringPasswordStore,
    PasswordStore,
    ServerRole,
)
from chrono_mail.config.paths import AppDirectories, default_directories, profile_directories
from chrono_mail.config.tags import KINDS as TAG_KINDS, SHORTCUTS as TAG_SHORTCUTS, TagColours, TagEntry, load_tags, parse_tags, save_tags, tags_to_text
from chrono_mail.config.sidebar import LOCAL_FOLDER_KINDS, Group, Pin, Sidebar, load_sidebar, parse_sidebar, save_sidebar, sidebar_to_text
from chrono_mail.config.rules import Action, Condition, Rule, RuleSet, load_rules, new_rule_id, parse_rules, rules_to_text, save_rules

# --- Version ------------------------------------------------------------
__version__ = "__init__.py 4.8.668"

# --- Version history ----------------------------------------------------
# v4.8.668: Pop3DeletePolicy is gone: Pop3Options holds three tick boxes (D-373)
# v2.3.320: Export profile_directories (D-243)
# v1.1.204: Export LOCAL_FOLDER_KINDS
# v0.5.135: Export TagEntry, TAG_KINDS and TAG_SHORTCUTS
# v0.0.72: Accepted certificates belong to one server (host and port)
# v0.0.60: Commands for collections, tags, contacts, events and tasks
# v0.0.47: Pinned favorites, account groups and search in combined views
# v0.0.33: Export the rules
# v0.0.9: Export the settings, the paths and the password stores
# v0.0.2: Initial skeleton


def new_account_id() -> str:
    """A random account id: 128 bits as 32 lower-case hex characters."""
    return os.urandom(16).hex()


__all__ = [
    "fingerprints_for",
    "server_pin",
    "valid_pin",
    "TagColours",
    "load_tags",
    "parse_tags",
    "TAG_KINDS",
    "TAG_SHORTCUTS",
    "TagEntry",
    "save_tags",
    "tags_to_text",
    "Group",
    "Pin",
    "Sidebar",
    "LOCAL_FOLDER_KINDS",
    "load_sidebar",
    "parse_sidebar",
    "save_sidebar",
    "sidebar_to_text",
    "Action",
    "Condition",
    "Rule",
    "RuleSet",
    "load_rules",
    "new_rule_id",
    "parse_rules",
    "rules_to_text",
    "save_rules",
    "ACCOUNT_ID_PATTERN",
    "AccountSettings",
    "AppConfig",
    "AppDirectories",
    "InMemoryPasswordStore",
    "KeyringPasswordStore",
    "PasswordStore",
    "Pop3Options",
    "ServerRole",
    "config_to_text",
    "default_directories",
    "profile_directories",
    "load_config",
    "new_account_id",
    "parse_config",
    "save_config",
]
