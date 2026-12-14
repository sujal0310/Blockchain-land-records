"""Hyperledger Fabric Permissioned Ledger & CouchDB World State Simulator.

Maintains:
1. Immutable hash-linked blocks ordered via Raft CFT consensus.
2. CouchDB-style JSON World State indexed by 14-digit ULPIN (Page 19 JSON schema).
3. Provenance index supporting GetHistoryForKey(ulpin) (Module 6, Table 7).
"""

import hashlib
import json
import os
import threading
import time
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional

from config import CHANNEL_NAME, CHAINCODE_NAME, LEDGER_PATH, ORDERING_PROTOCOL


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_json(obj: Any) -> str:
    encoded = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class FabricLedger:
    """Thread-safe persistent permissioned blockchain ledger + CouchDB world state."""

    def __init__(self, ledger_path: str = LEDGER_PATH):
        self.ledger_path = ledger_path
        self._lock = threading.RLock()
        self.blocks: List[Dict[str, Any]] = []
        self.world_state: Dict[str, Dict[str, Any]] = {}
        self._load_or_init()

    def _load_or_init(self) -> None:
        with self._lock:
            if os.path.exists(self.ledger_path):
                with open(self.ledger_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self.blocks = data.get("blocks", [])
                self.world_state = data.get("worldState", {})
                if self.blocks:
                    return
            # Create Genesis Block #0
            genesis_tx = {
                "txId": hashlib.sha256(b"GENESIS_LAND_RECORDS_CHANNEL").hexdigest()[:32],
                "chaincode": CHAINCODE_NAME,
                "function": "initLedger",
                "ulpin": "00000000000000",
                "endorsements": [
                    {"mspId": "SubRegistrarMSP", "officeCode": "SRO_PUNE_04", "decision": "GENESIS"},
                    {"mspId": "RevenueDeptMSP", "officeCode": "TEHSILDAR_HAVELI", "decision": "GENESIS"},
                ],
                "timestamp": _utc_now_iso(),
                "rwSet": {},
            }
            data_hash = _sha256_json([genesis_tx])
            prev_hash = "0" * 64
            ts = _utc_now_iso()
            block_hash = _sha256_json(
                {
                    "blockNumber": 0,
                    "previousBlockHash": prev_hash,
                    "dataHash": data_hash,
                    "timestamp": ts,
                    "orderingProtocol": ORDERING_PROTOCOL,
                }
            )
            self.blocks = [
                {
                    "blockNumber": 0,
                    "channel": CHANNEL_NAME,
                    "orderingService": ORDERING_PROTOCOL,
                    "previousBlockHash": prev_hash,
                    "dataHash": data_hash,
                    "blockHash": block_hash,
                    "timestamp": ts,
                    "transactions": [genesis_tx],
                }
            ]
            self.world_state = {}
            self._persist()

    def _persist(self) -> None:
        os.makedirs(os.path.dirname(self.ledger_path), exist_ok=True)
        tmp_path = self.ledger_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "channel": CHANNEL_NAME,
                    "orderingProtocol": ORDERING_PROTOCOL,
                    "blocks": self.blocks,
                    "worldState": self.world_state,
                },
                f,
                indent=2,
            )
        os.replace(tmp_path, self.ledger_path)

    def reset_for_seed(self) -> None:
        """Reset ledger back to genesis before deterministic seeding."""
        with self._lock:
            if os.path.exists(self.ledger_path):
                os.remove(self.ledger_path)
            self.blocks = []
            self.world_state = {}
            self._load_or_init()

    def get_world_state(self, ulpin: str) -> Optional[Dict[str, Any]]:
        """CouchDB getState(ulpin) equivalent."""
        with self._lock:
            rec = self.world_state.get(ulpin)
            return json.loads(json.dumps(rec)) if rec else None

    def query_world_state(self, query_str: str = "", encumbrance_status: str = "") -> List[Dict[str, Any]]:
        """CouchDB rich JSON query across ULPIN, surveyNumber, district, or encumbranceStatus."""
        with self._lock:
            q = (query_str or "").strip().lower()
            status_filter = (encumbrance_status or "").strip().upper()
            results = []
            for doc in self.world_state.values():
                if status_filter and doc.get("encumbranceStatus", "").upper() != status_filter:
                    continue
                if q:
                    hay = " ".join(
                        [
                            str(doc.get("ulpin", "")),
                            str(doc.get("surveyNumber", "")),
                            str(doc.get("district", "")),
                            str(doc.get("taluka", "")),
                            str(doc.get("village", "")),
                            str(doc.get("currentOwnerHash", "")),
                        ]
                    ).lower()
                    if q not in hay:
                        continue
                results.append(json.loads(json.dumps(doc)))
            results.sort(key=lambda x: x.get("ulpin", ""))
            return results

    def commit_transaction(
        self,
        ulpin: str,
        function_name: str,
        new_state: Dict[str, Any],
        endorsements: List[Dict[str, Any]],
        tx_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        committed_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Order and commit an endorsed transaction into the next Raft block."""
        start_ns = time.perf_counter_ns()
        with self._lock:
            ts = committed_at or _utc_now_iso()
            prev_block = self.blocks[-1]
            block_num = prev_block["blockNumber"] + 1
            if not tx_id:
                tx_seed = f"{block_num}:{ulpin}:{function_name}:{ts}:{prev_block['blockHash']}"
                tx_id = hashlib.sha256(tx_seed.encode("utf-8")).hexdigest()[:32]

            state_copy = json.loads(json.dumps(new_state))
            state_copy["committedAt"] = ts

            tx_record = {
                "txId": tx_id,
                "chaincode": CHAINCODE_NAME,
                "function": function_name,
                "ulpin": ulpin,
                "endorsements": endorsements,
                "metadata": metadata or {},
                "timestamp": ts,
                "rwSet": {
                    "key": ulpin,
                    "value": state_copy,
                },
            }

            data_hash = _sha256_json([tx_record])
            block_hash = _sha256_json(
                {
                    "blockNumber": block_num,
                    "previousBlockHash": prev_block["blockHash"],
                    "dataHash": data_hash,
                    "timestamp": ts,
                    "orderingProtocol": ORDERING_PROTOCOL,
                }
            )
            new_block = {
                "blockNumber": block_num,
                "channel": CHANNEL_NAME,
                "orderingService": ORDERING_PROTOCOL,
                "previousBlockHash": prev_block["blockHash"],
                "dataHash": data_hash,
                "blockHash": block_hash,
                "timestamp": ts,
                "transactions": [tx_record],
            }

            self.blocks.append(new_block)
            self.world_state[ulpin] = state_copy
            self._persist()

            commit_ms = round((time.perf_counter_ns() - start_ns) / 1_000_000, 3)
            return {
                "txId": tx_id,
                "blockNumber": block_num,
                "blockHash": block_hash,
                "previousBlockHash": prev_block["blockHash"],
                "timestamp": ts,
                "commitLatencyMs": commit_ms,
                "worldState": state_copy,
            }

    def get_history_for_key(self, ulpin: str) -> List[Dict[str, Any]]:
        """Fabric stub.getHistoryForKey(ulpin) equivalent returning chronological provenance."""
        with self._lock:
            history: List[Dict[str, Any]] = []
            for block in self.blocks:
                for tx in block.get("transactions", []):
                    if tx.get("ulpin") == ulpin:
                        val = tx.get("rwSet", {}).get("value", {})
                        history.append(
                            {
                                "blockNumber": block["blockNumber"],
                                "blockHash": block["blockHash"],
                                "txId": tx["txId"],
                                "function": tx["function"],
                                "timestamp": tx["timestamp"],
                                "endorsedBy": val.get("endorsedBy", []),
                                "endorsements": tx.get("endorsements", []),
                                "currentOwnerHash": val.get("currentOwnerHash", ""),
                                "deedSha256Hash": val.get("deedSha256Hash", ""),
                                "offChainStorageUri": val.get("offChainStorageUri", ""),
                                "encumbranceStatus": val.get("encumbranceStatus", ""),
                                "previousTxId": val.get("previousTxId", ""),
                                "metadata": tx.get("metadata", {}),
                            }
                        )
            return history

    def verify_chain_integrity(self) -> Dict[str, Any]:
        """Verify every block's previousBlockHash, dataHash, and blockHash link."""
        with self._lock:
            if not self.blocks:
                return {"valid": False, "checkedBlocks": 0, "error": "Empty ledger"}
            for idx, block in enumerate(self.blocks):
                expected_data_hash = _sha256_json(block["transactions"])
                if block["dataHash"] != expected_data_hash:
                    return {
                        "valid": False,
                        "checkedBlocks": idx + 1,
                        "error": f"Data hash mismatch at block #{block['blockNumber']}",
                    }
                expected_block_hash = _sha256_json(
                    {
                        "blockNumber": block["blockNumber"],
                        "previousBlockHash": block["previousBlockHash"],
                        "dataHash": block["dataHash"],
                        "timestamp": block["timestamp"],
                        "orderingProtocol": block["orderingService"],
                    }
                )
                if block["blockHash"] != expected_block_hash:
                    return {
                        "valid": False,
                        "checkedBlocks": idx + 1,
                        "error": f"Block hash tampered at block #{block['blockNumber']}",
                    }
                if idx > 0 and block["previousBlockHash"] != self.blocks[idx - 1]["blockHash"]:
                    return {
                        "valid": False,
                        "checkedBlocks": idx + 1,
                        "error": f"Broken previousBlockHash link at block #{block['blockNumber']}",
                    }
            return {
                "valid": True,
                "checkedBlocks": len(self.blocks),
                "latestBlockHash": self.blocks[-1]["blockHash"],
                "latestBlockNumber": self.blocks[-1]["blockNumber"],
            }
