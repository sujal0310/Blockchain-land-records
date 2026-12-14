/**
 * Browser Web Crypto API SHA-256 Helper (Section 7.2 & Figure 15).
 * Computes cryptographic SHA-256 digests directly in the browser without
 * transmitting unverified files when checking integrity.
 */
window.CryptoUtils = {
  async sha256File(file) {
    const arrayBuffer = await file.arrayBuffer();
    const hashBuffer = await crypto.subtle.digest("SHA-256", arrayBuffer);
    const hashArray = Array.from(new Uint8Array(hashBuffer));
    return hashArray.map((b) => b.toString(16).padStart(2, "0")).join("");
  },

  async sha256Text(text) {
    const encoder = new TextEncoder();
    const data = encoder.encode(text);
    const hashBuffer = await crypto.subtle.digest("SHA-256", data);
    const hashArray = Array.from(new Uint8Array(hashBuffer));
    return hashArray.map((b) => b.toString(16).padStart(2, "0")).join("");
  },

  shortHash(hash, head = 10, tail = 8) {
    if (!hash || hash.length <= head + tail + 3) return hash || "-";
    return `${hash.slice(0, head)}...${hash.slice(-tail)}`;
  },
};
