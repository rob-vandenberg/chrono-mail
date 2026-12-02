from dataclasses import dataclass, field

from chrono_mail.config import Action, Condition, Rule
from chrono_mail.core import ChronoMailError, FolderRole, MessageFlag, MessageRef, StorageError
from chrono_mail.engine.commands_tags import give_colours
from chrono_mail.engine.mailbox import Mailbox, parse_folder
from chrono_mail.index import html_to_text
from chrono_mail.mime import Address, ParsedMessage, header_values, parse_message

# --- Version ------------------------------------------------------------
__version__ = "rule_engine.py 4.8.664"

# --- Version history ----------------------------------------------------
# v4.8.664: apply_rules(out_of_junk=True): after Not junk, a rule's Mark as junk and Move to the Junk folder are skipped for that message;
#           its other actions run (the owner, Q154, D-238)
# v4.2.417: header_values is the one of mime (the index reads the delivery headers too, D-220)
# v2.1.308: RuleReport.placed: where each message is after the rules (Not junk tells where it went, D-238)
# v0.5.136: Tags: the condition tag is / is not, the actions add_tag and remove_tag; a later rule sees the tags an earlier one gave
# v0.5.123: The folder of a rule is made on the server first in an IMAP account (D-118)
# v0.2.101: The folder of a rule is made safely (one folder when rules run at the same time)
# v0.0.49: Rules without conditions for one account
# v0.0.33: Initial rule matching and actions

MAXIMUM_BODY_CHARACTERS: int = 200_000


def _address_texts(address: Address) -> tuple[str, ...]:
    return (address.address, address.name, f"{address.name} <{address.address}>" if address.name else address.address)


def _holds(operator: str, candidate: str, wanted: str) -> bool:
    candidate, wanted = candidate.casefold(), wanted.casefold()
    if operator in ("contains", "not_contains"):
        return wanted in candidate
    if operator in ("equals", "not_equals"):
        return candidate == wanted
    if operator == "starts_with":
        return candidate.startswith(wanted)
    if operator == "ends_with":
        return candidate.endswith(wanted)
    return False


def _any_holds(operator: str, candidates: tuple[str, ...], wanted: str) -> bool:
    """The negative operators hold when the positive one holds for none of the candidates."""
    positive = {"not_contains": "contains", "not_equals": "equals"}.get(operator, operator)
    found = any(_holds(positive, candidate, wanted) for candidate in candidates)
    return not found if operator.startswith("not_") else found


@dataclass(frozen=True, slots=True)
class Subject:
    """A message as the rules see it."""

    raw: bytes
    parsed: ParsedMessage
    tags: list[str] = field(default_factory=list)  # kept up to date while the rules run, so a later rule sees what an earlier one gave

    @staticmethod
    def of(raw: bytes, tags: tuple[str, ...] = ()) -> "Subject":
        return Subject(raw, parse_message(raw), list(tags))

    def body(self) -> str:
        text = self.parsed.text_body or (html_to_text(self.parsed.html_body) if self.parsed.html_body else "")
        return text[:MAXIMUM_BODY_CHARACTERS]


def condition_holds(condition: Condition, subject: Subject) -> bool:
    field_name, operator, value = condition.field, condition.operator, condition.value
    parsed = subject.parsed
    if field_name in ("from", "to", "cc"):
        addresses = {"from": parsed.from_addresses, "to": parsed.to_addresses, "cc": parsed.cc_addresses}[field_name]
        return _any_holds(operator, tuple(text for address in addresses for text in _address_texts(address)), value) if addresses else operator.startswith("not_")
    if field_name == "subject":
        return _any_holds(operator, (parsed.subject,), value)
    if field_name == "body":
        return _any_holds(operator, (subject.body(),), value)
    if field_name == "header":
        values = header_values(subject.raw, condition.name)
        return _any_holds(operator, values, value) if values else operator.startswith("not_")
    if field_name == "size":
        kilobytes = int(value) * 1024
        return len(subject.raw) > kilobytes if operator == "greater_than" else len(subject.raw) < kilobytes
    if field_name == "attachment":
        has = any(not attachment.inline for attachment in parsed.attachments)
        return has == (value == "yes")
    if field_name == "tag":
        has = any(tag.casefold() == " ".join(value.split()).casefold() for tag in subject.tags)
        return has if operator == "is" else not has
    return False


def rule_matches(rule: Rule, subject: Subject) -> bool:
    if not rule.conditions:
        return True  # a rule for an account alone: all the mail of that account
    results = (condition_holds(condition, subject) for condition in rule.conditions)
    return all(results) if rule.match == "all" else any(results)


def applies_to(rule: Rule, account_id: str) -> bool:
    return rule.enabled and (not rule.accounts or account_id in rule.accounts)


@dataclass
class RuleReport:
    examined: int = 0
    matched: int = 0
    actions: int = 0
    failed: list[str] = field(default_factory=list)
    placed: dict[str, MessageRef] = field(default_factory=dict)  # store id before the rules -> where the message is after them


def _folder_for(mailbox: Mailbox, path: str) -> tuple[str, ...]:
    """The folder named in a rule; made when it does not exist yet."""
    try:
        return mailbox.folder(path)
    except ChronoMailError:
        folder = parse_folder(path)
        mailbox.ensure_folder(folder)
        return folder


def execute_action(mailbox: Mailbox, reference: MessageRef, action: Action) -> MessageRef:
    """One action on one message. Returns where the message is afterwards."""
    if action.type == "move_to":
        target = _folder_for(mailbox, action.value)
        return reference if target == reference.folder_path else mailbox.move(reference, target)
    if action.type == "delete":
        mailbox.delete(reference, permanent=False)  # to Trash: never for good
        try:
            trash = mailbox.role_folder(FolderRole.TRASH)
        except StorageError:
            return reference
        return MessageRef(reference.account_id, trash, reference.store_id) if trash != reference.folder_path else reference
    if action.type == "mark_junk":
        junk = mailbox.role_folder(FolderRole.JUNK)
        return reference if junk == reference.folder_path else mailbox.move(reference, junk)
    if action.type in ("add_tag", "remove_tag"):
        name = " ".join(action.value.split())
        current = mailbox.tags_of(reference.store_id)
        kept = tuple(tag for tag in current if tag.casefold() != name.casefold())
        mailbox.set_tags(reference, (*kept, name) if action.type == "add_tag" else kept)
        if action.type == "add_tag":
            give_colours(mailbox.engine, (name,))  # a tag a rule makes is listed and shown like the others
        return reference
    flags = set(mailbox.current_flags(reference))
    change = {"mark_read": (MessageFlag.SEEN, True), "mark_unread": (MessageFlag.SEEN, False), "flag": (MessageFlag.FLAGGED, True), "unflag": (MessageFlag.FLAGGED, False)}.get(action.type)
    if change is not None:
        if change[1]:
            flags.add(change[0])
        else:
            flags.discard(change[0])
        mailbox.set_flags(reference, frozenset(flags))
    return reference


def _to_junk(mailbox: Mailbox, action: Action) -> bool:
    """Does this action put the message in the Junk folder? A folder that does not exist yet is never the Junk folder (and is not made here)."""
    if action.type == "mark_junk":
        return True
    if action.type != "move_to":
        return False
    try:
        return mailbox.folder(action.value) == mailbox.role_folder(FolderRole.JUNK)
    except ChronoMailError:
        return False


def apply_rules(
    mailbox: Mailbox, rules: tuple[Rule, ...], references: list[MessageRef], report: RuleReport | None = None, out_of_junk: bool = False,
) -> RuleReport:
    """Run the rules (in order) on these messages. The first rule that says stop ends the rules for that message.
    A failure with one message or one action is reported and the rest goes on. out_of_junk: the person just took these messages out of
    Junk (Not junk): a rule's action that would put them back in the Junk folder is skipped, the person's choice wins (D-238)."""
    outcome = report if report is not None else RuleReport()
    account_id = mailbox.account_id
    active = tuple(rule for rule in rules if applies_to(rule, account_id))
    if not active:
        return outcome
    for original in references:
        outcome.examined += 1
        try:
            subject = Subject.of(mailbox.store.read(original, hint=mailbox.hint(original.store_id)), mailbox.tags_of(original.store_id))
        except ChronoMailError as error:
            outcome.failed.append(f"A message could not be read for the rules: {error}")
            continue
        reference, matched = original, False
        for rule in active:
            if not rule_matches(rule, subject):
                continue
            matched = True
            stop = False
            for action in rule.actions:
                if action.type == "stop":
                    stop = True
                    break
                if out_of_junk and _to_junk(mailbox, action):
                    continue
                try:
                    reference = execute_action(mailbox, reference, action)
                    outcome.actions += 1
                    if action.type in ("add_tag", "remove_tag"):
                        subject.tags[:] = mailbox.tags_of(reference.store_id)
                except ChronoMailError as error:
                    outcome.failed.append(f"Rule '{rule.name}': {action.type} failed: {error}")
            if stop:
                break
        outcome.matched += 1 if matched else 0
        outcome.placed[original.store_id] = reference
    return outcome
