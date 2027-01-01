"""Where a contained child-run failure leaves a trace for the developer of the host.

The model and the events get one fixed sentence, because the message of an exception can
hold secrets or paths. Without more, a mistake in the host's own code, such as a
function that builds child hosts and does not take every argument, looks like any other
failure.
"""

from __future__ import annotations

import logging
import traceback

_log = logging.getLogger(__name__)


def log_child_failure(kind: str, error: Exception) -> None:
    """Log the class of ``error`` and the module and line that raised it; never its
    message, a value or a file path."""
    cause: BaseException = error
    while isinstance(cause, BaseExceptionGroup):
        # The task group around a run wraps what was raised in it.
        cause = cause.exceptions[0]
    place = "an unknown place"
    for frame, line in traceback.walk_tb(cause.__traceback__):
        place = f"{frame.f_globals.get('__name__', '?')}:{line}"
    _log.warning("a %s failed (%s at %s)", kind, type(cause).__name__, place)
