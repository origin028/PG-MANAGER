"""DATA_BACKEND=firestore: the small cross-cutting endpoints every owner screen depends on
(the PG picker, the home-screen overview, the unread-notifications badge)."""
from fastapi import APIRouter, Depends, status

from app.firestore_db import repo
from app.firestore_db.auth_deps import FSUser, get_current_fs_user
from app.schemas.common import APIResponse

properties_router = APIRouter()
reports_router = APIRouter()
notifications_router = APIRouter()


@properties_router.get("", status_code=status.HTTP_200_OK)
def list_properties(current_user: FSUser = Depends(get_current_fs_user)):
    props = repo.list_properties(current_user.company_id)
    return [{"id": p["id"], "name": p["name"], "property_type": p.get("property_type"), "city": p.get("city")} for p in props]


@reports_router.get("/homes", status_code=status.HTTP_200_OK)
def get_homes_overview(current_user: FSUser = Depends(get_current_fs_user)):
    return APIResponse(success=True, message="Homes overview.", data=repo.homes_overview(current_user.company_id))


@notifications_router.get("/unread-count", status_code=status.HTTP_200_OK)
def unread_count(current_user: FSUser = Depends(get_current_fs_user)):
    # Push/in-app notifications aren't ported yet for the Firestore demo path; always 0 for now.
    return APIResponse(success=True, message="Unread count.", data={"unread_count": 0})
