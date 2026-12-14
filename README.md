# Blockchain in E-Governance: Enhancing Transparency in Land Records

Full working prototype based on the project specification: **"Blockchain in E-Governance: Enhancing Transparency in Land Records"** (DILRMP / 14-digit ULPIN / Hyperledger Fabric Consortium Architecture).

## Implemented Architecture & Models

1. **4-Layer System Design (Section 6.1, Figure 1)**:
   - **Web Interface (`templates/`, `static/`)**: Dark-slate e-Governance SPA implementing all 10 Input & Output screens (Figures 7–16, Tables 5–6) plus Browser Web Crypto API SHA-256 verification.
   - **Application Logic (`app.py`, `blockchain/msp.py`)**: Transfer Orchestrator, HS256 JWT + X.509 MSP certificate binding, RBAC (`Citizen`, `Registrar`, `Revenue`, `Auditor`).
   - **Off-Chain Encrypted Vault (`vault/storage.py`)**: Authenticated encryption for full PDF deeds on disk, SHA-256 hashing (`FIPS PUB 180-4`), and content-addressed `ipfs://Qm...` URIs.
   - **Permissioned Blockchain (`blockchain/ledger.py`, `blockchain/chaincode.py`, `fabric-artifacts/`)**: Raft-ordered hash-linked blocks, CouchDB-style World State JSON documents, `GetHistoryForKey(ulpin)`, and smart-contract enforcement of `AND('SubRegistrarMSP.peer', 'RevenueDeptMSP.peer')`.
2. **6-Table ER Database Schema (`models/database.py`, Figure 5)**:
   - `LAND_PARCEL`, `PERSON`, `OWNERSHIP`, `TRANSACTION`, `DOCUMENT`, `AUDIT_EVENT`.
3. **5 Conceptual Classes (`models/entities.py`, Figure 6)**:
   - `User`, `LandParcel`, `LandTransaction`, `Document`, `SmartContract`.
4. **Hyperledger Fabric Reference Artifacts (`fabric-artifacts/`)**:
   - `landRecordContract.js`, `docker-compose.yaml`.

## Running the Website

```powershell
python app.py
```

Open `http://127.0.0.1:5050` in your browser.

## Running the Automated Verification Suite (Table 8)

```powershell
python -m unittest discover -s tests -v
```
