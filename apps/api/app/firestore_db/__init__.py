"""DATA_BACKEND=firestore: a no-cost datastore for the demo path (auth, residents, payments, kitchen).

Firestore's free tier (Spark/Blaze always-free quota) never bills for low read/write volume, unlike
Cloud SQL which bills a flat monthly fee just for existing. Collections are deliberately denormalized
so one screen load is one document read, not a query fan-out across tables.

This is a separate, self-contained slice of the app: it does not import SQLAlchemy, app.db.session, or
app.dependencies. See app/api/v1/firestore_endpoints/ for the routers that use this layer, and
app/core/config.py's DATA_BACKEND setting for the switch.
"""
