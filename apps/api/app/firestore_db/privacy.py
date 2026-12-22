"""DATA_BACKEND=firestore: consent records for ID uploads and account deletion requests.

Deletion is never automatic: the request lands in the owner's alerts and the owner decides, because
rent and payment records may have to be kept by law even after a resident leaves."""
import re
from typing import Optional

from app.core.config import settings
from app.core.exceptions import BadRequestError
from app.firestore_db.client import db
from app.firestore_db.ops import notify_owners
from app.firestore_db.repo import now_iso, update_resident

DELETION_KIND = "ACCOUNT_DELETION_REQUEST"
_VERSION = re.compile(r"[\w.-]{1,32}")


def consent_fields(version: object) -> dict:
    """What to store on the resident when they ticked "I agree" before sending ID photos: the policy
    version their app showed (as sent, if it looks like a version) and the server's own time."""
    if not isinstance(version, str) or not _VERSION.fullmatch(version.strip()):
        return {}
    return {"kyc_consent_version": version.strip(), "kyc_consent_at": now_iso()}


def photo_consent(photos: dict, version: object) -> dict:
    """consent_fields() for a form carrying ID photos. With REQUIRE_ID_PHOTO_CONSENT on, photos sent without
    the "I agree" box are refused (older apps never send it, so it stays off until every phone is updated)."""
    consent = consent_fields(version)
    if photos and not consent and settings.REQUIRE_ID_PHOTO_CONSENT:
        raise BadRequestError("Please tick \"I agree\" to let us keep your ID photos, then send them again. "
                              "If you don't see that box, update the app.")
    return consent


def request_deletion(resident: dict, *, source: str, reason: Optional[str] = None) -> None:
    """Marks the request on the resident and alerts the owner once (repeats fold into the same alert)."""
    name = resident.get("full_name") or "A resident"
    where = "from the website form. Confirm it is really them before acting" if source == "WEBSITE" else "in the app"
    note = f" Reason: {reason.strip()[:300]}" if reason and reason.strip() else ""
    update_resident(resident["id"], {"deletion_requested_at": now_iso(), "deletion_request_source": source})
    notify_owners(resident["company_id"], title=f"Account deletion request: {name}",
                  body=f"{name} asked for their account and data to be deleted, {where}. Payment records you must keep "
                       f"can stay; remove the rest.{note}",
                  kind=DELETION_KIND, link=f"/manage/resident/{resident['id']}", dedupe_key=f"{DELETION_KIND}:{resident['id']}",
                  property_id=resident.get("property_id"))


def residents_with_phone(phone: str) -> list[dict]:
    rows = db().collection("residents").where("phone", "==", phone).limit(10).stream()
    return [{**(r.to_dict() or {}), "id": r.id} for r in rows]
