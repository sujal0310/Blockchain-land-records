"""Chaincode Validation Engine (Module 4, Table 7 & Section 6.7).

Implements the Hyperledger Fabric smart contract rules:
- Endorsement Policy: AND('SubRegistrarMSP.peer', 'RevenueDeptMSP.peer')
- Active Parcel Check (14-digit ULPIN exists & encumbranceStatus === 'CLEAR')
- Seller Identity Verification (currentOwnerHash === sellerHash)
- Duplicate Transfer Lock (no parallel open mutation on same ULPIN)
- Valid Document Hash (64-char hex SHA-256 + valid offChainStorageUri)
"""

import re
from typing import Dict, Any, List, Optional

from blockchain.msp import MSPGateway

SHA256_RE = re.compile(r"^[a-f0-9]{64}$", re.IGNORECASE)
ULPIN_RE = re.compile(r"^\d{14}$")
URI_RE = re.compile(r"^(ipfs://[A-Za-z0-9]+|vault://[A-Za-z0-9_-]+)$")

OPEN_WORKFLOW_STATUSES = ("SUBMITTED", "UNDER_REGISTRAR_REVIEW", "REGISTRAR_ENDORSED")


class ChaincodeValidationError(Exception):
    """Raised when smart-contract domain rules reject a transaction."""


class EndorsementPolicyError(Exception):
    """Raised when AND('SubRegistrarMSP.peer', 'RevenueDeptMSP.peer') is unsatisfied."""


class ChaincodeEngine:
    """Deterministic Smart Contract engine mirroring landRecordContract.js."""

    @staticmethod
    def verify_dual_endorsement(endorsements: List[Dict[str, Any]]) -> List[str]:
        """Enforce AND('SubRegistrarMSP.peer', 'RevenueDeptMSP.peer')."""
        if not endorsements or not isinstance(endorsements, list):
            raise EndorsementPolicyError(
                "ENDORSEMENT POLICY FAILURE: Missing peer endorsements. Required AND('SubRegistrarMSP.peer', 'RevenueDeptMSP.peer')."
            )
        verified_msps = set()
        office_codes: List[str] = []
        for end in endorsements:
            if not MSPGateway.verify_endorsement(end):
                raise EndorsementPolicyError(
                    f"ENDORSEMENT POLICY FAILURE: Invalid cryptographic signature from {end.get('mspId', 'UNKNOWN')}."
                )
            if end.get("decision") == "ENDORSED":
                verified_msps.add(end["mspId"])
                if end["officeCode"] not in office_codes:
                    office_codes.append(end["officeCode"])

        required_msps = {"SubRegistrarMSP", "RevenueDeptMSP"}
        missing = required_msps - verified_msps
        if missing:
            raise EndorsementPolicyError(
                f"ENDORSEMENT POLICY FAILURE: Missing valid endorsement from {', '.join(sorted(missing))}. Policy is AND('SubRegistrarMSP.peer', 'RevenueDeptMSP.peer')."
            )
        return office_codes

    @staticmethod
    def validate_preconditions(
        ledger,
        conn,
        ulpin: str,
        seller_hash: str,
        deed_sha256: str,
        off_chain_uri: str,
        exclude_tx_id: str = "",
        tx_type: str = "Ownership transfer",
    ) -> Dict[str, Any]:
        """Simulate chaincode preconditions without mutating ledger state."""
        if not ULPIN_RE.match(ulpin or ""):
            raise ChaincodeValidationError(f"Invalid ULPIN '{ulpin}': must be exactly 14 digits")

        parcel = ledger.get_world_state(ulpin)

        # Duplicate Transfer Lock check in relational orchestrator
        if conn is not None:
            row = conn.execute(
                """
                SELECT t.transaction_id, t.status
                FROM "TRANSACTION" t
                JOIN LAND_PARCEL p ON t.parcel_id = p.parcel_id
                WHERE p.ulpin = ?
                  AND t.status IN ('SUBMITTED', 'UNDER_REGISTRAR_REVIEW', 'REGISTRAR_ENDORSED')
                  AND t.transaction_id != ?
                LIMIT 1
                """,
                (ulpin, exclude_tx_id or ""),
            ).fetchone()
            if row:
                raise ChaincodeValidationError(
                    f"Duplicate transfer lock: ULPIN {ulpin} already has active mutation {row['transaction_id']} ({row['status']})"
                )

        if tx_type == "Initial registration":
            if parcel is not None:
                raise ChaincodeValidationError(f"ULPIN {ulpin} already exists on ledger")
        else:
            if parcel is None:
                raise ChaincodeValidationError(f"ULPIN {ulpin} does not exist on ledger")

            status = parcel.get("encumbranceStatus", "")
            if tx_type == "Clear encumbrance":
                if status not in ("MORTGAGE_LOCKED", "SUB_JUDICE"):
                    raise ChaincodeValidationError(
                        f"Clear encumbrance blocked: parcel status is {status}"
                    )
            else:
                if status != "CLEAR":
                    raise ChaincodeValidationError(
                        f"Transfer blocked: parcel status is {status}"
                    )

            if tx_type == "Ownership transfer":
                if parcel.get("currentOwnerHash") != seller_hash:
                    raise ChaincodeValidationError(
                        "Seller identity hash does not match current recorded owner"
                    )

        if not SHA256_RE.match(deed_sha256 or ""):
            raise ChaincodeValidationError("Invalid SHA-256 document digest format")

        if not URI_RE.match(off_chain_uri or ""):
            raise ChaincodeValidationError("Invalid off-chain storage URI format")

        return {
            "valid": True,
            "ulpin": ulpin,
            "txType": tx_type,
            "parcelState": parcel,
        }

    @staticmethod
    def transfer_ownership(
        ledger,
        msp_gateway,
        ulpin: str,
        seller_hash: str,
        new_owner_hash: str,
        deed_sha256: str,
        off_chain_uri: str,
        endorsements: List[Dict[str, Any]],
        tx_metadata: Optional[Dict[str, Any]] = None,
        conn=None,
        exclude_tx_id: str = "",
    ) -> Dict[str, Any]:
        """Execute transferOwnership() chaincode (Page 21) after verifying dual endorsement."""
        endorsed_offices = ChaincodeEngine.verify_dual_endorsement(endorsements)
        ChaincodeEngine.validate_preconditions(
            ledger=ledger,
            conn=conn,
            ulpin=ulpin,
            seller_hash=seller_hash,
            deed_sha256=deed_sha256,
            off_chain_uri=off_chain_uri,
            exclude_tx_id=exclude_tx_id,
            tx_type="Ownership transfer",
        )
        if not SHA256_RE.match(new_owner_hash or ""):
            raise ChaincodeValidationError("Invalid newOwnerHash SHA-256 format")

        parcel = ledger.get_world_state(ulpin)
        prev_history = ledger.get_history_for_key(ulpin)
        prev_tx_id = prev_history[-1]["txId"] if prev_history else parcel.get("previousTxId", "")

        updated_parcel = dict(parcel)
        updated_parcel["previousTxId"] = prev_tx_id
        updated_parcel["currentOwnerHash"] = new_owner_hash
        updated_parcel["deedSha256Hash"] = deed_sha256
        updated_parcel["offChainStorageUri"] = off_chain_uri
        updated_parcel["endorsedBy"] = endorsed_offices
        updated_parcel["encumbranceStatus"] = "CLEAR"

        return ledger.commit_transaction(
            ulpin=ulpin,
            function_name="transferOwnership",
            new_state=updated_parcel,
            endorsements=endorsements,
            metadata=tx_metadata,
        )

    @staticmethod
    def register_parcel(
        ledger,
        ulpin: str,
        survey_number: str,
        district: str,
        taluka: str,
        village: str,
        area: str,
        owner_hash: str,
        deed_sha256: str,
        off_chain_uri: str,
        endorsements: List[Dict[str, Any]],
        tx_metadata: Optional[Dict[str, Any]] = None,
        conn=None,
        exclude_tx_id: str = "",
        previous_tx_id: str = "",
        committed_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Execute registerParcel() chaincode for initial ULPIN creation on ledger."""
        endorsed_offices = ChaincodeEngine.verify_dual_endorsement(endorsements)
        ChaincodeEngine.validate_preconditions(
            ledger=ledger,
            conn=conn,
            ulpin=ulpin,
            seller_hash=owner_hash,
            deed_sha256=deed_sha256,
            off_chain_uri=off_chain_uri,
            exclude_tx_id=exclude_tx_id,
            tx_type="Initial registration",
        )
        new_parcel = {
            "assetType": "LandParcelRecord",
            "ulpin": ulpin,
            "surveyNumber": survey_number,
            "district": district,
            "taluka": taluka,
            "village": village,
            "area": area,
            "currentOwnerHash": owner_hash,
            "deedSha256Hash": deed_sha256,
            "offChainStorageUri": off_chain_uri,
            "encumbranceStatus": "CLEAR",
            "endorsedBy": endorsed_offices,
            "previousTxId": previous_tx_id or ("0" * 32),
        }
        return ledger.commit_transaction(
            ulpin=ulpin,
            function_name="registerParcel",
            new_state=new_parcel,
            endorsements=endorsements,
            metadata=tx_metadata,
            committed_at=committed_at,
        )

    @staticmethod
    def update_encumbrance(
        ledger,
        ulpin: str,
        new_status: str,
        deed_sha256: str,
        off_chain_uri: str,
        endorsements: List[Dict[str, Any]],
        tx_metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Lock (MORTGAGE_LOCKED / SUB_JUDICE) or clear encumbrance status on ledger."""
        endorsed_offices = ChaincodeEngine.verify_dual_endorsement(endorsements)
        parcel = ledger.get_world_state(ulpin)
        if not parcel:
            raise ChaincodeValidationError(f"ULPIN {ulpin} does not exist on ledger")
        if new_status not in ("CLEAR", "MORTGAGE_LOCKED", "SUB_JUDICE", "ARCHIVED"):
            raise ChaincodeValidationError(f"Unsupported encumbranceStatus: {new_status}")
        if not SHA256_RE.match(deed_sha256 or ""):
            raise ChaincodeValidationError("Invalid SHA-256 document digest format")

        prev_history = ledger.get_history_for_key(ulpin)
        prev_tx_id = prev_history[-1]["txId"] if prev_history else parcel.get("previousTxId", "")

        updated_parcel = dict(parcel)
        updated_parcel["previousTxId"] = prev_tx_id
        updated_parcel["encumbranceStatus"] = new_status
        updated_parcel["deedSha256Hash"] = deed_sha256
        updated_parcel["offChainStorageUri"] = off_chain_uri
        updated_parcel["endorsedBy"] = endorsed_offices

        return ledger.commit_transaction(
            ulpin=ulpin,
            function_name="updateEncumbrance",
            new_state=updated_parcel,
            endorsements=endorsements,
            metadata=tx_metadata,
        )
