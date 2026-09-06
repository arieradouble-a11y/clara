"""Delivery policy: where it is safe to change the screen.

The two invariants that matter are lossless concatenation and independence from
arrival timing. Everything else is about not cutting through a construct.
"""
import pytest

from clara.delivery import BLOCK, COMPLETE, POLICIES, RAW, SENTENCE, Delivery, plan

SAMPLE = """# Пособие по уходу

Вы можете получить выплату. Заявление подаётся один раз.

## Как подать

1. Заполните форму А1.
2. Отправьте до 30 июня 2026 года.

```python
x = 1

y = 2
```

Готово."""


@pytest.mark.parametrize("policy", POLICIES)
def test_delivery_never_changes_the_text(policy):
    assert "".join(plan(SAMPLE, policy)) == SAMPLE


@pytest.mark.parametrize("policy", [SENTENCE, BLOCK, COMPLETE])
@pytest.mark.parametrize("arrival", [1, 3, 7, 64, 10_000])
def test_chunking_does_not_depend_on_how_the_text_arrived(policy, arrival):
    # network jitter must not change what the reader sees
    assert plan(SAMPLE, policy, arrival) == plan(SAMPLE, policy, 8)


def test_raw_mirrors_arrival_which_is_the_whole_problem_with_it():
    assert plan("abcdefgh", RAW, 2) == ["ab", "cd", "ef", "gh"]
    assert plan("abcdefgh", RAW, 4) == ["abcd", "efgh"]


def test_complete_commits_exactly_once():
    chunks = plan(SAMPLE, COMPLETE)
    assert chunks == [SAMPLE]


def test_block_commits_whole_paragraphs():
    chunks = plan("One two.\n\nThree four.\n\nFive.", BLOCK)
    assert chunks == ["One two.\n\n", "Three four.\n\n", "Five."]


def test_sentence_commits_at_sentence_ends():
    chunks = plan("One. Two! Three?", SENTENCE)
    assert chunks == ["One.", " Two!", " Three?"]


def test_sentence_does_not_cut_inside_a_number_or_a_domain():
    for text in ("Pay 1.5 million now. Done.", "See example.com today. Done."):
        chunks = plan(text, SENTENCE)
        assert len(chunks) == 2, chunks
        assert chunks[0].endswith("now.") or chunks[0].endswith("today.")


def test_sentence_does_not_split_on_initials():
    chunks = plan("Автор — А. С. Пушкин. Дальше текст.", SENTENCE)
    assert chunks[0] == "Автор — А. С. Пушкин."


def test_sentence_keeps_a_closing_quote_with_its_sentence():
    assert plan('Он сказал «да». Потом ушёл.', SENTENCE)[0] == 'Он сказал «да».'


def test_never_cuts_inside_a_code_block():
    # the blank line inside the fence is not a paragraph break
    text = "Intro.\n\n```py\na = 1\n\nb = 2\n```\n\nEnd."
    for policy in (SENTENCE, BLOCK):
        for chunk in plan(text, policy):
            assert chunk.count("```") % 2 == 0, (policy, chunk)


def test_an_unclosed_code_block_is_held_back_entirely():
    d = Delivery(BLOCK)
    assert d.feed("Intro.\n\n") == ["Intro.\n\n"]
    assert d.feed("```py\na = 1\n\nb = 2\n") == []     # fence still open
    assert d.close() == "```py\na = 1\n\nb = 2\n"


def test_never_cuts_inside_bold_or_a_link():
    d = Delivery(SENTENCE)
    assert d.feed("Pay **before 30 June. ") == []        # ** still open
    assert d.feed("2026**. Next.") == ["Pay **before 30 June. 2026**."]
    d2 = Delivery(SENTENCE)
    assert d2.feed("See [the form. ") == []              # bracket still open
    assert d2.feed("here](https://e.com). Next.") == ["See [the form. here](https://e.com)."]


def test_never_cuts_inside_an_inline_code_span():
    d = Delivery(SENTENCE)
    assert d.feed("Run `a. b") == []
    assert d.feed("` now. Next.") == ["Run `a. b` now."]


def test_a_list_is_committed_whole_not_item_by_item():
    # a list that gains items is a list that changed under the reader
    text = "Steps:\n\n1. Fill in form A1.\n2. Send it.\n3. Wait.\n\nDone."
    for chunk in plan(text, SENTENCE):
        assert not chunk.strip().startswith("2."), chunk
    assert plan(text, SENTENCE) == ["Steps:\n\n", "1. Fill in form A1.\n2. Send it.\n3. Wait.\n\n", "Done."]


def test_a_heading_is_not_split_mid_line():
    assert plan("## A. B. C.\n\nBody.", SENTENCE) == ["## A. B. C.\n\n", "Body."]


def test_commit_count_is_the_number_of_times_the_screen_moves():
    assert len(plan(SAMPLE, COMPLETE)) == 1
    assert len(plan(SAMPLE, BLOCK)) < len(plan(SAMPLE, SENTENCE))
    assert len(plan(SAMPLE, SENTENCE)) < len(plan(SAMPLE, RAW, 8))


def test_unknown_policy_is_rejected_loudly():
    with pytest.raises(ValueError, match="unknown delivery policy"):
        Delivery("fast")


def test_empty_input():
    for policy in POLICIES:
        assert plan("", policy) == []


# --- "Stop updating" ----------------------------------------------------------

def test_freeze_holds_the_screen_still_without_stopping_generation():
    d = Delivery(BLOCK)
    assert d.feed("One.\n\n") == ["One.\n\n"]
    d.freeze()
    assert d.feed("Two.\n\nThree.\n\n") == []    # screen still, text still arriving
    assert d.frozen is True
    assert d.pending == "Two.\n\nThree.\n\n"


def test_thaw_releases_what_arrived_while_frozen():
    d = Delivery(BLOCK)
    d.freeze()
    d.feed("One.\n\nTwo.\n\ntail")
    assert d.thaw() == ["One.\n\n", "Two.\n\n"]
    assert d.frozen is False
    assert d.close() == "tail"


def test_close_releases_a_frozen_stream():
    # a frozen screen that never shows the answer is the worse failure
    d = Delivery(SENTENCE)
    d.freeze()
    d.feed("One. Two.")
    assert d.close() == "One. Two."
    assert d.frozen is False


# --- the profile and the proxy ------------------------------------------------

def test_profile_carries_delivery_and_rejects_nonsense():
    from clara.profile import proxy_options, validate_profile

    assert validate_profile({"a11y_profile": "0.1", "delivery": "block"}) == []
    assert validate_profile({"a11y_profile": "0.1", "delivery": "fast"}) == [
        "'delivery' must be one of: block, complete, raw, sentence"
    ]
    assert proxy_options({"a11y_profile": "0.1", "delivery": "sentence"})["delivery"] == "sentence"
    # absent means no preference, never off
    assert "delivery" not in proxy_options({"a11y_profile": "0.1"})


def test_proxy_defaults_to_complete_so_nothing_regresses():
    from clara.llm.base import MockProvider
    from clara.proxy import completion_response, proxy_chat

    res = proxy_chat([{"role": "user", "content": "hi"}], provider=MockProvider())
    assert res.delivery == COMPLETE
    assert completion_response(res)["clara"]["delivery"] == COMPLETE


def test_proxy_rejects_an_unknown_policy_rather_than_guessing():
    from clara.llm.base import MockProvider
    from clara.proxy import proxy_chat

    with pytest.raises(ValueError, match="unknown delivery policy"):
        proxy_chat([{"role": "user", "content": "hi"}], provider=MockProvider(),
                   options={"delivery": "turbo"})


def _stream_content(res, model=""):
    """The content deltas of an emulated SSE stream, in order."""
    import json

    from clara.proxy import stream_events

    out = []
    for ev in stream_events(res, model):
        if ev.strip() == "data: [DONE]":
            continue
        delta = json.loads(ev[len("data: "):])["choices"][0]["delta"]
        if delta.get("content"):
            out.append(delta["content"])
    return out


@pytest.mark.parametrize("policy", POLICIES)
def test_the_stream_is_framed_by_the_policy_and_loses_nothing(policy):
    from clara.llm.base import MockProvider
    from clara.proxy import proxy_chat

    answer = ("# Benefits\n\nYou may be eligible. Apply once.\n\n"
              "1. Fill in form A1.\n2. Send it before 30 June 2026.\n\n"
              "```python\nx = 1\n```\n\nDone.")
    res = proxy_chat([{"role": "user", "content": answer}], model="clara-document",
                     provider=MockProvider(response=answer), options={"delivery": policy})
    units = _stream_content(res)
    assert "".join(units) == res.content
    if policy in (COMPLETE, RAW):
        # `raw` has no token arrival left to mirror, so it honestly collapses to
        # one frame rather than slicing text it already holds into fake tokens.
        assert units == [res.content]
    elif policy == BLOCK:
        assert units == [
            "# Benefits\n\n",
            "You may be eligible. Apply once.\n\n",
            "1. Fill in form A1.\n2. Send it before 30 June 2026.\n\n",   # the list, whole
            "```python\nx = 1\n```\n\n",                                  # the code, whole
            "Done.",
        ]
    else:
        assert len(units) > len(plan(res.content, BLOCK, len(res.content)))


def test_an_open_fence_swallows_the_end_of_the_buffer_too():
    """Regression: the unclosed-fence span used to end at len(buffer).

    That made the blank line legal as a cut at the exact end of one packet and
    illegal once the next packet landed — identical text, two different splits.
    """
    text = "````\n\n["
    assert plan(text, BLOCK, 1) == plan(text, BLOCK, 99) == [text]


def test_fuzz_lossless_and_arrival_independent():
    """The two invariants, against text built to hit every guard at random."""
    import random

    pieces = ["word ", "Ещё. ", "**bold** ", "`code` ", "[x](https://e.com) ",
              "\n\n", "\n", "# H\n", "- item\n", "1. item\n", "> q\n",
              "```py\nx = 1\n\ny = 2\n```\n", "А. С. Пушкин. ", "1.5 million. ",
              "«да». ", "unclosed **bold ", "half [link](", "```open\nno end\n"]
    rng = random.Random(20260906)
    for _ in range(400):
        text = "".join(rng.choice(pieces) for _ in range(rng.randint(1, 25)))
        for policy in (SENTENCE, BLOCK, COMPLETE):
            base = plan(text, policy, 8)
            assert "".join(base) == text, (policy, text)
            for arrival in (1, 5, 97, 10_000):
                assert plan(text, policy, arrival) == base, (policy, arrival, text)


def test_freezing_loses_nothing():
    d = Delivery(SENTENCE)
    out = list(d.feed("One. "))
    d.freeze()
    out += d.feed("Two. Three. ")
    out += d.thaw()
    out += d.feed("Four.")
    out.append(d.close())
    assert "".join(out) == "One. Two. Three. Four."
