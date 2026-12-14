/**
 * REST API Client for Permissioned Blockchain Land Records Portal.
 */
window.ApiClient = {
  getToken() {
    return localStorage.getItem("blr_jwt_token") || "";
  },

  setSession(sessionData) {
    if (sessionData && sessionData.token) {
      localStorage.setItem("blr_jwt_token", sessionData.token);
      localStorage.setItem("blr_session_user", JSON.stringify(sessionData.user));
      localStorage.setItem("blr_session_cert", JSON.stringify(sessionData.certificate));
    }
  },

  clearSession() {
    localStorage.removeItem("blr_jwt_token");
    localStorage.removeItem("blr_session_user");
    localStorage.removeItem("blr_session_cert");
  },

  getStoredUser() {
    try {
      return JSON.parse(localStorage.getItem("blr_session_user") || "null");
    } catch {
      return null;
    }
  },

  getStoredCert() {
    try {
      return JSON.parse(localStorage.getItem("blr_session_cert") || "null");
    } catch {
      return null;
    }
  },

  async request(path, options = {}) {
    const headers = Object.assign({}, options.headers || {});
    const token = this.getToken();
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }
    if (options.body && !(options.body instanceof FormData) && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json";
    }
    const resp = await fetch(path, Object.assign({}, options, { headers }));
    const contentType = resp.headers.get("content-type") || "";
    const payload = contentType.includes("application/json") ? await resp.json() : await resp.text();
    if (!resp.ok) {
      const msg = (payload && payload.error) || `HTTP ${resp.status}`;
      const err = new Error(msg);
      err.status = resp.status;
      err.payload = payload;
      throw err;
    }
    return payload;
  },

  getAccounts() {
    return this.request("/api/auth/accounts");
  },

  login(body) {
    return this.request("/api/auth/login", { method: "POST", body: JSON.stringify(body) });
  },

  getParcels(q = "", status = "") {
    const params = new URLSearchParams();
    if (q) params.set("q", q);
    if (status) params.set("status", status);
    return this.request(`/api/parcels?${params.toString()}`);
  },

  getParcel(ulpin) {
    return this.request(`/api/parcels/${encodeURIComponent(ulpin)}`);
  },

  getParcelHistory(ulpin) {
    return this.request(`/api/parcels/${encodeURIComponent(ulpin)}/history`);
  },

  uploadDocument(formDataOrJson) {
    if (formDataOrJson instanceof FormData) {
      return this.request("/api/documents/upload", { method: "POST", body: formDataOrJson });
    }
    return this.request("/api/documents/upload", {
      method: "POST",
      body: JSON.stringify(formDataOrJson),
    });
  },

  verifyDocument(formData) {
    return this.request("/api/documents/verify", { method: "POST", body: formData });
  },

  getTransactions(scope = "") {
    const q = scope ? `?scope=${encodeURIComponent(scope)}` : "";
    return this.request(`/api/transactions${q}`);
  },

  getTransaction(txId) {
    return this.request(`/api/transactions/${encodeURIComponent(txId)}`);
  },

  createTransaction(body) {
    return this.request("/api/transactions", { method: "POST", body: JSON.stringify(body) });
  },

  resubmitTransaction(txId, remarks) {
    return this.request(`/api/transactions/${encodeURIComponent(txId)}/resubmit`, {
      method: "POST",
      body: JSON.stringify({ remarks }),
    });
  },

  endorseTransaction(txId, body) {
    return this.request(`/api/transactions/${encodeURIComponent(txId)}/endorse`, {
      method: "POST",
      body: JSON.stringify(body),
    });
  },

  getBlocks() {
    return this.request("/api/ledger/blocks");
  },

  getSchemaOverview() {
    return this.request("/api/schema/overview");
  },

  runVerificationMatrix() {
    return this.request("/api/tests/run-matrix", { method: "POST" });
  },
};
