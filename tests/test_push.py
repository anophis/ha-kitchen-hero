"""Standard Webhooks signature check."""

import base64
import hashlib
import hmac
import time

from custom_components.kitchen_hero.push import verify_signature

SECRET = "whsec_" + base64.b64encode(b"k" * 32).decode()


def sign(msg_id: str, ts: str, body: bytes) -> str:
    mac = hmac.new(b"k" * 32, f"{msg_id}.{ts}.".encode() + body, hashlib.sha256).digest()
    return "v1," + base64.b64encode(mac).decode()


def test_valid_signature() -> None:
    ts = str(int(time.time()))
    body = b'{"type":"changes.available"}'
    assert verify_signature(SECRET, "msg_1", ts, body, sign("msg_1", ts, body))
    # Several signatures (key rotation): any valid one is enough.
    assert verify_signature(SECRET, "msg_1", ts, body, "v1,AAAA " + sign("msg_1", ts, body))


def test_rejects_tampering_and_replays() -> None:
    ts = str(int(time.time()))
    body = b'{"type":"changes.available"}'
    good = sign("msg_1", ts, body)
    assert not verify_signature(SECRET, "msg_1", ts, b"{}", good)
    assert not verify_signature(SECRET, "msg_2", ts, body, good)
    old = str(int(time.time()) - 3600)
    assert not verify_signature(SECRET, "msg_1", old, body, sign("msg_1", old, body))
    assert not verify_signature("", "msg_1", ts, body, good)
    assert not verify_signature(SECRET, "msg_1", "nan", body, good)
    assert not verify_signature(SECRET, "msg_1", ts, body, "")
