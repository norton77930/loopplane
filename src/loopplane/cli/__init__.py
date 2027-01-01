"""LoopPlane CLI host (feature 017-loopplane-cli-host).

A thin terminal host over the public Host Application Interface
(:mod:`loopplane.host`): the ``loopplane`` console command runs prompts through the
host and renders the run from the normalized event stream. Credential-free by
default (a built-in demo model); a real model is opt-in via ``LOOPPLANE_MODEL``. The
CLI executes no tool and re-emits no event bus (Constitution V/VI), and is additive —
installing the package without invoking the CLI changes nothing.
"""

from __future__ import annotations

import os
import sys
from contextlib import suppress

from loopplane.cli.app import build_host, dispatch, make_parser
from loopplane.cli.prompts import (
    LineSource,
    input_abandoned,
    parse_approval_answer,
    question_answer,
)
from loopplane.cli.providers import DemoModel, ModelConfigurationError, select_model
from loopplane.cli.remote import RemoteEndpoint, remote_loop
from loopplane.cli.render import EventRenderer
from loopplane.cli.session import chat_loop, resume_loop, run_once


def main() -> None:
    """The ``loopplane`` console entry point."""
    code = dispatch(sys.argv[1:])
    if input_abandoned():
        # The conversation ended while a read of the next line was still waiting
        # on the terminal: Ctrl-C at the prompt, or a remote server that went
        # away. Nothing can interrupt that read, and the interpreter's shutdown
        # would trip over it, so leave without that shutdown. The event loop has
        # already unwound, so the host is closed and nothing is left to save.
        try:
            for stream in (sys.stdout, sys.stderr):
                with suppress(Exception):  # nobody reads the output any more
                    stream.flush()
        finally:
            os._exit(code)
    raise SystemExit(code)


__all__ = [
    "DemoModel",
    "EventRenderer",
    "LineSource",
    "ModelConfigurationError",
    "RemoteEndpoint",
    "build_host",
    "chat_loop",
    "dispatch",
    "main",
    "make_parser",
    "parse_approval_answer",
    "question_answer",
    "remote_loop",
    "resume_loop",
    "run_once",
    "select_model",
]
