"""Conceptual domain classes matching the Class Diagram (Section 6.6, Figure 6).

Classes:
- User (userId, name, role, login(), viewRecord())
- LandParcel (parcelId, ULPIN, surveyNo, location, getHistory(), updateStatus())
- LandTransaction (transactionId, type, status, time, submit(), validate())
- Document (documentId, storageURI, contentHash, upload(), verifyHash())
- SmartContract (contractId, rulesVersion, checkOwnership(), recordTransfer())
"""

from dataclasses import dataclass, field, asdict
from typing import List, Optional, Dict, Any
import hashlib


@dataclass
class User:
    """Authenticated portal participant bound to a Fabric MSP X.509 certificate."""

    userId: str
    name: str
    role: str  # Citizen | Registrar | Revenue | Auditor
    mspId: str
    officeCode: str
    identityRef: str
    identityHash: str
    contact: str = ""
    certSerial: str = ""
    certFingerprint: str = ""

    def login(self, msp_gateway, otp_token: str = "") -> Dict[str, Any]:
        """Authenticate user and issue a JWT-style session token bound to MSP certificate."""
        return msp_gateway.issue_session_token(self, otp_token)

    def viewRecord(self, ledger, ulpin: str) -> Optional[Dict[str, Any]]:
        """Retrieve read-only parcel record from the CouchDB-style world state."""
        return ledger.get_world_state(ulpin)

    def to_public_dict(self) -> Dict[str, Any]:
        """Return safe non-PII public/session metadata."""
        return {
            "userId": self.userId,
            "name": self.name,
            "role": self.role,
            "mspId": self.mspId,
            "officeCode": self.officeCode,
            "identityRef": self.identityRef,
            "identityHash": self.identityHash,
            "certSerial": self.certSerial,
            "certFingerprint": self.certFingerprint,
        }


@dataclass
class LandParcel:
    """Represents a 14-digit ULPIN (Bhu-Aadhaar) geo-referenced land parcel."""

    parcelId: str
    ULPIN: str
    surveyNo: str
    location: str
    district: str = "Pune"
    taluka: str = "Haveli"
    village: str = "Kothrud"
    area: str = "1,250 sq.m"
    encumbranceStatus: str = "CLEAR"

    def getHistory(self, ledger) -> List[Dict[str, Any]]:
        """Query Fabric block history via GetHistoryForKey() for chronological title lineage."""
        return ledger.get_history_for_key(self.ULPIN)

    def updateStatus(self, conn, new_status: str) -> None:
        """Synchronize off-chain relational encumbrance status with world state."""
        self.encumbranceStatus = new_status
        conn.execute(
            "UPDATE LAND_PARCEL SET encumbrance_status = ? WHERE ulpin = ?",
            (new_status, self.ULPIN),
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Document:
    """Off-chain encrypted deed document anchored via SHA-256 digest."""

    documentId: str
    transactionId: str
    category: str
    filename: str
    storageURI: str
    contentHash: str
    encryptedPath: str = ""
    uploadedAt: str = ""

    @classmethod
    def upload(cls, vault, transaction_id: str, category: str, filename: str, raw_bytes: bytes) -> "Document":
        """Compute SHA-256 hash, encrypt bytes off-chain, and construct a Document record."""
        stored = vault.store_encrypted(filename=filename, raw_bytes=raw_bytes)
        return cls(
            documentId=stored["documentId"],
            transactionId=transaction_id,
            category=category,
            filename=filename,
            storageURI=stored["storageURI"],
            contentHash=stored["contentHash"],
            encryptedPath=stored["encryptedPath"],
            uploadedAt=stored["uploadedAt"],
        )

    def verifyHash(self, candidate_bytes: bytes) -> Dict[str, Any]:
        """Compare SHA-256(candidate_bytes) against the anchored contentHash (Section 8.4)."""
        computed = hashlib.sha256(candidate_bytes).hexdigest()
        return {
            "matches": computed.lower() == self.contentHash.lower(),
            "computedHash": computed,
            "recordedHash": self.contentHash,
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "documentId": self.documentId,
            "transactionId": self.transactionId,
            "category": self.category,
            "filename": self.filename,
            "storageURI": self.storageURI,
            "contentHash": self.contentHash,
            "uploadedAt": self.uploadedAt,
        }


@dataclass
class LandTransaction:
    """Multi-stage property registration / mutation transfer request."""

    transactionId: str
    parcelId: str
    ulpin: str
    initiatorId: str
    type: str
    status: str
    time: str
    sellerRef: str = ""
    sellerHash: str = ""
    buyerId: str = ""
    buyerRef: str = ""
    buyerHash: str = ""
    sharePct: float = 100.0
    declarationConfirmed: bool = False
    registrarEndorsed: bool = False
    registrarRemarks: str = ""
    registrarSig: str = ""
    revenueEndorsed: bool = False
    revenueRemarks: str = ""
    revenueSig: str = ""
    slaDeadline: str = ""
    ledgerTxId: str = ""
    blockNumber: Optional[int] = None
    documents: List[Dict[str, Any]] = field(default_factory=list)

    def submit(self, conn) -> None:
        """Persist a newly initiated transaction in the relational TRANSACTION table."""
        conn.execute(
            """
            INSERT INTO "TRANSACTION" (
                transaction_id, parcel_id, initiator_id, type, status,
                buyer_id, buyer_ref, seller_ref, share_pct, declaration_confirmed,
                registrar_endorsed, registrar_remarks, registrar_sig,
                revenue_endorsed, revenue_remarks, revenue_sig,
                sla_deadline, ledger_tx_id, block_number, time
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                self.transactionId,
                self.parcelId,
                self.initiatorId,
                self.type,
                self.status,
                self.buyerId,
                self.buyerRef,
                self.sellerRef,
                self.sharePct,
                1 if self.declarationConfirmed else 0,
                1 if self.registrarEndorsed else 0,
                self.registrarRemarks,
                self.registrarSig,
                1 if self.revenueEndorsed else 0,
                self.revenueRemarks,
                self.revenueSig,
                self.slaDeadline,
                self.ledgerTxId,
                self.blockNumber,
                self.time,
            ),
        )

    def validate(self, smart_contract, ledger, conn) -> Dict[str, Any]:
        """Run SmartContract preconditions prior to official endorsement or ledger commit."""
        primary_doc = self.documents[0] if self.documents else None
        deed_hash = primary_doc["contentHash"] if primary_doc else ""
        off_chain_uri = primary_doc["storageURI"] if primary_doc else ""
        return smart_contract.checkOwnership(
            ledger=ledger,
            conn=conn,
            ulpin=self.ulpin,
            seller_hash=self.sellerHash,
            deed_sha256=deed_hash,
            off_chain_uri=off_chain_uri,
            exclude_tx_id=self.transactionId,
            tx_type=self.type,
        )


@dataclass
class SmartContract:
    """Facade matching Figure 6 SmartContract class, delegating to Chaincode Engine."""

    contractId: str = "landRecordContract"
    rulesVersion: str = "2.5.0"

    def checkOwnership(
        self,
        ledger,
        conn,
        ulpin: str,
        seller_hash: str,
        deed_sha256: str,
        off_chain_uri: str,
        exclude_tx_id: str = "",
        tx_type: str = "Ownership transfer",
    ) -> Dict[str, Any]:
        """Validate all 4 smart-contract rules from Section 6.7."""
        from blockchain.chaincode import ChaincodeEngine
        return ChaincodeEngine.validate_preconditions(
            ledger=ledger,
            conn=conn,
            ulpin=ulpin,
            seller_hash=seller_hash,
            deed_sha256=deed_sha256,
            off_chain_uri=off_chain_uri,
            exclude_tx_id=exclude_tx_id,
            tx_type=tx_type,
        )

    def recordTransfer(
        self,
        ledger,
        msp_gateway,
        ulpin: str,
        seller_hash: str,
        new_owner_hash: str,
        deed_sha256: str,
        off_chain_uri: str,
        endorsements: List[Dict[str, Any]],
        tx_metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Invoke transferOwnership chaincode with dual-MSP endorsement enforcement."""
        from blockchain.chaincode import ChaincodeEngine
        return ChaincodeEngine.transfer_ownership(
            ledger=ledger,
            msp_gateway=msp_gateway,
            ulpin=ulpin,
            seller_hash=seller_hash,
            new_owner_hash=new_owner_hash,
            deed_sha256=deed_sha256,
            off_chain_uri=off_chain_uri,
            endorsements=endorsements,
            tx_metadata=tx_metadata,
        )
