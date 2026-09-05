"""doc-view: markdown -> a navigable article.

The invariant that matters most here is that this transform *loses nothing and
changes nothing*. Everything else is layout.
"""
import re

from clara.docview import article_html, outline, parse_markdown, to_document
from clara.structure import CODE, HEADING, LIST_ITEM, PARAGRAPH, QUOTE

SAMPLE = """# Benefits

You may be eligible.

## How to apply

1. Fill in form A1.
2. Send it before 30 June 2026.

- Bring your passport
- Bring proof of address

> You will get a decision in 20 days.

```python
x = 1
```

The end.
"""


def test_parses_every_block_type():
    kinds = [b.type for b in parse_markdown(SAMPLE)]
    assert HEADING in kinds and PARAGRAPH in kinds
    assert LIST_ITEM in kinds and QUOTE in kinds and CODE in kinds


def test_headings_keep_their_level():
    heads = [b for b in parse_markdown(SAMPLE) if b.type == HEADING]
    assert [(h.level, h.text) for h in heads] == [(1, "Benefits"), (2, "How to apply")]


def test_ordered_and_unordered_lists_do_not_merge():
    html = article_html(parse_markdown(SAMPLE))
    assert "<ol>" in html and "<ul>" in html
    # the ordered run must close before the bulleted one opens
    assert html.index("</ol>") < html.index("<ul>")


def test_code_is_preserved_byte_for_byte():
    src = "Text\n\n```python\ndef f():\n    return  '  a  '\n```\n"
    code = [b for b in parse_markdown(src) if b.type == CODE]
    assert len(code) == 1
    assert code[0].text == "def f():\n    return  '  a  '"
    assert code[0].info == "python"


def test_code_block_is_labelled_and_reachable_by_keyboard():
    html = article_html(parse_markdown("```python\nx = 1\n```\n"))
    assert "<figcaption>Code (python)</figcaption>" in html
    # SC 1.4.10 lets code keep a scroll container, but it has to be focusable
    assert '<pre tabindex="0">' in html


def test_tilde_fence_and_unclosed_fence():
    blocks = parse_markdown("~~~\na ``` b\n~~~\n")
    assert [b.type for b in blocks] == [CODE] and blocks[0].text == "a ``` b"
    unclosed = parse_markdown("```\nstill code\n")
    assert [b.type for b in unclosed] == [CODE] and unclosed[0].text == "still code"


def test_outline_ids_are_unique_and_anchors_resolve():
    html = article_html(parse_markdown("# A\n\n# A\n\ntext\n"))
    ids = re.findall(r'<h\d id="([^"]+)"', html)
    hrefs = re.findall(r'href="#([^"]+)"', html)
    assert ids == ["a", "a-2"]
    assert hrefs == ids          # every TOC link points at a heading that exists


def test_outline_handles_non_latin_headings():
    heads = outline(parse_markdown("# Пособие\n\n# Как подать\n"))
    assert [h["id"] for h in heads] == ["пособие", "как-подать"]


def test_heading_with_no_word_characters_still_gets_an_id():
    assert outline(parse_markdown("# ***\n"))[0]["id"] == "section"


def test_no_table_of_contents_for_a_single_heading():
    assert "clara-toc" not in article_html(parse_markdown("# Only\n\ntext\n"))
    assert "clara-toc" in article_html(parse_markdown("# One\n\n# Two\n"))


def test_headings_nest_under_the_title():
    html = article_html(parse_markdown("# Top\n\n## Sub\n"), title="Doc")
    assert html.count("<h1>") == 1                 # the title owns the only h1
    assert '<h2 id="top"' in html and '<h3 id="sub"' in html


def test_heading_level_is_capped_at_h6():
    html = article_html(parse_markdown("###### Deep\n\n###### Deep2\n"))
    assert "<h6" in html and "<h7" not in html


def test_heading_targets_are_focusable():
    # following an in-page link moves the virtual cursor but not always focus
    html = article_html(parse_markdown("# A\n\n# B\n"))
    assert html.count('tabindex="-1"') == 2


def test_nothing_is_dropped():
    words = set(re.findall(r"\w+", SAMPLE))
    rendered = set(re.findall(r"\w+", to_document(SAMPLE)["html"]))
    assert words - rendered == set()


def test_unknown_markdown_survives_as_text():
    html = article_html(parse_markdown("| a | b |\n| - | - |\n| 1 | 2 |\n"))
    for token in ("a", "b", "1", "2"):
        assert token in html


def test_inline_markup_becomes_real_elements():
    html = article_html(parse_markdown("**bold** and *it* and `code` and [x](https://e.com)\n"))
    assert "<strong>bold</strong>" in html
    assert "<em>it</em>" in html
    assert "<code>code</code>" in html
    assert '<a href="https://e.com">x</a>' in html


def test_asterisks_do_not_survive_as_literal_text():
    # screen readers drop these silently, so leaving them in is worse than useless
    assert "*" not in article_html(parse_markdown("**bold** text\n"))


def test_markdown_inside_a_code_span_is_not_re_parsed():
    html = article_html(parse_markdown("use `**not bold**` here\n"))
    assert "<code>**not bold**</code>" in html
    assert "<strong>" not in html


def test_images_render_with_their_alt_text():
    html = article_html(parse_markdown("![A red form](https://e.com/f.png)\n"))
    assert '<img src="https://e.com/f.png" alt="A red form">' in html


def test_badge_pattern_image_inside_a_link():
    html = article_html(parse_markdown("[![CI](https://e.com/b.svg)](https://e.com/run)\n"))
    assert '<a href="https://e.com/run"><img src="https://e.com/b.svg" alt="CI"></a>' in html


def test_relative_links_are_kept():
    assert '<a href="LICENSE">' in article_html(parse_markdown("[L](LICENSE)\n"))
    assert '<a href="#top">' in article_html(parse_markdown("[T](#top)\n"))


def test_dangerous_urls_never_become_links():
    for bad in ("javascript:alert(1)", "data:text/html,x", "vbscript:x",
                "java\tscript:alert(1)", "JaVaScRiPt:alert(1)", "&#106;avascript:x"):
        html = article_html(parse_markdown(f"[click]({bad})\n"))
        assert "<a " not in html and "href" not in html, bad
        assert "click" in html, bad          # the text is kept, only the link is not made


def test_dangerous_image_sources_never_become_images():
    html = article_html(parse_markdown("![alt](javascript:alert(1))\n"))
    assert "<img" not in html and "alt" in html


def test_html_in_the_source_is_escaped_not_executed():
    html = article_html(parse_markdown("<script>alert(1)</script>\n"))
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_quotes_in_a_heading_do_not_break_the_id_attribute():
    html = article_html(parse_markdown('# He said "no"\n\n# Second\n'))
    assert 'id="he-said-no"' in html


def test_the_article_contains_no_live_region():
    # a document is static by definition; a live region here would be a bug
    html = to_document(SAMPLE, title="T")["html"]
    for attr in ("aria-live", "role=\"alert\"", "role=\"status\"", "aria-busy"):
        assert attr not in html


def test_empty_input_is_an_empty_article_not_a_crash():
    doc = to_document("")
    assert doc["blocks"] == [] and doc["outline"] == []
    assert doc["html"].startswith("<article") and doc["html"].endswith("</article>")


def test_toc_label_is_translatable():
    html = article_html(parse_markdown("# А\n\n# Б\n"), toc_label="Содержание")
    assert 'aria-label="Содержание"' in html and "<h2>Содержание</h2>" in html


def test_crlf_input():
    assert [b.type for b in parse_markdown("# A\r\n\r\ntext\r\n")] == [HEADING, PARAGRAPH]


def test_export_kind_document():
    from clara.export import document_html

    page = document_html(title="Notice", kind="document", text=SAMPLE, lang="ru")
    assert page.count("<h1>") == 1 and '<html lang="ru">' in page
    assert '<nav class="clara-toc"' in page
    assert "@media print" in page          # a document has to be able to leave the screen


def test_code_caption_is_translatable():
    # a hardcoded English "Code" is mispronounced by a Russian screen reader
    html = article_html(parse_markdown("```python\nx = 1\n```\n"), code_label="Код")
    assert "<figcaption>Код (python)</figcaption>" in html
    plain = article_html(parse_markdown("```\nx = 1\n```\n"), code_label="Код")
    assert "<figcaption>Код</figcaption>" in plain


def test_document_endpoint_round_trip():
    from fastapi.testclient import TestClient

    from api.main import app

    r = TestClient(app).post("/document", json={
        "text": "# Пособие\n\nтекст\n\n## Сроки\n\n```py\nx=1\n```\n",
        "toc_label": "Содержание", "code_label": "Код",
    })
    assert r.status_code == 200
    d = r.json()
    assert [h["id"] for h in d["outline"]] == ["пособие", "сроки"]
    assert 'aria-label="Содержание"' in d["html"]
    assert "<figcaption>Код (py)</figcaption>" in d["html"]
    assert [b["type"] for b in d["blocks"]][:2] == ["heading", "paragraph"]


# --- the proxy's document mode ------------------------------------------------

def test_proxy_document_model_is_recognised():
    from clara.proxy import parse_model

    assert parse_model("clara-document") == ("document", None)
    assert parse_model("clara-doc") == ("document", None)
    assert parse_model("clara-plain") == ("plain", None)


def test_proxy_document_mode_changes_not_one_word():
    from clara.llm.base import MockProvider
    from clara.proxy import proxy_chat

    src = "# Заголовок\n\nВы должны подать до 30 июня 2026 года.\n\n## Второй\n\nтекст"
    res = proxy_chat([{"role": "user", "content": src}], model="clara-document",
                     provider=MockProvider(), options={"lang": "ru"})
    assert res.content == res.original          # byte-for-byte, no rewrite
    assert res.rewritten is False
    assert res.level == "document"
    assert [h["id"] for h in res.document["outline"]] == ["заголовок", "второй"]
    assert 'aria-label="Содержание"' in res.document["html"]


def test_proxy_document_mode_makes_only_one_model_call():
    from clara.llm.base import MockProvider
    from clara.proxy import proxy_chat

    class Counting(MockProvider):
        calls = 0

        def chat(self, *a, **k):
            type(self).calls += 1
            return super().chat(*a, **k)

        def complete(self, *a, **k):
            type(self).calls += 1
            return super().complete(*a, **k)

    p = Counting()
    proxy_chat([{"role": "user", "content": "# A\n\ntext"}], model="clara-document", provider=p)
    assert Counting.calls == 1                  # no simplify pass


def test_proxy_response_marks_that_nothing_was_rewritten():
    from clara.llm.base import MockProvider
    from clara.proxy import completion_response, models_response, proxy_chat

    res = proxy_chat([{"role": "user", "content": "# A\n\ntext\n\n# B"}],
                     model="clara-document", provider=MockProvider())
    body = completion_response(res, "clara-document")
    assert body["clara"]["rewritten"] is False
    assert "document" in body["clara"]
    assert body["choices"][0]["message"]["content"] == res.original
    assert "clara-document" in [m["id"] for m in models_response()["data"]]


def test_a_normal_proxy_answer_still_reports_that_it_was_rewritten():
    from clara.llm.base import MockProvider
    from clara.proxy import completion_response, proxy_chat

    body = completion_response(proxy_chat([{"role": "user", "content": "hello"}],
                                          model="clara-plain", provider=MockProvider()))
    assert body["clara"]["rewritten"] is True
    assert "document" not in body["clara"]
