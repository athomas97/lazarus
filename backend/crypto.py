
"""
Encryption for secrets stored in the database (API keys).

The encryption key itself is NEVER stored in the database or in git.
It comes from the environment variable LAZARUS_SECRET_KEY (put it in backend/.env).

Make a new key once with:
    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
"""
import os

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import String
from sqlalchemy.types import TypeDecorator


def _fernet() -> Fernet:
    key = os.environ.get("LAZARUS_SECRET_KEY")
    if not key:
        raise RuntimeError(
            "LAZARUS_SECRET_KEY is not set. Add it to backend/.env (see crypto.py for how to make one)."
        )
    return Fernet(key.encode())


class EncryptedString(TypeDecorator):
    """A text column that is encrypted on the way in and decrypted on the way out."""
    impl = String(512)
    cache_ok = True

    def process_bind_param(self, value, dialect):      # Python -> database
        if value is None:
            return None
        return _fernet().encrypt(value.encode()).decode()

    def process_result_value(self, value, dialect):    # database -> Python
        if value is None:
            return None
        try:
            return _fernet().decrypt(value.encode()).decode()
        except InvalidToken:
            raise RuntimeError("Could not decrypt an API key: LAZARUS_SECRET_KEY has changed.")


def mask(secret: str) -> str:
    """Show only the last 4 characters, e.g. for logs or a settings screen."""
    return "••••" + secret[-4:] if secret else ""
