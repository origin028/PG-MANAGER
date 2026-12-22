"""DATA_BACKEND=firestore: /expenses -- add, list, edit and delete what a home spends. Same paths and
reply shapes as the Postgres routes; amounts in whole paise underneath (app/firestore_db/expenses.py)."""
import datetime as dt
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field, field_validator

from app.core.exceptions import NotFoundError
from app.firestore_db import expenses, repo
from app.firestore_db.auth_deps import FSUser, require_fs_roles
from app.firestore_db.fsutil import today_iso
from app.schemas.common import APIResponse

router = APIRouter()
OWNER_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER")
AMOUNT = dict(gt=0, le=Decimal("99999999.99"), max_digits=10, decimal_places=2)  # rupees, at most 2 decimals


def _upper_in(allowed: tuple):
    def check(v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        v = v.strip().upper()
        if v not in allowed:
            raise ValueError(f"must be one of {', '.join(allowed)}")
        return v
    return check


class ExpenseIn(BaseModel):
    property_id: str = Field(min_length=1, max_length=64)
    category: str = "OTHER"
    title: str = Field(min_length=1, max_length=200)
    amount: Decimal = Field(**AMOUNT)
    method: str = "UPI"
    date: dt.date = Field(default_factory=lambda: dt.date.fromisoformat(today_iso()))  # today at the PG
    notes: Optional[str] = Field(default=None, max_length=2000)
    idempotency_key: Optional[str] = Field(default=None, max_length=100)

    _category = field_validator("category")(_upper_in(expenses.CATEGORIES))
    _method = field_validator("method")(_upper_in(expenses.METHODS))


class ExpensePatch(BaseModel):
    category: Optional[str] = None
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    amount: Optional[Decimal] = Field(default=None, **AMOUNT)
    method: Optional[str] = None
    date: Optional[dt.date] = None
    notes: Optional[str] = Field(default=None, max_length=2000)

    _category = field_validator("category")(_upper_in(expenses.CATEGORIES))
    _method = field_validator("method")(_upper_in(expenses.METHODS))


def _actor(u: FSUser) -> dict:
    return {"id": u.id, "name": u.full_name}


def _homes(u: FSUser) -> list[dict]:
    """The homes this login may see: every home of the company, or a manager's assigned ones."""
    props = repo.list_properties(u.company_id)
    if u.role_name != "SUPER_ADMIN" and u.property_ids:
        props = [p for p in props if p["id"] in u.property_ids]
    return props


def _home(property_id: str, u: FSUser) -> dict:
    prop = next((p for p in _homes(u) if p["id"] == property_id), None)
    if not prop:
        raise NotFoundError("Property not found.")
    return prop


def _mine(expense_id: str, u: FSUser) -> dict:
    e = expenses.get(expense_id, u.company_id)
    if e["property_id"] not in {p["id"] for p in _homes(u)}:
        raise NotFoundError("Expense record not found.")
    return e


@router.post("", status_code=status.HTTP_201_CREATED)
def create_expense(payload: ExpenseIn, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    prop = _home(payload.property_id, current_user)
    e = expenses.create(
        company_id=current_user.company_id, prop=prop, actor=_actor(current_user), category=payload.category,
        title=payload.title.strip(), amount_paise=expenses.to_paise(payload.amount), method=payload.method,
        date=payload.date.isoformat(), notes=(payload.notes or "").strip() or None, repeat_key=payload.idempotency_key)
    return APIResponse(success=True, message=f"Expense '{e['title']}' recorded successfully.", data=e)


@router.get("", status_code=status.HTTP_200_OK)
def list_expenses(property_id: Optional[str] = Query(None, max_length=64), category: Optional[str] = Query(None, max_length=50),
                  date_from: Optional[dt.date] = Query(None), date_to: Optional[dt.date] = Query(None),
                  current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    ids = [_home(property_id, current_user)["id"]] if property_id else [p["id"] for p in _homes(current_user)]
    items = expenses.list_for(ids, category=category.strip().upper() if category else None,
                              date_from=date_from.isoformat() if date_from else None,
                              date_to=date_to.isoformat() if date_to else None)
    total = sum(e["amount_paise"] for e in items)
    return APIResponse(success=True, message=f"Retrieved {len(items)} expense records.",
                       data={"expenses": items, "total_amount": total / 100, "total_paise": total, "count": len(items)})


@router.get("/{expense_id}", status_code=status.HTTP_200_OK)
def get_expense(expense_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    return APIResponse(success=True, message="Expense details retrieved successfully.", data=_mine(expense_id, current_user))


@router.patch("/{expense_id}", status_code=status.HTTP_200_OK)
def update_expense(expense_id: str, payload: ExpensePatch, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _mine(expense_id, current_user)
    sent = payload.model_dump(exclude_unset=True)
    patch = {k: v for k, v in sent.items() if v is not None or k == "notes"}
    if "amount" in patch:
        patch["amount_paise"] = expenses.to_paise(patch.pop("amount"))
    if "date" in patch:
        patch["date"] = patch["date"].isoformat()
    if "title" in patch:
        patch["title"] = patch["title"].strip()
    if "notes" in patch:
        patch["notes"] = (patch["notes"] or "").strip() or None
    e = expenses.update(expense_id, current_user.company_id, patch, _actor(current_user))
    return APIResponse(success=True, message="Expense updated successfully.", data=e)


@router.delete("/{expense_id}", status_code=status.HTTP_200_OK)
def delete_expense(expense_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    e = _mine(expense_id, current_user)
    expenses.delete(expense_id, current_user.company_id, _actor(current_user))
    return APIResponse(success=True, message=f"Expense '{e['title']}' deleted successfully.", data={"deleted_id": expense_id})
