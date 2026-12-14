"""Off-Chain Vault & Hasher (Module 5, Table 7 & Section 8.4).

- Computes SHA-256 digest H_orig = SHA-256(Deed_PDF_Bytes) per FIPS PUB 180-4.
- Encrypts full PDF deeds at rest off-chain (CTR keystream + HMAC-SHA256 tag).
- Generates content-addressed ipfs://Qm... storage URIs without putting PII/PDFs on-chain.
"""

import hashlib
import hmac
import os
import secrets
import uuid
from datetime import datetime, timezone
from typing import Dict, Any

from config import VAULT_DIR, VAULT_MASTER_KEY

_BASE58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _to_ipfs_cid_v0(sha256_bytes: bytes) -> str:
    """Encode multihash (0x12, 0x20 + 32-byte SHA-256) into a valid Base58 Qm... CID."""
    multihash = b"\x12\x20" + sha256_bytes
    num = int.from_bytes(multihash, "big")
    chars = []
    while num > 0:
        num, rem = divmod(num, 58)
        chars.append(_BASE58_ALPHABET[rem])
    for byte in multihash:
        if byte == 0:
            chars.append("1")
        else:
            break
    return "".join(reversed(chars))


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    """Generate a deterministic cryptographic keystream using SHA-256 counter blocks."""
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hashlib.sha256(key + nonce + counter.to_bytes(8, "big")).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def build_sample_pdf(title: str, lines: list[str]) -> bytes:
    """Build a minimal, standards-compliant PDF document in pure Python."""
    def _esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    text_ops = ["BT", "/F1 14 Tf", "50 760 Td", f"({_esc(title)}) Tj", "/F1 10 Tf", "0 -24 Td"]
    for line in lines:
        text_ops.append(f"({_esc(line)}) Tj")
        text_ops.append("0 -16 Td")
    text_ops.append("ET")
    stream_bytes = "\n".join(text_ops).encode("latin-1", errors="replace")

    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n"
        ),
        (
            f"4 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"\nendstream\nendobj\n"
        ),
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]

    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(pdf))
        pdf.extend(obj)

    xref_offset = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    pdf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        pdf.extend(f"{off:010d} 00000 n \n".encode("ascii"))

    pdf.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(pdf)


class OffChainVault:
    """Encrypts and stores deed PDFs off-chain while returning SHA-256 digests and URIs."""

    def __init__(self, vault_dir: str = VAULT_DIR, master_key_hex: str = VAULT_MASTER_KEY):
        self.vault_dir = vault_dir
        os.makedirs(self.vault_dir, exist_ok=True)
        self._enc_key = hashlib.sha256(bytes.fromhex(master_key_hex) + b"enc").digest()
        self._mac_key = hashlib.sha256(bytes.fromhex(master_key_hex) + b"mac").digest()

    def store_encrypted(self, filename: str, raw_bytes: bytes) -> Dict[str, Any]:
        """Compute SHA-256 of raw PDF, encrypt at rest, and return metadata + IPFS URI."""
        digest_bytes = hashlib.sha256(raw_bytes).digest()
        content_hash = digest_bytes.hex()
        cid = _to_ipfs_cid_v0(digest_bytes)
        storage_uri = f"ipfs://{cid}"

        nonce = secrets.token_bytes(16)
        stream = _keystream(self._enc_key, nonce, len(raw_bytes))
        ciphertext = bytes(a ^ b for a, b in zip(raw_bytes, stream))
        mac = hmac.new(self._mac_key, nonce + ciphertext, hashlib.sha256).digest()

        doc_id = f"DOC-{uuid.uuid4().hex[:10].upper()}"
        safe_name = f"{content_hash[:16]}_{doc_id}.enc"
        enc_path = os.path.join(self.vault_dir, safe_name)
        with open(enc_path, "wb") as f:
            f.write(nonce + mac + ciphertext)

        return {
            "documentId": doc_id,
            "filename": filename,
            "storageURI": storage_uri,
            "contentHash": content_hash,
            "encryptedPath": safe_name,
            "sizeBytes": len(raw_bytes),
            "uploadedAt": datetime.now(timezone.utc).isoformat(),
        }

    def retrieve_decrypted(self, encrypted_filename: str) -> bytes:
        """Decrypt an off-chain document after verifying its HMAC-SHA256 integrity tag."""
        enc_path = os.path.join(self.vault_dir, os.path.basename(encrypted_filename))
        if not os.path.exists(enc_path):
            raise FileNotFoundError(f"Encrypted vault object not found: {encrypted_filename}")
        with open(enc_path, "rb") as f:
            blob = f.read()
        if len(blob) < 48:
            raise ValueError("Corrupted encrypted vault blob")
        nonce = blob[:16]
        mac = blob[16:48]
        ciphertext = blob[48:]
        expected_mac = hmac.new(self._mac_key, nonce + ciphertext, hashlib.sha256).digest()
        if not hmac.compare_digest(mac, expected_mac):
            raise ValueError("Vault ciphertext authentication failed")
        stream = _keystream(self._enc_key, nonce, len(ciphertext))
        return bytes(a ^ b for a, b in zip(ciphertext, stream))
