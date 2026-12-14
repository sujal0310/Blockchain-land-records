"""Configuration for the Permissioned Blockchain Land Records Portal."""

import os
import secrets

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("BLR_DATA_DIR", os.path.join(BASE_DIR, "data"))
DB_PATH = os.path.join(DATA_DIR, "land_records.db")
LEDGER_PATH = os.path.join(DATA_DIR, "fabric_ledger.json")
VAULT_DIR = os.path.join(DATA_DIR, "offchain_vault")

# Secret keys for JWT-style session signing and off-chain vault encryption
# Persisted locally in data/ so sessions and encrypted files survive server restarts.
os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(VAULT_DIR, exist_ok=True)

_KEY_FILE = os.path.join(DATA_DIR, ".node_secrets.json")


def _load_or_create_secrets():
    import json
    if os.path.exists(_KEY_FILE):
        with open(_KEY_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    generated = {
        "jwt_secret": secrets.token_hex(32),
        "vault_master_key": secrets.token_hex(32),
        "msp_hmac_secret": secrets.token_hex(32),
    }
    with open(_KEY_FILE, "w", encoding="utf-8") as f:
        json.dump(generated, f, indent=2)
    return generated


_SECRETS = _load_or_create_secrets()
JWT_SECRET = os.environ.get("BLR_JWT_SECRET", _SECRETS["jwt_secret"])
VAULT_MASTER_KEY = os.environ.get("BLR_VAULT_KEY", _SECRETS["vault_master_key"])
MSP_HMAC_SECRET = os.environ.get("BLR_MSP_SECRET", _SECRETS["msp_hmac_secret"])

# Hyperledger Fabric Consortium Configuration (Section 4.1 & 6.7)
CHANNEL_NAME = "land-records-channel"
CHAINCODE_NAME = "landRecordContract"
CHAINCODE_VERSION = "2.5.0"
ORDERING_PROTOCOL = "Raft (CFT)"
ENDORSEMENT_POLICY = "AND('SubRegistrarMSP.peer', 'RevenueDeptMSP.peer')"

MSP_ORGS = {
    "SubRegistrarMSP": {
        "orgName": "Sub-Registrar Office",
        "peerId": "peer0.subregistrar.maharashtra.gov.in",
        "officeCode": "SRO_PUNE_04",
        "role": "Registrar",
    },
    "RevenueDeptMSP": {
        "orgName": "Revenue Department (Tehsildar)",
        "peerId": "peer0.revenue.maharashtra.gov.in",
        "officeCode": "TEHSILDAR_HAVELI",
        "role": "Revenue",
    },
    "SurveySettlementMSP": {
        "orgName": "Survey Settlement Office",
        "peerId": "peer0.survey.maharashtra.gov.in",
        "officeCode": "SLR_PUNE_01",
        "role": "Surveyor",
    },
    "StateAuditMSP": {
        "orgName": "State Audit & Banking Authority",
        "peerId": "peer0.audit.maharashtra.gov.in",
        "officeCode": "AUDIT_MH_01",
        "role": "Auditor",
    },
    "CitizenMSP": {
        "orgName": "DILRMP Citizen Portal",
        "peerId": "gateway.citizen.dilrmp.gov.in",
        "officeCode": "CITIZEN_PORTAL",
        "role": "Citizen",
    },
}

VALID_ENCUMBRANCE_STATUSES = ("CLEAR", "PENDING_MUTATION", "SUB_JUDICE", "MORTGAGE_LOCKED", "ARCHIVED")
TRANSACTION_TYPES = (
    "Ownership transfer",
    "Initial registration",
    "Mortgage / lien lock",
    "Court stay tag",
    "Clear encumbrance",
)
