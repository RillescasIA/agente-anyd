"""
WebAuthn / FIDO2 manager (Python puro, sin dependencias externas).
Soporta registro y autenticación biométrica (huella / FaceID / Windows Hello)
con claves públicas EC2 NIST P-256 (ES256, alg -7).
"""

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import struct
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import auth_manager

# Curva elíptica NIST P-256 (secp256r1)
_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
_A = _P - 3
_B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_GX = 0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296
_GY = 0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5

_CHALLENGES: Dict[str, Dict[str, Any]] = {}
_CHALLENGE_TTL = 180


def b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def b64u_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


# ---------- Micro-decodificador CBOR (RFC 8949, subconjunto WebAuthn) ----------
def _cbor_read_uint(buf: bytes, pos: int, ai: int) -> Tuple[int, int]:
    if ai < 24:
        return ai, pos
    if ai == 24:
        return buf[pos], pos + 1
    if ai == 25:
        return struct.unpack_from(">H", buf, pos)[0], pos + 2
    if ai == 26:
        return struct.unpack_from(">I", buf, pos)[0], pos + 4
    if ai == 27:
        return struct.unpack_from(">Q", buf, pos)[0], pos + 8
    raise ValueError(f"CBOR additional info unsupported: {ai}")


def cbor_decode(buf: bytes, pos: int = 0) -> Tuple[Any, int]:
    initial = buf[pos]
    pos += 1
    major = initial >> 5
    ai = initial & 0x1F
    if major == 0:  # unsigned int
        val, pos = _cbor_read_uint(buf, pos, ai)
        return val, pos
    if major == 1:  # negative int (-1 - n)
        val, pos = _cbor_read_uint(buf, pos, ai)
        return -1 - val, pos
    if major == 2:  # byte string
        length, pos = _cbor_read_uint(buf, pos, ai)
        return buf[pos : pos + length], pos + length
    if major == 3:  # text string
        length, pos = _cbor_read_uint(buf, pos, ai)
        return buf[pos : pos + length].decode("utf-8"), pos + length
    if major == 4:  # array
        length, pos = _cbor_read_uint(buf, pos, ai)
        arr = []
        for _ in range(length):
            item, pos = cbor_decode(buf, pos)
            arr.append(item)
        return arr, pos
    if major == 5:  # map
        length, pos = _cbor_read_uint(buf, pos, ai)
        mp = {}
        for _ in range(length):
            k, pos = cbor_decode(buf, pos)
            v, pos = cbor_decode(buf, pos)
            mp[k] = v
        return mp, pos
    if major == 7:
        if ai == 20:
            return False, pos
        if ai == 21:
            return True, pos
        if ai == 22:
            return None, pos
    raise ValueError(f"CBOR major type unsupported: {major}")


# ---------- Aritmética ECDSA NIST P-256 ----------
def _pt_add(p1: Optional[Tuple[int, int]], p2: Optional[Tuple[int, int]]) -> Optional[Tuple[int, int]]:
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2:
        if (y1 + y2) % _P == 0:
            return None
        lam = ((3 * x1 * x1 + _A) * pow((2 * y1) % _P, -1, _P)) % _P
    else:
        lam = ((y2 - y1) * pow((x2 - x1) % _P, -1, _P)) % _P
    x3 = (lam * lam - x1 - x2) % _P
    y3 = (lam * (x1 - x3) - y1) % _P
    return (x3, y3)


def _pt_mul(k: int, pt: Tuple[int, int]) -> Optional[Tuple[int, int]]:
    res = None
    addend: Optional[Tuple[int, int]] = pt
    while k > 0:
        if k & 1:
            res = _pt_add(res, addend)
        addend = _pt_add(addend, addend)
        k >>= 1
    return res


def _parse_der_sig(sig: bytes) -> Tuple[int, int]:
    if len(sig) < 8 or sig[0] != 0x30:
        raise ValueError("Firma DER inválida")
    idx = 2
    if sig[1] & 0x80:
        nlen = sig[1] & 0x7F
        idx = 2 + nlen
    if sig[idx] != 0x02:
        raise ValueError("DER r inválido")
    r_len = sig[idx + 1]
    r = int.from_bytes(sig[idx + 2 : idx + 2 + r_len], "big")
    idx = idx + 2 + r_len
    if sig[idx] != 0x02:
        raise ValueError("DER s inválido")
    s_len = sig[idx + 1]
    s = int.from_bytes(sig[idx + 2 : idx + 2 + s_len], "big")
    return r, s


def verify_es256(pub_x: int, pub_y: int, message: bytes, der_sig: bytes) -> bool:
    try:
        r, s = _parse_der_sig(der_sig)
        if not (1 <= r < _N and 1 <= s < _N):
            return False
        if (pub_y * pub_y - (pub_x * pub_x * pub_x + _A * pub_x + _B)) % _P != 0:
            return False
        z = int.from_bytes(hashlib.sha256(message).digest(), "big")
        w = pow(s, -1, _N)
        u1 = (z * w) % _N
        u2 = (r * w) % _N
        pt = _pt_add(_pt_mul(u1, (_GX, _GY)), _pt_mul(u2, (pub_x, pub_y)))
        if pt is None:
            return False
        return (pt[0] % _N) == r
    except Exception:
        return False


# ---------- Persistencia SQLite ----------
def ensure_table(db_path: str) -> None:
    conn = sqlite3.connect(db_path)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS webauthn_credentials (
            id TEXT PRIMARY KEY,
            username TEXT NOT NULL,
            public_key_x TEXT NOT NULL,
            public_key_y TEXT NOT NULL,
            sign_count INTEGER NOT NULL DEFAULT 0,
            device_label TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            last_used_at TEXT DEFAULT ''
        )
    """)
    conn.commit()
    conn.close()


def list_credential_ids(db_path: str, username: Optional[str] = None) -> List[str]:
    ensure_table(db_path)
    conn = sqlite3.connect(db_path)
    if username:
        rows = conn.execute("SELECT id FROM webauthn_credentials WHERE username = ?", (username,)).fetchall()
    else:
        rows = conn.execute("SELECT id FROM webauthn_credentials").fetchall()
    conn.close()
    return [r[0] for r in rows]


def _purge_expired_challenges() -> None:
    now = time.time()
    expired = [k for k, v in _CHALLENGES.items() if now - v["ts"] > _CHALLENGE_TTL]
    for k in expired:
        _CHALLENGES.pop(k, None)


def issue_challenge(kind: str, rp_id: str, origin: str, username: str = "") -> str:
    _purge_expired_challenges()
    ch = b64u_encode(secrets.token_bytes(32))
    _CHALLENGES[ch] = {
        "kind": kind,
        "rp_id": rp_id,
        "origin": origin,
        "username": username,
        "ts": time.time(),
    }
    return ch


def _consume_challenge(ch: str, expected_kind: str) -> Dict[str, Any]:
    _purge_expired_challenges()
    meta = _CHALLENGES.pop(ch, None)
    if not meta or meta["kind"] != expected_kind:
        raise ValueError("Challenge WebAuthn caducado o inválido")
    return meta


def _parse_client_data(client_data_b64: str, expected_type: str, expected_origin: str) -> Tuple[bytes, Dict[str, Any]]:
    raw = b64u_decode(client_data_b64)
    obj = json.loads(raw.decode("utf-8"))
    if obj.get("type") != expected_type:
        raise ValueError("Tipo de clientDataJSON inválido")
    if obj.get("origin") != expected_origin:
        raise ValueError(f"Origen WebAuthn no coincide: {obj.get('origin')}")
    return raw, obj


def register_credential(
    db_path: str,
    username: str,
    client_data_b64: str,
    attestation_b64: str,
    expected_origin: str,
    expected_rp_id: str,
    device_label: str = "",
) -> str:
    raw_cd, cd = _parse_client_data(client_data_b64, "webauthn.create", expected_origin)
    meta = _consume_challenge(cd.get("challenge", ""), "register")
    if meta["rp_id"] != expected_rp_id:
        raise ValueError("rpId no coincide")

    att_raw = b64u_decode(attestation_b64)
    att_obj, _ = cbor_decode(att_raw, 0)
    auth_data: bytes = att_obj["authData"]

    rp_hash = auth_data[:32]
    if not hmac.compare_digest(rp_hash, hashlib.sha256(expected_rp_id.encode("utf-8")).digest()):
        raise ValueError("rpIdHash inválido")

    flags = auth_data[32]
    if not (flags & 0x01) or not (flags & 0x40):  # UP + AT
        raise ValueError("Flags de attestation inválidos")

    sign_count = struct.unpack_from(">I", auth_data, 33)[0]
    # 37..53 = AAGUID (16B), 53..55 = credIdLen (2B)
    cred_len = struct.unpack_from(">H", auth_data, 53)[0]
    cred_id = auth_data[55 : 55 + cred_len]
    cose_key, _ = cbor_decode(auth_data[55 + cred_len :], 0)

    # COSE: 1=kty(2 EC2), 3=alg(-7 ES256), -1=crv(1 P-256), -2=x, -3=y
    if cose_key.get(1) != 2 or cose_key.get(3) != -7 or cose_key.get(-1) != 1:
        raise ValueError("Algoritmo de clave pública no soportado (requiere ES256 P-256)")
    x_bytes: bytes = cose_key[-2]
    y_bytes: bytes = cose_key[-3]
    if len(x_bytes) != 32 or len(y_bytes) != 32:
        raise ValueError("Coordenadas P-256 inválidas")

    cred_b64 = b64u_encode(cred_id)
    now_iso = datetime.now().isoformat(timespec="seconds")
    ensure_table(db_path)
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        INSERT OR REPLACE INTO webauthn_credentials
        (id, username, public_key_x, public_key_y, sign_count, device_label, created_at, last_used_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (cred_b64, username, x_bytes.hex(), y_bytes.hex(), sign_count, device_label[:80], now_iso, now_iso),
    )
    conn.commit()
    conn.close()
    return cred_b64


def verify_assertion(
    db_path: str,
    credential_id_b64: str,
    client_data_b64: str,
    authenticator_data_b64: str,
    signature_b64: str,
    expected_origin: str,
    expected_rp_id: str,
) -> str:
    raw_cd, cd = _parse_client_data(client_data_b64, "webauthn.get", expected_origin)
    meta = _consume_challenge(cd.get("challenge", ""), "login")
    if meta["rp_id"] != expected_rp_id:
        raise ValueError("rpId no coincide")

    auth_data = b64u_decode(authenticator_data_b64)
    if len(auth_data) < 37:
        raise ValueError("authenticatorData inválido")
    if not hmac.compare_digest(auth_data[:32], hashlib.sha256(expected_rp_id.encode("utf-8")).digest()):
        raise ValueError("rpIdHash inválido")
    flags = auth_data[32]
    if not (flags & 0x01):  # UP
        raise ValueError("Presencia de usuario requerida")
    new_count = struct.unpack_from(">I", auth_data, 33)[0]

    ensure_table(db_path)
    conn = sqlite3.connect(db_path)
    row = conn.execute(
        "SELECT username, public_key_x, public_key_y, sign_count FROM webauthn_credentials WHERE id = ?",
        (credential_id_b64,),
    ).fetchone()
    if not row:
        conn.close()
        raise ValueError("Credencial biométrica no reconocida")

    username, x_hex, y_hex, prev_count = row
    if prev_count > 0 and new_count != 0 and new_count <= prev_count:
        conn.close()
        raise ValueError("Contador de firma inválido")

    sig = b64u_decode(signature_b64)
    signed_payload = auth_data + hashlib.sha256(raw_cd).digest()
    if not verify_es256(int(x_hex, 16), int(y_hex, 16), signed_payload, sig):
        conn.close()
        raise ValueError("Firma biométrica inválida")

    conn.execute(
        "UPDATE webauthn_credentials SET sign_count = ?, last_used_at = ? WHERE id = ?",
        (max(prev_count, new_count), datetime.now().isoformat(timespec="seconds"), credential_id_b64),
    )
    conn.commit()
    conn.close()
    return username
