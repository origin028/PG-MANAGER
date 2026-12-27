from fastapi import APIRouter

from app.core.config import settings

from app.api.v1.endpoints import health

FIRESTORE = settings.DATA_BACKEND.strip().lower() == "firestore"

if FIRESTORE:
    # Everything is served from Firestore. The Postgres-only /users, /notices and /audit-logs routes
    # are not mounted here: nothing in the app calls /users or /notices, and their Postgres code would
    # crash without a database. Attendance needs a fingerprint machine, which this deployment has not
    # got: /attendance stays empty for older app builds, and /health tells newer ones to hide it.
    from app.api.v1.firestore_endpoints import (
        attendance, auth, beds, complaints, expenses, food_menus, kitchen, misc, payments,
        resident_mobile, residents, settings_ep, staff,
    )
    from app.api.v1.firestore_endpoints import announcements as announcements_module
    from app.api.v1.firestore_endpoints import rooms as rooms_module

    properties_router, reports_router, notifications_router = misc.properties_router, misc.reports_router, misc.notifications_router
    deposits_router = None  # the firestore residents router already serves /residents/{id}/deposit
    rooms_router, company_router = rooms_module.router, misc.company_router
    announcements_router = announcements_module.router
    from app.api.v1.firestore_endpoints import extras

    invoices_router = extras.invoices_router
    leads_router, public_router, receipts_router = extras.leads_router, extras.public_router, extras.receipts_router
    reports_router.add_api_route("/finance", extras.finance, methods=["GET"])
    reports_router.add_api_route("/payments/export", extras.export_payments, methods=["GET"])
    reports_router.add_api_route("/occupancy/export", extras.export_occupancy, methods=["GET"])
    reports_router.add_api_route("/accounts/export", extras.export_accounts, methods=["GET"])
    extras.install_notifications(notifications_router)
    expenses_router = expenses.router
    users_router = notices_router = None
    from app.api.v1.firestore_endpoints import audit_logs as fs_audit_logs

    audit_logs_router = fs_audit_logs.router
    from app.api.v1.firestore_endpoints import privacy as privacy_module

    resident_mobile.router.include_router(privacy_module.resident_router)
    from app.api.v1.firestore_endpoints import jobs as jobs_module

    jobs_router = jobs_module.router
    public_router.include_router(privacy_module.public_router)
else:
    from app.api.v1.endpoints import (
        attendance, audit_logs, auth, beds, complaints, deposits, expenses, food_menus, invoices, kitchen, leads,
        notices, notifications, payments, properties, public, receipts, reports, resident_mobile, residents, staff, users,
    )
    from app.api.v1.endpoints import announcements as announcements_module
    from app.api.v1.endpoints import company as company_module
    from app.api.v1.endpoints import rooms as rooms_module
    from app.api.v1.endpoints import settings as settings_ep

    properties_router, reports_router, notifications_router, deposits_router = (
        properties.router, reports.router, notifications.router, deposits.router,
    )
    rooms_router, company_router = rooms_module.router, company_module.router
    announcements_router = announcements_module.router
    invoices_router = invoices.router
    leads_router, public_router, receipts_router = leads.router, public.router, receipts.router
    expenses_router, users_router, notices_router = expenses.router, users.router, notices.router
    audit_logs_router = audit_logs.router
    jobs_router = None

v1_router = APIRouter()

v1_router.include_router(health.router, tags=["Health"])
v1_router.include_router(public_router, prefix="/public", tags=["Public website"])
v1_router.include_router(company_router, prefix="/company", tags=["Company & Bed Capacity"])
v1_router.include_router(auth.router, prefix="/auth", tags=["Authentication & Session"])
v1_router.include_router(resident_mobile.router, prefix="/resident", tags=["Resident Mobile App"])
v1_router.include_router(properties_router, prefix="/properties", tags=["Properties & Scoping"])
if users_router is not None:
    v1_router.include_router(users_router, prefix="/users", tags=["Users & Staff Access"])
v1_router.include_router(rooms_router, prefix="/rooms", tags=["Rooms"])
v1_router.include_router(beds.router, prefix="/beds", tags=["Beds & Allocations"])
v1_router.include_router(residents.router, prefix="/residents", tags=["Residents & KYC"])
if deposits_router is not None:
    v1_router.include_router(deposits_router, prefix="/residents", tags=["Security Deposit"])
v1_router.include_router(invoices_router, prefix="/invoices", tags=["Invoices & Billing"])
v1_router.include_router(payments.router, prefix="/payments", tags=["Payments & Ledger"])
v1_router.include_router(receipts_router, prefix="/receipts", tags=["Receipts & Invoicing"])
v1_router.include_router(complaints.router, prefix="/complaints", tags=["Complaints & Maintenance"])
v1_router.include_router(expenses_router, prefix="/expenses", tags=["Expenses"])
v1_router.include_router(announcements_router, prefix="/announcements", tags=["Announcements"])
v1_router.include_router(announcements_router, prefix="/announcement", tags=["Announcements"])
v1_router.include_router(kitchen.router, prefix="/kitchen", tags=["Kitchen & Meal Passes"])
v1_router.include_router(food_menus.router, prefix="/food-menus", tags=["Food Menu"])
v1_router.include_router(staff.router, prefix="/staff", tags=["Staff"])
v1_router.include_router(leads_router, prefix="/leads", tags=["Leads & CRM"])
if notices_router is not None:
    v1_router.include_router(notices_router, prefix="/notices", tags=["Notices & Broadcasts"])
v1_router.include_router(notifications_router, prefix="/notifications", tags=["Notifications"])
v1_router.include_router(reports_router, prefix="/reports", tags=["Reports & Analytics"])
v1_router.include_router(settings_ep.router, prefix="/settings", tags=["Settings & Enterprise"])
v1_router.include_router(attendance.router, prefix="/attendance", tags=["Attendance (Fingerprint)"])
if audit_logs_router is not None:
    v1_router.include_router(audit_logs_router, prefix="/audit-logs", tags=["Audit & Security"])
if jobs_router is not None:
    v1_router.include_router(jobs_router, prefix="/jobs", tags=["Scheduled jobs"])
