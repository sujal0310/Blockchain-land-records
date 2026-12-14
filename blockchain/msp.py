"""Identity & MSP Gateway (Module 1, Table 7).

Issues simulated X.509 certificates bound to Hyperledger Fabric MSP organizations,
creates/verifies signed JWT-style session tokens, and signs/verifies peer
endorsement proposals for AND('SubRegistrarMSP.peer', 'RevenueDeptMSP.peer').
"""

import base64
import hashlib
import hmac
import json
import time
from typing import Dict, Any, Optional, Tuple

from config import JWT_SECRET, MSP_HMAC_SECRET, MSP_ORGS


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


class MSPGateway:
    """Manages Fabric CA X.509 identities, RBAC session tokens, and peer endorsements."""

    @staticmethod
    def issue_x509_certificate(user_id: str, name: str, role: str, msp_id: str) -> Dict[str, Any]:
        """Generate a deterministic X.509-style institutional certificate record."""
        org = MSP_ORGS.get(msp_id, MSP_ORGS["CitizenMSP"])
        seed = f"{user_id}:{msp_id}:{role}:{org['officeCode']}".encode("utf-8")
        cert_serial = hashlib.sha256(seed).hexdigest()[:20].upper()
        cert_pem_body = base64.b64encode(
            json.dumps(
                {
                    "version": 3,
                    "serialNumber": cert_serial,
                    "issuer": f"CN=ca.{msp_id.lower()}.maharashtra.gov.in,O={org['orgName']}",
                    "subject": f"CN={user_id},OU={role},O={msp_id}",
                    "officeCode": org["officeCode"],
                    "keyUsage": ["digitalSignature", "nonRepudiation"],
                },
                sort_keys=True,
            ).encode("utf-8")
        ).decode("ascii")
        cert_fingerprint = hashlib.sha256(cert_pem_body.encode("utf-8")).hexdigest()
        return {
            "serialNumber": cert_serial,
            "mspId": msp_id,
            "orgName": org["orgName"],
            "peerId": org["peerId"],
            "officeCode": org["officeCode"],
            "subject": f"CN={name},OU={role},O={msp_id}",
            "issuer": f"CN=FabricCA,O={msp_id}",
            "fingerprint": cert_fingerprint,
            "pemPreview": f"-----BEGIN CERTIFICATE-----\n{cert_pem_body[:64]}...\n-----END CERTIFICATE-----",
        }

    @staticmethod
    def issue_session_token(user, otp_token: str = "", ttl_seconds: int = 86400) -> Dict[str, Any]:
        """Create a signed JWT-style token binding the session to the user's MSP identity."""
        now = int(time.time())
        header = {"alg": "HS256", "typ": "JWT"}
        payload = {
            "sub": user.userId,
            "name": user.name,
            "role": user.role,
            "mspId": user.mspId,
            "officeCode": user.officeCode,
            "identityRef": user.identityRef,
            "identityHash": user.identityHash,
            "certSerial": user.certSerial,
            "otpVerified": bool(otp_token),
            "iat": now,
            "exp": now + ttl_seconds,
        }
        h_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
        p_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        signing_input = f"{h_b64}.{p_b64}".encode("ascii")
        sig = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
        token = f"{h_b64}.{p_b64}.{_b64url_encode(sig)}"
        return {
            "token": token,
            "expiresAt": now + ttl_seconds,
            "user": user.to_public_dict(),
            "certificate": MSPGateway.issue_x509_certificate(
                user.userId, user.name, user.role, user.mspId
            ),
        }

    @staticmethod
    def verify_session_token(token: str) -> Tuple[bool, Optional[Dict[str, Any]], str]:
        """Validate HMAC-SHA256 JWT signature and expiration."""
        if not token or token.count(".") != 2:
            return False, None, "Malformed or missing authorization token"
        try:
            h_b64, p_b64, s_b64 = token.split(".")
            signing_input = f"{h_b64}.{p_b64}".encode("ascii")
            expected_sig = hmac.new(
                JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256
            ).digest()
            actual_sig = _b64url_decode(s_b64)
            if not hmac.compare_digest(expected_sig, actual_sig):
                return False, None, "Invalid token signature"
            payload = json.loads(_b64url_decode(p_b64).decode("utf-8"))
            if payload.get("exp", 0) < int(time.time()):
                return False, None, "Session token expired"
            return True, payload, ""
        except Exception as exc:
            return False, None, f"Token verification failed: {exc}"

    @staticmethod
    def sign_endorsement(
        msp_id: str,
        office_code: str,
        officer_id: str,
        transaction_id: str,
        ulpin: str,
        deed_sha256: str,
        decision: str = "ENDORSED",
    ) -> Dict[str, Any]:
        """Create a cryptographic peer endorsement signature for a transaction proposal."""
        canonical = json.dumps(
            {
                "mspId": msp_id,
                "officeCode": office_code,
                "officerId": officer_id,
                "transactionId": transaction_id,
                "ulpin": ulpin,
                "deedSha256": deed_sha256,
                "decision": decision,
            },
            sort_keys=True,
        )
        signature = hmac.new(
            MSP_HMAC_SECRET.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        return {
            "mspId": msp_id,
            "peerId": MSP_ORGS.get(msp_id, {}).get("peerId", f"peer0.{msp_id.lower()}"),
            "officeCode": office_code,
            "officerId": officer_id,
            "transactionId": transaction_id,
            "ulpin": ulpin,
            "deedSha256": deed_sha256,
            "decision": decision,
            "signature": signature,
        }

    @staticmethod
    def verify_endorsement(endorsement: Dict[str, Any]) -> bool:
        """Verify an endorsement object's cryptographic MSP signature."""
        if not isinstance(endorsement, dict):
            return False
        required = ("mspId", "officeCode", "officerId", "transactionId", "ulpin", "deedSha256", "signature")
        if any(k not in endorsement for k in required):
            return False
        expected = MSPGateway.sign_endorsement(
            msp_id=endorsement["mspId"],
            office_code=endorsement["officeCode"],
            officer_id=endorsement["officerId"],
            transaction_id=endorsement["transactionId"],
            ulpin=endorsement["ulpin"],
            deed_sha256=endorsement["deedSha256"],
            decision=endorsement.get("decision", "ENDORSED"),
        )
        return hmac.compare_digest(expected["signature"], str(endorsement["signature"]))
