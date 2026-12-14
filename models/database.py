"""Relational ER Database Schema (Section 6.5, Figure 5) & Deterministic Seeding.

Tables:
1. LAND_PARCEL (parcel_id PK, ulpin, survey_no, location, district, taluka, village, area, encumbrance_status)
2. PERSON (person_id PK, name, identity_ref, identity_hash, contact, role, msp_id, cert_fingerprint)
3. OWNERSHIP (ownership_id PK, parcel_id FK, person_id FK, share, valid_from, valid_to)
4. TRANSACTION (transaction_id PK, parcel_id FK, initiator_id FK, type, status, ...)
5. DOCUMENT (document_id PK, transaction_id FK, category, filename, storage_uri, content_hash, encrypted_path, uploaded_at)
6. AUDIT_EVENT (event_id PK, transaction_id FK, actor_id, actor_role, action, details, ledger_tx_hash, event_time)
"""

import hashlib
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Optional

from config import DB_PATH, MSP_ORGS
from blockchain.msp import MSPGateway
from blockchain.chaincode import ChaincodeEngine
from vault.storage import build_sample_pdf


def get_db(db_path: str = DB_PATH) -> sqlite3.Connection:
    """Open a SQLite connection with foreign-key enforcement and Row factory."""
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def _sha256_str(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def create_schema(conn: sqlite3.Connection) -> None:
    """Create the 6 core ER tables matching Figure 5 (Page 19)."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS LAND_PARCEL (
            parcel_id TEXT PRIMARY KEY,
            ulpin TEXT NOT NULL UNIQUE,
            survey_no TEXT NOT NULL,
            location TEXT NOT NULL,
            district TEXT NOT NULL,
            taluka TEXT NOT NULL,
            village TEXT NOT NULL,
            area TEXT NOT NULL,
            encumbrance_status TEXT NOT NULL DEFAULT 'CLEAR'
        );

        CREATE TABLE IF NOT EXISTS PERSON (
            person_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            identity_ref TEXT NOT NULL UNIQUE,
            identity_hash TEXT NOT NULL,
            contact TEXT NOT NULL,
            role TEXT NOT NULL,
            msp_id TEXT NOT NULL,
            office_code TEXT NOT NULL,
            cert_serial TEXT NOT NULL,
            cert_fingerprint TEXT NOT NULL,
            passcode TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS OWNERSHIP (
            ownership_id TEXT PRIMARY KEY,
            parcel_id TEXT NOT NULL,
            person_id TEXT NOT NULL,
            share REAL NOT NULL DEFAULT 100.0,
            valid_from TEXT NOT NULL,
            valid_to TEXT,
            FOREIGN KEY (parcel_id) REFERENCES LAND_PARCEL(parcel_id),
            FOREIGN KEY (person_id) REFERENCES PERSON(person_id)
        );

        CREATE TABLE IF NOT EXISTS "TRANSACTION" (
            transaction_id TEXT PRIMARY KEY,
            parcel_id TEXT NOT NULL,
            initiator_id TEXT NOT NULL,
            type TEXT NOT NULL,
            status TEXT NOT NULL,
            buyer_id TEXT,
            buyer_ref TEXT,
            seller_ref TEXT,
            share_pct REAL DEFAULT 100.0,
            declaration_confirmed INTEGER DEFAULT 0,
            registrar_endorsed INTEGER DEFAULT 0,
            registrar_remarks TEXT DEFAULT '',
            registrar_sig TEXT DEFAULT '',
            revenue_endorsed INTEGER DEFAULT 0,
            revenue_remarks TEXT DEFAULT '',
            revenue_sig TEXT DEFAULT '',
            sla_deadline TEXT DEFAULT '',
            ledger_tx_id TEXT DEFAULT '',
            block_number INTEGER,
            time TEXT NOT NULL,
            FOREIGN KEY (parcel_id) REFERENCES LAND_PARCEL(parcel_id),
            FOREIGN KEY (initiator_id) REFERENCES PERSON(person_id)
        );

        CREATE TABLE IF NOT EXISTS DOCUMENT (
            document_id TEXT PRIMARY KEY,
            transaction_id TEXT NOT NULL,
            category TEXT NOT NULL,
            filename TEXT NOT NULL,
            storage_uri TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            encrypted_path TEXT NOT NULL,
            uploaded_at TEXT NOT NULL,
            FOREIGN KEY (transaction_id) REFERENCES "TRANSACTION"(transaction_id)
        );

        CREATE TABLE IF NOT EXISTS AUDIT_EVENT (
            event_id TEXT PRIMARY KEY,
            transaction_id TEXT NOT NULL,
            actor_id TEXT NOT NULL,
            actor_role TEXT NOT NULL,
            action TEXT NOT NULL,
            details TEXT NOT NULL,
            ledger_tx_hash TEXT DEFAULT '',
            event_time TEXT NOT NULL,
            FOREIGN KEY (transaction_id) REFERENCES "TRANSACTION"(transaction_id)
        );
        """
    )
    conn.commit()


def init_db(ledger, vault, db_path: str = DB_PATH, force_reseed: bool = False) -> None:
    """Initialize schema and seed demo DILRMP / Maharashtra land records & Fabric blocks."""
    conn = get_db(db_path)
    try:
        create_schema(conn)
        existing_count = conn.execute("SELECT COUNT(*) AS cnt FROM LAND_PARCEL").fetchone()["cnt"]
        if existing_count > 0 and not force_reseed:
            return

        if force_reseed:
            conn.executescript(
                """
                DELETE FROM AUDIT_EVENT;
                DELETE FROM DOCUMENT;
                DELETE FROM "TRANSACTION";
                DELETE FROM OWNERSHIP;
                DELETE FROM PERSON;
                DELETE FROM LAND_PARCEL;
                """
            )
            ledger.reset_for_seed()

        # 1. Seed PERSON (Citizens, Registrar, Revenue Officer, Auditor)
        persons = [
            ("CIT-001", "Rajesh Deshmukh", "AADHAAR-XXXX-4821", "+91-98220-11401", "Citizen", "CitizenMSP", "demo123"),
            ("CIT-002", "Priya Kulkarni", "AADHAAR-XXXX-7394", "+91-98220-22802", "Citizen", "CitizenMSP", "demo123"),
            ("CIT-003", "Vikram Joshi", "AADHAAR-XXXX-1950", "+91-98220-33903", "Citizen", "CitizenMSP", "demo123"),
            ("REG-001", "Arvind Patil (SRO)", "SRO-PUNE-04-ID", "+91-020-25531004", "Registrar", "SubRegistrarMSP", "sro123"),
            ("REV-001", "Meera Deshpande (Tehsildar)", "TEH-HAVELI-01-ID", "+91-020-25532001", "Revenue", "RevenueDeptMSP", "rev123"),
            ("AUD-001", "Rohan Gokhale (Auditor)", "AUD-MH-01-ID", "+91-020-25539001", "Auditor", "StateAuditMSP", "aud123"),
        ]
        person_hashes = {}
        for pid, name, id_ref, contact, role, msp_id, passcode in persons:
            id_hash = _sha256_str(id_ref)
            person_hashes[pid] = id_hash
            cert = MSPGateway.issue_x509_certificate(pid, name, role, msp_id)
            conn.execute(
                """
                INSERT INTO PERSON (
                    person_id, name, identity_ref, identity_hash, contact, role,
                    msp_id, office_code, cert_serial, cert_fingerprint, passcode
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    name,
                    id_ref,
                    id_hash,
                    contact,
                    role,
                    msp_id,
                    MSP_ORGS[msp_id]["officeCode"],
                    cert["serialNumber"],
                    cert["fingerprint"],
                    passcode,
                ),
            )

        # 2. Seed LAND_PARCEL (5 geo-referenced Maharashtra ULPIN parcels)
        parcels = [
            ("PCL-001", "27140900123456", "42/1A", "Kothrud, Haveli, Pune", "Pune", "Haveli", "Kothrud", "1,250 sq.m", "CLEAR"),
            ("PCL-002", "27140900654321", "108/2B", "Baner, Haveli, Pune", "Pune", "Haveli", "Baner", "2,400 sq.m", "CLEAR"),
            ("PCL-003", "27140900987654", "19/4", "Hinjewadi, Mulshi, Pune", "Pune", "Mulshi", "Hinjewadi", "850 sq.m", "CLEAR"),
            ("PCL-004", "27140900112233", "77/3C", "Wakad, Haveli, Pune", "Pune", "Haveli", "Wakad", "1,600 sq.m", "MORTGAGE_LOCKED"),
            ("PCL-005", "27140900445566", "55/8", "Malegaon, Baramati, Pune", "Pune", "Baramati", "Malegaon", "3,100 sq.m", "SUB_JUDICE"),
        ]
        for row in parcels:
            conn.execute(
                """
                INSERT INTO LAND_PARCEL (
                    parcel_id, ulpin, survey_no, location, district, taluka, village, area, encumbrance_status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                row,
            )

        def _dual_endorse(tx_id: str, ulpin: str, deed_hash: str):
            return [
                MSPGateway.sign_endorsement(
                    msp_id="SubRegistrarMSP",
                    office_code="SRO_PUNE_04",
                    officer_id="REG-001",
                    transaction_id=tx_id,
                    ulpin=ulpin,
                    deed_sha256=deed_hash,
                    decision="ENDORSED",
                ),
                MSPGateway.sign_endorsement(
                    msp_id="RevenueDeptMSP",
                    office_code="TEHSILDAR_HAVELI",
                    officer_id="REV-001",
                    transaction_id=tx_id,
                    ulpin=ulpin,
                    deed_sha256=deed_hash,
                    decision="ENDORSED",
                ),
            ]

        base_time = datetime(2026, 9, 15, 10, 30, 0, tzinfo=timezone.utc)

        def _record_committed_tx(
            tx_id: str,
            parcel_id: str,
            ulpin: str,
            survey_no: str,
            district: str,
            taluka: str,
            village: str,
            area: str,
            tx_type: str,
            initiator_id: str,
            buyer_id: Optional[str],
            seller_ref: str,
            buyer_ref: str,
            pdf_title: str,
            pdf_lines: list[str],
            filename: str,
            ts_iso: str,
            is_initial: bool = False,
            encumbrance_target: Optional[str] = None,
        ):
            pdf_bytes = build_sample_pdf(pdf_title, pdf_lines)
            stored_doc = vault.store_encrypted(filename, pdf_bytes)
            deed_hash = stored_doc["contentHash"]
            uri = stored_doc["storageURI"]
            endorsements = _dual_endorse(tx_id, ulpin, deed_hash)

            if is_initial:
                res = ChaincodeEngine.register_parcel(
                    ledger=ledger,
                    ulpin=ulpin,
                    survey_number=survey_no,
                    district=district,
                    taluka=taluka,
                    village=village,
                    area=area,
                    owner_hash=person_hashes[buyer_id or initiator_id],
                    deed_sha256=deed_hash,
                    off_chain_uri=uri,
                    endorsements=endorsements,
                    tx_metadata={"txId": tx_id, "type": tx_type, "surveyNo": survey_no},
                    committed_at=ts_iso,
                )
            elif encumbrance_target:
                res = ChaincodeEngine.update_encumbrance(
                    ledger=ledger,
                    ulpin=ulpin,
                    new_status=encumbrance_target,
                    deed_sha256=deed_hash,
                    off_chain_uri=uri,
                    endorsements=endorsements,
                    tx_metadata={"txId": tx_id, "type": tx_type},
                )
            else:
                res = ChaincodeEngine.transfer_ownership(
                    ledger=ledger,
                    msp_gateway=MSPGateway,
                    ulpin=ulpin,
                    seller_hash=person_hashes[initiator_id],
                    new_owner_hash=person_hashes[buyer_id],
                    deed_sha256=deed_hash,
                    off_chain_uri=uri,
                    endorsements=endorsements,
                    tx_metadata={"txId": tx_id, "type": tx_type, "sharePct": 100.0},
                )

            conn.execute(
                """
                INSERT INTO "TRANSACTION" (
                    transaction_id, parcel_id, initiator_id, type, status,
                    buyer_id, buyer_ref, seller_ref, share_pct, declaration_confirmed,
                    registrar_endorsed, registrar_remarks, registrar_sig,
                    revenue_endorsed, revenue_remarks, revenue_sig,
                    sla_deadline, ledger_tx_id, block_number, time
                ) VALUES (?, ?, ?, ?, 'COMMITTED', ?, ?, ?, 100.0, 1, 1, ?, ?, 1, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tx_id,
                    parcel_id,
                    initiator_id,
                    tx_type,
                    buyer_id,
                    buyer_ref,
                    seller_ref,
                    "Identity, stamp duty and original deed verified.",
                    endorsements[0]["signature"],
                    "7/12 extract & mutation eligibility verified.",
                    endorsements[1]["signature"],
                    ts_iso,
                    res["txId"],
                    res["blockNumber"],
                    ts_iso,
                ),
            )
            conn.execute(
                """
                INSERT INTO DOCUMENT (
                    document_id, transaction_id, category, filename, storage_uri,
                    content_hash, encrypted_path, uploaded_at
                ) VALUES (?, ?, 'Sale Deed', ?, ?, ?, ?, ?)
                """,
                (
                    stored_doc["documentId"],
                    tx_id,
                    filename,
                    uri,
                    deed_hash,
                    stored_doc["encryptedPath"],
                    ts_iso,
                ),
            )
            conn.execute(
                """
                INSERT INTO AUDIT_EVENT (
                    event_id, transaction_id, actor_id, actor_role, action,
                    details, ledger_tx_hash, event_time
                ) VALUES (?, ?, 'REV-001', 'Revenue', 'LEDGER_COMMIT', ?, ?, ?)
                """,
                (
                    f"EVT-{tx_id}",
                    tx_id,
                    f"Committed {tx_type} on ULPIN {ulpin} to Block #{res['blockNumber']}",
                    res["txId"],
                    ts_iso,
                ),
            )
            return res

        # Seed Parcel 1: 27140900123456 (Initial registration -> Transfer to CIT-001 Rajesh)
        _record_committed_tx(
            tx_id="LR-2026-001",
            parcel_id="PCL-001",
            ulpin="27140900123456",
            survey_no="42/1A",
            district="Pune",
            taluka="Haveli",
            village="Kothrud",
            area="1,250 sq.m",
            tx_type="Initial registration",
            initiator_id="CIT-002",
            buyer_id="CIT-002",
            seller_ref="GOVT-MAHA-REVENUE",
            buyer_ref="AADHAAR-XXXX-7394",
            pdf_title="DILRMP Initial Record of Rights (7/12) - ULPIN 27140900123456",
            pdf_lines=[
                "ULPIN: 27140900123456 | Survey No: 42/1A | Village: Kothrud, Pune",
                "Recorded Holder: Priya Kulkarni (AADHAAR-XXXX-7394)",
                "Area: 1,250 sq.m | Encumbrance: CLEAR",
                "Endorsed By: SRO_PUNE_04 & TEHSILDAR_HAVELI",
            ],
            filename="deed-27140900123456-genesis.pdf",
            ts_iso=(base_time + timedelta(days=1)).isoformat(),
            is_initial=True,
        )
        _record_committed_tx(
            tx_id="LR-2026-002",
            parcel_id="PCL-001",
            ulpin="27140900123456",
            survey_no="42/1A",
            district="Pune",
            taluka="Haveli",
            village="Kothrud",
            area="1,250 sq.m",
            tx_type="Ownership transfer",
            initiator_id="CIT-002",
            buyer_id="CIT-001",
            seller_ref="AADHAAR-XXXX-7394",
            buyer_ref="AADHAAR-XXXX-4821",
            pdf_title="Registered Sale Deed - ULPIN 27140900123456",
            pdf_lines=[
                "ULPIN: 27140900123456 | Survey No: 42/1A | Kothrud, Haveli, Pune",
                "Seller: Priya Kulkarni (AADHAAR-XXXX-7394)",
                "Buyer: Rajesh Deshmukh (AADHAAR-XXXX-4821) | Share: 100%",
                "Stamp Duty Paid & Verified under Registration Act, 1908",
            ],
            filename="sale-deed-27140900123456.pdf",
            ts_iso=(base_time + timedelta(days=12)).isoformat(),
        )
        conn.execute(
            "INSERT INTO OWNERSHIP VALUES ('OWN-001', 'PCL-001', 'CIT-002', 100.0, ?, ?)",
            ((base_time + timedelta(days=1)).isoformat(), (base_time + timedelta(days=12)).isoformat()),
        )
        conn.execute(
            "INSERT INTO OWNERSHIP VALUES ('OWN-002', 'PCL-001', 'CIT-001', 100.0, ?, NULL)",
            ((base_time + timedelta(days=12)).isoformat(),),
        )

        # Seed Parcel 2: 27140900654321 (3 consecutive owners for Test Case 8 Provenance Query)
        _record_committed_tx(
            tx_id="LR-2026-010",
            parcel_id="PCL-002",
            ulpin="27140900654321",
            survey_no="108/2B",
            district="Pune",
            taluka="Haveli",
            village="Baner",
            area="2,400 sq.m",
            tx_type="Initial registration",
            initiator_id="CIT-003",
            buyer_id="CIT-003",
            seller_ref="GOVT-MAHA-REVENUE",
            buyer_ref="AADHAAR-XXXX-1950",
            pdf_title="Initial RoR Registration - ULPIN 27140900654321",
            pdf_lines=[
                "ULPIN: 27140900654321 | Survey No: 108/2B | Baner, Pune",
                "Owner 1: Vikram Joshi (AADHAAR-XXXX-1950)",
            ],
            filename="deed-baner-owner1.pdf",
            ts_iso=(base_time + timedelta(days=2)).isoformat(),
            is_initial=True,
        )
        _record_committed_tx(
            tx_id="LR-2026-011",
            parcel_id="PCL-002",
            ulpin="27140900654321",
            survey_no="108/2B",
            district="Pune",
            taluka="Haveli",
            village="Baner",
            area="2,400 sq.m",
            tx_type="Ownership transfer",
            initiator_id="CIT-003",
            buyer_id="CIT-002",
            seller_ref="AADHAAR-XXXX-1950",
            buyer_ref="AADHAAR-XXXX-7394",
            pdf_title="Sale Deed Transfer #2 - ULPIN 27140900654321",
            pdf_lines=[
                "ULPIN: 27140900654321 | Survey No: 108/2B | Baner, Pune",
                "Seller: Vikram Joshi -> Buyer: Priya Kulkarni",
            ],
            filename="deed-baner-owner2.pdf",
            ts_iso=(base_time + timedelta(days=15)).isoformat(),
        )
        _record_committed_tx(
            tx_id="LR-2026-012",
            parcel_id="PCL-002",
            ulpin="27140900654321",
            survey_no="108/2B",
            district="Pune",
            taluka="Haveli",
            village="Baner",
            area="2,400 sq.m",
            tx_type="Ownership transfer",
            initiator_id="CIT-002",
            buyer_id="CIT-001",
            seller_ref="AADHAAR-XXXX-7394",
            buyer_ref="AADHAAR-XXXX-4821",
            pdf_title="Sale Deed Transfer #3 - ULPIN 27140900654321",
            pdf_lines=[
                "ULPIN: 27140900654321 | Survey No: 108/2B | Baner, Pune",
                "Seller: Priya Kulkarni -> Buyer: Rajesh Deshmukh",
            ],
            filename="deed-baner-owner3.pdf",
            ts_iso=(base_time + timedelta(days=28)).isoformat(),
        )
        conn.execute(
            "INSERT INTO OWNERSHIP VALUES ('OWN-003', 'PCL-002', 'CIT-003', 100.0, ?, ?)",
            ((base_time + timedelta(days=2)).isoformat(), (base_time + timedelta(days=15)).isoformat()),
        )
        conn.execute(
            "INSERT INTO OWNERSHIP VALUES ('OWN-004', 'PCL-002', 'CIT-002', 100.0, ?, ?)",
            ((base_time + timedelta(days=15)).isoformat(), (base_time + timedelta(days=28)).isoformat()),
        )
        conn.execute(
            "INSERT INTO OWNERSHIP VALUES ('OWN-005', 'PCL-002', 'CIT-001', 100.0, ?, NULL)",
            ((base_time + timedelta(days=28)).isoformat(),),
        )

        # Seed Parcel 3: 27140900987654 (Committed owner CIT-001 + Pending LR-2026-004 awaiting Revenue endorsement)
        _record_committed_tx(
            tx_id="LR-2026-003",
            parcel_id="PCL-003",
            ulpin="27140900987654",
            survey_no="19/4",
            district="Pune",
            taluka="Mulshi",
            village="Hinjewadi",
            area="850 sq.m",
            tx_type="Initial registration",
            initiator_id="CIT-001",
            buyer_id="CIT-001",
            seller_ref="GOVT-MAHA-REVENUE",
            buyer_ref="AADHAAR-XXXX-4821",
            pdf_title="Initial RoR - ULPIN 27140900987654",
            pdf_lines=[
                "ULPIN: 27140900987654 | Survey No: 19/4 | Hinjewadi, Mulshi",
                "Owner: Rajesh Deshmukh (AADHAAR-XXXX-4821)",
            ],
            filename="deed-hinjewadi-genesis.pdf",
            ts_iso=(base_time + timedelta(days=5)).isoformat(),
            is_initial=True,
        )
        conn.execute(
            "INSERT INTO OWNERSHIP VALUES ('OWN-006', 'PCL-003', 'CIT-001', 100.0, ?, NULL)",
            ((base_time + timedelta(days=5)).isoformat(),),
        )

        # Pending transaction LR-2026-004 (Registrar endorsed, Revenue pending — matches Figure 16)
        pending_pdf = build_sample_pdf(
            "Pending Sale Deed - LR-2026-004",
            [
                "ULPIN: 27140900987654 | Survey No: 19/4 | Hinjewadi",
                "Seller: Rajesh Deshmukh -> Buyer: Priya Kulkarni",
                "Status: Registrar Endorsed, Awaiting Tehsildar Revenue Endorsement",
            ],
        )
        pending_doc = vault.store_encrypted("sale-deed-LR-2026-004.pdf", pending_pdf)
        reg_sig_pending = MSPGateway.sign_endorsement(
            msp_id="SubRegistrarMSP",
            office_code="SRO_PUNE_04",
            officer_id="REG-001",
            transaction_id="LR-2026-004",
            ulpin="27140900987654",
            deed_sha256=pending_doc["contentHash"],
            decision="ENDORSED",
        )
        pending_ts = datetime.now(timezone.utc) - timedelta(hours=4)
        sla_ts = pending_ts + timedelta(hours=32)
        conn.execute(
            """
            INSERT INTO "TRANSACTION" (
                transaction_id, parcel_id, initiator_id, type, status,
                buyer_id, buyer_ref, seller_ref, share_pct, declaration_confirmed,
                registrar_endorsed, registrar_remarks, registrar_sig,
                revenue_endorsed, revenue_remarks, revenue_sig,
                sla_deadline, ledger_tx_id, block_number, time
            ) VALUES (
                'LR-2026-004', 'PCL-003', 'CIT-001', 'Ownership transfer', 'REGISTRAR_ENDORSED',
                'CIT-002', 'AADHAAR-XXXX-7394', 'AADHAAR-XXXX-4821', 100.0, 1,
                1, 'Identity and stamp duty receipt verified by SRO_PUNE_04.', ?,
                0, '', '', ?, '', NULL, ?
            )
            """,
            (reg_sig_pending["signature"], sla_ts.isoformat(), pending_ts.isoformat()),
        )
        conn.execute(
            """
            INSERT INTO DOCUMENT (
                document_id, transaction_id, category, filename, storage_uri,
                content_hash, encrypted_path, uploaded_at
            ) VALUES (?, 'LR-2026-004', 'Sale Deed', 'sale-deed-LR-2026-004.pdf', ?, ?, ?, ?)
            """,
            (
                pending_doc["documentId"],
                pending_doc["storageURI"],
                pending_doc["contentHash"],
                pending_doc["encryptedPath"],
                pending_ts.isoformat(),
            ),
        )
        conn.execute(
            """
            INSERT INTO AUDIT_EVENT (
                event_id, transaction_id, actor_id, actor_role, action,
                details, ledger_tx_hash, event_time
            ) VALUES ('EVT-LR-2026-004-REG', 'LR-2026-004', 'REG-001', 'Registrar',
                      'REGISTRAR_ENDORSED', 'Endorsed by SubRegistrarMSP (SRO_PUNE_04); queued for Revenue Dept.', '', ?)
            """,
            (pending_ts.isoformat(),),
        )

        # Seed Parcel 4: 27140900112233 (MORTGAGE_LOCKED)
        _record_committed_tx(
            tx_id="LR-2026-020",
            parcel_id="PCL-004",
            ulpin="27140900112233",
            survey_no="77/3C",
            district="Pune",
            taluka="Haveli",
            village="Wakad",
            area="1,600 sq.m",
            tx_type="Initial registration",
            initiator_id="CIT-002",
            buyer_id="CIT-002",
            seller_ref="GOVT-MAHA-REVENUE",
            buyer_ref="AADHAAR-XXXX-7394",
            pdf_title="Initial RoR - ULPIN 27140900112233",
            pdf_lines=["ULPIN: 27140900112233 | Survey No: 77/3C | Wakad, Pune", "Owner: Priya Kulkarni"],
            filename="deed-wakad-genesis.pdf",
            ts_iso=(base_time + timedelta(days=6)).isoformat(),
            is_initial=True,
        )
        _record_committed_tx(
            tx_id="LR-2026-021",
            parcel_id="PCL-004",
            ulpin="27140900112233",
            survey_no="77/3C",
            district="Pune",
            taluka="Haveli",
            village="Wakad",
            area="1,600 sq.m",
            tx_type="Mortgage / lien lock",
            initiator_id="CIT-002",
            buyer_id="CIT-002",
            seller_ref="AADHAAR-XXXX-7394",
            buyer_ref="SBI-MORTGAGE-LIEN",
            pdf_title="Bank Mortgage Lien Notice - ULPIN 27140900112233",
            pdf_lines=[
                "ULPIN: 27140900112233 | Survey No: 77/3C | Wakad, Pune",
                "Status: MORTGAGE_LOCKED (State Bank of India Home Loan Lien)",
            ],
            filename="mortgage-lien-wakad.pdf",
            ts_iso=(base_time + timedelta(days=18)).isoformat(),
            encumbrance_target="MORTGAGE_LOCKED",
        )
        conn.execute(
            "INSERT INTO OWNERSHIP VALUES ('OWN-007', 'PCL-004', 'CIT-002', 100.0, ?, NULL)",
            ((base_time + timedelta(days=6)).isoformat(),),
        )

        # Seed Parcel 5: 27140900445566 (SUB_JUDICE)
        _record_committed_tx(
            tx_id="LR-2026-030",
            parcel_id="PCL-005",
            ulpin="27140900445566",
            survey_no="55/8",
            district="Pune",
            taluka="Baramati",
            village="Malegaon",
            area="3,100 sq.m",
            tx_type="Initial registration",
            initiator_id="CIT-003",
            buyer_id="CIT-003",
            seller_ref="GOVT-MAHA-REVENUE",
            buyer_ref="AADHAAR-XXXX-1950",
            pdf_title="Initial RoR - ULPIN 27140900445566",
            pdf_lines=["ULPIN: 27140900445566 | Survey No: 55/8 | Malegaon, Baramati", "Owner: Vikram Joshi"],
            filename="deed-baramati-genesis.pdf",
            ts_iso=(base_time + timedelta(days=7)).isoformat(),
            is_initial=True,
        )
        _record_committed_tx(
            tx_id="LR-2026-031",
            parcel_id="PCL-005",
            ulpin="27140900445566",
            survey_no="55/8",
            district="Pune",
            taluka="Baramati",
            village="Malegaon",
            area="3,100 sq.m",
            tx_type="Court stay tag",
            initiator_id="CIT-003",
            buyer_id="CIT-003",
            seller_ref="AADHAAR-XXXX-1950",
            buyer_ref="CIVIL-COURT-STAY",
            pdf_title="Civil Court Stay Order - ULPIN 27140900445566",
            pdf_lines=[
                "ULPIN: 27140900445566 | Survey No: 55/8 | Malegaon, Baramati",
                "Status: SUB_JUDICE (Civil Court Injunction Stay Order #CS-412/2026)",
            ],
            filename="court-stay-baramati.pdf",
            ts_iso=(base_time + timedelta(days=20)).isoformat(),
            encumbrance_target="SUB_JUDICE",
        )
        conn.execute(
            "INSERT INTO OWNERSHIP VALUES ('OWN-008', 'PCL-005', 'CIT-003', 100.0, ?, NULL)",
            ((base_time + timedelta(days=7)).isoformat(),),
        )

        conn.commit()
    finally:
        conn.close()
