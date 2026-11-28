
"""
Store and read AI provider API keys (voice + text), encrypted in the database.

Add a key (it asks for the key without showing it on screen):
    python api_keys.py add

List saved keys (keys are masked):
    python api_keys.py list

From backend code:
    from api_keys import get_active
    text = get_active("text")     # -> ApiCredential with .model_name, .base_url, .api_key (decrypted)
"""
import sys
from getpass import getpass

from dotenv import load_dotenv
from sqlalchemy import select

load_dotenv()  # reads backend/.env -> LAZARUS_SECRET_KEY

from crypto import mask  # noqa: E402
from models import ApiCredential, CredentialType, SessionLocal, create_tables  # noqa: E402


def add_credential(name, credential_type, model_name, base_url, api_key, description=None):
    """Save a new credential and make it the active one for its type."""
    ctype = CredentialType(credential_type)
    with SessionLocal() as db:
        # only one active credential per type
        for old in db.scalars(select(ApiCredential).where(ApiCredential.credential_type == ctype)):
            old.is_active = False
        cred = ApiCredential(name=name, description=description, credential_type=ctype,
                             model_name=model_name, base_url=base_url, api_key=api_key, is_active=True)
        db.add(cred)
        db.commit()
        return cred.id


def get_active(credential_type):
    """The credential the app should use for 'text' or 'voice'. The api_key comes back decrypted."""
    with SessionLocal() as db:
        cred = db.scalars(
            select(ApiCredential).where(
                ApiCredential.credential_type == CredentialType(credential_type),
                ApiCredential.is_active.is_(True),
            )
        ).first()
        if cred is None:
            raise LookupError(f"No active {credential_type} API key. Run: python api_keys.py add")
        db.expunge(cred)   # usable after the session closes
        return cred


def list_credentials():
    with SessionLocal() as db:
        for c in db.scalars(select(ApiCredential).order_by(ApiCredential.credential_type)):
            star = "*" if c.is_active else " "
            print(f"{star} [{c.credential_type.value:5}] {c.name:20} {c.model_name:28} {c.base_url:35} {mask(c.api_key)}")


if __name__ == "__main__":
    create_tables()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
    if cmd == "add":
        ctype = input("Type (text/voice): ").strip().lower()
        name = input("Name: ").strip()
        description = input("Description (optional): ").strip() or None
        model = input("Model name: ").strip()
        url = input("API URL: ").strip()
        key = getpass("API key (hidden): ").strip()
        new_id = add_credential(name, ctype, model, url, key, description)
        print(f"Saved credential #{new_id} ({ctype}), key {mask(key)}")
    else:
        list_credentials()
