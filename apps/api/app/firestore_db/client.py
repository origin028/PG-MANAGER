"""Lazy Firestore client singleton. Not constructed at import time: Cloud Run supplies credentials
via its attached service account automatically (Application Default Credentials), so no key file
or extra config is needed there. Locally, `gcloud auth application-default login` is enough.
"""
from functools import lru_cache


@lru_cache(maxsize=1)
def db():
    from google.cloud import firestore

    return firestore.Client()
