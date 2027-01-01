"""Encryption at rest for the refresh tokens (reading Gmail, and sending the invitations) and for people's own Gemini keys.

Stored as {"v": 2, "ciphertext": ...} with a key derived from TOKEN_ENCRYPTION_KEY. Version 1 records (key derived
from SESSION_SECRET, the original scheme) can still be read, so an existing token keeps working; the next login
stores a version 2 record. On localhost without TOKEN_ENCRYPTION_KEY, new tokens are still written as version 1.

A Gemini key is encrypted with a key of its own for each person: copied into another person's row it cannot be opened.
"""
import base64

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

_INFO = {1: b"job-tracker/gmail-refresh-token/v1", 2: b"job-tracker/gmail-refresh-token/v2"}


_OWN_KEY_INFO = b"appltrack/gemini-key/v1\0"  # and the id of the person


class DecryptError(Exception):
    pass


def _derived(secret: str, info: bytes) -> Fernet:
    if not secret:
        raise ValueError("No encryption key is set")
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(secret.encode())
    return Fernet(base64.urlsafe_b64encode(key))


def _fernet(secret: str, version: int = 1) -> Fernet:
    return _derived(secret, _INFO[version])


def encrypt(plaintext: str, secret: str, version: int = 1) -> str:
    return _fernet(secret, version).encrypt(plaintext.encode()).decode()


def decrypt(ciphertext: str, secret: str, version: int = 1) -> str:
    try:
        return _fernet(secret, version).decrypt(ciphertext.encode()).decode()
    except (InvalidToken, ValueError) as e:  # wrong or missing key, or tampered data
        raise DecryptError("Could not decrypt the stored Gmail token (was the encryption key changed?)") from e


def seal_token(token: str, settings) -> dict:
    """The sync_state record for a refresh token."""
    if settings.token_encryption_key:
        return {"v": 2, "ciphertext": encrypt(token, settings.token_encryption_key, 2)}
    return {"v": 1, "ciphertext": encrypt(token, settings.session_secret, 1)}


def open_token(record: dict, settings) -> str:
    version = int(record.get("v") or 1)
    if version not in _INFO:
        raise DecryptError(f"Unknown token record version {version}")
    secret = settings.token_encryption_key if version == 2 else settings.session_secret
    return decrypt(record["ciphertext"], secret, version)


def _own_key_cipher(user_id: str, settings) -> Fernet:
    return _derived(settings.token_encryption_key or settings.session_secret, _OWN_KEY_INFO + str(user_id).encode())


def seal_key(key: str, user_id: str, settings) -> str:
    """This person's Gemini key, readable again only for this person."""
    return _own_key_cipher(user_id, settings).encrypt(key.encode()).decode()


def open_key(ciphertext: str, user_id: str, settings) -> str:
    try:
        return _own_key_cipher(user_id, settings).decrypt(ciphertext.encode()).decode()
    except (InvalidToken, ValueError) as e:
        raise DecryptError("Could not decrypt the stored key") from e
