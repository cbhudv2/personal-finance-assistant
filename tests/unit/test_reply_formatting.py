import pytest

from app.bot.rich_text import format_reply, size


def span(part, entity):
    encoded = part.text.encode("utf-16-le")
    return encoded[entity.offset * 2 : (entity.offset + entity.length) * 2].decode("utf-16-le")


def test_headings_bold_italic_lists_and_amounts_render_as_telegram_text():
    (part,) = format_reply(
        "## Monthly summary\n\nAvailable: **€800.00**\n\n- Food: *€30.00*\n- Other: €20.00"
    )
    assert part.text == "Monthly summary\n\nAvailable: €800.00\n\n• Food: €30.00\n• Other: €20.00"
    assert [(entity.type, span(part, entity)) for entity in part.entities] == [
        ("bold", "Monthly summary"),
        ("bold", "€800.00"),
        ("italic", "€30.00"),
    ]


def test_entity_offsets_count_emoji_as_two_utf16_units():
    (part,) = format_reply("😀 **Ušteđevina €1.00**")
    (entity,) = part.entities
    assert entity.offset == 3 and span(part, entity) == "Ušteđevina €1.00"


def test_nested_heading_styles_are_deduplicated():
    (part,) = format_reply("## **Summary**")
    assert part.text == "Summary" and len(part.entities) == 1
    assert part.entities[0].type == "bold"


def test_long_bold_reply_splits_entities_without_losing_unicode_or_money():
    text = ("😀 €800.00 " * 500).rstrip()
    parts = format_reply("**" + text + "**", units=37)
    assert "".join(part.text for part in parts) == text
    for part in parts:
        assert size(part.text) <= 37
        assert len(part.entities) == 1
        assert part.entities[0].offset == 0
        assert part.entities[0].length == size(part.text.rstrip())


def test_code_is_literal_and_excluded_from_surrounding_emphasis():
    (part,) = format_reply("**Total `price_1 < 2` due**")
    assert part.text == "Total price_1 < 2 due"
    code = next(entity for entity in part.entities if entity.type == "code")
    assert span(part, code) == "price_1 < 2"
    assert all(
        entity.type == "code"
        or entity.offset + entity.length <= code.offset
        or entity.offset >= code.offset + code.length
        for entity in part.entities
    )


def test_fenced_code_is_split_safely_and_keeps_literal_markdown():
    text = "**€800** <tag> " * 50
    parts = format_reply("```text\n" + text + "\n```", units=61)
    assert "".join(part.text for part in parts) == text
    assert all(
        entity.type == "pre" and entity.language == "text"
        for part in parts
        for entity in part.entities
    )
    assert all(
        entity.offset + entity.length <= size(part.text)
        for part in parts
        for entity in part.entities
    )


def test_numbered_lists_keep_start_and_nested_bullets():
    (part,) = format_reply("3. First\n4. Second\n   - Nested")
    assert part.text == "3. First\n4. Second\n  • Nested"


def test_safe_links_and_nested_bold_use_explicit_entities():
    (part,) = format_reply("[**Docs**](https://example.com/?a=1&b=2)")
    assert part.text == "Docs"
    assert {entity.type for entity in part.entities} == {"bold", "text_link"}
    assert (
        next(entity for entity in part.entities if entity.type == "text_link").url
        == "https://example.com/?a=1&b=2"
    )


@pytest.mark.parametrize(
    "source", ["[link](javascript:alert(1))", "[link](tg://user?id=1)", "[link](http://[)"]
)
def test_unsupported_or_malformed_links_do_not_become_active_entities(source):
    parts = format_reply(source)
    assert parts and all(entity.type != "text_link" for part in parts for entity in part.entities)


def test_raw_html_and_unmatched_markers_are_plain_text():
    source = "<b>€800</b> & <script> **unclosed"
    (part,) = format_reply(source)
    assert part.text == source and not part.entities
