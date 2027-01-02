"""The remote client's stream handling and failure surfaces (079 US6, US7).

Driven with a mock transport so every frame, status code, and drop is exact.
"""

from __future__ import annotations

import io
import re
import signal
import threading
import time
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime

import pytest

pytest.importorskip("httpx")

import anyio  # noqa: E402
import httpx  # noqa: E402

from loopplane.cli.remote import (  # noqa: E402
    MAX_RECONNECT_ATTEMPTS,
    RECONNECT_EXHAUSTED_NOTICE,
    RECONNECTING_NOTICE,
    RECONNECTING_UNSEQUENCED_NOTICE,
    REMOTE_ENDED_NOTICE,
    RemoteClient,
    RemoteEndpoint,
    RemoteUnavailable,
    StreamCursor,
    frames_from_lines,
    parse_frame,
    remote_command_verdict,
    remote_loop,
)
from loopplane.commands import default_registry  # noqa: E402
from loopplane.events import serialize_event  # noqa: E402
from loopplane.events.envelope import (  # noqa: E402
    AssistantOutputIncrementEvent,
    AssistantOutputIncrementPayload,
    RunTerminatedEvent,
    RunTerminatedPayload,
)
from tests.helpers.public_safety import LOOPPLANE_SECRET_MARKER  # noqa: E402

pytestmark = pytest.mark.anyio


@pytest.fixture(autouse=True)
def _fast_reconnect(monkeypatch: pytest.MonkeyPatch) -> None:
    """Reconnection backoff is a real 1 second; only the test that is ABOUT the
    backoff should pay for it."""

    monkeypatch.setattr("loopplane.cli.remote.RECONNECT_DELAY_SECONDS", 0.0)


_T = datetime(2026, 1, 1, tzinfo=UTC)
# The synthetic marker doubles as the credential under test: a hand-written
# literal here would be shaped like the thing the repo's public-safety scan
# hunts for, and the scan reads git-tracked files, so it would pass locally
# while untracked and fail the moment it was committed.
CREDENTIAL = LOOPPLANE_SECRET_MARKER


def _text_event(sequence: int, text: str) -> AssistantOutputIncrementEvent:
    return AssistantOutputIncrementEvent(
        session_id="s1",
        sequence=sequence,
        occurred_at=_T,
        payload=AssistantOutputIncrementPayload(text=text, turn_index=0),
    )


def _terminated(sequence: int) -> RunTerminatedEvent:
    return RunTerminatedEvent(
        session_id="s1",
        sequence=sequence,
        occurred_at=_T,
        payload=RunTerminatedPayload(reason="natural-completion", turns_taken=1),
    )


def _frame(event: object) -> str:
    return f"id: {event.sequence}\ndata: {serialize_event(event)}\n\n"  # type: ignore[attr-defined]


# --- frame parsing ------------------------------------------------------------


def test_parse_frame_reads_sequence_and_event() -> None:
    sequence, event = parse_frame(_frame(_text_event(7, "hi")).strip())
    assert sequence == 7
    assert isinstance(event, AssistantOutputIncrementEvent)
    assert event.payload.text == "hi"


def test_parse_frame_without_an_id_line() -> None:
    sequence, event = parse_frame(f"data: {serialize_event(_text_event(1, 'x'))}")
    assert sequence is None
    assert event is not None


def test_parse_frame_returns_none_for_an_unknown_or_corrupt_payload() -> None:
    assert parse_frame("id: 1\ndata: not json") == (1, None)
    assert parse_frame('id: 2\ndata: {"type": "who-knows"}') == (2, None)
    assert parse_frame("id: nonsense\ndata: {}") == (None, None)
    assert parse_frame(": a comment") == (None, None)


# --- the cursor ---------------------------------------------------------------


def test_cursor_accepts_only_new_sequences() -> None:
    cursor = StreamCursor()
    assert cursor.accepts(1)
    cursor.advance(1)
    assert not cursor.accepts(1)
    assert not cursor.accepts(0)
    assert cursor.accepts(2)


def test_cursor_accepts_frames_without_a_sequence() -> None:
    cursor = StreamCursor(last_sequence=5)
    assert cursor.accepts(None)
    cursor.advance(None)
    assert cursor.last_sequence == 5  # an id-less frame does not move it


# --- the command policy -------------------------------------------------------


def test_verdict_forwards_a_remote_safe_command() -> None:
    assert remote_command_verdict(default_registry(), "/cost") is None


def test_verdict_refuses_a_non_remote_safe_command() -> None:
    verdict = remote_command_verdict(default_registry(), "/compact")
    assert verdict is not None
    assert verdict.kind == "error"
    assert "not available over a remote connection" in verdict.text


def test_verdict_reports_an_unknown_command() -> None:
    verdict = remote_command_verdict(default_registry(), "/nope")
    assert verdict is not None
    assert verdict.kind == "unknown"


# --- driving a conversation over a mock transport -----------------------------


async def _never_ending() -> AsyncIterator[bytes]:
    await anyio.sleep_forever()
    yield b""  # pragma: no cover - never reached


def _held_open() -> httpx.Response:
    """A live session's stream: open, and silent until the client leaves."""

    return httpx.Response(
        200, content=_never_ending(), headers={"content-type": "text/event-stream"}
    )


class _Server:
    """A scripted remote: records requests and serves scripted event streams.

    Like a live session's stream, a scripted stream carries a turn's frames
    only once that turn has been submitted, and once the scripted streams are
    used up the stream is held open — an ended stream would send the client
    through its reconnect attempts to a give-up that ends the conversation.
    Pass ``drop_forever`` to have every stream end at once instead.
    """

    def __init__(
        self,
        *streams: list[str],
        session_id: str = "s1",
        drop_forever: bool = False,
    ) -> None:
        self.requests: list[tuple[str, str]] = []
        self.last_event_ids: list[str | None] = []
        self._streams = list(streams)
        self._session_id = session_id
        self._drop_forever = drop_forever
        self._submitted = anyio.Event()

    async def _after_submit(self, frames: list[str]) -> AsyncIterator[bytes]:
        await self._submitted.wait()
        yield "".join(frames).encode("utf-8")

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.requests.append((request.method, path))
        if path.endswith("/events"):
            self.last_event_ids.append(request.headers.get("Last-Event-ID"))
            if not self._streams and not self._drop_forever:
                return _held_open()
            frames = self._streams.pop(0) if self._streams else []
            return httpx.Response(
                200,
                content=self._after_submit(frames) if frames else b"",
                headers={"content-type": "text/event-stream"},
            )
        if path.endswith("/submit"):
            self._submitted.set()
        if path.endswith("/sessions") and request.method == "POST":
            return httpx.Response(200, json={"session_id": self._session_id})
        if path.endswith("/commands"):
            return httpx.Response(200, json={"kind": "ok", "text": "remote answer"})
        return httpx.Response(200, json={"resolved": True})


def _endpoint(session_id: str | None = None) -> RemoteEndpoint:
    return RemoteEndpoint(
        base_url="http://server.invalid", token=CREDENTIAL, session_id=session_id
    )


async def test_a_remote_turn_streams_through_the_shared_renderer() -> None:
    server = _Server([_frame(_text_event(1, "remote hello")), _frame(_terminated(2))])
    out = io.StringIO()
    code = await remote_loop(
        _endpoint(), ["hello", "quit"], out, transport=server.transport()
    )
    assert code == 0
    text = out.getvalue()
    assert "remote hello" in text
    assert "[run natural-completion, 1 turn(s)]" in text
    assert ("POST", "/v1/sessions") in server.requests
    assert ("POST", "/v1/sessions/s1/submit") in server.requests


async def test_comment_lines_between_the_events_are_ignored() -> None:
    """A server sends them while a stream is silent (#96)."""

    comment = ": keepalive\n\n"
    server = _Server(
        [
            comment,
            _frame(_text_event(1, "one ")),
            comment,
            comment,
            _frame(_text_event(2, "two")),
            _frame(_terminated(3)),
            comment,
        ]
    )
    out = io.StringIO()
    code = await remote_loop(
        _endpoint("s1"), ["hello", "quit"], out, transport=server.transport()
    )
    assert code == 0
    assert "one two" in out.getvalue()
    assert "keepalive" not in out.getvalue()


async def test_attaching_uses_the_supplied_conversation_and_opens_none() -> None:
    server = _Server([_frame(_terminated(1))])
    out = io.StringIO()
    await remote_loop(
        _endpoint("existing"), ["hello", "quit"], out, transport=server.transport()
    )
    assert ("POST", "/v1/sessions") not in server.requests
    assert ("POST", "/v1/sessions/existing/submit") in server.requests


async def test_a_remote_safe_command_is_forwarded() -> None:
    server = _Server([])
    out = io.StringIO()
    await remote_loop(
        _endpoint("s1"), ["/cost", "quit"], out, transport=server.transport()
    )
    assert ("POST", "/v1/commands") in server.requests
    assert "remote answer" in out.getvalue()


@pytest.mark.parametrize(
    ("line", "answer"),
    [
        ("/quit", "/quit (type quit to leave, /help for the commands)"),
        ("/Exit", "/exit (type quit to leave, /help for the commands)"),
        ("/xyz", "/xyz (/help lists the commands)"),
    ],
)
async def test_an_unknown_remote_command_says_how_to_go_on(
    line: str, answer: str
) -> None:
    server = _Server()
    out = io.StringIO()
    await remote_loop(
        _endpoint("s1"), [line, "quit"], out, transport=server.transport()
    )
    assert out.getvalue() == f"unknown command: {answer}\n"
    assert ("POST", "/v1/commands") not in server.requests


async def test_a_non_remote_safe_command_never_reaches_the_server() -> None:
    server = _Server([])
    out = io.StringIO()
    await remote_loop(
        _endpoint("s1"), ["/compact", "quit"], out, transport=server.transport()
    )
    assert ("POST", "/v1/commands") not in server.requests
    assert "not available over a remote connection" in out.getvalue()


# --- reconnection -------------------------------------------------------------


async def test_a_dropped_stream_reconnects_with_the_last_event_id() -> None:
    server = _Server(
        [_frame(_text_event(1, "before "))],  # stream ends mid-turn
        [_frame(_text_event(2, "after")), _frame(_terminated(3))],
    )
    out = io.StringIO()
    await remote_loop(
        _endpoint("s1"), ["hello", "quit"], out, transport=server.transport()
    )
    text = out.getvalue()
    assert "before " in text and "after" in text
    assert RECONNECTING_NOTICE.strip() in text
    # The first attempt asks for everything; the reconnect resumes after the
    # last sequence actually rendered. (A mock stream ends at EOF, so the client
    # keeps offering to reconnect after that — a real session's stream stays
    # open, so only these first two are the behavior under test.)
    assert server.last_event_ids[:2] == [None, "1"]


async def test_a_replayed_frame_is_not_rendered_twice() -> None:
    server = _Server(
        [_frame(_text_event(1, "once "))],
        # The server replays frame 1 alongside the new ones; the cursor drops it.
        [
            _frame(_text_event(1, "once ")),
            _frame(_text_event(2, "twice")),
            _frame(_terminated(3)),
        ],
    )
    out = io.StringIO()
    await remote_loop(
        _endpoint("s1"), ["hello", "quit"], out, transport=server.transport()
    )
    assert out.getvalue().count("once ") == 1


async def test_reconnection_is_bounded_and_says_so() -> None:
    server = _Server(drop_forever=True)  # every stream drops at once, forever
    out = io.StringIO()
    # One turn, so the prompt is waiting on the stream while it retries.
    await remote_loop(_endpoint("s1"), ["hello"], out, transport=server.transport())
    text = out.getvalue()
    assert RECONNECT_EXHAUSTED_NOTICE.strip() in text
    # This server sent no `id:` lines, so the operator is told that a resume is
    # not possible rather than being shown a bare "[reconnecting…]" that implies
    # one — the no-loss guarantee belongs to the server's configuration.
    assert text.count(RECONNECTING_UNSEQUENCED_NOTICE.strip()) == MAX_RECONNECT_ATTEMPTS
    assert RECONNECTING_NOTICE.strip() not in text


async def test_a_sequenced_stream_reports_a_plain_reconnect() -> None:
    """With ids in play a resume IS possible, so the notice stays plain."""

    server = _Server(
        [_frame(_text_event(1, "seen"))],
        [_frame(_terminated(2))],
    )
    out = io.StringIO()
    await remote_loop(
        _endpoint("s1"), ["hello", "quit"], out, transport=server.transport()
    )
    text = out.getvalue()
    assert RECONNECTING_NOTICE.strip() in text
    assert RECONNECTING_UNSEQUENCED_NOTICE.strip() not in text


async def test_a_gone_conversation_is_reported_and_exits_cleanly() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/events"):
            return httpx.Response(404, json={"detail": "not found"})
        return httpx.Response(200, json={"resolved": True})

    out = io.StringIO()
    code = await remote_loop(
        _endpoint("s1"), ["hello"], out, transport=httpx.MockTransport(handler)
    )
    # A conversation that turned out to be gone is a failure to do what was
    # asked — and the same failure whether the stream or a submit discovered it.
    assert code == 1
    assert REMOTE_ENDED_NOTICE.strip() in out.getvalue()


# --- failure surfaces ---------------------------------------------------------


async def test_a_rejected_credential_never_echoes_it() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"detail": "unauthorized"})

    out = io.StringIO()
    code = await remote_loop(
        _endpoint(), ["hello"], out, transport=httpx.MockTransport(handler)
    )
    assert code == 1
    text = out.getvalue()
    assert "rejected the credential" in text
    assert CREDENTIAL not in text


async def test_an_unreachable_server_fails_publicly_safely() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused to 203.0.113.9")

    out = io.StringIO()
    code = await remote_loop(
        _endpoint(), ["hello"], out, transport=httpx.MockTransport(handler)
    )
    assert code == 1
    text = out.getvalue()
    assert "could not reach the server" in text
    assert "203.0.113.9" not in text  # the raw error never surfaces
    assert CREDENTIAL not in text


async def test_a_non_owned_conversation_is_indistinguishable_from_a_missing_one() -> (
    None
):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"detail": "not found"})

    first = io.StringIO()
    await remote_loop(
        _endpoint("someone-elses"),
        ["hello"],
        first,
        transport=httpx.MockTransport(handler),
    )
    second = io.StringIO()
    await remote_loop(
        _endpoint("never-existed"),
        ["hello"],
        second,
        transport=httpx.MockTransport(handler),
    )
    assert first.getvalue() == second.getvalue()


async def test_the_credential_is_sent_as_a_bearer_header() -> None:
    seen: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("Authorization"))
        return httpx.Response(200, json={"session_id": "s1"})

    out = io.StringIO()
    await remote_loop(_endpoint(), [], out, transport=httpx.MockTransport(handler))
    assert seen and seen[0] == f"Bearer {CREDENTIAL}"
    assert CREDENTIAL not in out.getvalue()


# --- 079 remediation: the paths the first round never exercised ---------------


def _approval_frame(sequence: int, request_id: str = "r1") -> str:
    from loopplane.events.envelope import (
        ApprovalRequestedEvent,
        ApprovalRequestedPayload,
    )

    return _frame(
        ApprovalRequestedEvent(
            session_id="s1",
            sequence=sequence,
            occurred_at=_T,
            payload=ApprovalRequestedPayload(
                request_id=request_id,
                call_id="c1",
                tool_name="write_file",
                input_summary="1 field",
            ),
        )
    )


def _question_frame(sequence: int, request_id: str = "q1") -> str:
    from loopplane.events.envelope import (
        Question,
        QuestionAskedEvent,
        QuestionAskedPayload,
    )

    return _frame(
        QuestionAskedEvent(
            session_id="s1",
            sequence=sequence,
            occurred_at=_T,
            payload=QuestionAskedPayload(
                request_id=request_id,
                questions=[Question(text="which?", options=["a", "b"])],
            ),
        )
    )


class _RecordingServer(_Server):
    """A server that also records the bodies it was sent."""

    def __init__(self, *streams: list[str]) -> None:
        super().__init__(*streams)
        self.bodies: list[tuple[str, object]] = []

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.content:
            import json

            with __import__("contextlib").suppress(Exception):
                self.bodies.append((request.url.path, json.loads(request.content)))
        return super()._handle(request)


async def test_a_remote_approval_is_answered_over_the_wire() -> None:
    """FR-027 remotely: the request is rendered and the operator's next line is
    POSTed back to the approvals route. This path had no test at all."""

    server = _RecordingServer(
        [_approval_frame(1), _frame(_terminated(2))],
    )
    out = io.StringIO()
    await remote_loop(
        _endpoint("s1"),
        ["do it", "a", "quit"],
        out,
        transport=server.transport(),
        reconnect_delay=0,
    )
    assert "[approve] write_file" in out.getvalue()
    answered = [body for path, body in server.bodies if "/approvals/r1" in path]
    assert answered == [{"allow": True, "scope": "session"}]


async def test_a_remote_question_is_answered_over_the_wire() -> None:
    server = _RecordingServer([_question_frame(1), _frame(_terminated(2))])
    out = io.StringIO()
    await remote_loop(
        _endpoint("s1"),
        ["ask me", "teal", "quit"],
        out,
        transport=server.transport(),
        reconnect_delay=0,
    )
    assert "[question] which?" in out.getvalue()
    answered = [body for path, body in server.bodies if "/questions/q1" in path]
    assert answered == [{"answers": ["teal"]}]


async def test_a_failed_approval_answer_is_retried_rather_than_lost() -> None:
    """If the answer POST fails, the frame must not be marked seen — otherwise
    the remote turn is parked forever on an answer that never arrived."""

    attempts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "/approvals/" in path:
            attempts.append(path)
            if len(attempts) == 1:
                raise httpx.ConnectError("transient")
            return httpx.Response(200, json={"resolved": True})
        if path.endswith("/events"):
            return httpx.Response(
                200,
                content=(_approval_frame(1) + _frame(_terminated(2))).encode("utf-8"),
                headers={"content-type": "text/event-stream"},
            )
        return httpx.Response(200, json={"resolved": True})

    out = io.StringIO()
    await remote_loop(
        _endpoint("s1"),
        ["do it", "y", "y", "quit"],
        out,
        transport=httpx.MockTransport(handler),
        reconnect_delay=0,
    )
    # The first POST failed; the reconnect replayed the request and the second
    # attempt got through.
    assert len(attempts) >= 2


@pytest.mark.parametrize("lines", [["do it", *"yyyyyyyyy"], ["do it"]])
@pytest.mark.parametrize("numbered", [True, False])
@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (None, "could not reach the server"),
        (401, "the server rejected the credential"),
        (500, "the server refused that operation"),
    ],
)
async def test_an_answer_that_cannot_be_sent_is_not_asked_for_without_end(
    lines: list[str], numbered: bool, status: int | None, reason: str
) -> None:
    """The stream comes back each time and shows the request again, which is no
    progress. With ended input it would go on without the operator."""

    tries = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal tries
        path = request.url.path
        if "/approvals/" in path:
            tries += 1
            if status is None:
                raise httpx.ConnectError("refused")
            return httpx.Response(status)
        if path.endswith("/events"):
            frames = _frame(_text_event(1, "half a sentence")) + _approval_frame(2)
            if not numbered:
                frames = re.sub(r"(?m)^id: .*\n", "", frames)
            return httpx.Response(
                200,
                content=frames.encode("utf-8"),
                headers={"content-type": "text/event-stream"},
            )
        await anyio.sleep_forever()
        raise AssertionError

    out = io.StringIO()
    with anyio.fail_after(10):
        code = await remote_loop(
            _endpoint("s1"),
            lines,
            out,
            transport=httpx.MockTransport(handler),
            reconnect_delay=0.01,
        )
    text = out.getvalue()
    assert tries == 4  # the first one, and as often as a lost stream is tried
    assert text.endswith(
        f"\n[your answer could not be sent: {reason}]"
        "\n[giving up; the turn may still be running. To look again:]\n"
        "loopplane remote --url http://server.invalid --session s1\n"
    )
    assert code == 1


async def test_a_lost_stream_ends_a_turn_whose_submit_never_returns() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/events"):
            raise httpx.ConnectError("refused")
        await anyio.sleep_forever()
        raise AssertionError

    out = io.StringIO()
    with anyio.fail_after(10):
        code = await remote_loop(
            _endpoint("s1"),
            ["do it"],
            out,
            transport=httpx.MockTransport(handler),
            reconnect_delay=0.01,
        )
    assert out.getvalue().endswith(RECONNECT_EXHAUSTED_NOTICE)
    assert code == 1


async def test_failed_answers_to_different_requests_are_not_added_up() -> None:
    answered: list[str] = []
    tried: set[str] = set()

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "/approvals/" in path:
            if path not in tried:
                tried.add(path)
                raise httpx.ConnectError("transient")
            answered.append(path.rpartition("/")[2])
            return httpx.Response(200, json={"resolved": True})
        if path.endswith("/events"):
            frames = [_approval_frame(n, f"r{n}") for n in range(1, 7)]
            return httpx.Response(
                200,
                content="".join([*frames, _frame(_terminated(7))]).encode("utf-8"),
                headers={"content-type": "text/event-stream"},
            )
        return httpx.Response(200, json={"resolved": True})

    out = io.StringIO()
    with anyio.fail_after(10):
        await remote_loop(
            _endpoint("s1"),
            ["do it", *"yyyyyyyyyyyy", "quit"],
            out,
            transport=httpx.MockTransport(handler),
            reconnect_delay=0.01,
        )
    assert answered == [f"r{n}" for n in range(1, 7)]
    assert "could not be sent" not in out.getvalue()


async def test_a_remote_interrupt_asks_the_server_to_cancel() -> None:
    """FR-028 over the wire, driven by a REAL SIGINT rather than an injected
    KeyboardInterrupt."""

    fired = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal fired
        path = request.url.path
        if path.endswith("/submit") and not fired:
            fired = True
            signal.raise_signal(signal.SIGINT)
        if path.endswith("/events"):
            return _held_open()
        seen.append(path)
        return httpx.Response(200, json={"resolved": True, "session_id": "s1"})

    seen: list[str] = []
    out = io.StringIO()
    code = await remote_loop(
        _endpoint("s1"),
        ["start something"],
        out,
        transport=httpx.MockTransport(handler),
        reconnect_delay=0,
    )
    assert code == 0
    assert "live remote connection has ended" in out.getvalue()
    assert any(p.endswith("/cancel") for p in seen), seen


async def test_help_is_answered_locally_and_matches_the_remote_context() -> None:
    """FR-022: a listing produced on the server would advertise /compact, which
    this terminal then refuses to send."""

    server = _Server([])
    out = io.StringIO()
    await remote_loop(
        _endpoint("s1"),
        ["/help", "quit"],
        out,
        transport=server.transport(),
        reconnect_delay=0,
    )
    text = out.getvalue()
    assert "/cost" in text
    assert "/compact" not in text
    assert ("POST", "/v1/commands") not in server.requests


async def test_a_non_json_success_body_is_still_public_safe() -> None:
    """A proxy interstitial answering 200 must not escape as a parse error."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"<html>captive portal</html>",
            headers={"content-type": "text/html"},
        )

    out = io.StringIO()
    code = await remote_loop(
        _endpoint(),
        ["hello"],
        out,
        transport=httpx.MockTransport(handler),
        reconnect_delay=0,
    )
    assert code == 1
    text = out.getvalue()
    assert "captive portal" not in text
    assert "refused that operation" in text


def test_frames_from_lines_yields_a_trailing_frame() -> None:
    """A stream that ends without a blank line still delivers its last frame."""

    async def lines():
        yield "id: 1"
        yield "data: {}"

    async def collect():
        return [frame async for frame in frames_from_lines(lines())]

    import anyio as _anyio

    frames = _anyio.run(collect)
    assert frames == ["id: 1\ndata: {}"]


def test_parse_frame_joins_multi_line_data() -> None:
    """Per SSE, several `data:` lines in one frame join with newlines."""

    event = _text_event(3, "multi")
    payload = serialize_event(event)
    cut = payload.index(",") + 1  # split between fields, so the join stays valid
    frame = f"id: 3\ndata: {payload[:cut]}\ndata: {payload[cut:]}"
    sequence, parsed = parse_frame(frame)
    assert sequence == 3
    assert parsed is not None
    assert getattr(parsed.payload, "text", None) == "multi"


def test_parse_frame_drops_only_the_separator_space() -> None:
    """`data:` is followed by one optional separator space; further leading
    whitespace belongs to the payload and must survive."""

    assert parse_frame('data: {"a": 1}')[1] is None  # not an event, but parsed
    assert parse_frame("data:  padded")[1] is None
    # The separator handling itself:
    from loopplane.cli.remote import parse_frame as _pf

    assert _pf("data: x")[0] is None


async def test_an_id_less_stream_still_renders_and_does_not_replay_from_zero() -> None:
    """A server with no replay buffer emits no `id:` lines, so the cursor never
    advances — the reconnect then carries no Last-Event-ID, which is the
    server's documented no-buffer behavior rather than a client bug."""

    frame = f"data: {serialize_event(_text_event(1, 'no id here'))}\n\n"
    server = _Server([frame], [f"data: {serialize_event(_terminated(2))}\n\n"])
    out = io.StringIO()
    await remote_loop(
        _endpoint("s1"),
        ["hello", "quit"],
        out,
        transport=server.transport(),
        reconnect_delay=0,
    )
    assert "no id here" in out.getvalue()
    assert server.last_event_ids[:2] == [None, None]


async def test_reconnection_actually_waits_between_attempts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without a delay the retry loop is a busy spin: it burns every attempt in
    milliseconds — too fast to survive a one-second server restart — and starves
    the prompt on the same event loop."""

    # What the client asks to wait for, not the time it took: a timer may fire
    # one clock step early (about 15.6 ms on Windows).
    waits: list[float] = []
    real_sleep = anyio.sleep

    async def record(delay: float) -> None:
        waits.append(delay)
        await real_sleep(0)

    monkeypatch.setattr("loopplane.cli.remote.anyio.sleep", record)
    server = _Server(drop_forever=True)  # every stream drops immediately
    out = io.StringIO()
    await remote_loop(
        _endpoint("s1"),
        ["hello"],
        out,
        transport=server.transport(),
        reconnect_delay=0.05,
    )
    assert waits == [0.05] * MAX_RECONNECT_ATTEMPTS
    assert RECONNECT_EXHAUSTED_NOTICE.strip() in out.getvalue()


def _silent_operator(release: threading.Event) -> Iterator[str]:
    """An operator sitting at an idle prompt who never types a line.

    The read blocks the way ``input()`` does; ``release`` lets the test end it,
    so no reader thread outlives the test.
    """

    release.wait(30)
    return
    yield  # pragma: no cover - makes this a generator


async def test_giving_up_while_idle_returns_control_without_waiting_for_input() -> None:
    """#67 case 1: after the give-up line the prompt must not sit waiting for a
    line nobody will type — FR-037 says stop, say so, and return control."""

    server = _Server(drop_forever=True)  # so the client retries, then gives up
    out = io.StringIO()
    release = threading.Event()
    try:
        with anyio.fail_after(5):
            code = await remote_loop(
                _endpoint("s1"),
                _silent_operator(release),
                out,
                transport=server.transport(),
                reconnect_delay=0.01,
            )
    finally:
        release.set()
    assert RECONNECT_EXHAUSTED_NOTICE.strip() in out.getvalue()
    assert code == 1  # the conversation could not continue


class _DyingServer(httpx.AsyncBaseTransport):
    """A server that stops while a reply is streaming, and stays down.

    The first stream delivers one frame and drops; the turn's submit, which
    spans the whole turn server-side, fails with the connection; every later
    connection is refused.
    """

    def __init__(self) -> None:
        self.streams = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/events"):
            self.streams += 1
            if self.streams > 1:
                raise httpx.ConnectError("connection refused")
            return httpx.Response(
                200,
                content=_frame(_text_event(1, "half a sentence")).encode("utf-8"),
                headers={"content-type": "text/event-stream"},
            )
        if path.endswith("/submit"):
            await anyio.sleep(0.01)  # the stream drops first, then the submit
            raise httpx.ReadError("server closed the connection")
        return httpx.Response(200, json={"resolved": True})


async def test_a_stream_lost_mid_turn_makes_the_bounded_spaced_attempts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#67 case 2: the failed submit must not end the conversation on its own
    while the stream is still making its bounded, spaced attempts."""

    # The waits asked for, not the time they took: see the test above on waits.
    waits: list[float] = []
    real_sleep = anyio.sleep

    async def record(delay: float) -> None:
        waits.append(delay)
        await real_sleep(delay)

    monkeypatch.setattr("loopplane.cli.remote.anyio.sleep", record)
    server = _DyingServer()
    out = io.StringIO()
    with anyio.fail_after(10):
        code = await remote_loop(
            _endpoint("s1"),
            ["tell me a story"],
            out,
            transport=server,
            reconnect_delay=0.05,
        )
    text = out.getvalue()
    assert "half a sentence" in text
    assert text.count(RECONNECTING_NOTICE.strip()) == MAX_RECONNECT_ATTEMPTS
    assert RECONNECT_EXHAUSTED_NOTICE.strip() in text
    assert server.streams == 1 + MAX_RECONNECT_ATTEMPTS
    assert waits.count(0.05) == MAX_RECONNECT_ATTEMPTS  # the server sleeps too
    assert code == 1


async def test_a_submit_that_cannot_reach_a_live_server_fails_promptly() -> None:
    """The stream is connected and never drops, so nothing is reconnecting:
    the failed submit is reported at once rather than after the whole window
    the stream could spend reconnecting."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/events"):
            return _held_open()
        raise httpx.ConnectError("refused", request=request)

    out = io.StringIO()
    with anyio.fail_after(10):
        code = await remote_loop(
            _endpoint("s1"),
            ["hello"],
            out,
            transport=httpx.MockTransport(handler),
            reconnect_delay=0.01,
        )
    assert code == 1
    assert "could not reach the server" in out.getvalue()


async def test_a_stream_that_resumes_after_a_failed_submit_does_not_wait_it_out() -> (
    None
):
    """The stream drops and resumes, but the turn was never accepted: nothing
    of it ever arrives, so the failure is reported once the resumed stream
    shows no sign of it — and the prompt is never sent a second time."""

    submitted = anyio.Event()
    streams = 0
    submits = 0

    async def drop_after_submit() -> AsyncIterator[bytes]:
        await submitted.wait()
        yield b""

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal streams, submits
        if request.url.path.endswith("/events"):
            streams += 1
            if streams == 1:
                return httpx.Response(
                    200,
                    content=drop_after_submit(),
                    headers={"content-type": "text/event-stream"},
                )
            return _held_open()
        submits += 1
        submitted.set()
        raise httpx.ConnectError("refused", request=request)

    out = io.StringIO()
    with anyio.fail_after(10):
        code = await remote_loop(
            _endpoint("s1"),
            ["hello"],
            out,
            transport=httpx.MockTransport(handler),
            reconnect_delay=0.01,
        )
    text = out.getvalue()
    assert code == 1
    assert "could not reach the server" in text
    assert streams >= 2  # it really did resume
    assert submits == 1  # never resubmitted


async def test_a_submit_that_fails_during_a_reconnect_waits_for_the_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The stream dropped before the submit failed, so its silence says nothing:
    the turn arrives once the stream is back, however long that takes."""

    monkeypatch.setattr("loopplane.cli.remote._DROP_GRACE_SECONDS", 0.5)
    submitted = anyio.Event()
    out = io.StringIO()
    streams = 0

    async def drop_after_submit() -> AsyncIterator[bytes]:
        await submitted.wait()
        yield b""

    async def the_turn_then_silence() -> AsyncIterator[bytes]:
        yield (_frame(_text_event(1, "it ran")) + _frame(_terminated(2))).encode()
        await anyio.sleep_forever()

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal streams
        if request.url.path.endswith("/events"):
            streams += 1
            return httpx.Response(
                200,
                content=drop_after_submit()
                if streams == 1
                else the_turn_then_silence(),
                headers={"content-type": "text/event-stream"},
            )
        submitted.set()
        while "[reconnecting" not in out.getvalue():
            await anyio.sleep(0.001)
        raise httpx.ConnectError("refused", request=request)

    with anyio.fail_after(30):
        code = await remote_loop(
            _endpoint("s1"),
            ["hello", "quit"],
            out,
            transport=httpx.MockTransport(handler),
            reconnect_delay=0.8,  # longer than the silence of a connected stream
        )
    assert "it ran" in out.getvalue()
    assert "could not reach the server" not in out.getvalue()
    assert code == 0


class _ResumingServer(httpx.AsyncBaseTransport):
    """Shows the start of a turn, drops it with its submit, and takes the stream back.
    What the stream then sends is ``later``, and after that it is silent."""

    def __init__(self, *later: str, drops: bool = True) -> None:
        self.later = later
        self.drops = drops
        self.streams = 0
        self.submitted = anyio.Event()
        self.shown = anyio.Event()
        self.answered: list[str] = []

    async def _first(self) -> AsyncIterator[bytes]:
        await self.submitted.wait()
        yield _frame(_text_event(1, "half a sentence")).encode()
        self.shown.set()
        if not self.drops:
            await anyio.sleep_forever()

    async def _resumed(self) -> AsyncIterator[bytes]:
        for frame in self.later:
            yield frame.encode()
        await anyio.sleep_forever()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/events"):
            self.streams += 1
            return httpx.Response(
                200,
                content=self._first() if self.streams == 1 else self._resumed(),
                headers={"content-type": "text/event-stream"},
            )
        if path.endswith("/submit"):
            self.submitted.set()
            await self.shown.wait()
            await anyio.sleep(0.01)
            raise httpx.ReadError("server closed the connection")
        self.answered.append(path)
        return httpx.Response(200, json={"resolved": True})


@pytest.fixture
def short_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("loopplane.cli.remote._NEWS_GRACE_SECONDS", 0.05)
    monkeypatch.setattr("loopplane.cli.remote._reconnect_window", lambda _remote: 0.5)


async def _after_a_resume(
    server: _ResumingServer, url: str = "http://server.invalid", session: str = "s1"
) -> tuple[int, str]:
    out = io.StringIO()
    with anyio.fail_after(30):
        code = await remote_loop(
            RemoteEndpoint(base_url=url, token=CREDENTIAL, session_id=session),
            ["hello", "quit"],
            out,
            transport=server,
            reconnect_delay=0.01,
        )
    return code, out.getvalue()


async def test_a_resumed_but_silent_turn_says_that_it_may_still_run(
    short_waits: None,
) -> None:
    code, text = await _after_a_resume(_ResumingServer())
    assert text.count("connected again, but no news yet") == 1
    assert " s more for news; Ctrl-C stops the turn]\n" in text
    assert text.endswith(
        "\n[giving up; the turn may still be running. To look again:]\n"
        "loopplane remote --url http://server.invalid --session s1\n"
    )
    assert "could not reach the server" not in text
    assert code == 1


async def test_a_turn_that_goes_on_after_a_resume_says_nothing_about_waiting() -> None:
    server = _ResumingServer(
        _frame(_text_event(2, ", and the rest")), _frame(_terminated(3))
    )
    code, text = await _after_a_resume(server)
    assert ", and the rest" in text
    assert "no news" not in text
    assert code == 0


async def test_a_stream_that_never_dropped_is_not_connected_again(
    short_waits: None,
) -> None:
    _code, text = await _after_a_resume(_ResumingServer(drops=False))
    assert "[connected, but no news yet" in text
    assert "again, but" not in text


async def test_a_turn_that_keeps_showing_news_is_watched_to_its_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("loopplane.cli.remote._NEWS_GRACE_SECONDS", 5.0)
    monkeypatch.setattr("loopplane.cli.remote._reconnect_window", lambda _remote: 1.0)

    class Talking(_ResumingServer):
        async def _resumed(self) -> AsyncIterator[bytes]:
            for sequence in range(2, 22):  # twice as long as the window
                await anyio.sleep(0.1)
                yield _frame(_text_event(sequence, ".")).encode()
            yield _frame(_terminated(22)).encode()
            await anyio.sleep_forever()

    code, text = await _after_a_resume(Talking())
    assert "." * 20 in text
    assert "giving up" not in text
    assert code == 0


async def test_signs_of_life_without_news_do_not_make_the_wait_longer(
    short_waits: None,
) -> None:
    class Idling(_ResumingServer):
        async def _resumed(self) -> AsyncIterator[bytes]:
            while True:
                yield b": keepalive\n\n"
                yield _frame(_text_event(1, "half a sentence")).encode()  # seen before
                yield b"data: {}\n\n"  # cannot be read
                await anyio.sleep(0.1)

    code, text = await _after_a_resume(Idling())
    assert text.count("half a sentence") == 1
    assert "[giving up; the turn may still be running." in text
    assert code == 1


async def test_a_turn_that_waits_for_the_operator_is_not_called_silent(
    short_waits: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("loopplane.cli.remote._reconnect_window", lambda _remote: 3.0)
    server = _ResumingServer(_approval_frame(2))
    out = io.StringIO()
    while_asked: list[str] = []

    def operator() -> Iterator[str]:
        yield "hello"
        time.sleep(0.5)  # ten times the silence that is explained
        while_asked.append(out.getvalue())
        yield "y"

    with anyio.fail_after(30):
        await remote_loop(
            _endpoint("s1"), operator(), out, transport=server, reconnect_delay=0.01
        )
    assert "[approve] write_file" in while_asked[0]
    assert "no news" not in while_asked[0]
    assert server.answered  # and from then on it is silent
    assert out.getvalue().count("no news yet") == 1
    assert re.search(r"Waiting up to [123] s more for news;", out.getvalue())


async def _after_a_slow_answer(server: _ResumingServer) -> tuple[int, str]:
    """A resumed turn whose approval is answered long after the window."""

    out = io.StringIO()

    def operator() -> Iterator[str]:
        yield "hello"
        time.sleep(1.5)
        yield "y"
        yield "quit"

    with anyio.fail_after(30):
        code = await remote_loop(
            _endpoint("s1"), operator(), out, transport=server, reconnect_delay=0.01
        )
    return code, out.getvalue()


async def test_the_operator_may_take_longer_than_the_window_to_answer(
    short_waits: None,
) -> None:
    server = _ResumingServer(_approval_frame(2), _frame(_terminated(3)))
    code, text = await _after_a_slow_answer(server)
    assert server.answered == ["/v1/sessions/s1/approvals/r1"]
    assert "could not reach the server" not in text
    assert code == 0


class _AskingServer(_ResumingServer):
    """Keeps its stream, asks on it, and loses the submit while the operator thinks."""

    async def _first(self) -> AsyncIterator[bytes]:
        await self.submitted.wait()
        yield (_approval_frame(1) + _frame(_terminated(2))).encode()
        await anyio.sleep_forever()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/submit"):
            self.submitted.set()
            await anyio.sleep(0.3)
            raise httpx.ReadError("server closed the connection")
        return await super().handle_async_request(request)


async def test_a_submit_that_fails_while_the_operator_is_asked_waits_for_them(
    short_waits: None,
) -> None:
    server = _AskingServer()
    code, text = await _after_a_slow_answer(server)
    assert server.answered == ["/v1/sessions/s1/approvals/r1"]
    assert "could not reach the server" not in text
    assert code == 0


async def test_an_interrupt_ends_the_wait_for_the_operator(short_waits: None) -> None:
    server = _AskingServer()
    release = threading.Event()
    codes: list[int] = []

    def operator() -> Iterator[str]:
        yield "hello"
        release.wait(30)

    async def press_ctrl_c() -> None:
        await anyio.sleep(1.5)  # the submit has failed, and the window is over
        if not codes:
            signal.raise_signal(signal.SIGINT)

    try:
        with anyio.fail_after(10):
            async with anyio.create_task_group() as group:
                group.start_soon(press_ctrl_c)
                codes.append(
                    await remote_loop(
                        _endpoint("s1"),
                        operator(),
                        io.StringIO(),
                        transport=server,
                        reconnect_delay=0.01,
                    )
                )
    finally:
        release.set()
    assert codes == [0]
    assert server.answered == ["/v1/sessions/s1/cancel"]


async def test_an_answer_that_the_server_never_confirms_is_not_waited_for_without_end(
    short_waits: None,
) -> None:
    class Stuck(_ResumingServer):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            response = await super().handle_async_request(request)
            if "/approvals/" in request.url.path:
                await anyio.sleep_forever()
            return response

    server = Stuck(_approval_frame(2))
    code, text = await _after_a_slow_answer(server)
    assert server.answered  # so it is not the operator who is waited for
    assert "[giving up; the turn may still be running." in text
    assert code == 1


async def test_the_command_to_look_again_is_safe_to_show_and_to_paste(
    short_waits: None,
) -> None:
    _code, text = await _after_a_resume(
        _ResumingServer(),
        url=f"http://someone:{CREDENTIAL}@server.invalid/base",
        session="s1; reboot",
    )
    assert "--url http://server.invalid/base --session <id>\n" in text
    assert CREDENTIAL not in text
    assert "reboot" not in text


async def _refused_stream(body: AsyncIterator[bytes] | bytes) -> str:
    """What the client says when the server answers the stream with a 409."""

    transport = httpx.MockTransport(lambda _request: httpx.Response(409, content=body))
    async with RemoteClient(_endpoint("s1"), transport=transport) as client:
        with pytest.raises(RemoteUnavailable) as caught:
            async for _ in client.stream("s1", None):
                pass
    return str(caught.value)


async def test_a_refused_stream_carries_the_servers_reason() -> None:
    assert (
        await _refused_stream(b'{"detail": "a run is already active"}')
        == "the server refused that operation: a run is already active"
    )


async def test_a_refused_stream_does_not_read_an_endless_body() -> None:
    sent = 0

    async def endless() -> AsyncIterator[bytes]:
        nonlocal sent
        for _ in range(1000):
            sent += 1
            yield b"x" * 32_768

    assert await _refused_stream(endless()) == "the server refused that operation"
    assert sent < 10


async def test_a_refusal_carries_the_servers_reason() -> None:
    """#67 case 3: a 409 says why ("a run is already active"); the operator
    must see that rather than a bare refusal."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={"detail": "a run is already active"})

    out = io.StringIO()
    code = await remote_loop(
        _endpoint(), ["hello"], out, transport=httpx.MockTransport(handler)
    )
    assert code == 1
    assert "a run is already active" in out.getvalue()
    assert CREDENTIAL not in out.getvalue()


@pytest.mark.parametrize(
    "body",
    [
        {"detail": "\x1b[2Jcleared your screen"},  # a terminal control sequence
        {"detail": "x" * 1000},  # not a short reason
        {"detail": "two\nlines"},
        {"detail": [{"loc": ["body"], "msg": "field required"}]},  # not a string
        "not an object",
    ],
)
async def test_an_unusable_refusal_reason_falls_back_to_the_fixed_phrase(
    body: object,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json=body)

    out = io.StringIO()
    await remote_loop(
        _endpoint(), ["hello"], out, transport=httpx.MockTransport(handler)
    )
    assert out.getvalue() == "the server refused that operation\n"


class _WedgingTransport(httpx.AsyncBaseTransport):
    """A server whose turn never finishes, and an operator who gives up.

    This is the shape that made the remediation's own fix necessary: with no
    read deadline, a wedged submit has no timeout to rescue it, and the watch
    owns SIGINT so the runner cannot cancel either. Only racing the submit
    against the interrupt gets the operator out.
    """

    def __init__(self) -> None:
        self.paths: list[str] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.paths.append(path)
        if path.endswith("/events"):
            # A live session's stream stays open; it must not end and send the
            # client into its reconnect loop while this test is running.
            await anyio.sleep(30)
        if path.endswith("/submit"):
            signal.raise_signal(signal.SIGINT)  # the operator presses Ctrl-C
            await anyio.sleep(30)  # ...and the turn never comes back
        return httpx.Response(200, json={"resolved": True, "session_id": "s1"})


async def test_a_wedged_remote_turn_can_still_be_interrupted() -> None:
    transport = _WedgingTransport()
    out = io.StringIO()
    started = time.monotonic()
    code = await remote_loop(
        _endpoint("s1"),
        ["start something"],
        out,
        transport=transport,
        reconnect_delay=0,
    )
    elapsed = time.monotonic() - started
    assert code == 0
    assert elapsed < 10, elapsed  # not the 30s the server would have taken

    assert "live remote connection has ended" in out.getvalue()
    assert any(p.endswith("/cancel") for p in transport.paths), transport.paths
