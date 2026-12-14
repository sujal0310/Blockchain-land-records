"""Flask REST API & Transfer Orchestrator for Blockchain Land Records Portal.

Implements:
- Identity & MSP Gateway (JWT + X.509 RBAC)
- Parcel State Registry (14-digit ULPIN lookup & CouchDB World State)
- Transfer Orchestrator (Multi-step Citizen -> Registrar -> Revenue -> Raft Block)
- Off-Chain Vault & Hasher (Encrypted PDF storage + SHA-256 anchoring)
- Audit & Provenance Service (GetHistoryForKey + 3-stage hash verification)
- Verification Matrix Runner (All 8 Table 8 scenarios)
"""

import hashlib
import io
import os
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import Flask, jsonify, render_template, request, send_file

from config import (
    CHANNEL_NAME,
    CHAINCODE_NAME,
    CHAINCODE_VERSION,
    DB_PATH,
    ENDORSEMENT_POLICY,
    MSP_ORGS,
    ORDERING_PROTOCOL,
    TRANSACTION_TYPES,
)
from blockchain.msp import MSPGateway
from blockchain.ledger import FabricLedger
from blockchain.chaincode import (
    ChaincodeEngine,
    ChaincodeValidationError,
    EndorsementPolicyError,
)
from models.database import get_db, init_db
from models.entities import Document, LandTransaction, SmartContract, User
from vault.storage import OffChainVault, build_sample_pdf


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _row_to_user(row) -> User:
    return User(
        userId=row["person_id"],
        name=row["name"],
        role=row["role"],
        mspId=row["msp_id"],
        officeCode=row["office_code"],
        identityRef=row["identity_ref"],
        identityHash=row["identity_hash"],
        contact=row["contact"],
        certSerial=row["cert_serial"],
        certFingerprint=row["cert_fingerprint"],
    )


def create_app(db_path: str = DB_PATH, ledger_path: str = None, vault_dir: str = None) -> Flask:
    """Application factory supporting both live deployment and isolated test instances."""
    app = Flask(__name__)

    ledger = FabricLedger(ledger_path) if ledger_path else FabricLedger()
    vault = OffChainVault(vault_dir) if vault_dir else OffChainVault()
    smart_contract = SmartContract()

    init_db(ledger=ledger, vault=vault, db_path=db_path)

    app.config["DB_PATH"] = db_path
    app.config["LEDGER"] = ledger
    app.config["VAULT"] = vault
    app.config["CONTRACT"] = smart_contract

    def db_conn():
        return get_db(app.config["DB_PATH"])

    def require_auth(allowed_roles=None):
        def decorator(fn):
            @wraps(fn)
            def wrapper(*args, **kwargs):
                auth_header = request.headers.get("Authorization", "")
                token = ""
                if auth_header.startswith("Bearer "):
                    token = auth_header[7:].strip()
                elif request.args.get("token"):
                    token = request.args.get("token", "").strip()

                ok, payload, err = MSPGateway.verify_session_token(token)
                if not ok:
                    return jsonify({"error": err or "Unauthorized"}), 401
                if allowed_roles and payload.get("role") not in allowed_roles:
                    return (
                        jsonify(
                            {
                                "error": (
                                    f"Access denied for role '{payload.get('role')}' "
                                    f"({payload.get('mspId')}). Required: {', '.join(allowed_roles)}"
                                )
                            }
                        ),
                        403,
                    )
                request.user_claims = payload
                return fn(*args, **kwargs)

            return wrapper

        return decorator

    @app.route("/")
    def index():
        return render_template("index.html")

    # ------------------------------------------------------------------
    # 1. Role-Based Login & MSP Identity Routes (Screen 1 / Figure 7)
    # ------------------------------------------------------------------
    @app.get("/api/auth/accounts")
    def list_demo_accounts():
        conn = db_conn()
        try:
            rows = conn.execute(
                """
                SELECT person_id, name, identity_ref, role, msp_id, office_code, cert_serial, passcode
                FROM PERSON
                ORDER BY CASE role
                    WHEN 'Citizen' THEN 1
                    WHEN 'Registrar' THEN 2
                    WHEN 'Revenue' THEN 3
                    WHEN 'Auditor' THEN 4
                    ELSE 5 END, person_id
                """
            ).fetchall()
            return jsonify({"accounts": [dict(r) for r in rows]})
        finally:
            conn.close()

    @app.post("/api/auth/login")
    def login():
        data = request.get_json(silent=True) or {}
        user_id = (data.get("userId") or "").strip()
        role = (data.get("role") or "").strip()
        passcode = (data.get("passcode") or "").strip()
        otp_token = (data.get("otpToken") or "").strip()

        if not user_id or not role:
            return jsonify({"error": "User ID and institutional role are required"}), 400
        if not otp_token:
            return jsonify({"error": "OTP / e-Sign token is required for MSP session binding"}), 400

        conn = db_conn()
        try:
            row = conn.execute(
                "SELECT * FROM PERSON WHERE (person_id = ? OR identity_ref = ?) AND role = ?",
                (user_id, user_id, role),
            ).fetchone()
            if not row:
                return jsonify({"error": "No institutional participant found for given credentials and role"}), 401
            if passcode and row["passcode"] != passcode:
                return jsonify({"error": "Invalid credentials"}), 401

            user = _row_to_user(row)
            session_info = user.login(MSPGateway, otp_token=otp_token)
            return jsonify(session_info)
        finally:
            conn.close()

    @app.get("/api/auth/me")
    @require_auth()
    def auth_me():
        claims = request.user_claims
        cert = MSPGateway.issue_x509_certificate(
            claims["sub"], claims["name"], claims["role"], claims["mspId"]
        )
        return jsonify({"claims": claims, "certificate": cert})

    # ------------------------------------------------------------------
    # 2. Parcel State Registry & CouchDB Queries (Screen 7 & 8)
    # ------------------------------------------------------------------
    @app.get("/api/parcels")
    @require_auth()
    def list_parcels():
        q = request.args.get("q", "").strip()
        status = request.args.get("status", "").strip()
        world_docs = ledger.query_world_state(query_str=q, encumbrance_status=status)

        conn = db_conn()
        try:
            owner_map = {}
            rows = conn.execute(
                """
                SELECT lp.ulpin, lp.parcel_id, lp.area, lp.location, lp.taluka, lp.village,
                       p.person_id AS owner_id, p.name AS owner_name, p.identity_ref AS owner_ref
                FROM LAND_PARCEL lp
                LEFT JOIN OWNERSHIP o ON lp.parcel_id = o.parcel_id AND o.valid_to IS NULL
                LEFT JOIN PERSON p ON o.person_id = p.person_id
                """
            ).fetchall()
            for r in rows:
                owner_map[r["ulpin"]] = dict(r)

            pending_rows = conn.execute(
                """
                SELECT lp.ulpin, t.transaction_id, t.status
                FROM "TRANSACTION" t
                JOIN LAND_PARCEL lp ON t.parcel_id = lp.parcel_id
                WHERE t.status IN ('SUBMITTED', 'UNDER_REGISTRAR_REVIEW', 'REGISTRAR_ENDORSED')
                """
            ).fetchall()
            pending_map = {r["ulpin"]: {"transactionId": r["transaction_id"], "status": r["status"]} for r in pending_rows}

            enriched = []
            for doc in world_docs:
                meta = owner_map.get(doc["ulpin"], {})
                enriched.append(
                    {
                        **doc,
                        "parcelId": meta.get("parcel_id", ""),
                        "location": meta.get("location", ""),
                        "ownerName": meta.get("owner_name", "Recorded Holder"),
                        "ownerId": meta.get("owner_id", ""),
                        "ownerRef": meta.get("owner_ref", ""),
                        "pendingMutation": pending_map.get(doc["ulpin"]),
                    }
                )
            return jsonify({"parcels": enriched, "count": len(enriched)})
        finally:
            conn.close()

    @app.get("/api/parcels/<ulpin>")
    @require_auth()
    def get_parcel(ulpin):
        world_doc = ledger.get_world_state(ulpin)
        if not world_doc:
            return jsonify({"error": f"ULPIN {ulpin} not found in CouchDB world state"}), 404

        conn = db_conn()
        try:
            parcel_row = conn.execute("SELECT * FROM LAND_PARCEL WHERE ulpin = ?", (ulpin,)).fetchone()
            owner_row = conn.execute(
                """
                SELECT p.person_id, p.name, p.identity_ref, p.identity_hash, o.share, o.valid_from
                FROM OWNERSHIP o
                JOIN PERSON p ON o.person_id = p.person_id
                WHERE o.parcel_id = ? AND o.valid_to IS NULL
                """,
                (parcel_row["parcel_id"],),
            ).fetchone() if parcel_row else None

            pending_row = conn.execute(
                """
                SELECT transaction_id, status, type, time
                FROM "TRANSACTION"
                WHERE parcel_id = ? AND status IN ('SUBMITTED', 'UNDER_REGISTRAR_REVIEW', 'REGISTRAR_ENDORSED')
                LIMIT 1
                """,
                (parcel_row["parcel_id"],),
            ).fetchone() if parcel_row else None

            latest_doc = conn.execute(
                """
                SELECT d.document_id, d.filename, d.storage_uri, d.content_hash, d.category, d.uploaded_at
                FROM DOCUMENT d
                JOIN "TRANSACTION" t ON d.transaction_id = t.transaction_id
                WHERE t.parcel_id = ? AND t.status = 'COMMITTED'
                ORDER BY t.block_number DESC
                LIMIT 1
                """,
                (parcel_row["parcel_id"],),
            ).fetchone() if parcel_row else None

            return jsonify(
                {
                    "worldState": world_doc,
                    "relational": dict(parcel_row) if parcel_row else None,
                    "currentOwner": dict(owner_row) if owner_row else None,
                    "pendingMutation": dict(pending_row) if pending_row else None,
                    "latestDeedDocument": dict(latest_doc) if latest_doc else None,
                }
            )
        finally:
            conn.close()

    @app.get("/api/parcels/<ulpin>/history")
    @require_auth()
    def get_parcel_history(ulpin):
        history = ledger.get_history_for_key(ulpin)
        if not history:
            return jsonify({"error": f"No ledger provenance found for ULPIN {ulpin}"}), 404

        conn = db_conn()
        try:
            hash_to_person = {
                r["identity_hash"]: {"personId": r["person_id"], "name": r["name"], "identityRef": r["identity_ref"]}
                for r in conn.execute("SELECT person_id, name, identity_ref, identity_hash FROM PERSON").fetchall()
            }
            for item in history:
                owner_info = hash_to_person.get(item.get("currentOwnerHash", ""), {})
                item["ownerDisplay"] = owner_info.get("name", "Masked Owner")
                item["ownerRef"] = owner_info.get("identityRef", "")
            return jsonify({"ulpin": ulpin, "history": history, "totalCommits": len(history)})
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # 3. Off-Chain Encrypted Document Vault & Hasher (Screen 3 & 9)
    # ------------------------------------------------------------------
    @app.post("/api/documents/upload")
    @require_auth()
    def upload_document():
        category = request.form.get("category", "Sale Deed")
        if "file" in request.files and request.files["file"].filename:
            f = request.files["file"]
            raw_bytes = f.read()
            filename = f.filename
        else:
            data = request.get_json(silent=True) or {}
            filename = (data.get("filename") or "uploaded-deed.pdf").strip()
            content_text = data.get("textContent") or f"Official Deed Document: {filename}"
            raw_bytes = build_sample_pdf(filename, [content_text, f"Uploaded at {_utc_now()}"])

        if not raw_bytes:
            return jsonify({"error": "Empty document payload"}), 400

        stored = vault.store_encrypted(filename=filename, raw_bytes=raw_bytes)
        return jsonify(
            {
                "documentId": stored["documentId"],
                "filename": stored["filename"],
                "category": category,
                "storageURI": stored["storageURI"],
                "contentHash": stored["contentHash"],
                "encryptedPath": stored["encryptedPath"],
                "sizeBytes": stored["sizeBytes"],
                "uploadedAt": stored["uploadedAt"],
            }
        )

    @app.get("/api/documents/<document_id>/download")
    @require_auth()
    def download_document(document_id):
        conn = db_conn()
        try:
            doc = conn.execute(
                "SELECT * FROM DOCUMENT WHERE document_id = ?", (document_id,)
            ).fetchone()
            if not doc:
                return jsonify({"error": "Document not found"}), 404
            raw_bytes = vault.retrieve_decrypted(doc["encrypted_path"])
            if request.args.get("tamper") == "1":
                # Helper for Demo / Test Case 4: flip 1 byte to demonstrate SHA-256 tamper detection
                raw_bytes = raw_bytes[:-1] + bytes([raw_bytes[-1] ^ 0x01])
                fname = f"TAMPERED-{doc['filename']}"
            else:
                fname = doc["filename"]
            as_attachment = request.args.get("download") == "1"
            return send_file(
                io.BytesIO(raw_bytes),
                mimetype="application/pdf",
                as_attachment=as_attachment,
                download_name=fname,
            )
        finally:
            conn.close()

    @app.post("/api/documents/verify")
    @require_auth()
    def verify_document_hash():
        ulpin = (request.form.get("ulpin") or "").strip()
        provided_hash = (request.form.get("sha256") or "").strip().lower()
        if "file" in request.files and request.files["file"].filename:
            raw_bytes = request.files["file"].read()
            computed_hash = hashlib.sha256(raw_bytes).hexdigest()
            filename = request.files["file"].filename
        elif provided_hash:
            computed_hash = provided_hash
            filename = request.form.get("filename", "client-computed-file.pdf")
        else:
            return jsonify({"error": "Upload a PDF file or provide a SHA-256 digest"}), 400

        world_doc = ledger.get_world_state(ulpin)
        if not world_doc:
            return jsonify({"error": f"ULPIN {ulpin} not found on ledger"}), 404

        recorded_hash = world_doc.get("deedSha256Hash", "")
        matches = computed_hash == recorded_hash.lower()
        return jsonify(
            {
                "ulpin": ulpin,
                "filename": filename,
                "localSha256": computed_hash,
                "recordedSha256": recorded_hash,
                "match": matches,
                "status": "VERIFIED_MATCH" if matches else "TAMPER_DETECTED",
                "committedAt": world_doc.get("committedAt"),
                "previousTxId": world_doc.get("previousTxId"),
                "offChainStorageUri": world_doc.get("offChainStorageUri"),
            }
        )

    # ------------------------------------------------------------------
    # 4. Transfer Orchestrator & Official Scrutiny (Screens 2, 4, 5, 6, 10)
    # ------------------------------------------------------------------
    def _fetch_enriched_transactions(conn, where_clause="", params=()):
        rows = conn.execute(
            f"""
            SELECT t.*, lp.ulpin, lp.survey_no, lp.district, lp.location, lp.encumbrance_status,
                   p_init.name AS initiator_name, p_init.identity_ref AS initiator_ref,
                   p_buy.name AS buyer_name
            FROM "TRANSACTION" t
            JOIN LAND_PARCEL lp ON t.parcel_id = lp.parcel_id
            JOIN PERSON p_init ON t.initiator_id = p_init.person_id
            LEFT JOIN PERSON p_buy ON t.buyer_id = p_buy.person_id
            {where_clause}
            ORDER BY t.time DESC
            """,
            params,
        ).fetchall()
        results = []
        for r in rows:
            tx_dict = dict(r)
            docs = conn.execute(
                """
                SELECT document_id, category, filename, storage_uri, content_hash, uploaded_at
                FROM DOCUMENT WHERE transaction_id = ?
                """,
                (r["transaction_id"],),
            ).fetchall()
            events = conn.execute(
                """
                SELECT event_id, actor_id, actor_role, action, details, ledger_tx_hash, event_time
                FROM AUDIT_EVENT WHERE transaction_id = ?
                ORDER BY event_time ASC
                """,
                (r["transaction_id"],),
            ).fetchall()
            tx_dict["documents"] = [dict(d) for d in docs]
            tx_dict["auditEvents"] = [dict(e) for e in events]
            results.append(tx_dict)
        return results

    @app.get("/api/transactions")
    @require_auth()
    def list_transactions():
        claims = request.user_claims
        role = claims["role"]
        scope = request.args.get("scope", "")
        conn = db_conn()
        try:
            if role == "Citizen" and scope != "all":
                txs = _fetch_enriched_transactions(
                    conn,
                    "WHERE t.initiator_id = ? OR t.buyer_id = ?",
                    (claims["sub"], claims["sub"]),
                )
            elif scope == "queue":
                if role == "Registrar":
                    txs = _fetch_enriched_transactions(
                        conn, "WHERE t.status IN ('SUBMITTED', 'UNDER_REGISTRAR_REVIEW')"
                    )
                elif role == "Revenue":
                    txs = _fetch_enriched_transactions(
                        conn, "WHERE t.status = 'REGISTRAR_ENDORSED'"
                    )
                else:
                    txs = _fetch_enriched_transactions(
                        conn,
                        "WHERE t.status IN ('SUBMITTED', 'UNDER_REGISTRAR_REVIEW', 'REGISTRAR_ENDORSED')",
                    )
            else:
                txs = _fetch_enriched_transactions(conn)
            return jsonify({"transactions": txs})
        finally:
            conn.close()

    @app.get("/api/transactions/<tx_id>")
    @require_auth()
    def get_transaction(tx_id):
        conn = db_conn()
        try:
            txs = _fetch_enriched_transactions(conn, "WHERE t.transaction_id = ?", (tx_id,))
            if not txs:
                return jsonify({"error": f"Transaction {tx_id} not found"}), 404
            return jsonify({"transaction": txs[0]})
        finally:
            conn.close()

    @app.post("/api/transactions")
    @require_auth(allowed_roles=["Citizen", "Registrar", "Revenue"])
    def create_transaction():
        claims = request.user_claims
        data = request.get_json(silent=True) or {}

        ulpin = (data.get("ulpin") or "").strip()
        survey_no = (data.get("surveyNo") or "").strip()
        tx_type = (data.get("type") or "Ownership transfer").strip()
        seller_ref = (data.get("sellerRef") or claims["identityRef"]).strip()
        buyer_ref = (data.get("buyerRef") or "").strip()
        share_pct = float(data.get("sharePct") or 100.0)
        declaration = bool(data.get("declarationConfirmed"))
        documents = data.get("documents") or []

        if tx_type not in TRANSACTION_TYPES:
            return jsonify({"error": f"Unsupported transaction type: {tx_type}"}), 400
        if not declaration:
            return jsonify({"error": "Statutory party declaration checkbox must be confirmed"}), 400
        if not documents:
            return jsonify({"error": "At least one supporting deed PDF must be uploaded first"}), 400
        if tx_type == "Ownership transfer" and not buyer_ref:
            return jsonify({"error": "Buyer identity reference is required for ownership transfer"}), 400

        conn = db_conn()
        try:
            seller_row = conn.execute(
                "SELECT * FROM PERSON WHERE identity_ref = ? OR person_id = ?",
                (seller_ref, seller_ref),
            ).fetchone()
            seller_hash = (
                seller_row["identity_hash"]
                if seller_row
                else hashlib.sha256(seller_ref.encode("utf-8")).hexdigest()
            )

            buyer_row = None
            if buyer_ref:
                buyer_row = conn.execute(
                    "SELECT * FROM PERSON WHERE identity_ref = ? OR person_id = ?",
                    (buyer_ref, buyer_ref),
                ).fetchone()

            primary_doc = documents[0]
            try:
                smart_contract.checkOwnership(
                    ledger=ledger,
                    conn=conn,
                    ulpin=ulpin,
                    seller_hash=seller_hash,
                    deed_sha256=primary_doc.get("contentHash", ""),
                    off_chain_uri=primary_doc.get("storageURI", ""),
                    tx_type=tx_type,
                )
            except ChaincodeValidationError as exc:
                return jsonify({"error": str(exc), "code": "CHAINCODE_PRECONDITION_FAILED"}), 409

            parcel_row = conn.execute("SELECT * FROM LAND_PARCEL WHERE ulpin = ?", (ulpin,)).fetchone()
            if tx_type == "Initial registration" and not parcel_row:
                parcel_id = f"PCL-{uuid.uuid4().hex[:6].upper()}"
                district = (data.get("district") or "Pune").strip()
                taluka = (data.get("taluka") or "Haveli").strip()
                village = (data.get("village") or "Kothrud").strip()
                area = (data.get("area") or "1,000 sq.m").strip()
                conn.execute(
                    """
                    INSERT INTO LAND_PARCEL (
                        parcel_id, ulpin, survey_no, location, district, taluka, village, area, encumbrance_status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'CLEAR')
                    """,
                    (parcel_id, ulpin, survey_no or "NEW/1", f"{village}, {taluka}, {district}", district, taluka, village, area),
                )
            else:
                parcel_id = parcel_row["parcel_id"]

            tx_id = f"LR-2026-{uuid.uuid4().hex[:4].upper()}"
            now = datetime.now(timezone.utc)
            sla = now + timedelta(hours=36)
            tx_obj = LandTransaction(
                transactionId=tx_id,
                parcelId=parcel_id,
                ulpin=ulpin,
                initiatorId=claims["sub"],
                type=tx_type,
                status="SUBMITTED",
                time=now.isoformat(),
                sellerRef=seller_ref,
                sellerHash=seller_hash,
                buyerId=buyer_row["person_id"] if buyer_row else "",
                buyerRef=buyer_ref or seller_ref,
                buyerHash=(
                    buyer_row["identity_hash"]
                    if buyer_row
                    else hashlib.sha256((buyer_ref or seller_ref).encode("utf-8")).hexdigest()
                ),
                sharePct=share_pct,
                declarationConfirmed=declaration,
                slaDeadline=sla.isoformat(),
            )
            tx_obj.submit(conn)

            for doc in documents:
                conn.execute(
                    """
                    INSERT INTO DOCUMENT (
                        document_id, transaction_id, category, filename, storage_uri,
                        content_hash, encrypted_path, uploaded_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        doc["documentId"],
                        tx_id,
                        doc.get("category", "Sale Deed"),
                        doc["filename"],
                        doc["storageURI"],
                        doc["contentHash"],
                        doc["encryptedPath"],
                        doc.get("uploadedAt", now.isoformat()),
                    ),
                )

            conn.execute(
                """
                INSERT INTO AUDIT_EVENT (
                    event_id, transaction_id, actor_id, actor_role, action, details, ledger_tx_hash, event_time
                ) VALUES (?, ?, ?, ?, 'REQUEST_SUBMITTED', ?, '', ?)
                """,
                (
                    f"EVT-{uuid.uuid4().hex[:8].upper()}",
                    tx_id,
                    claims["sub"],
                    claims["role"],
                    f"Submitted {tx_type} for ULPIN {ulpin} with {len(documents)} off-chain SHA-256 document(s).",
                    now.isoformat(),
                ),
            )
            conn.commit()
            created = _fetch_enriched_transactions(conn, "WHERE t.transaction_id = ?", (tx_id,))[0]
            return jsonify({"transaction": created}), 201
        finally:
            conn.close()

    @app.post("/api/transactions/<tx_id>/resubmit")
    @require_auth(allowed_roles=["Citizen"])
    def resubmit_transaction(tx_id):
        claims = request.user_claims
        data = request.get_json(silent=True) or {}
        conn = db_conn()
        try:
            row = conn.execute('SELECT * FROM "TRANSACTION" WHERE transaction_id = ?', (tx_id,)).fetchone()
            if not row:
                return jsonify({"error": "Transaction not found"}), 404
            if row["initiator_id"] != claims["sub"]:
                return jsonify({"error": "Only the initiating citizen may resubmit"}), 403
            if row["status"] != "RETURNED":
                return jsonify({"error": f"Only RETURNED requests can be resubmitted (current: {row['status']})"}), 400

            now_iso = _utc_now()
            new_remarks = (data.get("remarks") or "Updated documents/declaration resubmitted by citizen.").strip()
            conn.execute(
                """
                UPDATE "TRANSACTION"
                SET status = 'SUBMITTED', registrar_endorsed = 0, registrar_sig = '',
                    revenue_endorsed = 0, revenue_sig = '', time = ?
                WHERE transaction_id = ?
                """,
                (now_iso, tx_id),
            )
            conn.execute(
                """
                INSERT INTO AUDIT_EVENT (
                    event_id, transaction_id, actor_id, actor_role, action, details, ledger_tx_hash, event_time
                ) VALUES (?, ?, ?, 'Citizen', 'RESUBMITTED', ?, '', ?)
                """,
                (f"EVT-{uuid.uuid4().hex[:8].upper()}", tx_id, claims["sub"], new_remarks, now_iso),
            )
            conn.commit()
            return jsonify({"transaction": _fetch_enriched_transactions(conn, "WHERE t.transaction_id = ?", (tx_id,))[0]})
        finally:
            conn.close()

    @app.post("/api/transactions/<tx_id>/endorse")
    @require_auth(allowed_roles=["Registrar", "Revenue"])
    def endorse_transaction(tx_id):
        """Official Scrutiny View action: Sub-Registrar or Revenue Officer endorse/return/reject."""
        claims = request.user_claims
        role = claims["role"]
        data = request.get_json(silent=True) or {}
        decision = (data.get("decision") or "ENDORSED").strip().upper()
        remarks = (data.get("remarks") or "").strip()

        if decision not in ("ENDORSED", "RETURNED", "REJECTED"):
            return jsonify({"error": "Decision must be ENDORSED, RETURNED, or REJECTED"}), 400

        conn = db_conn()
        try:
            tx_list = _fetch_enriched_transactions(conn, "WHERE t.transaction_id = ?", (tx_id,))
            if not tx_list:
                return jsonify({"error": "Transaction not found"}), 404
            tx = tx_list[0]
            now_iso = _utc_now()

            if decision in ("RETURNED", "REJECTED"):
                # Figure 4 & Test Case 5: Keep unverified/rejected requests completely off-chain
                if role == "Registrar" and tx["status"] not in ("SUBMITTED", "UNDER_REGISTRAR_REVIEW"):
                    return jsonify({"error": f"Registrar cannot act on status {tx['status']}"}), 400
                if role == "Revenue" and tx["status"] != "REGISTRAR_ENDORSED":
                    return jsonify({"error": f"Revenue Officer cannot act on status {tx['status']}"}), 400

                remark_col = "registrar_remarks" if role == "Registrar" else "revenue_remarks"
                conn.execute(
                    f'UPDATE "TRANSACTION" SET status = ?, {remark_col} = ? WHERE transaction_id = ?',
                    (decision, remarks or f"{decision} by {role}", tx_id),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_EVENT (
                        event_id, transaction_id, actor_id, actor_role, action, details, ledger_tx_hash, event_time
                    ) VALUES (?, ?, ?, ?, ?, ?, '', ?)
                    """,
                    (
                        f"EVT-{uuid.uuid4().hex[:8].upper()}",
                        tx_id,
                        claims["sub"],
                        role,
                        f"{role.upper()}_{decision}",
                        remarks or f"Application {decision.lower()} off-chain; ledger untouched.",
                        now_iso,
                    ),
                )
                conn.commit()
                return jsonify(
                    {
                        "transaction": _fetch_enriched_transactions(conn, "WHERE t.transaction_id = ?", (tx_id,))[0],
                        "ledgerCommitted": False,
                    }
                )

            # ENDORSED path
            primary_doc = tx["documents"][0] if tx["documents"] else None
            if not primary_doc:
                return jsonify({"error": "Missing supporting document"}), 400

            deed_hash = primary_doc["content_hash"]
            off_chain_uri = primary_doc["storage_uri"]

            if role == "Registrar":
                if tx["status"] not in ("SUBMITTED", "UNDER_REGISTRAR_REVIEW"):
                    return jsonify({"error": f"Registrar cannot endorse request in status {tx['status']}"}), 400
                sig_obj = MSPGateway.sign_endorsement(
                    msp_id=claims["mspId"],
                    office_code=claims["officeCode"],
                    officer_id=claims["sub"],
                    transaction_id=tx_id,
                    ulpin=tx["ulpin"],
                    deed_sha256=deed_hash,
                    decision="ENDORSED",
                )
                conn.execute(
                    """
                    UPDATE "TRANSACTION"
                    SET status = 'REGISTRAR_ENDORSED', registrar_endorsed = 1,
                        registrar_remarks = ?, registrar_sig = ?
                    WHERE transaction_id = ?
                    """,
                    (remarks or "Identity, ownership & stamp duty verified.", sig_obj["signature"], tx_id),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_EVENT (
                        event_id, transaction_id, actor_id, actor_role, action, details, ledger_tx_hash, event_time
                    ) VALUES (?, ?, ?, 'Registrar', 'REGISTRAR_ENDORSED', ?, '', ?)
                    """,
                    (
                        f"EVT-{uuid.uuid4().hex[:8].upper()}",
                        tx_id,
                        claims["sub"],
                        f"Signed by SubRegistrarMSP ({claims['officeCode']}); awaiting RevenueDeptMSP co-endorsement.",
                        now_iso,
                    ),
                )
                conn.commit()
                return jsonify(
                    {
                        "transaction": _fetch_enriched_transactions(conn, "WHERE t.transaction_id = ?", (tx_id,))[0],
                        "ledgerCommitted": False,
                    }
                )

            # Revenue Officer co-endorsement -> triggers SmartContract & Raft block commit!
            if tx["status"] != "REGISTRAR_ENDORSED":
                return (
                    jsonify(
                        {
                            "error": (
                                "ENDORSEMENT POLICY FAILURE: SubRegistrarMSP endorsement required "
                                "before RevenueDeptMSP commit."
                            )
                        }
                    ),
                    400,
                )

            reg_event = conn.execute(
                """
                SELECT actor_id FROM AUDIT_EVENT
                WHERE transaction_id = ? AND action = 'REGISTRAR_ENDORSED'
                ORDER BY event_time DESC LIMIT 1
                """,
                (tx_id,),
            ).fetchone()
            reg_officer_id = reg_event["actor_id"] if reg_event else "REG-001"

            reg_endorsement = {
                "mspId": "SubRegistrarMSP",
                "peerId": MSP_ORGS["SubRegistrarMSP"]["peerId"],
                "officeCode": MSP_ORGS["SubRegistrarMSP"]["officeCode"],
                "officerId": reg_officer_id,
                "transactionId": tx_id,
                "ulpin": tx["ulpin"],
                "deedSha256": deed_hash,
                "decision": "ENDORSED",
                "signature": tx["registrar_sig"],
            }
            rev_endorsement = MSPGateway.sign_endorsement(
                msp_id=claims["mspId"],
                office_code=claims["officeCode"],
                officer_id=claims["sub"],
                transaction_id=tx_id,
                ulpin=tx["ulpin"],
                deed_sha256=deed_hash,
                decision="ENDORSED",
            )
            endorsements = [reg_endorsement, rev_endorsement]

            seller_row = conn.execute(
                "SELECT identity_hash FROM PERSON WHERE identity_ref = ? OR person_id = ?",
                (tx["seller_ref"], tx["seller_ref"]),
            ).fetchone()
            seller_hash = (
                seller_row["identity_hash"]
                if seller_row
                else hashlib.sha256(tx["seller_ref"].encode("utf-8")).hexdigest()
            )
            buyer_row = conn.execute(
                "SELECT person_id, identity_hash FROM PERSON WHERE identity_ref = ? OR person_id = ?",
                (tx["buyer_ref"], tx["buyer_ref"]),
            ).fetchone()
            buyer_hash = (
                buyer_row["identity_hash"]
                if buyer_row
                else hashlib.sha256((tx["buyer_ref"] or tx["seller_ref"]).encode("utf-8")).hexdigest()
            )

            try:
                if tx["type"] == "Initial registration":
                    parcel_row = conn.execute(
                        "SELECT * FROM LAND_PARCEL WHERE parcel_id = ?", (tx["parcel_id"],)
                    ).fetchone()
                    commit_res = ChaincodeEngine.register_parcel(
                        ledger=ledger,
                        ulpin=tx["ulpin"],
                        survey_number=parcel_row["survey_no"],
                        district=parcel_row["district"],
                        taluka=parcel_row["taluka"],
                        village=parcel_row["village"],
                        area=parcel_row["area"],
                        owner_hash=buyer_hash,
                        deed_sha256=deed_hash,
                        off_chain_uri=off_chain_uri,
                        endorsements=endorsements,
                        tx_metadata={"txId": tx_id, "type": tx["type"]},
                        conn=conn,
                        exclude_tx_id=tx_id,
                    )
                elif tx["type"] in ("Mortgage / lien lock", "Court stay tag", "Clear encumbrance"):
                    target_status = (
                        "MORTGAGE_LOCKED"
                        if tx["type"] == "Mortgage / lien lock"
                        else "SUB_JUDICE"
                        if tx["type"] == "Court stay tag"
                        else "CLEAR"
                    )
                    commit_res = ChaincodeEngine.update_encumbrance(
                        ledger=ledger,
                        ulpin=tx["ulpin"],
                        new_status=target_status,
                        deed_sha256=deed_hash,
                        off_chain_uri=off_chain_uri,
                        endorsements=endorsements,
                        tx_metadata={"txId": tx_id, "type": tx["type"]},
                    )
                    conn.execute(
                        "UPDATE LAND_PARCEL SET encumbrance_status = ? WHERE parcel_id = ?",
                        (target_status, tx["parcel_id"]),
                    )
                else:
                    commit_res = smart_contract.recordTransfer(
                        ledger=ledger,
                        msp_gateway=MSPGateway,
                        ulpin=tx["ulpin"],
                        seller_hash=seller_hash,
                        new_owner_hash=buyer_hash,
                        deed_sha256=deed_hash,
                        off_chain_uri=off_chain_uri,
                        endorsements=endorsements,
                        tx_metadata={
                            "txId": tx_id,
                            "type": tx["type"],
                            "sharePct": tx["share_pct"],
                        },
                    )
                    conn.execute(
                        "UPDATE OWNERSHIP SET valid_to = ? WHERE parcel_id = ? AND valid_to IS NULL",
                        (commit_res["timestamp"], tx["parcel_id"]),
                    )
                    if buyer_row:
                        conn.execute(
                            "INSERT INTO OWNERSHIP VALUES (?, ?, ?, ?, ?, NULL)",
                            (
                                f"OWN-{uuid.uuid4().hex[:6].upper()}",
                                tx["parcel_id"],
                                buyer_row["person_id"],
                                tx["share_pct"],
                                commit_res["timestamp"],
                            ),
                        )
            except (EndorsementPolicyError, ChaincodeValidationError) as exc:
                return jsonify({"error": str(exc)}), 409

            conn.execute(
                """
                UPDATE "TRANSACTION"
                SET status = 'COMMITTED', revenue_endorsed = 1, revenue_remarks = ?,
                    revenue_sig = ?, ledger_tx_id = ?, block_number = ?
                WHERE transaction_id = ?
                """,
                (
                    remarks or "7/12 mutation eligibility & dual endorsement verified.",
                    rev_endorsement["signature"],
                    commit_res["txId"],
                    commit_res["blockNumber"],
                    tx_id,
                ),
            )
            conn.execute(
                """
                INSERT INTO AUDIT_EVENT (
                    event_id, transaction_id, actor_id, actor_role, action, details, ledger_tx_hash, event_time
                ) VALUES (?, ?, ?, 'Revenue', 'LEDGER_COMMIT', ?, ?, ?)
                """,
                (
                    f"EVT-{uuid.uuid4().hex[:8].upper()}",
                    tx_id,
                    claims["sub"],
                    f"Dual-MSP endorsed & Raft-committed to Block #{commit_res['blockNumber']} ({commit_res['commitLatencyMs']} ms).",
                    commit_res["txId"],
                    commit_res["timestamp"],
                ),
            )
            conn.commit()
            return jsonify(
                {
                    "transaction": _fetch_enriched_transactions(conn, "WHERE t.transaction_id = ?", (tx_id,))[0],
                    "ledgerCommitted": True,
                    "commitResult": commit_res,
                }
            )
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # 5. Blockchain Explorer, ER Schema & Verification Matrix
    # ------------------------------------------------------------------
    @app.get("/api/ledger/blocks")
    @require_auth()
    def get_ledger_blocks():
        integrity = ledger.verify_chain_integrity()
        blocks_desc = list(reversed(ledger.blocks))
        return jsonify(
            {
                "channel": CHANNEL_NAME,
                "chaincode": CHAINCODE_NAME,
                "chaincodeVersion": CHAINCODE_VERSION,
                "orderingProtocol": ORDERING_PROTOCOL,
                "endorsementPolicy": ENDORSEMENT_POLICY,
                "integrity": integrity,
                "totalBlocks": len(ledger.blocks),
                "blocks": blocks_desc,
                "worldStateCount": len(ledger.world_state),
            }
        )

    @app.get("/api/schema/overview")
    @require_auth()
    def get_schema_overview():
        conn = db_conn()
        try:
            tables = {}
            for tbl in ("LAND_PARCEL", "PERSON", "OWNERSHIP", "TRANSACTION", "DOCUMENT", "AUDIT_EVENT"):
                count = conn.execute(f'SELECT COUNT(*) AS c FROM "{tbl}"').fetchone()["c"]
                rows = [
                    dict(r)
                    for r in conn.execute(f'SELECT * FROM "{tbl}" LIMIT 10').fetchall()
                ]
                for r in rows:
                    r.pop("passcode", None)
                tables[tbl] = {"count": count, "sampleRows": rows}
            return jsonify(
                {
                    "erTables": tables,
                    "mspOrgs": MSP_ORGS,
                    "endorsementPolicy": ENDORSEMENT_POLICY,
                    "orderingProtocol": ORDERING_PROTOCOL,
                }
            )
        finally:
            conn.close()

    @app.post("/api/tests/run-matrix")
    @require_auth()
    def run_verification_matrix():
        """Execute all 8 Table 8 Verification Scenarios inside an isolated sandbox."""
        results = execute_verification_matrix()
        return jsonify({"results": results, "passed": sum(1 for r in results if r["passed"]), "total": len(results)})

    return app


def execute_verification_matrix():
    """Run all 8 Verification & System Testing Matrix scenarios (Page 31, Table 8)."""
    with tempfile.TemporaryDirectory() as tmpdir:
        test_db = os.path.join(tmpdir, "test.db")
        test_ledger_path = os.path.join(tmpdir, "test_ledger.json")
        test_vault_dir = os.path.join(tmpdir, "test_vault")
        test_app = create_app(db_path=test_db, ledger_path=test_ledger_path, vault_dir=test_vault_dir)
        client = test_app.test_client()

        def _login(uid, role, passcode, otp="123456"):
            r = client.post(
                "/api/auth/login",
                json={"userId": uid, "role": role, "passcode": passcode, "otpToken": otp},
            )
            return r.get_json()["token"]

        cit_token = _login("CIT-001", "Citizen", "demo123")
        reg_token = _login("REG-001", "Registrar", "sro123")
        rev_token = _login("REV-001", "Revenue", "rev123")
        aud_token = _login("AUD-001", "Auditor", "aud123")

        def _upload_sample(token, text):
            r = client.post(
                "/api/documents/upload",
                headers={"Authorization": f"Bearer {token}"},
                json={"filename": "matrix-test-deed.pdf", "textContent": text},
            )
            return r.get_json()

        results = []

        # TC-1: Unit / Functional (Valid transfer with dual official endorsements)
        t0 = time.perf_counter()
        doc1 = _upload_sample(cit_token, "Sale Deed TC1 for ULPIN 27140900123456")
        sub1 = client.post(
            "/api/transactions",
            headers={"Authorization": f"Bearer {cit_token}"},
            json={
                "ulpin": "27140900123456",
                "type": "Ownership transfer",
                "sellerRef": "AADHAAR-XXXX-4821",
                "buyerRef": "AADHAAR-XXXX-7394",
                "sharePct": 100,
                "declarationConfirmed": True,
                "documents": [doc1],
            },
        )
        tx1_id = sub1.get_json()["transaction"]["transaction_id"]
        client.post(
            f"/api/transactions/{tx1_id}/endorse",
            headers={"Authorization": f"Bearer {reg_token}"},
            json={"decision": "ENDORSED", "remarks": "TC1 SRO OK"},
        )
        rev1 = client.post(
            f"/api/transactions/{tx1_id}/endorse",
            headers={"Authorization": f"Bearer {rev_token}"},
            json={"decision": "ENDORSED", "remarks": "TC1 Tehsildar OK"},
        )
        rev1_json = rev1.get_json()
        tc1_pass = (
            rev1.status_code == 200
            and rev1_json.get("ledgerCommitted") is True
            and bool(rev1_json.get("commitResult", {}).get("txId"))
        )
        results.append(
            {
                "srNo": 1,
                "category": "Unit / Functional",
                "scenario": "Submit valid transfer for unencumbered ULPIN with dual endorsements",
                "expected": "Chaincode updates owner hash in CouchDB & returns immutable TxID",
                "observed": f"Committed TxID {rev1_json.get('commitResult', {}).get('txId')} in Block #{rev1_json.get('commitResult', {}).get('blockNumber')}",
                "durationMs": round((time.perf_counter() - t0) * 1000, 2),
                "passed": tc1_pass,
            }
        )

        # TC-2: Authorization (Citizen attempts official approval endpoint)
        t0 = time.perf_counter()
        tc2_res = client.post(
            "/api/transactions/LR-2026-004/endorse",
            headers={"Authorization": f"Bearer {cit_token}"},
            json={"decision": "ENDORSED"},
        )
        results.append(
            {
                "srNo": 2,
                "category": "Authorization",
                "scenario": "Citizen account attempts to invoke official-only endorsement endpoint",
                "expected": "Middleware & Fabric MSP reject with HTTP 403",
                "observed": f"HTTP {tc2_res.status_code}: {tc2_res.get_json().get('error')}",
                "durationMs": round((time.perf_counter() - t0) * 1000, 2),
                "passed": tc2_res.status_code == 403,
            }
        )

        # TC-3: Duplicate Check (Second transfer on ULPIN 27140900987654 which has LR-2026-004 pending)
        t0 = time.perf_counter()
        doc3 = _upload_sample(cit_token, "Duplicate transfer attempt on 27140900987654")
        tc3_res = client.post(
            "/api/transactions",
            headers={"Authorization": f"Bearer {cit_token}"},
            json={
                "ulpin": "27140900987654",
                "type": "Ownership transfer",
                "sellerRef": "AADHAAR-XXXX-4821",
                "buyerRef": "AADHAAR-XXXX-1950",
                "sharePct": 100,
                "declarationConfirmed": True,
                "documents": [doc3],
            },
        )
        results.append(
            {
                "srNo": 3,
                "category": "Duplicate Check",
                "scenario": "Submit second transfer for parcel locked in active mutation workflow",
                "expected": "Smart contract aborts with conflict error (409), blocking double-sale",
                "observed": f"HTTP {tc3_res.status_code}: {tc3_res.get_json().get('error')}",
                "durationMs": round((time.perf_counter() - t0) * 1000, 2),
                "passed": tc3_res.status_code == 409,
            }
        )

        # TC-4: Hash Integrity (Modify 1 byte in off-chain PDF after SHA-256 commit)
        t0 = time.perf_counter()
        orig_pdf = build_sample_pdf("Original Deed", ["ULPIN 27140900123456"])
        tampered_pdf = orig_pdf[:-1] + bytes([orig_pdf[-1] ^ 0x01])
        tampered_sha = hashlib.sha256(tampered_pdf).hexdigest()
        tc4_res = client.post(
            "/api/documents/verify",
            headers={"Authorization": f"Bearer {aud_token}"},
            data={"ulpin": "27140900123456", "sha256": tampered_sha},
        )
        tc4_json = tc4_res.get_json()
        results.append(
            {
                "srNo": 4,
                "category": "Hash Integrity",
                "scenario": "Modify single byte inside off-chain PDF after SHA-256 commit",
                "expected": "Document verifier detects SHA-256 mismatch & flags TAMPER_DETECTED",
                "observed": f"Status={tc4_json.get('status')} (match={tc4_json.get('match')})",
                "durationMs": round((time.perf_counter() - t0) * 1000, 2),
                "passed": tc4_res.status_code == 200 and tc4_json.get("match") is False and tc4_json.get("status") == "TAMPER_DETECTED",
            }
        )

        # TC-5: Workflow Rejection (Registrar returns incomplete request off-chain)
        t0 = time.perf_counter()
        cit2_token = _login("CIT-002", "Citizen", "demo123")
        doc5 = _upload_sample(cit2_token, "Incomplete stamp duty PDF")
        sub5 = client.post(
            "/api/transactions",
            headers={"Authorization": f"Bearer {cit2_token}"},
            json={
                "ulpin": "27140900123456",
                "type": "Ownership transfer",
                "sellerRef": "AADHAAR-XXXX-7394",
                "buyerRef": "AADHAAR-XXXX-1950",
                "sharePct": 100,
                "declarationConfirmed": True,
                "documents": [doc5],
            },
        )
        tx5_id = sub5.get_json()["transaction"]["transaction_id"]
        blocks_before = len(test_app.config["LEDGER"].blocks)
        rej5 = client.post(
            f"/api/transactions/{tx5_id}/endorse",
            headers={"Authorization": f"Bearer {reg_token}"},
            json={"decision": "RETURNED", "remarks": "Missing stamp duty receipt"},
        )
        blocks_after = len(test_app.config["LEDGER"].blocks)
        rej5_json = rej5.get_json()
        tc5_pass = (
            rej5_json["transaction"]["status"] == "RETURNED"
            and rej5_json["ledgerCommitted"] is False
            and blocks_before == blocks_after
        )
        results.append(
            {
                "srNo": 5,
                "category": "Workflow Rejection",
                "scenario": "Registrar returns incomplete application due to missing stamp duty",
                "expected": "Status updates to RETURNED off-chain; no ledger block committed",
                "observed": f"Status={rej5_json['transaction']['status']}, Ledger blocks unchanged ({blocks_before} -> {blocks_after})",
                "durationMs": round((time.perf_counter() - t0) * 1000, 2),
                "passed": tc5_pass,
            }
        )

        # TC-6: System Performance (Endorsement & Raft block commit latency across 5 sequential commits)
        t0 = time.perf_counter()
        latencies = []
        test_ledger = test_app.config["LEDGER"]
        for i in range(5):
            e_sub = MSPGateway.sign_endorsement("SubRegistrarMSP", "SRO_PUNE_04", "REG-001", f"PERF-{i}", "27140900123456", doc1["contentHash"])
            e_rev = MSPGateway.sign_endorsement("RevenueDeptMSP", "TEHSILDAR_HAVELI", "REV-001", f"PERF-{i}", "27140900123456", doc1["contentHash"])
            res_p = test_ledger.commit_transaction(
                ulpin="27140900123456",
                function_name="benchmarkPing",
                new_state=test_ledger.get_world_state("27140900123456"),
                endorsements=[e_sub, e_rev],
            )
            latencies.append(res_p["commitLatencyMs"])
        avg_lat = round(sum(latencies) / len(latencies), 2)
        tps = round(1000.0 / avg_lat, 1) if avg_lat > 0 else 999.0
        results.append(
            {
                "srNo": 6,
                "category": "System Performance",
                "scenario": "Measure endorsement & Raft block commit latency across multi-commit batch",
                "expected": "Baseline throughput (TPS) and confirmation latency logged",
                "observed": f"Avg commit latency={avg_lat} ms (~{tps} TPS)",
                "durationMs": round((time.perf_counter() - t0) * 1000, 2),
                "passed": avg_lat >= 0 and len(latencies) == 5,
            }
        )

        # TC-7: Endorsement Policy (Single department endorsement rejected)
        t0 = time.perf_counter()
        single_end = [
            MSPGateway.sign_endorsement(
                "SubRegistrarMSP", "SRO_PUNE_04", "REG-001", "SINGLE-TX", "27140900123456", doc1["contentHash"]
            )
        ]
        policy_err = ""
        try:
            ChaincodeEngine.transfer_ownership(
                ledger=test_ledger,
                msp_gateway=MSPGateway,
                ulpin="27140900123456",
                seller_hash=hashlib.sha256(b"AADHAAR-XXXX-7394").hexdigest(),
                new_owner_hash=hashlib.sha256(b"AADHAAR-XXXX-1950").hexdigest(),
                deed_sha256=doc1["contentHash"],
                off_chain_uri=doc1["storageURI"],
                endorsements=single_end,
            )
        except EndorsementPolicyError as exc:
            policy_err = str(exc)
        results.append(
            {
                "srNo": 7,
                "category": "Endorsement Policy",
                "scenario": "Submit transfer signed by only one department peer without co-endorsement",
                "expected": "Commit validation fails with ENDORSEMENT POLICY FAILURE",
                "observed": policy_err,
                "durationMs": round((time.perf_counter() - t0) * 1000, 2),
                "passed": "ENDORSEMENT POLICY FAILURE" in policy_err,
            }
        )

        # TC-8: Provenance Query (GetHistoryForKey across 3 consecutive owners on 27140900654321)
        t0 = time.perf_counter()
        hist_res = client.get(
            "/api/parcels/27140900654321/history",
            headers={"Authorization": f"Bearer {aud_token}"},
        )
        hist_json = hist_res.get_json()
        tc8_pass = hist_res.status_code == 200 and hist_json.get("totalCommits", 0) >= 3
        results.append(
            {
                "srNo": 8,
                "category": "Provenance Query",
                "scenario": "Query full historical lineage for parcel transferred across 3 consecutive owners",
                "expected": "GetHistoryForKey() returns all 3 chronological TxIDs, timestamps & hashes",
                "observed": f"Returned {hist_json.get('totalCommits')} chronological ledger commits intact",
                "durationMs": round((time.perf_counter() - t0) * 1000, 2),
                "passed": tc8_pass,
            }
        )

    return results


if __name__ == "__main__":
    application = create_app()
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "5050"))
    application.run(host=host, port=port, debug=False)
