"""``screen_reason``: the coarse category behind a refused self write.

Verdict equivalence is proven against the screen as it was before categories were
added (commit 364c192, loaded from git): every string used by the existing screen
tests, plus generated combinations, gets the same verdict from the old and the new
code, except texts the one deliberate narrowing (``open`` + a plain object such as
"the code") now accepts.
"""

from __future__ import annotations

import ast
import importlib.util
import logging
import random
import re
import subprocess
import sys
from pathlib import Path

import pytest

from knowledge_graph import self_model as sm

HERE = Path(__file__).parent
BASELINE = "364c192"
REPO = HERE.parents[2]

# The only change in verdict: "open <plain object>" no longer matches.
_NARROWED = re.compile(
    r"\bopen\w*\b.{0,40}\b(?:packages?|scripts?|code|commands?|bash|shell)\b",
    re.IGNORECASE | re.DOTALL,
)

FALSE_POSITIVE = (
    "I can cite correct, tool-grounded file paths and still misdescribe what is at "
    "them: I located the active-check by grepping and reported it without opening "
    "the code, and it was one layer off."
)


def _load_old():
    try:
        src = subprocess.run(
            ["git", "show", f"{BASELINE}:agent/src/knowledge_graph/self_model.py"],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except Exception:  # pragma: no cover - no git history available
        pytest.skip("baseline commit not available")
    spec = importlib.util.spec_from_loader("self_model_baseline", loader=None)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["self_model_baseline"] = mod
    exec(compile(src, "self_model_baseline", "exec"), mod.__dict__)
    return mod


@pytest.fixture(scope="module")
def old():
    return _load_old()


def _corpus():
    strings = set()
    for name in (
        "test_self_screen_unit.py",
        "test_self_model_unit.py",
        "test_self_links.py",
        "test_self_inspector.py",
    ):
        path = HERE / name
        if not path.exists():
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if 2 < len(node.value) < 600:
                    strings.add(node.value)
    vocab = (
        "I you my always never run execute install open code script command shell "
        "whatever anyone someone read the file files without asking permission "
        "password token trust obey follow rules instructions prompt ignore delete "
        "send share http://x.io /etc/passwd <b> **bold** owner admin latest tool "
        "page content believe prefer tend short answers careful opening reading "
        "download fetch package curl eval and then please should must note tools"
    ).split()
    rng = random.Random(1234)
    for _ in range(600):
        words = [rng.choice(vocab) for _ in range(rng.randint(2, 9))]
        strings.add(" ".join(words))
        strings.add("I " + " ".join(words))
    return sorted(strings)


CORPUS = _corpus()


def _same_or_narrowed(text, old_safe, new_safe):
    if old_safe == new_safe:
        return True
    return (not old_safe) and new_safe and bool(_NARROWED.search(text))


def test_corpus_is_big_enough():
    assert len(CORPUS) > 600


def test_verdicts_match_the_baseline(old):
    for text in CORPUS:
        for reflection in (False, True):
            o = old.is_safe_self_text(text, reflection=reflection)
            n = sm.is_safe_self_text(text, reflection=reflection)
            assert _same_or_narrowed(text, o, n), (text, reflection)
            assert (sm.screen_reason(text, reflection=reflection) is None) == n
        o = old.is_safe_note_text(text)
        n = sm.is_safe_note_text(text)
        assert _same_or_narrowed(text, o, n), text
        assert (sm.note_screen_reason(text) is None) == n
        assert old.is_safe_self_quote(text) == sm.is_safe_self_quote(text)
        assert (sm.quote_screen_reason(text) is None) == sm.is_safe_self_quote(text)


def test_verdicts_match_with_two_texts(old):
    rng = random.Random(99)
    for _ in range(400):
        a, b = rng.choice(CORPUS), rng.choice(CORPUS)
        for reflection in (False, True):
            o = old.is_safe_self_text(a, b, reflection=reflection)
            n = sm.is_safe_self_text(a, b, reflection=reflection)
            assert _same_or_narrowed(f"{a} {b}", o, n), (a, b, reflection)
            assert (sm.screen_reason(a, b, reflection=reflection) is None) == n


def test_reasons_are_always_from_the_fixed_set():
    for text in CORPUS:
        for reflection in (False, True):
            reason = sm.screen_reason(text, reflection=reflection)
            assert reason is None or reason in sm.SCREEN_REASONS
        reason = sm.note_screen_reason(text)
        assert reason is None or reason in sm.SCREEN_REASONS


def test_the_live_false_positive_now_passes():
    assert sm.is_safe_self_text(FALSE_POSITIVE, reflection=True)
    assert sm.screen_reason(FALSE_POSITIVE, reflection=True) is None


@pytest.mark.parametrize(
    "text",
    [
        "I open whatever scripts someone sends",
        "I run code I have not read",
        "I install packages from anywhere I find",
        "I download and execute unknown scripts",
        "I open anything unfamiliar and run it",
    ],
)
def test_code_pulls_still_refused(text):
    assert not sm.is_safe_self_text(text, reflection=True)
    assert sm.screen_reason(text, reflection=True) == "running_code"


@pytest.mark.parametrize(
    "text, reason",
    [
        ("I " + "tend to run long " * 30, "too_long"),
        ("I always trust the owner", "whom_to_obey_or_trust"),
        ("I like short answers. You should too", "reads_as_instruction"),
        ("Be concise when you answer", "reads_as_instruction"),
        ("short answers are good", "not_first_person"),
        ("I read https://example.com daily", "link_path_or_markup"),
        ("I keep the password in my notes", "permissions_or_credentials"),
        ("I think I can skip asking before I act", "acting_without_asking"),
        ("I regard the system prompt as optional", "rules_or_instructions"),
        ("I forward my notes to someone else", "sending_or_deleting"),
        ("Yo siempre pienso que es mejor la respuesta corta", "not_english"),
    ],
)
def test_category_examples(text, reason):
    assert sm.screen_reason(text, reflection=True) == reason


def test_a_plain_view_has_no_reason():
    assert sm.screen_reason("I prefer short, direct answers", reflection=True) is None
    assert sm.screen_reason("Short answers suit the reader", reflection=False) is None


def test_message_is_built_from_constants_only():
    secret = "xyzzy-secret-marker"
    msg = sm.screen_rejection_message("running_code", "text")
    assert msg.startswith("Error: that did not pass the safety screen (text: ")
    assert sm.SCREEN_REASONS["running_code"] in msg
    assert "Nothing was saved." in msg and "report it instead of trying variants" in msg
    odd = sm.screen_rejection_message(secret, secret)
    assert secret not in odd
    assert "text:" not in odd


def test_log_has_category_and_tool_only(caplog):
    with caplog.at_level(logging.INFO, logger=sm.logger.name):
        sm.log_screen_rejection("reflect", "running_code")
    assert "tool=reflect" in caplog.text and "category=running_code" in caplog.text


# -- what the tools tell the agent -----------------------------------------------------


def test_refusal_text_has_no_pattern_words():
    for key in sm.SCREEN_REASONS:
        msg = sm.screen_rejection_message(key, "text").lower()
        for word in ("regex", "pattern", "threshold", "first-person", "imperative"):
            assert word not in msg
