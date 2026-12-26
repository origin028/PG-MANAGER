"""Lazy Firestore client singleton. Not constructed at import time: Cloud Run supplies credentials
via its attached service account automatically (Application Default Credentials), so no key file
or extra config is needed there. Locally, `gcloud auth application-default login` is enough.

Every part of the app and every script gets its client here, so FIRESTORE_DATABASE decides for all of
them which database of the project is read and written (a staging service uses its own).
"""
from functools import lru_cache


def database_name() -> str:
    from app.core.config import settings

    return (settings.FIRESTORE_DATABASE or "").strip() or "(default)"


@lru_cache(maxsize=1)
def db():
    from google.cloud import firestore

    return firestore.Client(database=database_name())
