"""Explicit, local-only filtering rules for experimental personal sources."""

import re
from typing import Literal

from pydantic import Field, field_validator, model_validator

from app.models import Model


class ChatRule(Model):
    chat_id: str = Field(pattern=r"^-?[0-9]{1,20}$")
    topic: Literal["study", "work", "leisure", "competitions", "other"]
    direction: Literal["incoming", "outgoing", "all"] = "incoming"
    match_all: bool = Field(default=False, strict=True)
    include: list[str] = Field(default_factory=list, max_length=20)
    exclude: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("include", "exclude")
    @classmethod
    def valid_terms(cls, values):
        cleaned = [value.strip() for value in values]
        if any(
            not value or len(value) > 80 or re.search(r"[\x00-\x1f\x7f]", value)
            for value in cleaned
        ):
            raise ValueError("Keywords must be non-empty single-line text, at most 80 characters")
        if len({value.casefold() for value in cleaned}) != len(cleaned):
            raise ValueError("Duplicate keywords")
        return cleaned

    @model_validator(mode="after")
    def explicit_matching(self):
        if self.match_all == bool(self.include):
            raise ValueError("Choose matching keywords or explicitly allow all text")
        return self


class PersonalChatRule(ChatRule):
    review_unmatched: bool = Field(default=False, strict=True)
    max_age_hours: int = Field(default=24, strict=True, ge=1, le=168)


class Rules(Model):
    rules: list[ChatRule] = Field(max_length=30)

    @model_validator(mode="after")
    def unique_chats(self):
        if len({rule.chat_id for rule in self.rules}) != len(self.rules):
            raise ValueError("Each chat can have only one rule")
        return self


class PersonalRules(Rules):
    rules: list[PersonalChatRule] = Field(max_length=30)


def matches(rule, text, outgoing):
    direction = rule["direction"]
    if direction != "all" and (type(outgoing) is not bool or outgoing != (direction == "outgoing")):
        return False
    if len(text) > 10000:
        return False
    value = text.casefold()
    if any(term.casefold() in value for term in rule["exclude"]):
        return False
    visible = text[:2000].casefold()
    return not rule["include"] or any(term.casefold() in visible for term in rule["include"])
