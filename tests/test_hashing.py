"""Tests for core/hashing.py — canonical_json and sha256_hex."""
from __future__ import annotations

from filo.core.hashing import canonical_json, sha256_hex


# ── canonical_json ────────────────────────────────────────────────────────────

def test_canonical_json_sorts_keys():
    result = canonical_json({"b": 2, "a": 1})
    assert result == b'{"a":1,"b":2}'


def test_canonical_json_nested_keys_sorted():
    result = canonical_json({"z": {"b": 2, "a": 1}})
    assert result == b'{"z":{"a":1,"b":2}}'


def test_canonical_json_no_spaces():
    result = canonical_json({"x": [1, 2, 3]})
    assert b" " not in result


def test_canonical_json_list_preserves_order():
    r1 = canonical_json([3, 1, 2])
    r2 = canonical_json([1, 2, 3])
    assert r1 != r2


def test_canonical_json_same_dict_different_insertion_order_equal():
    d1 = {"a": 1, "b": 2}
    d2 = {"b": 2, "a": 1}
    assert canonical_json(d1) == canonical_json(d2)


def test_canonical_json_returns_bytes():
    assert isinstance(canonical_json({}), bytes)


def test_canonical_json_none_value():
    result = canonical_json({"k": None})
    assert result == b'{"k":null}'


def test_canonical_json_non_serialisable_falls_back_to_str():
    from uuid import UUID
    uid = UUID("12345678-1234-5678-1234-567812345678")
    result = canonical_json({"id": uid})
    assert b"12345678" in result


# ── sha256_hex ────────────────────────────────────────────────────────────────

def test_sha256_hex_returns_64_char_string():
    h = sha256_hex(b"hello")
    assert len(h) == 64
    assert all(c in "0123456789abcdef" for c in h)


def test_sha256_hex_deterministic():
    assert sha256_hex(b"abc") == sha256_hex(b"abc")


def test_sha256_hex_different_inputs_differ():
    assert sha256_hex(b"abc") != sha256_hex(b"abd")


def test_sha256_hex_known_value():
    # echo -n "hello" | sha256sum
    assert sha256_hex(b"hello") == (
        "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"
    )


def test_canonical_json_and_sha256_compose_deterministically():
    obj = {"tool": "search", "args": {"q": "test"}}
    h1 = sha256_hex(canonical_json(obj))
    h2 = sha256_hex(canonical_json(obj))
    assert h1 == h2
