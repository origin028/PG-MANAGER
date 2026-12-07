import uuid
from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import parse_qs, urlparse

import sqlalchemy as sa

from app.models.invoice import Invoice
from app.models.property import Property
from app.models.receipt import Receipt
from tests.test_upi_rent_payments import make_token_header, upi_test_context  # noqa: F401


class TestDirectUpi8000BillWorkflow:
    """End-to-end backend tests covering the Rs 8,000 New Bill -> Direct UPI Intent -> UTR Verification -> Receipt flow."""

    def test_centralized_upi_merchant_config_uses_verified_values_without_invented_mc(
        self, client, upi_test_context
    ):
        res_headers = make_token_header(
            upi_test_context["res1_user_id"], "RESIDENT", upi_test_context["company_id"]
        )
        res2_headers = make_token_header(
            upi_test_context["res2_user_id"], "RESIDENT", upi_test_context["company_id"]
        )
        cfg_res = client.get("/api/v1/payments/upi/config", headers=res_headers)
        assert cfg_res.status_code == 200, cfg_res.text
        cfg = cfg_res.json()["data"]

        assert cfg["payee_vpa"] == "vyapar.178604511536@hdfcbank"
        assert cfg["payee_name"] == "SMART GROUP PG S"
        assert cfg["currency"] == "INR"
        assert cfg["merchant_code"] is None

        pkgs = {app["id"]: app["package_name"] for app in cfg["supported_apps"]}
        assert pkgs["google_pay"] == "com.google.android.apps.nbu.paisa.user"
        assert pkgs["phonepe"] == "com.phonepe.app"
        assert pkgs["navi"] == "com.naviapp"

    def test_owner_creates_8000_bill_resident_pays_via_upi_and_owner_confirms_with_utr(
        self, client, upi_test_context
    ):
        mgr_headers = make_token_header(
            upi_test_context["manager_user_id"], "PROPERTY_MANAGER", upi_test_context["company_id"]
        )
        res_headers = make_token_header(
            upi_test_context["res1_user_id"], "RESIDENT", upi_test_context["company_id"]
        )
        res2_headers = make_token_header(
            upi_test_context["res2_user_id"], "RESIDENT", upi_test_context["company_id"]
        )

        # 1. Owner/Manager creates a real Rs 8,000 New Bill
        bill_res = client.post(
            "/api/v1/invoices",
            json={
                "property_id": str(upi_test_context["prop_id"]),
                "resident_id": str(upi_test_context["res1_id"]),
                "invoice_type": "MAINTENANCE",
                "billing_month": "2026-12",
                "amount": 8000.00,
                "due_date": str(date.today() + timedelta(days=7)),
                "notes": "Rs 8,000 Direct UPI test bill",
            },
            headers=mgr_headers,
        )
        assert bill_res.status_code == 201, bill_res.text
        inv_created = bill_res.json()["data"]
        inv_id = inv_created["id"]
        assert Decimal(str(inv_created["amount"])) == Decimal("8000.00")
        assert inv_created["status"] == "PENDING"

        # 2. Resident sees exact Rs 8,000 balance (zero gateway/convenience fee added)
        list_res = client.get("/api/v1/resident/invoices", headers=res_headers)
        assert list_res.status_code == 200
        res_inv = next((i for i in list_res.json()["data"] if i["id"] == inv_id), None)
        assert res_inv is not None
        assert res_inv["amount"] == 8000.00
        assert res_inv["outstanding_balance"] == 8000.00
        assert res_inv["can_pay"] is True

        # Other resident cannot initiate payment for Resident 1's Rs 8,000 bill
        other_res_init = client.post(
            "/api/v1/payments/upi/initiate",
            json={"invoice_id": inv_id},
            headers=res2_headers,
        )
        assert other_res_init.status_code == 403

        # 3. Resident initiates Direct UPI Intent (client-supplied amount mismatch is ignored)
        idem_key = f"upi-8000-{uuid.uuid4().hex[:8]}"
        init_res = client.post(
            "/api/v1/payments/upi/initiate",
            json={
                "invoice_id": inv_id,
                "idempotency_key": idem_key,
                "app_name": "Navi",
                "package_name": "com.naviapp",
                "amount": 1.00,  # untrusted client field ignored
            },
            headers=res_headers,
        )
        assert init_res.status_code == 201, init_res.text
        init_data = init_res.json()["data"]
        payment_id = init_data["payment_id"]
        txn_ref = init_data["transaction_ref"]

        assert init_data["amount"] == 8000.00
        assert init_data["currency"] == "INR"
        assert init_data["payee_vpa"] == "vyapar.178604511536@hdfcbank"
        assert init_data["payee_name"] == "SMART GROUP PG S"
        assert init_data["merchant_code"] is None
        assert init_data["apps"]["google_pay"]["package_name"] == "com.google.android.apps.nbu.paisa.user"
        assert init_data["apps"]["phonepe"]["package_name"] == "com.phonepe.app"
        assert init_data["apps"]["navi"]["package_name"] == "com.naviapp"

        parsed_uri = parse_qs(urlparse(init_data["upi_uri"]).query)
        assert parsed_uri["pa"] == ["vyapar.178604511536@hdfcbank"]
        assert parsed_uri["pn"] == ["SMART GROUP PG S"]
        assert parsed_uri["am"] == ["8000.00"]
        assert parsed_uri["cu"] == ["INR"]
        assert parsed_uri["tr"] == [txn_ref]
        assert "mc" not in parsed_uri

        # Duplicate initiation with same idempotency_key returns existing attempt without creating a second row
        dup_init = client.post(
            "/api/v1/payments/upi/initiate",
            json={"invoice_id": inv_id, "idempotency_key": idem_key},
            headers=res_headers,
        )
        assert dup_init.status_code == 201
        assert dup_init.json()["data"]["payment_id"] == payment_id
        assert dup_init.json()["data"]["transaction_ref"] == txn_ref

        # 4. UPI App returns SUCCESS -> must stay PENDING_VERIFICATION, invoice stays unpaid
        cb_res = client.post(
            "/api/v1/payments/upi/response",
            json={
                "payment_id": payment_id,
                "status": "SUCCESS",
                "txn_ref": txn_ref,
                "upi_txn_id": "NPCI8000CLAIM01",
                "response_code": "00",
                "app_package": "com.naviapp",
            },
            headers=res_headers,
        )
        assert cb_res.status_code == 200
        cb_data = cb_res.json()["data"]
        assert cb_data["status"] == "PENDING_VERIFICATION"
        assert cb_data["is_settled"] is False
        assert cb_data["receipt_id"] is None

        # Owner sees pending verification payment in GET /payments
        pending_list = client.get(
            f"/api/v1/payments?property_id={upi_test_context['prop_id']}&page_size=100",
            headers=mgr_headers,
        )
        assert pending_list.status_code == 200
        listed_pay = next((p for p in pending_list.json()["data"]["items"] if p["id"] == payment_id), None)
        assert listed_pay is not None
        assert listed_pay["status"] == "PENDING_VERIFICATION"
        assert listed_pay["transaction_ref"] == txn_ref
        assert listed_pay["client_upi_txn_id"] == "NPCI8000CLAIM01"
        assert listed_pay["app_package"] == "com.naviapp"
        assert listed_pay["is_settled"] is False

        # Resident cannot self-settle their own payment via admin-settle
        self_settle = client.post(
            f"/api/v1/payments/upi/{payment_id}/admin-settle",
            json={"bank_reference": "SELF-UTR-0001"},
            headers=res_headers,
        )
        assert self_settle.status_code == 403

        # 5. Owner verifies bank credit and settles with actual UTR -> PAID + 1 Receipt
        settle_res = client.post(
            f"/api/v1/payments/upi/{payment_id}/admin-settle",
            json={"bank_reference": "UTR8000HDFC123456", "notes": "Verified Rs 8,000 credit"},
            headers=mgr_headers,
        )
        assert settle_res.status_code == 200, settle_res.text
        settled = settle_res.json()["data"]
        assert settled["status"] == "PAID"
        assert settled["is_settled"] is True
        assert settled["bank_reference"] == "UTR8000HDFC123456"
        receipt_id = settled["receipt_id"]
        assert receipt_id is not None
        assert settled["receipt_number"].startswith("RCT-UPI-")

        # Repeated settle call is idempotent and does not issue a duplicate receipt
        settle_again = client.post(
            f"/api/v1/payments/upi/{payment_id}/admin-settle",
            json={"bank_reference": "UTR8000HDFC123456"},
            headers=mgr_headers,
        )
        assert settle_again.status_code == 200
        assert settle_again.json()["data"]["receipt_id"] == receipt_id

        # 6. Verify Resident payment history & receipt PDF access + Owner finance update
        r_hist = client.get("/api/v1/resident/payments", headers=res_headers)
        assert r_hist.status_code == 200
        hist_item = next((p for p in r_hist.json()["data"] if p["id"] == payment_id), None)
        assert hist_item is not None
        assert hist_item["status"] == "PAID"
        assert hist_item["receipt_id"] == receipt_id
        assert hist_item["bank_reference"] == "UTR8000HDFC123456"

        pdf_res = client.get(f"/api/v1/receipts/{receipt_id}/pdf", headers=res_headers)
        assert pdf_res.status_code == 200
        assert pdf_res.headers["content-type"] == "application/pdf"
        assert pdf_res.content.startswith(b"%PDF-")

        # 7. Already-paid invoice cannot be initiated again
        reinit_paid = client.post(
            "/api/v1/payments/upi/initiate",
            json={"invoice_id": inv_id, "idempotency_key": f"upi-8000-new-{uuid.uuid4().hex[:6]}"},
            headers=res_headers,
        )
        assert reinit_paid.status_code == 409

        # Same settled idempotency_key also cannot re-initiate payment
        reinit_same_key = client.post(
            "/api/v1/payments/upi/initiate",
            json={"invoice_id": inv_id, "idempotency_key": idem_key},
            headers=res_headers,
        )
        assert reinit_same_key.status_code == 409

        db = client.app.state.testing_session()
        try:
            inv_db = db.get(Invoice, uuid.UUID(inv_id))
            assert inv_db.status == "PAID"
            assert Decimal(str(inv_db.paid_amount)) == Decimal("8000.00")
            receipt_count = db.scalar(
                sa.select(sa.func.count(Receipt.id)).where(Receipt.payment_id == uuid.UUID(payment_id))
            )
            assert receipt_count == 1
        finally:
            db.close()

    def test_cross_property_invoice_and_partial_balance_and_incomplete_callback(
        self, client, upi_test_context
    ):
        res1_headers = make_token_header(
            upi_test_context["res1_user_id"], "RESIDENT", upi_test_context["company_id"]
        )
        mgr_headers = make_token_header(
            upi_test_context["manager_user_id"], "PROPERTY_MANAGER", upi_test_context["company_id"]
        )

        # Create invoice belonging to Resident 1's ID but allocated to another property -> must block with 403
        db = client.app.state.testing_session()
        try:
            other_prop = db.scalar(sa.select(Property).where(Property.code == "ORIGIN_H2"))
            cross_prop_inv = Invoice(
                property_id=other_prop.id,
                resident_id=upi_test_context["res1_id"],
                invoice_number=f"INV-XPROP-{uuid.uuid4().hex[:4]}",
                billing_month="2026-12",
                invoice_type="RENT",
                amount=Decimal("5000.00"),
                paid_amount=Decimal("0.00"),
                due_date=date(2026, 12, 10),
                status="PENDING",
            )
            db.add(cross_prop_inv)
            db.commit()
            cross_prop_inv_id = str(cross_prop_inv.id)
        finally:
            db.close()

        cross_res = client.post(
            "/api/v1/payments/upi/initiate",
            json={"invoice_id": cross_prop_inv_id},
            headers=res1_headers,
        )
        assert cross_res.status_code == 403
        assert "allocated property" in cross_res.json()["error"]["message"]

        # Partial payment of Rs 3,000 against Rs 8,000 bill leaves Rs 5,000 exact remaining balance
        bill_res = client.post(
            "/api/v1/invoices",
            json={
                "property_id": str(upi_test_context["prop_id"]),
                "resident_id": str(upi_test_context["res1_id"]),
                "invoice_type": "ELECTRICITY",
                "billing_month": "2026-12",
                "amount": 8000.00,
                "due_date": str(date.today() + timedelta(days=5)),
            },
            headers=mgr_headers,
        )
        assert bill_res.status_code == 201
        partial_inv_id = bill_res.json()["data"]["id"]

        collect_res = client.post(
            "/api/v1/payments/collect",
            json={
                "resident_id": str(upi_test_context["res1_id"]),
                "invoice_id": partial_inv_id,
                "property_id": str(upi_test_context["prop_id"]),
                "collect_amount": "3000.00",
                "payment_mode": "CASH",
            },
            headers=mgr_headers,
        )
        assert collect_res.status_code == 201
        assert collect_res.json()["data"]["remaining_balance"] == 5000.00

        # Initiate UPI on remaining balance -> must be exact Rs 5,000.00
        upi_partial = client.post(
            "/api/v1/payments/upi/initiate",
            json={"invoice_id": partial_inv_id},
            headers=res1_headers,
        )
        assert upi_partial.status_code == 201
        p_data = upi_partial.json()["data"]
        assert p_data["amount"] == 5000.00
        assert "am=5000.00" in p_data["upi_uri"]

        # Incomplete/UNKNOWN callback leaves payment in PENDING_VERIFICATION (unsettled)
        unk_res = client.post(
            "/api/v1/payments/upi/response",
            json={
                "payment_id": p_data["payment_id"],
                "status": "UNKNOWN",
                "txn_ref": p_data["transaction_ref"],
                "app_package": "com.phonepe.app",
            },
            headers=res1_headers,
        )
        assert unk_res.status_code == 200
        assert unk_res.json()["data"]["status"] == "PENDING_VERIFICATION"
        assert unk_res.json()["data"]["is_settled"] is False

        # Settle remaining Rs 5,000 with UTR -> invoice becomes PAID (total paid 8,000)
        settle_rem = client.post(
            f"/api/v1/payments/upi/{p_data['payment_id']}/admin-settle",
            json={"bank_reference": f"UTR-REM-{uuid.uuid4().hex[:6]}"},
            headers=mgr_headers,
        )
        assert settle_rem.status_code == 200
        assert settle_rem.json()["data"]["status"] == "PAID"

        inv_check = client.get(f"/api/v1/invoices/{partial_inv_id}", headers=mgr_headers)
        assert inv_check.status_code == 200
        assert inv_check.json()["data"]["status"] == "PAID"
        assert inv_check.json()["data"]["remaining_amount"] == 0.0

    def test_failed_and_cancelled_payments_leave_invoice_unpaid(self, client, upi_test_context):
        res1_headers = make_token_header(
            upi_test_context["res1_user_id"], "RESIDENT", upi_test_context["company_id"]
        )
        mgr_headers = make_token_header(
            upi_test_context["manager_user_id"], "PROPERTY_MANAGER", upi_test_context["company_id"]
        )

        bill_res = client.post(
            "/api/v1/invoices",
            json={
                "property_id": str(upi_test_context["prop_id"]),
                "resident_id": str(upi_test_context["res1_id"]),
                "invoice_type": "PENALTY",
                "billing_month": "2026-12",
                "amount": 500.00,
                "due_date": str(date.today() + timedelta(days=3)),
            },
            headers=mgr_headers,
        )
        assert bill_res.status_code == 201
        inv_id = bill_res.json()["data"]["id"]

        # Cancel flow via callback
        init1 = client.post(
            "/api/v1/payments/upi/initiate",
            json={"invoice_id": inv_id, "idempotency_key": "cancel-attempt-1"},
            headers=res1_headers,
        ).json()["data"]
        can1 = client.post(
            "/api/v1/payments/upi/response",
            json={"payment_id": init1["payment_id"], "status": "CANCELLED"},
            headers=res1_headers,
        )
        assert can1.status_code == 200
        assert can1.json()["data"]["status"] == "CANCELLED"
        assert can1.json()["data"]["receipt_id"] is None

        # Retry with same idempotency_key reuses cancelled record cleanly, then fails
        init2 = client.post(
            "/api/v1/payments/upi/initiate",
            json={"invoice_id": inv_id, "idempotency_key": "cancel-attempt-1"},
            headers=res1_headers,
        )
        assert init2.status_code == 201
        fail2 = client.post(
            "/api/v1/payments/upi/response",
            json={"payment_id": init2.json()["data"]["payment_id"], "status": "FAILURE", "response_code": "ZM"},
            headers=res1_headers,
        )
        assert fail2.status_code == 200
        assert fail2.json()["data"]["status"] == "FAILED"
        assert fail2.json()["data"]["receipt_id"] is None

        inv_check = client.get(f"/api/v1/invoices/{inv_id}", headers=mgr_headers)
        assert inv_check.status_code == 200
        assert inv_check.json()["data"]["status"] == "PENDING"
        assert inv_check.json()["data"]["paid_amount"] == 0.0

        # Zero-balance invoice cannot initiate UPI payment
        db = client.app.state.testing_session()
        try:
            zero_inv = Invoice(
                property_id=upi_test_context["prop_id"],
                resident_id=upi_test_context["res1_id"],
                invoice_number=f"INV-ZERO-{uuid.uuid4().hex[:4]}",
                billing_month="2026-12",
                invoice_type="OTHER",
                amount=Decimal("0.00"),
                paid_amount=Decimal("0.00"),
                due_date=date.today() + timedelta(days=3),
                status="PENDING",
            )
            db.add(zero_inv)
            db.commit()
            zero_inv_id = str(zero_inv.id)
        finally:
            db.close()

        zero_init = client.post(
            "/api/v1/payments/upi/initiate",
            json={"invoice_id": zero_inv_id},
            headers=res1_headers,
        )
        assert zero_init.status_code == 400
