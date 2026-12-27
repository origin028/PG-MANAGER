"""DATA_BACKEND=firestore: owner's weekly food menu editor (MenuEditor component). Photo upload
per meal is stored inline on a Firestore document (base64, under the 1 MiB doc limit), the same
way KYC photos are -- no Cloud Storage bucket, so it stays on the free Spark plan."""
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, File, Response, UploadFile, status
from pydantic import BaseModel, Field

from app.core.meal_times import refuse_overlap, tidy_times
from app.core.exceptions import BadRequestError, NotFoundError
from app.firestore_db import meals, repo
from app.firestore_db.auth_deps import FSUser, get_current_fs_user, may_manage, require_fs_roles
from app.schemas.common import APIResponse

router = APIRouter()
MENU_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER", "KITCHEN")
MEALS = (*meals.MEALS, "SNACKS")


Dish = Annotated[str, Field(max_length=200)]


class FoodMenuCreateRequest(BaseModel):
    property_id: str
    day_of_week: str
    meal_type: str
    dishes: list[Dish] = Field(default_factory=list, max_length=50)
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    is_active: bool = True


class FoodMenuUpdateRequest(BaseModel):
    day_of_week: Optional[str] = None
    meal_type: Optional[str] = None
    dishes: Optional[list[Dish]] = Field(default=None, max_length=50)
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    is_active: Optional[bool] = None


def _own_property(property_id: str, current_user: FSUser) -> dict:
    prop = repo.get_property(property_id)
    if not prop or prop.get("company_id") != current_user.company_id or not may_manage(current_user, prop["id"]):
        raise NotFoundError("Property not found.")
    return prop


def _own_menu_item(menu_id: str, current_user: FSUser) -> dict:
    item = repo.get_food_menu_item(menu_id)
    if not item:
        raise NotFoundError("Menu item not found.")
    _own_property(item["property_id"], current_user)
    return item


def _check(fields: dict) -> dict:
    """Same spelling for every day, meal and time, so the app, the menu and the meal pass agree."""
    for key, known in (("day_of_week", meals.DAYS), ("meal_type", MEALS)):
        fields[key] = fields[key].strip().upper()
        if fields[key] not in known:
            raise BadRequestError(f"'{fields[key]}' is not one of {', '.join(known).lower()}.")
    fields["start_time"], fields["end_time"] = tidy_times(fields["meal_type"], fields.get("start_time"), fields.get("end_time"))
    if fields.get("property_id"):
        same_day = [m for m in repo.list_food_menu(fields["property_id"])
                    if m.get("day_of_week") == fields["day_of_week"] and m.get("id") != fields.get("id")]
        refuse_overlap(fields["meal_type"], fields["start_time"], fields["end_time"], same_day)
    return fields


@router.get("", status_code=status.HTTP_200_OK)
def list_food_menu(property_id: str, current_user: FSUser = Depends(require_fs_roles(*MENU_ROLES))):
    _own_property(property_id, current_user)
    items = repo.list_food_menu(property_id)
    return APIResponse(success=True, message=f"{len(items)} items.", data=items)


@router.post("", status_code=status.HTTP_201_CREATED)
def create_food_menu_item(payload: FoodMenuCreateRequest, current_user: FSUser = Depends(require_fs_roles(*MENU_ROLES))):
    _own_property(payload.property_id, current_user)
    item = repo.create_food_menu(**_check(payload.model_dump()))
    return APIResponse(success=True, message="Menu item created.", data=item)


@router.patch("/{menu_id}", status_code=status.HTTP_200_OK)
def update_food_menu_item(menu_id: str, payload: FoodMenuUpdateRequest, current_user: FSUser = Depends(require_fs_roles(*MENU_ROLES))):
    item = _own_menu_item(menu_id, current_user)
    # Only the times can be cleared; a null anywhere else means "leave it".
    patch = {k: v for k, v in payload.model_dump(exclude_unset=True).items() if v is not None or k in ("start_time", "end_time")}
    if patch.keys() & {"day_of_week", "meal_type", "start_time", "end_time"}:
        checked = _check({**item, **patch})
        patch = {k: checked[k] for k in patch}
    item = repo.update_food_menu_item(menu_id, patch)
    return APIResponse(success=True, message="Menu item updated.", data=item)


@router.delete("/{menu_id}", status_code=status.HTTP_200_OK)
def delete_food_menu_item(menu_id: str, current_user: FSUser = Depends(require_fs_roles(*MENU_ROLES))):
    _own_menu_item(menu_id, current_user)
    repo.delete_food_menu_item(menu_id)
    return APIResponse(success=True, message="Menu item deleted.", data={})


@router.post("/{menu_id}/image", status_code=status.HTTP_200_OK)
async def upload_menu_image(menu_id: str, photo: UploadFile = File(...),
                            current_user: FSUser = Depends(require_fs_roles(*MENU_ROLES))):
    import base64

    _own_menu_item(menu_id, current_user)
    content = await photo.read()
    kind = (photo.content_type or "").lower()
    if not content or not (content[:3] == b"\xff\xd8\xff" or content[:8] == b"\x89PNG\r\n\x1a\n"):
        raise BadRequestError("Pick a JPG or PNG photo.")
    if len(content) > repo.MAX_KYC_DOC_BYTES:
        raise BadRequestError(f"That photo is too large ({len(content) // 1024} KB). Use one under 700 KB.")
    from app.firestore_db.client import db

    db().collection("meal_photos").document(menu_id).set({
        "content_type": kind if kind in ("image/jpeg", "image/png") else "image/jpeg",
        "data_b64": base64.b64encode(content).decode("ascii"), "uploaded_at": repo.now_iso(),
    })
    repo.update_food_menu_item(menu_id, {"has_image": True})
    return APIResponse(success=True, message="Photo added.", data={"has_image": True})


@router.get("/{menu_id}/image", status_code=status.HTTP_200_OK)
def get_menu_image(menu_id: str, current_user: FSUser = Depends(get_current_fs_user)):
    import base64

    from app.firestore_db.client import db

    item = repo.get_food_menu_item(menu_id)
    prop = repo.get_property(item["property_id"]) if item else None
    elsewhere = current_user.resident.get("property_id") != (item or {}).get("property_id") if current_user.resident \
        else not may_manage(current_user, (item or {}).get("property_id"))
    if not item or not prop or prop.get("company_id") != current_user.company_id or elsewhere:
        raise NotFoundError("No photo for this meal.")
    snap = db().collection("meal_photos").document(menu_id).get()
    if not snap.exists:
        raise NotFoundError("No photo for this meal.")
    d = snap.to_dict()
    return Response(content=base64.b64decode(d["data_b64"]), media_type=d.get("content_type") or "image/jpeg",
                    headers={"Cache-Control": "private, max-age=3600"})
