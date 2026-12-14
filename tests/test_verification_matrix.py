"""Automated verification suite covering Table 8 (Section 8.5) & smart-contract locks."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app, execute_verification_matrix


class TestBlockchainLandRecords(unittest.TestCase):
    def test_table8_verification_matrix(self):
        results = execute_verification_matrix()
        self.assertEqual(len(results), 8)
        for item in results:
            with self.subTest(srNo=item["srNo"], category=item["category"]):
                self.assertTrue(item["passed"], f"Failed TC-{item['srNo']}: {item['observed']}")

    def test_mortgage_and_court_stay_locks_block_transfers(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            app = create_app(
                db_path=os.path.join(tmpdir, "db.sqlite"),
                ledger_path=os.path.join(tmpdir, "ledger.json"),
                vault_dir=os.path.join(tmpdir, "vault"),
            )
            client = app.test_client()
            tok = client.post(
                "/api/auth/login",
                json={"userId": "CIT-002", "role": "Citizen", "passcode": "demo123", "otpToken": "123456"},
            ).get_json()["token"]
            doc = client.post(
                "/api/documents/upload",
                headers={"Authorization": f"Bearer {tok}"},
                json={"filename": "locked-deed.pdf", "textContent": "Locked parcel test"},
            ).get_json()

            # MORTGAGE_LOCKED parcel 27140900112233
            res_mort = client.post(
                "/api/transactions",
                headers={"Authorization": f"Bearer {tok}"},
                json={
                    "ulpin": "27140900112233",
                    "type": "Ownership transfer",
                    "sellerRef": "AADHAAR-XXXX-7394",
                    "buyerRef": "AADHAAR-XXXX-4821",
                    "sharePct": 100,
                    "declarationConfirmed": True,
                    "documents": [doc],
                },
            )
            self.assertEqual(res_mort.status_code, 409)
            self.assertIn("MORTGAGE_LOCKED", res_mort.get_json()["error"])

            # SUB_JUDICE parcel 27140900445566
            res_sub = client.post(
                "/api/transactions",
                headers={"Authorization": f"Bearer {tok}"},
                json={
                    "ulpin": "27140900445566",
                    "type": "Ownership transfer",
                    "sellerRef": "AADHAAR-XXXX-1950",
                    "buyerRef": "AADHAAR-XXXX-4821",
                    "sharePct": 100,
                    "declarationConfirmed": True,
                    "documents": [doc],
                },
            )
            self.assertEqual(res_sub.status_code, 409)
            self.assertIn("SUB_JUDICE", res_sub.get_json()["error"])

            # Chain integrity check
            blocks_res = client.get("/api/ledger/blocks", headers={"Authorization": f"Bearer {tok}"})
            self.assertEqual(blocks_res.status_code, 200)
            self.assertTrue(blocks_res.get_json()["integrity"]["valid"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
