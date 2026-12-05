"""Pure-Python solver for the DiamWall 503 challenge page.

The site answers throttled requests with HTTP 503 and a body titled
"Checking your browser ...". That page inlines a JavaScript proof of work:

1. it probes whether cookies are usable, otherwise it reloads with
   ``?no_cookie=true``;
2. it embeds a small hash implementation. The five init constants
   ``1732584193/4023233417/2562383102/271733878/3285377520`` and the 20-byte
   digest make it SHA-1, not SHA-256 -- solving as SHA-256 never gets a 200;
3. it reads a hexadecimal challenge ``c`` from the page, takes
   ``n1 = int(c[0], 16)``, then increments ``i`` from 0 until the digest of
   ``c + i`` satisfies ``digest[n1] == A and digest[n1 + 1] == B``;
4. it writes ``<name>=c+i`` and ``<time>=elapsed seconds`` and reloads.

Because the loop starts at zero and breaks on the first hit, the ``i`` computed
here is identical to the browser's.

Obfuscated variable names and string array order rotate per response, so the
page is parsed by **value shape** (a long hexadecimal string is the challenge,
names ending in ``token=`` / ``time=`` are cookie names) rather than by
identifier.
"""

from __future__ import annotations

import hashlib
import re
import time

from zlibrary_async_const import ParseFailed, ZlibError

_HEXISH = re.compile(r"[0-9A-F]{32,64}")
_QUOTED = re.compile(r"'([^']{2,64})'")
# Anchored strictly on the pair s[n1] / s[n1 + 0x1]. A looser pattern such as
# `.{0,40}?0x` reads the `0x1` of `n1 + 0x1` as the second target byte.
_TARGET = re.compile(
    r"s\[n1\]\s*===\s*0x([0-9a-fA-F]{1,2})\s*\)?\s*(?:&&|\and\b)\s*\(?\s*"
    r"s\[n1\s*\+\s*0x1\]\s*===\s*0x([0-9a-fA-F]{1,2})"
)
_SHA1_MARK = "4023233417"
_SHA256_MARK = "1779033703"
DEFAULT_TARGETS = (0xB0, 0x0B)
MAX_TRIES = 4_000_000
COOKIE_MAX_AGE = 600


def is_challenge(body: str) -> bool:
    """True when the response is a DiamWall gate rather than real content."""
    head = (body or "")[:4000]
    return ("Checking your browser" in head) or ("Verifying your browser" in head)


def parse_challenge(html: str) -> dict:
    """Extract challenge, cookie names, target bytes and hash algorithm."""
    challenge = token_name = time_name = None
    for value in _QUOTED.findall(html or ""):
        if not challenge and _HEXISH.fullmatch(value):
            challenge = value
        elif value.endswith("token=") and not token_name:
            token_name = value
        elif value.endswith("time=") and not time_name:
            time_name = value
    if not challenge:
        raise ParseFailed("挑战页里找不到十六进制挑战串，无法本地求解")

    targets = DEFAULT_TARGETS
    match = _TARGET.search(html or "")
    if match:
        try:
            targets = (int(match.group(1), 16), int(match.group(2), 16))
        except ValueError:
            pass

    if _SHA256_MARK in (html or "") and _SHA1_MARK not in (html or ""):
        algorithm = "sha256"
    else:
        algorithm = "sha1"

    return {
        "challenge": challenge,
        "token_name": token_name or "c_token=",
        "time_name": time_name or "c_time=",
        "targets": targets,
        "algorithm": algorithm,
        "index": int(challenge[0], 16),
    }


def solve(spec: dict, deadline: float | None = None) -> tuple:
    """Return ``(i, seconds)``; ``i`` matches what the browser computes."""
    challenge = spec["challenge"]
    index = spec["index"]
    want_a, want_b = spec["targets"]
    hasher = hashlib.sha256 if spec["algorithm"] == "sha256" else hashlib.sha1
    prefix = challenge.encode()
    start = time.monotonic()
    i = 0
    while i < MAX_TRIES:
        digest = hasher(prefix + str(i).encode()).digest()
        if len(digest) > index + 1 and digest[index] == want_a and digest[index + 1] == want_b:
            return i, time.monotonic() - start
        i += 1
        if deadline is not None and time.monotonic() > deadline:
            break
    raise ZlibError(
        "%s PoW 在 %d 次尝试内没找到解（目标字节 0x%02x/0x%02x 位置 %d）"
        % (spec["algorithm"], i, want_a, want_b, index)
    )


def answer_cookies(spec: dict, i: int, wall_seconds: float) -> list:
    """Build the two cookie strings the gate expects, host-scoped to ``/``."""
    token = spec["challenge"] + str(i)
    name = spec["token_name"].rstrip("=")
    time_name = spec["time_name"].rstrip("=")
    return [
        "%s=%s; Path=/; Max-Age=%d" % (name, token, COOKIE_MAX_AGE),
        "%s=%.3f; Path=/; Max-Age=%d" % (time_name, wall_seconds, COOKIE_MAX_AGE),
    ]


def solve_page(html: str, extra_wait: float = 0.8) -> dict:
    """Parse, solve and assemble cookies in one call.

    ``extra_wait`` pads the reported elapsed time so ``c_time`` stays
    self-consistent with a human-scale round trip instead of a bare 0.03s.
    """
    spec = parse_challenge(html)
    i, pow_seconds = solve(spec)
    if extra_wait > 0 and pow_seconds < extra_wait:
        time.sleep(extra_wait - pow_seconds)
    wall = max(pow_seconds, extra_wait)
    return {
        "spec": spec,
        "i": i,
        "pow_seconds": pow_seconds,
        "wall_seconds": wall,
        "cookies": answer_cookies(spec, i, wall),
        "token": spec["challenge"] + str(i),
    }
