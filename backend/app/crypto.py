"""Encryption at rest for the Gmail refresh token (key derived from SESSION_SECRET)."""
import base64

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


class DecryptError(Exception):
    pass


def _fernet(secret: str) -> Fernet:
    if not secret:
        raise ValueError("SESSION_SECRET is not set")
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"job-tracker/gmail-refresh-token/v1").derive(
        secret.encode()
    )
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(plaintext: str, secret: str) -> str:
    return _fernet(secret).encrypt(plaintext.encode()).decode()


def decrypt(ciphertext: str, secret: str) -> str:
    try:
        return _fernet(secret).decrypt(ciphertext.encode()).decode()
    except InvalidToken as e:  # wrong SESSION_SECRET or tampered data
        raise DecryptError("Could not decrypt stored token (was SESSION_SECRET changed?)") from e
