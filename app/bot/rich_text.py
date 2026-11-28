"""Convert AI Markdown to explicit Telegram entities; never interpret raw HTML."""

from dataclasses import dataclass
from urllib.parse import urlsplit

from aiogram.types import MessageEntity
from markdown_it import MarkdownIt
from markdown_it.token import Token

from app.localization import split_text

PARSER = MarkdownIt("commonmark", {"html": False}).enable("strikethrough")
INLINE = {"strong": "bold", "em": "italic", "s": "strikethrough"}


def size(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


@dataclass(frozen=True)
class FormattedPart:
    text: str
    entities: list[MessageEntity]


class _Renderer:
    def __init__(self) -> None:
        self.text = ""
        self.position = 0
        self.entities: list[MessageEntity] = []
        self.opened: list[MessageEntity | None] = []
        self.lists: list[int | None] = []

    def append(self, text: str) -> None:
        self.text += text
        self.position += size(text)

    def newline(self, count: int = 1) -> None:
        if self.text:
            existing = len(self.text) - len(self.text.rstrip("\n"))
            self.append("\n" * max(0, count - existing))

    def open(self, kind: str | None, *, url: str | None = None) -> None:
        self.opened.append(
            MessageEntity(type=kind, offset=self.position, length=0, url=url) if kind else None
        )

    def close(self) -> None:
        entity = self.opened.pop()
        if entity is None:
            return
        length = self.position - entity.offset
        if length:
            self.entities.append(entity.model_copy(update={"length": length}))

    def code(self, text: str, *, block: bool = False, language: str = "") -> None:
        if text:
            self.entities.append(
                MessageEntity(
                    type="pre" if block else "code",
                    offset=self.position,
                    length=size(text),
                    language=language or None,
                )
            )
            self.append(text)

    def render(self, tokens: list[Token]) -> None:
        for token in tokens:
            kind = token.type
            prefix, _, suffix = kind.rpartition("_")
            if prefix in INLINE and suffix in {"open", "close"}:
                if suffix == "open":
                    self.open(INLINE[prefix])
                else:
                    self.close()
            elif kind == "inline":
                self.render(token.children or [])
            elif kind in {"text", "html_inline", "html_block", "image"}:
                self.append(token.content)
            elif kind in {"softbreak", "hardbreak"}:
                self.append("\n")
            elif kind == "code_inline":
                self.code(token.content)
            elif kind == "link_open":
                url = str(token.attrGet("href") or "")
                # Invalid destinations remain readable text, without an active link.
                try:
                    target = urlsplit(url)
                    host = target.hostname or ""
                    safe = (
                        target.scheme in {"http", "https"}
                        and bool(host)
                        and not any(char.isspace() or char in "%<>[]" for char in host)
                    )
                    _ = target.port  # Validate malformed port values without changing the URL.
                except ValueError:
                    safe = False
                self.open("text_link" if safe else None, url=url if safe else None)
            elif kind == "link_close":
                self.close()
            elif kind == "heading_open":
                self.newline(2)
                self.open("bold")
            elif kind == "heading_close":
                self.close()
                self.newline(2)
            elif kind == "paragraph_close":
                self.newline(1 if self.lists else 2)
            elif kind in {"bullet_list_open", "ordered_list_open"}:
                self.newline()
                self.lists.append(
                    int(token.attrGet("start") or 1) if kind == "ordered_list_open" else None
                )
            elif kind == "list_item_open":
                self.newline()
                number = self.lists[-1]
                self.append(
                    "  " * (len(self.lists) - 1) + (f"{number}. " if number is not None else "• ")
                )
                if number is not None:
                    self.lists[-1] = number + 1
            elif kind in {"bullet_list_close", "ordered_list_close"}:
                self.lists.pop()
                self.newline(1 if self.lists else 2)
            elif kind == "blockquote_open":
                self.newline()
                self.append("› ")
            elif kind in {"blockquote_close", "hr"}:
                self.newline(2)
            elif kind in {"fence", "code_block"}:
                self.newline()
                language = token.info.split()[0] if token.info.strip() else ""
                self.code(token.content, block=True, language=language)
                self.newline(2)


def _valid_entities(entities: list[MessageEntity]) -> list[MessageEntity]:
    # Telegram forbids formatting/links overlapping code. Split surrounding styles
    # around code spans rather than sending invalid nested entities.
    code = [
        (item.offset, item.offset + item.length)
        for item in entities
        if item.type in {"code", "pre"}
    ]
    output: list[MessageEntity] = []
    seen: set[tuple[str, int, int, str | None, str | None]] = set()
    for entity in entities:
        ranges = [(entity.offset, entity.offset + entity.length)]
        if entity.type not in {"code", "pre"}:
            for start, end in code:
                ranges = [
                    piece
                    for left, right in ranges
                    for piece in ((left, min(right, start)), (max(left, end), right))
                    if piece[0] < piece[1]
                ]
        for start, end in ranges:
            key = (entity.type, start, end, entity.url, entity.language)
            if key not in seen:
                seen.add(key)
                output.append(entity.model_copy(update={"offset": start, "length": end - start}))
    return sorted(output, key=lambda item: (item.offset, -item.length))


def format_reply(content: str, *, units: int = 4000) -> list[FormattedPart]:
    renderer = _Renderer()
    renderer.render(PARSER.parse(content))
    text = renderer.text.rstrip("\n") or content
    entities = _valid_entities(renderer.entities)
    parts = []
    offset = 0
    for part in split_text(text, units=units):
        end = offset + size(part)
        clipped = []
        encoded = part.encode("utf-16-le")
        for entity in entities:
            start = max(entity.offset, offset) - offset
            stop = min(entity.offset + entity.length, end) - offset
            if start >= stop:
                continue
            span = encoded[start * 2 : stop * 2].decode("utf-16-le")
            # Telegram entity spans exclude trailing whitespace; preserve the text.
            length = size(span.rstrip())
            if length:
                clipped.append(entity.model_copy(update={"offset": start, "length": length}))
        parts.append(FormattedPart(part, clipped))
        offset = end
    return parts
