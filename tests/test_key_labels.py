# ruff: noqa: F811
"""The name a service's message gives a key is kept, and a key in the same place is left out (S-2795)."""

import pytest

from tests.test_done_tab import api  # noqa: F401
from tests.test_secrets_kept import fact, run

NAME = "Harbor-Alpha-Release"
GONE = "in the message"


def noted(api, value, *, mail, rest=" Test"):
    _, store, cfg = api
    says = f"The API key {value}{rest} expires on December 26, 2026."
    _, kept = run(store, cfg, [fact(says, mail.strip().splitlines()[-1])], mail=mail, summary=says)
    assert kept["ops"][0]["status"] == "applied", kept["ops"][0]["reason"]
    return kept["ops"][0]["op"]["text"], kept["summary"]


@pytest.mark.parametrize(
    "mail",
    [
        f'Your API key "{NAME} Test" expires on December 26, 2026.',
        f"Your API key named “{NAME} Test” expires on December 26, 2026.",
        f"Subject: {NAME} Test expires soon\n\nOne of your keys expires on December 26, 2026.",
    ],
)
def test_the_name_the_message_gives_a_key_is_kept_in_the_fact_and_the_summary(api, mail):
    text, summary = noted(api, NAME, mail=mail)
    assert NAME in text and NAME in summary and GONE not in text + summary


@pytest.mark.parametrize(
    ("value", "mail"),
    [
        ("hb7-Kq29xZ-44TTw", 'Your API key "hb7-Kq29xZ-44TTw" expires on December 26, 2026.'),
        (
            "hb7-Kq29xZ-44TTw",
            "Subject: hb7-Kq29xZ-44TTw expires soon\n\nOne of your keys expires on December 26, 2026.",
        ),
        ("Correct-Horse-Battery", "Your new API key is below.\n\nCorrect-Horse-Battery expires on December 26, 2026."),
        ("Correct-Horse-Battery", "Your API key is Correct-Horse-Battery and it expires on December 26, 2026."),
    ],
)
def test_a_key_in_the_same_place_is_still_left_out(api, value, mail):
    text, summary = noted(api, value, mail=mail, rest="")
    assert value not in text + summary and GONE in text


def test_a_password_written_as_plain_words_is_never_taken_for_a_name(api):
    _, store, cfg = api
    mail = 'The password "Correct-Horse-Battery" ends on December 26, 2026.'
    says = "The password Correct-Horse-Battery ends on December 26, 2026."
    _, kept = run(store, cfg, [fact(says, mail)], mail=mail, summary=says)
    assert "Correct-Horse-Battery" not in kept["ops"][0]["op"]["text"] + kept["summary"]
