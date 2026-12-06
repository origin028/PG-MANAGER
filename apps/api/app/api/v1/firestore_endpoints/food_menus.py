"""DATA_BACKEND=firestore: owner's weekly food menu editor (MenuEditor component). Photo upload
per meal is out of scope for the demo path -- has_image always false."""
from typing import Optional

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field

from app.core.exceptions import NotFoundError
from app.firestore_db import repo
from app.firestore_db.auth_deps import FSUser, require_fs_roles
from app.schemas.common import APIResponse

router = APIRouter()
OWNER_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER")


class FoodMenuCreateRequest(BaseModel):
    property_id: str
    day_of_week: str
    meal_type: str
    dishes: list[str] = Field(default_factory=list)
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    is_active: bool = True


class FoodMenuUpdateRequest(BaseModel):
    day_of_week: Optional[str] = None
    meal_type: Optional[str] = None
    dishes: Optional[list[str]] = None
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    is_active: Optional[bool] = None


def _own_property(property_id: str, current_user: FSUser) -> dict:
    prop = repo.get_property(property_id)
    if not prop or prop.get("company_id") != current_user.company_id:
        raise NotFoundError("Property not found.")
    return prop


def _own_menu_item(menu_id: str, current_user: FSUser) -> dict:
    item = repo.get_food_menu_item(menu_id)
    if not item:
        raise NotFoundError("Menu item not found.")
    _own_property(item["property_id"], current_user)
    return item


@router.get("", status_code=status.HTTP_200_OK)
def list_food_menu(property_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_property(property_id, current_user)
    items = repo.list_food_menu(property_id)
    return APIResponse(success=True, message=f"{len(items)} items.", data=items)


@router.post("", status_code=status.HTTP_201_CREATED)
def create_food_menu_item(payload: FoodMenuCreateRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_property(payload.property_id, current_user)
    item = repo.create_food_menu(property_id=payload.property_id, day_of_week=payload.day_of_week,
                                  meal_type=payload.meal_type, dishes=payload.dishes,
                                  start_time=payload.start_time, end_time=payload.end_time)
    return APIResponse(success=True, message="Menu item created.", data=item)


@router.patch("/{menu_id}", status_code=status.HTTP_200_OK)
def update_food_menu_item(menu_id: str, payload: FoodMenuUpdateRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_menu_item(menu_id, current_user)
    item = repo.update_food_menu_item(menu_id, payload.model_dump(exclude_none=True))
    return APIResponse(success=True, message="Menu item updated.", data=item)


@router.delete("/{menu_id}", status_code=status.HTTP_200_OK)
def delete_food_menu_item(menu_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_menu_item(menu_id, current_user)
    repo.delete_food_menu_item(menu_id)
    return APIResponse(success=True, message="Menu item deleted.", data={})
