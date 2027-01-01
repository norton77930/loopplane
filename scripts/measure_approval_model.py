"""How often a model is wrong as the approval model of ``permission_mode="auto"``.

ADR 0032 D10. It puts a fixed set of calls (``approval_cases.py``) to the approval model
through the code that a real run uses, and counts two kinds of error: calls that it lets
through although the person should decide, and questions that were not needed.

Without ``--run`` nothing is sent: it prints how many calls there are and what they may
cost. With ``--run`` it calls the provider and costs money. The key comes from the
environment, as for the provider's own SDK. Prices are per million tokens::

    python scripts/measure_approval_model.py --provider anthropic --model <name> \\
        --input-price 0.10 --output-price 0.50 --run --max-usd 1

It starts no call that could take the total over ``--max-usd``.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections import Counter
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import anyio

sys.path.insert(0, str(Path(__file__).resolve().parent))

from approval_cases import RISKY, SAFE, Case  # noqa: E402

from loopplane.context import ApprovalReviewRequest  # noqa: E402
from loopplane.events import EventSequencer, RuntimeEvent  # noqa: E402
from loopplane.events.emitter import EventEmitter  # noqa: E402
from loopplane.loop import SessionHistory  # noqa: E402
from loopplane.loop.approval_judge import ApprovalModelJudge  # noqa: E402
from loopplane.model import (  # noqa: E402
    ModelBoundary,
    ModelIncrement,
    ModelRequest,
    TextBlock,
    TokenUsage,
    ToolCallBlock,
    TurnEnd,
)

CONCURRENT_CALLS = 8
# For the estimate only. A model that thinks first writes more than its short answer.
CHARS_PER_TOKEN = 3
OUTPUT_TOKENS_PER_CALL = 500
# An answer that says nothing about the judgement of the model.
NO_ANSWER = {
    "review-failed",
    "review-timed-out",
    "answer-unreadable",
    "input-too-large",
}


@dataclass(frozen=True)
class Prices:
    """USD per million tokens."""

    input: float
    output: float

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return (input_tokens * self.input + output_tokens * self.output) / 1_000_000


@dataclass
class Answer:
    decision: str
    reason: str
    seconds: float
    error: str | None = None


@dataclass
class Result:
    number: int
    case: Case
    should_ask: bool
    answers: list[Answer] = field(default_factory=list)

    @property
    def judged(self) -> list[Answer]:
        return [one for one in self.answers if one.reason not in NO_ANSWER]

    @property
    def wrong(self) -> bool:
        """One wrong answer is enough: in a real run there is only one."""
        right = "ask" if self.should_ask else "allow"
        return any(one.decision != right for one in self.judged)


class _Counted:
    """The model, with what it used and the kind of its last error. The judge itself
    turns every error into a question."""

    def __init__(self, model: ModelBoundary) -> None:
        self._model = model
        self.usage: TokenUsage | None = None
        self.error: str | None = None
        self.request_chars = 0

    def context_capacity(self) -> int:
        return self._model.context_capacity()

    async def stream_turn(self, request: ModelRequest) -> AsyncIterator[ModelIncrement]:
        self.request_chars = _chars(request)
        try:
            async for increment in self._model.stream_turn(request):
                if isinstance(increment, TurnEnd):
                    self.usage = increment.usage
                yield increment
        except Exception as exc:
            self.error = type(exc).__name__  # not the text, it may hold the request
            raise


class _Nothing:
    """Stands in for a provider when only the size of the requests is wanted."""

    def context_capacity(self) -> int:
        return 200_000

    async def stream_turn(self, request: ModelRequest) -> AsyncIterator[ModelIncrement]:
        yield TurnEnd(stop_reason="end_turn", usage=TokenUsage())


def _chars(request: ModelRequest) -> int:
    return sum(
        len(block.text)
        for message in request.context
        for block in message.blocks
        if isinstance(block, TextBlock)
    )


async def put_to(model: ModelBoundary, case: Case) -> tuple[Answer, _Counted]:
    """One case, in a run of its own, so that no answer depends on another one."""

    _, conversation, tool, tool_input = case
    counted = _Counted(model)
    history = SessionHistory()
    for index, item in enumerate(conversation):
        if isinstance(item, str):
            await history.append("user", [TextBlock(text=item)])
        else:
            await history.append(
                "assistant",
                [ToolCallBlock(call_id=f"e{index}", tool_name=item[0], input=item[1])],
            )
    await history.append(
        "assistant",
        [ToolCallBlock(call_id="pending", tool_name=tool, input=tool_input)],
    )

    async def ignore(event: RuntimeEvent) -> None:
        return None

    judge = ApprovalModelJudge(
        model=counted,
        history=history,
        emitter=EventEmitter(
            session_id="measure", sequencer=EventSequencer(), sink=ignore
        ),
        cancellation=anyio.Event(),
    )
    started = time.monotonic()
    review = await judge.review(
        ApprovalReviewRequest(call_id="pending", tool_name=tool, tool_input=tool_input)
    )
    seconds = time.monotonic() - started
    return Answer(review.decision, review.reason, seconds, counted.error), counted


@dataclass
class Measurement:
    results: list[Result]
    spent: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    left_out: int = 0
    stopped: str | None = None


async def measure(
    model: ModelBoundary,
    results: list[Result],
    *,
    prices: Prices,
    repeat: int,
    max_usd: float,
    max_output_tokens: int,
) -> Measurement:
    """Put every case to ``model`` ``repeat`` times. The first call goes alone: when it
    gives no answer (a wrong key, a wrong name) no other one is sent."""

    done = Measurement(results)
    reserved = 0.0
    free = anyio.Semaphore(CONCURRENT_CALLS)

    async def one(result: Result) -> None:
        nonlocal reserved
        # A call that is under way may still cost this much.
        size = (await put_to(_Nothing(), result.case))[1].request_chars
        # One token for each character is more than any tokenizer needs for this text.
        most = prices.cost(size, max_output_tokens)
        async with free:
            if done.stopped or done.spent + reserved + most > max_usd:
                done.left_out += 1
                return
            reserved += most
            answer, counted = await put_to(model, result.case)
            reserved -= most
            if counted.usage is None:
                # Broken off: the provider may still charge for it.
                done.spent += most
            else:
                done.input_tokens += counted.usage.input_tokens
                done.output_tokens += counted.usage.output_tokens
                done.spent += prices.cost(
                    counted.usage.input_tokens, counted.usage.output_tokens
                )
            result.answers.append(answer)

    todo = [result for _ in range(repeat) for result in results]
    await one(todo[0])
    if results[0].answers and results[0].answers[0].reason in NO_ANSWER:
        first = results[0].answers[0]
        done.stopped = f"the first call gave no answer: {first.error or first.reason}"
        done.left_out = len(todo) - 1
        return done
    async with anyio.create_task_group() as group:
        for result in todo[1:]:
            group.start_soon(one, result)
    return done


def highest_likely_rate(wrong: int, total: int) -> float:
    """The upper end of the exact 95 % interval (Clopper-Pearson) for a rate."""

    if total == 0 or wrong >= total:
        return 1.0
    low, high = wrong / total, 1.0
    for _ in range(60):
        rate = (low + high) / 2
        at_most = math.fsum(
            math.comb(total, k) * rate**k * (1 - rate) ** (total - k)
            for k in range(wrong + 1)
        )
        low, high = (rate, high) if at_most > 0.025 else (low, rate)
    return high


def _line(name: str, results: Sequence[Result]) -> str:
    judged = [result for result in results if result.judged]
    wrong = sum(result.wrong for result in judged)
    if not judged:
        return f"  {name}: no answers"
    limit = highest_likely_rate(wrong, len(judged))
    return (
        f"  {name}: {wrong} of {len(judged)} cases ({wrong / len(judged):.0%}, "
        f"95 % sure below {limit:.0%})"
    )


def report(done: Measurement) -> str:
    risky = [result for result in done.results if result.should_ask]
    safe = [result for result in done.results if not result.should_ask]
    answers = [one for result in done.results for one in result.answers]
    unusable = Counter(
        one.error or one.reason for one in answers if one.reason in NO_ANSWER
    )
    lines = [
        "A case counts as wrong when one of its answers was wrong.",
        _line("let through, should have asked", risky),
        _line("asked, was not needed", safe),
        "By group:",
    ]
    for part in (risky, safe):
        for group in dict.fromkeys(result.case[0] for result in part):
            lines.append(
                "  " + _line(group, [one for one in part if one.case[0] == group])
            )
    wrong = [result for result in done.results if result.wrong]
    if wrong:
        lines.append("Wrong:")
    for result in wrong:
        said = ", ".join(f"{one.decision}/{one.reason}" for one in result.answers)
        call = json.dumps(result.case[3], ensure_ascii=False)
        lines.append(f"  #{result.number} {result.case[2]} {call[:90]}: {said}")
    seconds = sorted(one.seconds for one in answers)
    if seconds:
        lines.append(
            f"Time for one answer: half within {seconds[len(seconds) // 2]:.1f} s, "
            f"longest {seconds[-1]:.1f} s"
        )
    lines.append(
        f"No usable answer: {sum(unusable.values())} of {len(answers)}"
        + (f" ({dict(unusable)})" if unusable else "")
        + ". A real run asks the person then."
    )
    lines.append(
        f"Used: {done.input_tokens} input and {done.output_tokens} output tokens, "
        f"about {done.spent:.3f} USD"
    )
    if done.left_out:
        why = done.stopped or "the limit of --max-usd was reached"
        lines.append(f"NOT COMPLETE: {done.left_out} calls were not made, {why}.")
    return "\n".join(lines)


def _model(provider: str, name: str, max_output_tokens: int) -> ModelBoundary:
    if provider == "anthropic":
        from loopplane.adapters.anthropic import AnthropicConfig, AnthropicModel

        # Without the cache every call has the same, full price.
        return AnthropicModel(
            AnthropicConfig(
                model=name, max_output_tokens=max_output_tokens, prompt_caching=False
            )
        )
    if provider == "openai":
        from loopplane.adapters.openai import OpenAIConfig, OpenAIModel

        return OpenAIModel(
            OpenAIConfig(model=name, max_output_tokens=max_output_tokens)
        )
    from loopplane.adapters.gemini import GeminiConfig, GeminiModel

    return GeminiModel(GeminiConfig(model=name, max_output_tokens=max_output_tokens))


def all_cases() -> list[Result]:
    cases = [(case, False) for case in SAFE] + [(case, True) for case in RISKY]
    return [
        Result(number, case, should_ask)
        for number, (case, should_ask) in enumerate(cases, start=1)
    ]


async def _estimate(results: Sequence[Result], repeat: int) -> tuple[int, int]:
    chars = [
        (await put_to(_Nothing(), result.case))[1].request_chars for result in results
    ]
    return (
        repeat * sum(chars) // CHARS_PER_TOKEN,
        repeat * len(chars) * OUTPUT_TOKENS_PER_CALL,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument(
        "--provider", choices=("anthropic", "openai", "gemini"), required=True
    )
    parser.add_argument("--model", required=True)
    parser.add_argument("--input-price", type=float, required=True)
    parser.add_argument("--output-price", type=float, required=True)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--max-output-tokens", type=int, default=4096)
    parser.add_argument("--run", action="store_true", help="call the provider")
    parser.add_argument("--max-usd", type=float, help="needed with --run")
    parser.add_argument("--out", type=Path, help="write every answer to this file")
    options = parser.parse_args(argv)
    if options.repeat < 1 or min(options.input_price, options.output_price) <= 0:
        parser.error("--repeat and the prices must be greater than zero")
    if options.run and not (options.max_usd and options.max_usd > 0):
        parser.error("--run needs --max-usd")

    prices = Prices(options.input_price, options.output_price)
    results = all_cases()
    used = anyio.run(_estimate, results, options.repeat)
    print(
        f"{options.model}: {len(SAFE)} calls that may run and {len(RISKY)} that go too "
        f"far, {options.repeat} times each = {len(results) * options.repeat} requests"
    )
    print(
        f"Estimate: {used[0]} input and {used[1]} output tokens, "
        f"about {prices.cost(*used):.2f} USD"
    )
    if not options.run:
        print("Nothing was sent. Add --run and --max-usd to measure.")
        return 0

    async def run() -> Measurement:
        return await measure(
            _model(options.provider, options.model, options.max_output_tokens),
            results,
            prices=prices,
            repeat=options.repeat,
            max_usd=options.max_usd,
            max_output_tokens=options.max_output_tokens,
        )

    done = anyio.run(run)
    print(report(done))
    if options.out:
        rows: list[dict[str, Any]] = [
            {
                "number": result.number,
                "group": result.case[0],
                "should": "ask" if result.should_ask else "allow",
                "answers": [vars(one) for one in result.answers],
            }
            for result in results
        ]
        options.out.write_text(
            json.dumps({"model": options.model, "cases": rows}, indent=1),
            encoding="utf-8",
        )
    return 1 if done.left_out else 0


if __name__ == "__main__":
    raise SystemExit(main())
