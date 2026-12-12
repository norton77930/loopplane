import hashlib
import os
import sys
import tempfile

import pytest


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    """Default ``--basetemp`` when the command line did not give one.

    Not pytest's own ``pytest-of-<user>`` root: on a developer machine its ACL
    denied ``os.scandir`` (d5e8e9d). On Windows a short directory below the
    system temp dir, one per checkout so concurrent checkouts never wipe each
    other's, keeps deep desktop artifact trees under the 260-character limit
    however long the checkout path is (#95). Elsewhere the checkout-relative
    ``tmp/pytest`` as before.
    """
    if config.option.basetemp is not None:
        return
    if sys.platform == "win32":
        checkout = os.path.normcase(str(config.rootpath)).encode("utf-8")
        digest = hashlib.sha256(checkout).hexdigest()[:8]
        config.option.basetemp = os.path.join(tempfile.gettempdir(), f"lp-{digest}")
    else:
        config.option.basetemp = os.path.join("tmp", "pytest")


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
