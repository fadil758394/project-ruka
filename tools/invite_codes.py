"""Generate private invitation codes and seal short-lived catalog URLs."""
import hashlib
import secrets

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CONTEXT = b"ruka-catalog-v1"


def generate():
    return "RUKA-" + "-".join("".join(secrets.choice(ALPHABET) for _ in range(4)) for _ in range(4))


def material(code):
    raw = code.removeprefix("RUKA-").replace("-", "")
    if len(raw) != 16 or any(c not in ALPHABET for c in raw):
        raise ValueError("Malformed invitation code")
    return raw.encode("ascii")


def filename(code):
    return hashlib.sha256(b"ruka-lookup-v1:" + material(code)).hexdigest() + ".bin"


def seal(code, link):
    nonce = secrets.token_bytes(12)
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=nonce, info=CONTEXT).derive(material(code))
    return nonce + AESGCM(key).encrypt(nonce, link.encode("utf-8"), CONTEXT)
