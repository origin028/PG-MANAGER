import io
import uuid
import sqlalchemy as sa

from app.core.config import settings
from app.models.invoice import Invoice
from app.models.payment import Payment
from tests.test_upi_rent_payments import make_token_header, upi_test_context  # noqa: F401


# Minimal valid 1x1 PNG bytes for magic-byte upload validation
_VALID_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


class TestUpiVerificationWorkflow:
    """End-to-end tests for merchant config, UTR submission, screenshot proof, admin stats, and verification."""

    def test_upi_config_returns_configured_merchant(self, client, upi_test_context):
        res_headers = make_token_header(
            upi_test_context["res1_user_id"], "RESIDENT", upi_test_context["company_id"]
        )
        res = client.get("/api/v1/payments/upi/config", headers=res_headers)
        assert res.status_code == 200
        data = res.json()["data"]
        assert data["payee_vpa"] == settings.UPI_MERCHANT_VPA
        assert data["payee_name"] == settings.UPI_MERCHANT_NAME
        assert data["currency"] == "INR"
        app_ids = {a["id"] for a in data["supported_apps"]}
        assert {"google_pay", "phonepe", "paytm", "navi", "bhim"}.issubset(app_ids)

    def test_submit_utr_upload_proof_and_admin_approve_workflow(
        self, client, upi_test_context
    ):
        res_headers = make_token_header(
            upi_test_context["res1_user_id"], "RESIDENT", upi_test_context["company_id"]
        )
        other_res_headers = make_token_header(
            upi_test_context["res2_user_id"], "RESIDENT", upi_test_context["company_id"]
        )
        admin_headers = make_token_header(
            upi_test_context["manager_user_id"], "PROPERTY_MANAGER", upi_test_context["company_id"]
        )

        # 1. Initiate UPI payment
        init_res = client.post(
            "/api/v1/payments/upi/initiate",
            json={"invoice_id": str(upi_test_context["inv_payable_id"])},
            headers=res_headers,
        )
        assert init_res.status_code == 201
        payment_id = init_res.json()["data"]["payment_id"]

        # 2. Resident submits UTR -> stays PENDING_VERIFICATION, verification_status=SUBMITTED
        utr_res = client.post(
            f"/api/v1/payments/upi/{payment_id}/submit-utr",
            json={"utr_number": "412345678901", "payment_method": "Google Pay"},
            headers=res_headers,
        )
        assert utr_res.status_code == 200
        utr_data = utr_res.json()["data"]
        assert utr_data["status"] == "PENDING_VERIFICATION"
        assert utr_data["verification_status"] == "SUBMITTED"
        assert utr_data["utr_number"] == "412345678901"
        assert utr_data["is_settled"] is False

        # Invoice MUST remain PENDING (never marked PAID before admin approval)
        inv_res = client.get("/api/v1/resident/invoices", headers=res_headers)
        assert inv_res.status_code == 200
        inv_row = next(
            i for i in inv_res.json()["data"] if i["id"] == str(upi_test_context["inv_payable_id"])
        )
        assert inv_row["status"] == "PENDING"
        assert float(inv_row["paid_amount"]) == 0.0

        # 3. Invalid file pretending to be PNG is rejected
        bad_proof = client.post(
            f"/api/v1/payments/upi/{payment_id}/upload-proof",
            files={"proof": ("fake.png", io.BytesIO(b"not-a-png"), "image/png")},
            headers=res_headers,
        )
        assert bad_proof.status_code == 400

        # 4. Valid PNG screenshot upload succeeds
        good_proof = client.post(
            f"/api/v1/payments/upi/{payment_id}/upload-proof",
            files={"proof": ("receipt.png", io.BytesIO(_VALID_PNG_BYTES), "image/png")},
            headers=res_headers,
        )
        assert good_proof.status_code == 200
        assert good_proof.json()["data"]["has_screenshot"] is True

        # 5. Unrelated resident cannot access payment proof (403)
        denied = client.get(f"/api/v1/payments/{payment_id}/proof", headers=other_res_headers)
        assert denied.status_code == 403

        # Owning resident and Admin can fetch decrypted proof
        own_proof = client.get(f"/api/v1/payments/{payment_id}/proof", headers=res_headers)
        assert own_proof.status_code == 200
        assert own_proof.content == _VALID_PNG_BYTES

        admin_proof = client.get(f"/api/v1/payments/{payment_id}/proof", headers=admin_headers)
        assert admin_proof.status_code == 200
        assert admin_proof.content == _VALID_PNG_BYTES

        # 6. Duplicate UTR on another payment attempt is blocked
        init_res_2 = client.post(
            "/api/v1/payments/upi/initiate",
            json={"invoice_id": str(upi_test_context["inv_partial_id"])},
            headers=res_headers,
        )
        assert init_res_2.status_code == 201
        payment_id_2 = init_res_2.json()["data"]["payment_id"]
        dup_utr = client.post(
            f"/api/v1/payments/upi/{payment_id_2}/submit-utr",
            json={"utr_number": "412345678901"},
            headers=res_headers,
        )
        assert dup_utr.status_code == 409

        # 7. Admin stats before approval
        stats_before = client.get(
            f"/api/v1/payments/admin/stats?property_id={upi_test_context['prop_id']}",
            headers=admin_headers,
        )
        assert stats_before.status_code == 200
        sb = stats_before.json()["data"]
        assert sb["pending_verification"] >= 1

        # 8. Admin approves first payment -> settles invoice, sets verified_by & VERIFIED, issues receipt
        approve = client.post(
            f"/api/v1/payments/upi/{payment_id}/admin-settle",
            json={"bank_reference": "412345678901", "notes": "Matched in HDFC statement"},
            headers=admin_headers,
        )
        assert approve.status_code == 200
        app_data = approve.json()["data"]
        assert app_data["status"] == "PAID"
        assert app_data["verification_status"] == "VERIFIED"
        assert app_data["is_settled"] is True
        assert app_data["receipt_id"] is not None

        inv_res_after = client.get("/api/v1/resident/invoices", headers=res_headers)
        assert inv_res_after.status_code == 200
        inv_after = next(
            i for i in inv_res_after.json()["data"] if i["id"] == str(upi_test_context["inv_payable_id"])
        )
        assert inv_after["status"] == "PAID"
        assert float(inv_after["paid_amount"]) == 12000.00

        list_res = client.get(
            f"/api/v1/payments?property_id={upi_test_context['prop_id']}&page_size=50",
            headers=admin_headers,
        )
        assert list_res.status_code == 200
        pay_item = next(p for p in list_res.json()["data"]["items"] if p["id"] == payment_id)
        assert pay_item["verified_by_name"] is not None
        assert pay_item["verified_at"] is not None
        assert pay_item["has_screenshot"] is True
        assert pay_item["utr_number"] == "412345678901"

        # 9. Admin rejects second payment with reason
        reject = client.post(
            f"/api/v1/payments/upi/{payment_id_2}/reconcile",
            json={"action": "REJECT", "notes": "UTR not found in bank statement"},
            headers=admin_headers,
        )
        assert reject.status_code == 200
        rej_data = reject.json()["data"]
        assert rej_data["status"] == "FAILED"
        assert rej_data["verification_status"] == "REJECTED"
        assert rej_data["rejection_reason"] == "UTR not found in bank statement"

        # 10. Admin stats after approval & rejection
        stats_after = client.get(
            f"/api/v1/payments/admin/stats?property_id={upi_test_context['prop_id']}",
            headers=admin_headers,
        )
        assert stats_after.status_code == 200
        sa_data = stats_after.json()["data"]
        assert sa_data["successful_payments"] >= 1
        assert sa_data["rejected_payments"] >= 1
        assert sa_data["total_collected_rent"] >= 12000.0

    def test_statement_csv_reconciliation_from_youpi(self, client, upi_test_context):
        res_headers = make_token_header(
            upi_test_context["res1_user_id"], "RESIDENT", upi_test_context["company_id"]
        )
        admin_headers = make_token_header(
            upi_test_context["manager_user_id"], "PROPERTY_MANAGER", upi_test_context["company_id"]
        )

        # Initiate payment for inv_partial (outstanding 5000.00) and submit UTR 401537805904
        init_res = client.post(
            "/api/v1/payments/upi/initiate",
            json={"invoice_id": str(upi_test_context["inv_partial_id"])},
            headers=res_headers,
        )
        assert init_res.status_code == 201
        payment_id = init_res.json()["data"]["payment_id"]
        exact_amount = f"{init_res.json()['data']['amount']:.2f}"
        utr = "401537805904"
        assert (
            client.post(
                f"/api/v1/payments/upi/{payment_id}/submit-utr",
                json={"utr_number": utr},
                headers=res_headers,
            ).status_code
            == 200
        )

        # Also test amount mismatch conflict on inv_payable (12000.00) with UTR 401537805999
        init_res_2 = client.post(
            "/api/v1/payments/upi/initiate",
            json={"invoice_id": str(upi_test_context["inv_payable_id"])},
            headers=res_headers,
        )
        assert init_res_2.status_code == 201
        payment_id_2 = init_res_2.json()["data"]["payment_id"]
        assert (
            client.post(
                f"/api/v1/payments/upi/{payment_id_2}/submit-utr",
                json={"utr_number": "401537805999"},
                headers=res_headers,
            ).status_code
            == 200
        )

        csv_text = (
            "Date,Narration,Chq./Ref.No.,Value Dt,Withdrawal Amt.,Deposit Amt.,Closing Balance\n"
            f"13/12/2026,UPI-RESIDENT-res@okaxis-HDFC0001-{utr}-RENT,0000{utr},13/12/2026,,{exact_amount},15000.00\n"
            "13/12/2026,UPI-RESIDENT-res@okaxis-HDFC0001-401537805999-PART,0000401537805999,13/12/2026,,100.00,15100.00\n"
            "13/12/2026,ATM WITHDRAWAL,,13/12/2026,500.00,,14600.00\n"
        )
        rec_res = client.post(
            "/api/v1/payments/upi/reconcile/statement",
            json={"property_id": str(upi_test_context["prop_id"]), "csv_text": csv_text},
            headers=admin_headers,
        )
        assert rec_res.status_code == 200
        body = rec_res.json()["data"]
        assert body["reconciled"] == 1
        assert body["conflicts"] == 1
        assert body["ignored"] == 1

        # Re-importing the same statement must be idempotent (DUPLICATE, 0 new reconciliations)
        rec_res_2 = client.post(
            "/api/v1/payments/upi/reconcile/statement",
            json={"property_id": str(upi_test_context["prop_id"]), "csv_text": csv_text},
            headers=admin_headers,
        )
        assert rec_res_2.status_code == 200
        body_2 = rec_res_2.json()["data"]
        assert body_2["reconciled"] == 0
        assert body_2["duplicates"] == 1

    def test_settled_payment_takes_no_new_claim_and_statement_import_skips_unpayable_bills(
        self, client, upi_test_context
    ):
        from app.models.stored_upload import StoredUpload

        db_session = client.app.state.testing_session()

        ctx = upi_test_context
        res = make_token_header(ctx["res1_user_id"], "RESIDENT", ctx["company_id"])
        other = make_token_header(ctx["res2_user_id"], "RESIDENT", ctx["company_id"])
        admin = make_token_header(ctx["manager_user_id"], "PROPERTY_MANAGER", ctx["company_id"])
        utrs = {"inv_payable_id": "401537800001", "inv_partial_id": "401537800002"}
        pays = {}
        for inv, utr in utrs.items():
            data = client.post("/api/v1/payments/upi/initiate", json={"invoice_id": str(ctx[inv])}, headers=res).json()["data"]
            pays[inv] = data["payment_id"], data["amount"]
            url = f"/api/v1/payments/upi/{data['payment_id']}"
            assert client.post(f"{url}/submit-utr", json={"utr_number": utr}, headers=res).status_code == 200

        # Someone else's upload is refused before anything is stored.
        def upload(payment_id, headers):
            return client.post(f"/api/v1/payments/upi/{payment_id}/upload-proof", headers=headers,
                               files={"proof": ("r.png", io.BytesIO(_VALID_PNG_BYTES), "image/png")})
        first = pays["inv_payable_id"][0]
        assert upload(first, other).status_code == 403
        kept = sa.select(sa.func.count()).select_from(StoredUpload).where(
            StoredUpload.purpose == "PAYMENT_PROOF", StoredUpload.deleted_at.is_(None))
        assert db_session.scalar(kept) == 0
        # A second screenshot replaces the first one instead of piling up.
        assert [upload(first, res).status_code for _ in range(2)] == [200, 200]
        db_session.expire_all()
        assert db_session.scalar(kept) == 1
        shown = client.get(f"/api/v1/payments/{first}/proof", headers=res)
        assert shown.headers["x-content-type-options"] == "nosniff"

        # The first bill can no longer be paid: the import reports it and still settles the next line.
        db_session.execute(sa.update(Invoice).where(Invoice.id == ctx["inv_payable_id"]).values(status="CANCELLED"))
        db_session.commit()
        rows = "".join(f"13/12/2026,UPI-{utrs[i]}-RENT,,{pays[i][1]:.2f}\n" for i in utrs)
        body = client.post(
            "/api/v1/payments/upi/reconcile/statement", headers=admin,
            json={"property_id": str(ctx["prop_id"]), "csv_text": "Date,Narration,Withdrawal,Deposit\n" + rows},
        ).json()["data"]
        assert (body["conflicts"], body["reconciled"]) == (1, 1)

        # A settled payment cannot be reopened by a new claim or screenshot.
        second = pays["inv_partial_id"][0]
        assert client.post(f"/api/v1/payments/upi/{second}/submit-utr", json={"utr_number": "999999999999"}, headers=res).status_code == 409
        assert upload(second, res).status_code == 409
        db_session.expire_all()
        assert db_session.get(Payment, uuid.UUID(second)).status == "PAID"
