from fastapi import APIRouter

from app.core.config import settings

from app.api.v1.endpoints import (
    attendance,
    complaints,
    expenses,
    food_menus,
    health,
    invoices,
    leads,
    notices,
    public,
    announcements,
    audit_logs,
    receipts,
    settings as settings_ep,
    staff,
    users,
)

FIRESTORE = settings.DATA_BACKEND.strip().lower() == "firestore"

if FIRESTORE:
    # No-cost demo path: auth, residents, payments, kitchen, beds, properties, reports and
    # notifications are served from Firestore. Everything else below still expects Postgres and
    # is left mounted for later (see app/firestore_db/__init__.py and CHANGES_SUMMARY follow-up).
    from app.api.v1.firestore_endpoints import auth, beds, kitchen, misc, payments, resident_mobile, residents
    from app.api.v1.firestore_endpoints import rooms as rooms_module

    properties_router, reports_router, notifications_router = misc.properties_router, misc.reports_router, misc.notifications_router
    deposits_router = None  # the firestore residents router already serves /residents/{id}/deposit
    rooms_router, company_router = rooms_module.router, misc.company_router
else:
    from app.api.v1.endpoints import auth, beds, deposits, kitchen, notifications, payments, properties, reports, resident_mobile, residents
    from app.api.v1.endpoints import company as company_module
    from app.api.v1.endpoints import rooms as rooms_module

    properties_router, reports_router, notifications_router, deposits_router = (
        properties.router, reports.router, notifications.router, deposits.router,
    )
    rooms_router, company_router = rooms_module.router, company_module.router

v1_router = APIRouter()

v1_router.include_router(health.router, tags=["Health"])
v1_router.include_router(public.router, prefix="/public", tags=["Public website"])
v1_router.include_router(company_router, prefix="/company", tags=["Company & Bed Capacity"])
v1_router.include_router(auth.router, prefix="/auth", tags=["Authentication & Session"])
v1_router.include_router(resident_mobile.router, prefix="/resident", tags=["Resident Mobile App"])
v1_router.include_router(properties_router, prefix="/properties", tags=["Properties & Scoping"])
v1_router.include_router(users.router, prefix="/users", tags=["Users & Staff Access"])
v1_router.include_router(rooms_router, prefix="/rooms", tags=["Rooms"])
v1_router.include_router(beds.router, prefix="/beds", tags=["Beds & Allocations"])
v1_router.include_router(residents.router, prefix="/residents", tags=["Residents & KYC"])
if deposits_router is not None:
    v1_router.include_router(deposits_router, prefix="/residents", tags=["Security Deposit"])
v1_router.include_router(invoices.router, prefix="/invoices", tags=["Invoices & Billing"])
v1_router.include_router(payments.router, prefix="/payments", tags=["Payments & Ledger"])
v1_router.include_router(receipts.router, prefix="/receipts", tags=["Receipts & Invoicing"])
v1_router.include_router(complaints.router, prefix="/complaints", tags=["Complaints & Maintenance"])
v1_router.include_router(expenses.router, prefix="/expenses", tags=["Expenses"])
v1_router.include_router(announcements.router, prefix="/announcements", tags=["Announcements"])
v1_router.include_router(announcements.router, prefix="/announcement", tags=["Announcements"])
v1_router.include_router(kitchen.router, prefix="/kitchen", tags=["Kitchen & Meal Passes"])
v1_router.include_router(food_menus.router, prefix="/food-menus", tags=["Food Menu"])
v1_router.include_router(staff.router, prefix="/staff", tags=["Staff"])
v1_router.include_router(leads.router, prefix="/leads", tags=["Leads & CRM"])
v1_router.include_router(notices.router, prefix="/notices", tags=["Notices & Broadcasts"])
v1_router.include_router(notifications_router, prefix="/notifications", tags=["Notifications"])
v1_router.include_router(reports_router, prefix="/reports", tags=["Reports & Analytics"])
v1_router.include_router(settings_ep.router, prefix="/settings", tags=["Settings & Enterprise"])
v1_router.include_router(attendance.router, prefix="/attendance", tags=["Attendance (Fingerprint)"])
v1_router.include_router(audit_logs.router, prefix="/audit-logs", tags=["Audit & Security"])
