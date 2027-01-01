"""The CLI parser and command dispatch (spec FR-001-FR-003, FR-007, FR-011,
FR-012; spec 079 US1, US3, US6).

``dispatch`` parses argv, builds a host over the public Host Application Interface,
and runs the selected command via ``anyio.run``. The CLI executes no tool and
re-emits no bus — it only renders the normalized event stream (Constitution V/VI).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import TextIO

import anyio

from loopplane.cli.prompts import (
    PROMPT,
    read_broken_by_turn_interrupt,
    turn_interrupts,
)
from loopplane.cli.providers import ModelConfigurationError, select_model
from loopplane.cli.remote import RemoteEndpoint, remote_loop
from loopplane.cli.session import (
    INTERRUPTED_NOTICE,
    chat_loop,
    resume_loop,
    run_completed,
    run_for_answer,
    run_once,
)
from loopplane.host import LoopPlaneHost, RuntimeConfig, StorageConfig
from loopplane.host.host import NO_STRUCTURED_OUTPUT, output_schema_request_error

TOKEN_ENV = "LOOPPLANE_TOKEN"

EXIT_INTERRUPTED = 130
"""``run`` stopped by Ctrl-C: 128 + SIGINT, as shells report it."""

_REMOTE_USAGE = f"remote needs --url and a credential (--token or {TOKEN_ENV})\n"
_RESUME_FAILED = "could not resume (use --store and a valid session id)\n"


def build_host(store: str | None = None) -> LoopPlaneHost:
    """A host over the selected model, optionally with a durable session store."""
    storage = StorageConfig(root=Path(store)) if store else None
    return LoopPlaneHost(RuntimeConfig(model=select_model(os.environ), storage=storage))


class _SchemaFileError(Exception):
    """``--output-schema`` names a file that cannot be used. ``str()`` is a fixed
    reason: never a line of the file."""


def _load_output_schema(path: str) -> dict[str, object]:
    """The JSON Schema in the UTF-8 file ``path``, with or without a byte order
    mark. Checked here, so that a bad one stops before a model is built."""
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raise _SchemaFileError("it is not UTF-8 text") from None
    except OSError:
        raise _SchemaFileError("the file could not be read") from None
    try:
        schema = json.loads(text)
    except (ValueError, RecursionError):
        raise _SchemaFileError("it is not JSON") from None
    if not isinstance(schema, dict):
        raise _SchemaFileError("it is not a JSON object")
    try:
        # The host's own check; whether the model supports it, ``run`` says.
        problem = output_schema_request_error(schema, supports=True)
    except Exception:
        # A "$schema" that is not text makes the validator itself fail.
        problem = "malformed output_schema"
    if problem is not None:
        raise _SchemaFileError("it is not a valid JSON Schema")
    return schema


def _turn_count(value: str) -> int:
    try:
        count = int(value)
    except ValueError:
        count = 0
    if count < 1:
        raise argparse.ArgumentTypeError("must be a whole number of 1 or more")
    return count


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="loopplane", description="Run the LoopPlane agent from the terminal."
    )
    parser.add_argument("--store", help="a directory for durable sessions")
    sub = parser.add_subparsers(dest="command")
    chat_parser = sub.add_parser("chat", help="hold an interactive chat")
    run_parser = sub.add_parser("run", help="run one prompt and exit")
    run_parser.add_argument("prompt", help="the prompt to run")
    run_parser.add_argument(
        "--output-schema",
        metavar="FILE",
        help="a JSON Schema the answer must match; stdout then gets only the answer",
    )
    sub.add_parser("sessions", help="list durable sessions")
    resume_parser = sub.add_parser("resume", help="resume a durable session")
    resume_parser.add_argument("session_id", help="the session to resume")
    for command in (chat_parser, run_parser, resume_parser):
        command.add_argument(
            "--max-turns",
            type=_turn_count,
            metavar="N",
            help="the most model turns for each message",
        )
    remote_parser = sub.add_parser("remote", help="drive an agent on a remote server")
    remote_parser.add_argument("--url", help="the remote server root")
    remote_parser.add_argument(
        "--token", help=f"the credential (defaults to ${TOKEN_ENV})"
    )
    remote_parser.add_argument("--session", help="attach to an existing conversation")
    return parser


def _stdin_lines(out: TextIO) -> Iterator[str]:
    """Prompt-and-read real stdin lines (FR-011).

    Interrupting here — at an idle prompt — ends the conversation, which is what
    it has always meant. Interrupting *during* a turn is a different thing
    entirely: the interactive loop catches that one and cancels only the turn
    (spec 079 FR-010, FR-013).
    """
    show_prompt = True
    while True:
        if show_prompt:
            out.write(PROMPT)
            out.flush()
        show_prompt = True
        interrupts = turn_interrupts()
        try:
            line = input()
        except (EOFError, KeyboardInterrupt):
            if read_broken_by_turn_interrupt(interrupts):
                show_prompt = False  # still the same prompt
                continue
            out.write("\n")
            return
        yield line


async def _run_for_answer(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    try:
        schema = _load_output_schema(args.output_schema)
        answered = await run_for_answer(
            build_host(args.store),
            args.prompt,
            out,
            err,
            output_schema=schema,
            turn_budget=args.max_turns,
            durable=bool(args.store),
        )
    except _SchemaFileError as error:
        err.write(f"cannot use --output-schema: {error}\n")
        return 2
    except ValueError as error:
        # The host refuses before any model call; anything else is not ours.
        if str(error) != NO_STRUCTURED_OUTPUT:
            raise
        err.write(f"cannot use --output-schema: {error}\n")
        return 2
    return 0 if answered else 1


async def _run(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    if args.command == "run" and args.output_schema is not None:
        return await _run_for_answer(args, out, err)
    if args.command == "run":
        outcome = await run_once(
            build_host(args.store),
            args.prompt,
            out,
            turn_budget=args.max_turns,
            durable=bool(args.store),
        )
        # A script learns that the run failed or is incomplete (ADR 0026 D6).
        return 0 if run_completed(outcome) else 1
    if args.command == "chat":
        await chat_loop(
            build_host(args.store),
            _stdin_lines(out),
            out,
            turn_budget=args.max_turns,
        )
        return 0
    if args.command == "sessions":
        summaries = build_host(args.store).list_sessions()
        if not summaries:
            out.write(
                "no durable sessions in this store\n"
                if args.store
                else "no durable sessions (configure --store)\n"
            )
        for summary in summaries:
            out.write(f"{summary.session_id}  {summary.last_active_at.isoformat()}\n")
        return 0
    if args.command == "resume":
        host = build_host(args.store)
        try:
            await resume_loop(
                host,
                args.session_id,
                _stdin_lines(out),
                out,
                turn_budget=args.max_turns,
            )
        except (KeyError, RuntimeError):
            out.write(_RESUME_FAILED)
            return 1
        return 0
    if args.command == "remote":
        token = args.token or os.environ.get(TOKEN_ENV)
        if not args.url or not token:
            # Never echo what was supplied — only that something is missing.
            out.write(_REMOTE_USAGE)
            return 2
        endpoint = RemoteEndpoint(
            base_url=args.url, token=token, session_id=args.session
        )
        return await remote_loop(endpoint, _stdin_lines(out), out)
    return 2


def dispatch(
    argv: Sequence[str], out: TextIO | None = None, *, err: TextIO | None = None
) -> int:
    """Parse ``argv`` and run the command; returns a process exit code.

    ``err`` is used only by ``run --output-schema``, which keeps ``out`` for the
    answer."""
    stream = out if out is not None else sys.stdout
    errors = err if err is not None else sys.stderr
    args = make_parser().parse_args(list(argv))
    if args.command is None:
        make_parser().print_help(stream)
        return 2
    # Where to say why nothing ran: not on a stdout that a script reads.
    notices = errors if getattr(args, "output_schema", None) is not None else stream
    try:
        return anyio.run(_run, args, stream, errors)
    except ModelConfigurationError as error:
        # The person named a model that cannot be built. Say so and stop: no turn
        # runs, so nothing can pass for an answer from that model.
        notices.write(f"{error}\n")
        return 2
    except KeyboardInterrupt:
        if args.command == "run":
            # A script must not take a half-written answer for a finished one.
            notices.write(INTERRUPTED_NOTICE)
            return EXIT_INTERRUPTED
        # Ctrl-C at an idle prompt. The interactive loop installs its own
        # handler only while a turn is running, so this window belongs to the
        # runtime's handling — which cancels the task and re-raises here. End
        # the way this command always has: a newline, and a clean exit.
        stream.write("\n")
        return 0
