"""In mail from someone else, "I" is the sender: the project they say they run is not the person's (S-1288 part 4)."""

from __future__ import annotations

from engine.ops import ProjectAddOp, ProjectRoleIn
from engine.whose_i import says_i, senders_own

WORDS = ["I", "me", "my", "I'm"]


def project(quote: str, roles: bool = True) -> ProjectAddOp:
    return ProjectAddOp.model_validate(
        {
            "op": "project.add",
            "name": "Harbor Notes",
            "evidence": {"quote": quote},
            "roles": [ProjectRoleIn(person="me", role="run").model_dump()] if roles else [],
        }
    )


def test_a_project_the_sender_says_they_run_is_theirs_when_the_mail_is_from_someone_else():
    ops = [project("I'm running Harbor Notes this autumn")]
    assert senders_own(ops, from_other=True, first_person_words=WORDS) == [0]


def test_the_persons_own_note_is_not_touched():
    ops = [project("I'm running Harbor Notes this autumn")]
    assert senders_own(ops, from_other=False, first_person_words=WORDS) == []


def test_a_project_named_without_a_first_person_word_is_left_alone():
    ops = [project("The Harbor Notes plan opens in March", roles=False)]
    assert senders_own(ops, from_other=True, first_person_words=WORDS) == []


def test_a_first_person_word_inside_quoted_words_is_not_the_senders_claim():
    assert not says_i('The board wrote "I will run it" in the minutes', WORDS)
    assert says_i("Please let me know about Harbor Notes", WORDS)
