# checkout-web (payment-link page): NOT DEPLOYED

This page is **not deployed and does not work with the live backend** (`DATA_BACKEND=firestore`). It calls
`/api/v1/payments/links/...`, which only the Postgres backend has, and its fallback server address is an old one.
Residents pay rent inside the app (Pay tab, UPI). Do not deploy this folder; it is kept only for a possible
Postgres/payment-gateway setup later.
