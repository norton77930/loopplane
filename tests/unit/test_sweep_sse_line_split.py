"""``parse_frame`` splits an SSE frame on ``\\n`` only: U+2028, U+2029 and U+0085
are not SSE line terminators, so an event whose text contains one must come back
intact rather than being cut (and dropped) while the cursor advances.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest

httpx = pytest.importorskip("httpx")

from loopplane.cli.remote import (  # noqa: E402
    RemoteClient,
    RemoteEndpoint,
    lines_from_text,
    parse_frame,
)
from loopplane.events import serialize_event  # noqa: E402
from loopplane.events.envelope import (  # noqa: E402
    AssistantOutputIncrementEvent,
    AssistantOutputIncrementPayload,
)

_T = datetime(2026, 1, 1, tzinfo=UTC)


def _text_event(text: str) -> AssistantOutputIncrementEvent:
    return AssistantOutputIncrementEvent(
        session_id="s1",
        sequence=4,
        occurred_at=_T,
        payload=AssistantOutputIncrementPayload(text=text, turn_index=0),
    )


@pytest.mark.parametrize("separator", ["\u2028", "\u2029", "\u0085"])
def test_parse_frame_keeps_an_event_whose_text_has_a_unicode_line_separator(
    separator: str,
) -> None:
    text = f"before{separator}after"
    event = _text_event(text)
    wire = serialize_event(event)
    assert separator in wire  # the serializer emits it raw: the frame must survive
    sequence, parsed = parse_frame(f"id: 4\ndata: {wire}")
    assert sequence == 4
    assert isinstance(parsed, AssistantOutputIncrementEvent)
    assert parsed.payload.text == text


def test_parse_frame_still_handles_crlf_line_endings() -> None:
    wire = serialize_event(_text_event("hi"))
    sequence, parsed = parse_frame(f"id: 4\r\ndata: {wire}\r\n")
    assert sequence == 4
    assert isinstance(parsed, AssistantOutputIncrementEvent)
    assert parsed.payload.text == "hi"


# --- the live stream: frames are assembled from the wire text, split on "\n" only ----


class _Chunks(httpx.AsyncByteStream):
    """A response body delivered as exactly these network chunks."""

    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk


async def _streamed(chunks: list[bytes]) -> list[tuple[int | None, object]]:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            stream=_Chunks(chunks),
            headers={"content-type": "text/event-stream"},
        )

    endpoint = RemoteEndpoint(base_url="http://server.invalid", token="t")
    async with RemoteClient(endpoint, transport=httpx.MockTransport(handler)) as client:
        return [item async for item in client.stream("s1", None)]


def _frame_bytes(event: AssistantOutputIncrementEvent, eol: str = "\n") -> bytes:
    wire = serialize_event(event)
    return f"id: {event.sequence}{eol}data: {wire}{eol}{eol}".encode()


@pytest.mark.anyio
@pytest.mark.parametrize("separator", ["\u2028", "\u2029", "\u0085"])
async def test_stream_keeps_a_unicode_line_separator_inside_a_data_payload(
    separator: str,
) -> None:
    text = f"before{separator}after"
    (item,) = await _streamed([_frame_bytes(_text_event(text))])
    sequence, event = item
    assert sequence == 4
    assert isinstance(event, AssistantOutputIncrementEvent)
    assert event.payload.text == text


@pytest.mark.anyio
async def test_stream_joins_a_frame_boundary_split_across_chunks() -> None:
    first, second = _frame_bytes(_text_event("one")), _frame_bytes(_text_event("two"))
    wire = first + second
    cut = len(first) - 1  # between the two newlines of the first frame's blank line
    items = await _streamed([wire[:cut], wire[cut:]])
    assert [e.payload.text for _, e in items] == ["one", "two"]  # type: ignore[union-attr]


@pytest.mark.anyio
async def test_stream_does_not_corrupt_a_multibyte_character_split_across_chunks() -> (
    None
):
    text = "na\u00efve \u2028 \u65e5\u672c\u8a9e \U0001f600"
    wire = _frame_bytes(_text_event(text))
    for cut in range(1, len(wire)):  # every possible chunk boundary
        items = await _streamed([wire[:cut], wire[cut:]])
        assert [e.payload.text for _, e in items] == [text]  # type: ignore[union-attr]


@pytest.mark.anyio
async def test_stream_accepts_crlf_line_endings() -> None:
    items = await _streamed([_frame_bytes(_text_event("hi"), eol="\r\n")])
    assert [(s, e.payload.text) for s, e in items] == [(4, "hi")]  # type: ignore[union-attr]


@pytest.mark.anyio
async def test_stream_handles_a_trailing_frame_without_a_final_blank_line() -> None:
    wire = _frame_bytes(_text_event("tail")).rstrip(b"\n")
    items = await _streamed([wire])
    assert [e.payload.text for _, e in items] == ["tail"]  # type: ignore[union-attr]


@pytest.mark.anyio
async def test_lines_from_text_splits_on_newline_only_across_chunks() -> None:
    async def chunks() -> AsyncIterator[str]:
        for chunk in ("a\u2028b\r", "\nc\u0085", "d\n\ne", "f\r"):
            yield chunk

    assert [line async for line in lines_from_text(chunks())] == [
        "a\u2028b",
        "c\u0085d",
        "",
        "ef",
    ]
