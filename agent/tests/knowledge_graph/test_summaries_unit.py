from knowledge_graph.summaries import adds_information, clean_summary


def test_rephrasings_collapse_to_the_fullest_wording():
    text = ("The user built realtypad.ai.\n"
            "The user built realtypad.ai, an AI-first real estate deal research platform.\n"
            "The user's cat is Biscuit.")
    out = clean_summary(text)
    assert "AI-first" in out and "Biscuit" in out and "built realtypad.ai.\n" not in out
    assert out.count("realtypad.ai") == 1


def test_distinct_lines_and_single_lines_are_left_alone():
    text = "Likes tabs over spaces.\nPrefers Postgres to MySQL."
    assert clean_summary(text) == text
    assert clean_summary("One line.") == "One line."
    assert clean_summary("") == ""


def test_adds_information():
    assert not adds_information("The user is building Sparky now.", "The user is building Sparky.")
    assert adds_information("The user is building Sparky.", "It runs on Postgres with pgvector.")


import pytest

CHANGED = [
    ("The user has 3 dogs.", "The user has 4 dogs."),
    ("The user is allergic to peanuts.", "The user is not allergic to peanuts."),
    ("The user lives in Berlin.", "The user no longer lives in Berlin."),
    ("The meeting is on Monday at 5pm.", "The meeting is on Tuesday at 5pm."),
    ("The budget is 500 dollars.", "The budget is 5000 dollars."),
    ("The vendor is Acme.", "The vendor is Beta."),
    ("The user likes it.", "The user doesn't like it."),
]


@pytest.mark.parametrize("old,new", CHANGED)
def test_a_changed_fact_is_information_and_both_lines_survive(old, new):
    assert adds_information(old, new) and adds_information(new, old)
    text = f"{old}\n{new}"
    assert clean_summary(text) == text


def test_identical_and_subset_lines_are_still_repeats():
    assert not adds_information("The user has 3 dogs.", "The user has 3 dogs.")
    assert not adds_information("The user has 3 dogs and a cat.", "The user has 3 dogs.")
