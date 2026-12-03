"""Sweep S3: a failed or cancelled JWKS refresh counts for the unknown-kid
throttle, so an unreachable IdP is not hit once per token; recovery still admits a
rotated key."""

from __future__ import annotations

import functools
import time
from typing import Any

import anyio
import pytest

pytest.importorskip("jwt")
pytest.importorskip("cryptography")

import jwt  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from jwt.algorithms import RSAAlgorithm  # noqa: E402

from loopplane.webapi import auth_jwt, jwt_authenticator  # noqa: E402
from loopplane.webapi.auth import Principal  # noqa: E402

pytestmark = pytest.mark.anyio

ISS = "https://issuer.example"
AUD = "loopplane-api"
_KEY_A = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_KEY_B = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class _Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def _jwk(key: Any, kid: str) -> dict[str, Any]:
    jwk = RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    jwk.update({"kid": kid, "alg": "RS256", "use": "sig"})
    return jwk


def _bearer(key: Any, kid: str) -> str:
    now = int(time.time())
    claims = {"iss": ISS, "aud": AUD, "sub": "user-1", "iat": now, "exp": now + 300}
    token = jwt.encode(claims, key, algorithm="RS256", headers={"kid": kid})
    return f"Bearer {token}"


async def test_failed_refresh_counts_for_the_throttle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = _Clock()
    idp: dict[str, Any] = {"up": True, "keys": [_jwk(_KEY_A, "a")], "fetches": 0}

    async def _fetch(self: auth_jwt._JwksResolver) -> list[dict[str, Any]]:
        idp["fetches"] += 1
        if not idp["up"]:
            raise OSError("idp unreachable")
        return list(idp["keys"])

    monkeypatch.setattr(auth_jwt._JwksResolver, "_fetch_jwks", _fetch)
    monkeypatch.setattr(
        auth_jwt,
        "_JwksResolver",
        functools.partial(auth_jwt._JwksResolver, clock=clock),
    )
    verify = jwt_authenticator(
        issuer=ISS,
        audience=AUD,
        jwks_url="https://issuer.example/jwks",
        refresh_min_interval=60.0,
        cache_ttl=3600,
    )

    assert await verify(_bearer(_KEY_A, "a")) == Principal(id="user-1")
    assert idp["fetches"] == 1

    idp["up"] = False
    clock.t += 61  # the throttle interval has elapsed; the cache is still fresh
    for index in range(10):
        assert await verify(_bearer(_KEY_B, f"unknown-{index}")) is None
    assert idp["fetches"] == 2  # one failed attempt, not one per token

    # A known kid still verifies from the cache, with no fetch.
    assert await verify(_bearer(_KEY_A, "a")) == Principal(id="user-1")
    assert idp["fetches"] == 2

    # The IdP recovers with a rotated key; the next permitted refresh admits it.
    idp["up"] = True
    idp["keys"] = [_jwk(_KEY_A, "a"), _jwk(_KEY_B, "b")]
    clock.t += 61
    assert await verify(_bearer(_KEY_B, "b")) == Principal(id="user-1")
    assert idp["fetches"] == 3


async def test_cancelled_refresh_counts_for_the_throttle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = _Clock()
    idp: dict[str, Any] = {"hang": False, "fetches": 0}
    fetch_started = anyio.Event()

    async def _fetch(self: auth_jwt._JwksResolver) -> list[dict[str, Any]]:
        idp["fetches"] += 1
        if idp["hang"]:
            fetch_started.set()
            await anyio.Event().wait()  # never set: only cancellation ends it
        return [_jwk(_KEY_A, "a")]

    monkeypatch.setattr(auth_jwt._JwksResolver, "_fetch_jwks", _fetch)
    monkeypatch.setattr(
        auth_jwt,
        "_JwksResolver",
        functools.partial(auth_jwt._JwksResolver, clock=clock),
    )
    verify = jwt_authenticator(
        issuer=ISS,
        audience=AUD,
        jwks_url="https://issuer.example/jwks",
        refresh_min_interval=60.0,
        cache_ttl=3600,
    )

    assert await verify(_bearer(_KEY_A, "a")) == Principal(id="user-1")
    assert idp["fetches"] == 1

    idp["hang"] = True
    clock.t += 61  # the throttle interval has elapsed; the cache is still fresh
    outcome: dict[str, Any] = {}

    async def _lookup() -> None:
        try:
            outcome["result"] = await verify(_bearer(_KEY_B, "unknown-1"))
        except anyio.get_cancelled_exc_class():
            outcome["cancelled"] = True
            raise

    async with anyio.create_task_group() as tg:
        tg.start_soon(_lookup)
        await fetch_started.wait()
        clock.t += 1  # the cancelled attempt is stamped at this time
        tg.cancel_scope.cancel()

    assert outcome == {"cancelled": True}  # propagated, not turned into a rejection
    assert idp["fetches"] == 2

    # Inside the interval from the cancelled attempt: no fetch.
    idp["hang"] = False  # a regression then fails on the count instead of hanging
    clock.t += 59
    assert await verify(_bearer(_KEY_B, "unknown-2")) is None
    assert idp["fetches"] == 2
