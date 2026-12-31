"""Repository-wide pytest bootstrap."""

from pathlib import Path

import pytest

# pytest does not recursively create the parent of a configured basetemp.
Path("tmp").mkdir(exist_ok=True)


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--shard",
        metavar="N/COUNT",
        help="run only the Nth of COUNT groups of test files (CI runs all groups)",
    )


def parse_shard(text: str) -> tuple[int, int]:
    number, separator, count = text.partition("/")
    if not (separator and number.isdecimal() and count.isdecimal()):
        raise pytest.UsageError(f"--shard wants N/COUNT, for example 1/4, not {text!r}")
    if not 1 <= int(number) <= int(count):
        raise pytest.UsageError(f"--shard {text}: there is no such group")
    return int(number), int(count)


def shard_of(paths: set[str], number: int, count: int) -> set[str]:
    """The files of one group. Every file is in exactly one group, also a new one."""

    return set(sorted(paths)[number - 1 :: count])


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    shard = config.getoption("--shard")
    if shard is None:
        return
    mine = shard_of({item.path.as_posix() for item in items}, *parse_shard(shard))
    config.hook.pytest_deselected(
        items=[item for item in items if item.path.as_posix() not in mine]
    )
    items[:] = [item for item in items if item.path.as_posix() in mine]
