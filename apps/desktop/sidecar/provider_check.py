"""Whether this sidecar can load what each provider needs (078).

For the packaged smoke, which uses a scripted model. No key and no network: each
adapter is built as the app builds it, so it imports its SDK and makes a real
client, and nothing is sent.
"""

from __future__ import annotations

import json
from operator import attrgetter

import bridge

_MODEL_ID = "provider-check"
_FAKE_KEY = "provider-check-fake-key"

# What ``stream_turn`` of each adapter uses first. An SDK can import such a part
# only when it is first used, so building the client is not enough.
_FIRST_USE = {
    "anthropic": "messages.create",
    "openai": "chat.completions.create",
    "gemini": "aio.models.generate_content_stream",
    "openrouter": "chat.completions.create",
    "ollama": "chat.completions.create",
}


def run_provider_check() -> int:
    """Print one JSON line and return the exit code: 0 only if all loaded."""

    loaded: list[str] = []
    failed: dict[str, str] = {}
    for name, provider in bridge.DESKTOP_PROVIDERS.items():
        try:
            model = provider.build(_MODEL_ID, _FAKE_KEY, None)
            attrgetter(_FIRST_USE[name])(model._client)
        except Exception as error:  # noqa: BLE001
            # The type only: a message can hold what the adapter was given.
            failed[name] = type(error).__name__
        else:
            loaded.append(name)
    print(json.dumps({"loaded": loaded, "failed": failed}), flush=True)
    return 1 if failed else 0
