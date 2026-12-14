/**
 * Permissioned Blockchain Land Records Portal (SPA)
 * Implements all 10 Input/Output Screens (Figures 7-16, Tables 5-6),
 * Blockchain Explorer, ER/UML Models Overview, and Table 8 Verification Matrix.
 */
(function () {
  const state = {
    user: ApiClient.getStoredUser(),
    cert: ApiClient.getStoredCert(),
    accounts: [],
    route: "login",
    selectedUlpin: "27140900123456",
    selectedTxId: null,
    parcels: [],
    parcelDetail: null,
    parcelHistory: null,
    transactions: [],
    blocksData: null,
    schemaData: null,
    matrixResults: null,
    wizardStep: 1,
    wizard: {
      ulpin: "27140900123456",
      surveyNo: "42/1A",
      district: "Pune",
      taluka: "Haveli",
      village: "Kothrud",
      area: "1,250 sq.m",
      type: "Ownership transfer",
      parcelState: null,
      parcelError: "",
      documents: [],
      sellerRef: "",
      buyerRef: "AADHAAR-XXXX-7394",
      sharePct: 100,
      declarationConfirmed: false,
    },
    verifier: {
      ulpin: "27140900123456",
      filename: "",
      localSha256: "",
      recordedSha256: "",
      result: null,
    },
  };

  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function toast(msg, type = "info") {
    const area = document.getElementById("toast-area");
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = msg;
    area.appendChild(el);
    setTimeout(() => el.remove(), 4200);
  }

  function fmtDate(iso) {
    if (!iso) return "-";
    try {
      return new Date(iso).toLocaleString("en-IN", {
        day: "2-digit",
        month: "short",
        year: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      });
    } catch {
      return iso;
    }
  }

  function encumbranceBadge(status) {
    const s = (status || "CLEAR").toUpperCase();
    if (s === "CLEAR") return `<span class="badge badge-clear">CLEAR</span>`;
    if (s === "MORTGAGE_LOCKED") return `<span class="badge badge-warn">MORTGAGE_LOCKED</span>`;
    if (s === "SUB_JUDICE") return `<span class="badge badge-danger">SUB_JUDICE</span>`;
    if (s === "ARCHIVED") return `<span class="badge badge-info">ARCHIVED</span>`;
    return `<span class="badge badge-info">${esc(s)}</span>`;
  }

  function txStatusBadge(status) {
    const map = {
      COMMITTED: "badge-clear",
      REGISTRAR_ENDORSED: "badge-info",
      SUBMITTED: "badge-warn",
      UNDER_REGISTRAR_REVIEW: "badge-warn",
      RETURNED: "badge-danger",
      REJECTED: "badge-danger",
    };
    const cls = map[status] || "badge-info";
    return `<span class="badge ${cls}">${esc(status)}</span>`;
  }

  function stageProgressHtml(tx) {
    const st = tx.status;
    const isRejected = st === "RETURNED" || st === "REJECTED";
    const s1 = "done";
    const s2 = tx.registrar_endorsed ? "done" : st === "SUBMITTED" ? "current" : isRejected ? "rejected" : "";
    const s3 = tx.revenue_endorsed ? "done" : st === "REGISTRAR_ENDORSED" ? "current" : "";
    const s4 = st === "COMMITTED" ? "done" : "";
    return `
      <div class="stage-track">
        <span class="stage-dot ${s1}">Submitted</span>
        <span>&rarr;</span>
        <span class="stage-dot ${s2}">Registrar (SRO)</span>
        <span>&rarr;</span>
        <span class="stage-dot ${s3}">Revenue (Tehsildar)</span>
        <span>&rarr;</span>
        <span class="stage-dot ${s4}">Raft Committed</span>
        ${isRejected ? `<span class="stage-dot rejected">${esc(st)}</span>` : ""}
      </div>
    `;
  }

  function slaRemainingText(deadlineIso) {
    if (!deadlineIso) return "36h SLA";
    const diffMs = new Date(deadlineIso).getTime() - Date.now();
    if (diffMs <= 0) return "SLA Breached";
    const hrs = Math.floor(diffMs / 3600000);
    const mins = Math.floor((diffMs % 3600000) / 60000);
    return `${hrs}h ${mins}m remaining`;
  }

  function updateHeader() {
    const nav = document.getElementById("main-nav");
    const sess = document.getElementById("session-controls");
    if (!state.user) {
      nav.innerHTML = `<button class="nav-btn active" data-route="login">Sign In</button>`;
      sess.innerHTML = `<span class="session-pill">Guest | Demo Portal</span>`;
      return;
    }

    const role = state.user.role;
    const items = [
      { id: "parcels", label: "Parcels" },
      { id: "lineage", label: "Audit history" },
      { id: "verifier", label: "Hash Verifier" },
    ];

    if (role === "Citizen") {
      items.unshift({ id: "citizen-dashboard", label: "Requests" });
      items.splice(1, 0, { id: "wizard", label: "+ New Transfer" });
    } else if (role === "Registrar" || role === "Revenue") {
      items.unshift({ id: "review-queue", label: "Review Queue" });
      items.splice(1, 0, { id: "wizard", label: "+ Initiate Request" });
    } else if (role === "Auditor") {
      items.unshift({ id: "citizen-dashboard", label: "All Requests" });
    }

    items.push({ id: "explorer", label: "Blockchain & Models" });
    items.push({ id: "matrix", label: "Verification Tests" });

    nav.innerHTML = items
      .map(
        (it) =>
          `<button class="nav-btn ${state.route === it.id ? "active" : ""}" data-route="${it.id}">${esc(it.label)}</button>`
      )
      .join("");

    sess.innerHTML = `
      <span class="session-pill"><strong>${esc(state.user.role)}</strong> | ${esc(state.user.officeCode)}</span>
      <button class="btn btn-sm" id="btn-switch-role">Switch Role</button>
    `;

    nav.querySelectorAll(".nav-btn").forEach((btn) => {
      btn.addEventListener("click", () => navigate(btn.dataset.route));
    });

    document.getElementById("btn-switch-role").addEventListener("click", () => {
      ApiClient.clearSession();
      state.user = null;
      state.cert = null;
      navigate("login");
    });
  }

  async function navigate(route, opts = {}) {
    if (!state.user && route !== "login") {
      route = "login";
    }
    state.route = route;
    if (opts.ulpin) state.selectedUlpin = opts.ulpin;
    if (opts.txId) state.selectedTxId = opts.txId;
    updateHeader();
    await renderCurrentView();
  }

  async function renderCurrentView() {
    const root = document.getElementById("view-root");
    try {
      switch (state.route) {
        case "login":
          await renderLogin(root);
          break;
        case "citizen-dashboard":
          await renderCitizenDashboard(root);
          break;
        case "wizard":
          await renderTransferWizard(root);
          break;
        case "parcels":
          await renderParcelsView(root);
          break;
        case "lineage":
          await renderLineageView(root);
          break;
        case "verifier":
          await renderVerifierView(root);
          break;
        case "review-queue":
          await renderReviewQueue(root);
          break;
        case "scrutiny":
          await renderScrutinyView(root);
          break;
        case "explorer":
          await renderExplorerView(root);
          break;
        case "matrix":
          await renderMatrixView(root);
          break;
        default:
          await renderParcelsView(root);
      }
    } catch (err) {
      if (err.status === 401) {
        ApiClient.clearSession();
        state.user = null;
        await navigate("login");
        toast("Session expired. Please sign in again.", "error");
        return;
      }
      toast(err.message || "Unexpected error", "error");
    }
  }

  // -------------------------------------------------------------------
  // SCREEN 1: Role-Based Login (Figure 7)
  // -------------------------------------------------------------------
  async function renderLogin(root) {
    if (!state.accounts.length) {
      const data = await ApiClient.getAccounts();
      state.accounts = data.accounts || [];
    }

    const defaultAcc = state.accounts[0] || {
      person_id: "CIT-001",
      role: "Citizen",
      passcode: "demo123",
      msp_id: "CitizenMSP",
    };

    root.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">Role-based login</h1>
          <p class="page-subtitle">Land records portal | Hyperledger Fabric MSP authentication &amp; JWT session binding</p>
        </div>
      </div>

      <div class="split-grid">
        <div class="card">
          <h2 class="card-title">Sign in</h2>
          <form id="login-form">
            <div class="field-group">
              <label class="field-label" for="login-role">Institutional role</label>
              <select class="select" id="login-role">
                <option value="Citizen">Citizen / Landowner (CitizenMSP)</option>
                <option value="Registrar">Sub-Registrar (SubRegistrarMSP)</option>
                <option value="Revenue">Revenue Officer / Tehsildar (RevenueDeptMSP)</option>
                <option value="Auditor">Auditor / Bank Officer (StateAuditMSP)</option>
              </select>
            </div>
            <div class="field-group">
              <label class="field-label" for="login-userid">User credentials (Participant ID or Aadhaar Ref)</label>
              <input class="input" id="login-userid" value="${esc(defaultAcc.person_id)}" required />
            </div>
            <div class="field-group">
              <label class="field-label" for="login-passcode">Passcode</label>
              <input class="input" id="login-passcode" type="password" value="${esc(defaultAcc.passcode)}" required />
            </div>
            <div class="field-group">
              <label class="field-label" for="login-otp">OTP / e-Sign token</label>
              <input class="input" id="login-otp" value="ESIGN-2026-8841" placeholder="Enter OTP / e-Sign token" required />
            </div>
            <div class="btn-row">
              <button type="submit" class="btn btn-primary">Sign in with MSP Certificate</button>
            </div>
          </form>

          <hr style="border:none;border-top:1px solid var(--border);margin:20px 0;" />
          <div class="field-label" style="margin-bottom:10px;">Quick Demo Participants (Click to populate &amp; sign in)</div>
          <div class="grid-2">
            ${state.accounts
              .map(
                (a) => `
              <div class="demo-account-card" data-uid="${esc(a.person_id)}" data-role="${esc(a.role)}" data-pass="${esc(a.passcode)}">
                <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
                  <strong>${esc(a.name)}</strong>
                  <span class="badge badge-info">${esc(a.role)}</span>
                </div>
                <div class="mono" style="color:var(--text-secondary);margin-top:4px;">${esc(a.person_id)} · ${esc(a.msp_id)}</div>
                <div style="font-size:11px;color:var(--text-muted);margin-top:2px;">Ref: ${esc(a.identity_ref)} | Office: ${esc(a.office_code)}</div>
              </div>
            `
              )
              .join("")}
          </div>
        </div>

        <div class="card">
          <h2 class="card-title">Request overview</h2>
          <div class="kv-list">
            <div class="kv-item">
              <div class="kv-label">Access request</div>
              <div class="kv-value" id="login-overview-role">Sign in to Citizen portal</div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Fabric MSP binding</div>
              <div class="kv-value mono" id="login-overview-msp">CitizenMSP (CITIZEN_PORTAL)</div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Endorsement policy</div>
              <div class="kv-value mono">AND('SubRegistrarMSP.peer', 'RevenueDeptMSP.peer')</div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Security &amp; Cryptography</div>
              <div class="kv-value">X.509 PKI Certificates, Signed HS256 JWT, Off-Chain Encrypted Vault (SHA-256)</div>
            </div>
          </div>
        </div>
      </div>
    `;

    const roleSelect = document.getElementById("login-role");
    const uidInput = document.getElementById("login-userid");
    const passInput = document.getElementById("login-passcode");
    const overviewRole = document.getElementById("login-overview-role");
    const overviewMsp = document.getElementById("login-overview-msp");

    roleSelect.addEventListener("change", () => {
      const match = state.accounts.find((a) => a.role === roleSelect.value);
      if (match) {
        uidInput.value = match.person_id;
        passInput.value = match.passcode;
        overviewRole.textContent = `Sign in to ${match.role} portal`;
        overviewMsp.textContent = `${match.msp_id} (${match.office_code})`;
      }
    });

    async function doLogin(userId, role, passcode, otpToken) {
      const res = await ApiClient.login({ userId, role, passcode, otpToken });
      ApiClient.setSession(res);
      state.user = res.user;
      state.cert = res.certificate;
      state.wizard.sellerRef = res.user.identityRef;
      toast(`Authenticated as ${res.user.name} (${res.user.mspId})`, "success");
      if (res.user.role === "Registrar" || res.user.role === "Revenue") {
        await navigate("review-queue");
      } else if (res.user.role === "Auditor") {
        await navigate("parcels");
      } else {
        await navigate("citizen-dashboard");
      }
    }

    document.getElementById("login-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await doLogin(
          uidInput.value.trim(),
          roleSelect.value,
          passInput.value.trim(),
          document.getElementById("login-otp").value.trim()
        );
      } catch (err) {
        toast(err.message, "error");
      }
    });

    root.querySelectorAll(".demo-account-card").forEach((card) => {
      card.addEventListener("click", async () => {
        try {
          await doLogin(card.dataset.uid, card.dataset.role, card.dataset.pass, "ESIGN-2026-8841");
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
  }

  // -------------------------------------------------------------------
  // SCREEN 6: Citizen Dashboard (Figure 12)
  // -------------------------------------------------------------------
  async function renderCitizenDashboard(root) {
    const scope = state.user.role === "Auditor" ? "all" : "";
    const data = await ApiClient.getTransactions(scope);
    state.transactions = data.transactions || [];
    const latest = state.transactions[0] || null;

    root.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">${state.user.role === "Auditor" ? "All Mutation Requests" : "Citizen dashboard"}</h1>
          <p class="page-subtitle">Track real-time registration &amp; mutation progress, ledger TxIDs, and block timestamps</p>
        </div>
        <div class="btn-row">
          ${state.user.role !== "Auditor" ? `<button class="btn btn-primary" id="btn-new-req">+ Initiate Land Transfer</button>` : ""}
          <button class="btn" id="btn-go-parcels">Browse ULPIN Parcels</button>
        </div>
      </div>

      <div class="split-grid">
        <div class="card">
          <h2 class="card-title">Submitted requests (${state.transactions.length})</h2>
          ${
            state.transactions.length === 0
              ? `<p style="color:var(--text-muted);">No requests submitted yet. Click "+ Initiate Land Transfer" to start.</p>`
              : `
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Request / ULPIN</th>
                  <th>Type &amp; Progress</th>
                  <th>Status / TxID</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                ${state.transactions
                  .map(
                    (tx) => `
                  <tr>
                    <td>
                      <strong>${esc(tx.transaction_id)}</strong><br/>
                      <span class="mono" style="color:var(--text-secondary);">${esc(tx.ulpin)}</span><br/>
                      <span style="font-size:11px;color:var(--text-muted);">Survey ${esc(tx.survey_no)} · ${esc(tx.district)}</span>
                    </td>
                    <td>
                      <div style="margin-bottom:6px;font-weight:500;">${esc(tx.type)}</div>
                      ${stageProgressHtml(tx)}
                    </td>
                    <td>
                      ${txStatusBadge(tx.status)}
                      <div class="mono" style="margin-top:6px;font-size:11px;color:var(--text-secondary);">
                        ${tx.ledger_tx_id ? `TxID: ${esc(CryptoUtils.shortHash(tx.ledger_tx_id, 10, 6))} (Blk #${esc(tx.block_number)})` : "Off-chain workflow"}
                      </div>
                      <div style="font-size:11px;color:var(--text-muted);">${esc(fmtDate(tx.time))}</div>
                    </td>
                    <td>
                      <div class="btn-row">
                        <button class="btn btn-sm btn-inspect-tx" data-tx="${esc(tx.transaction_id)}">Inspect</button>
                        ${
                          tx.status === "RETURNED" && state.user.role === "Citizen"
                            ? `<button class="btn btn-sm btn-warning btn-resubmit-tx" data-tx="${esc(tx.transaction_id)}">Resubmit</button>`
                            : ""
                        }
                      </div>
                    </td>
                  </tr>
                `
                  )
                  .join("")}
              </tbody>
            </table>
          </div>`
          }
        </div>

        <div class="card">
          <h2 class="card-title">Request overview</h2>
          ${
            latest
              ? `
            <div class="kv-list">
              <div class="kv-item">
                <div class="kv-label">Request / Parcel</div>
                <div class="kv-value">${esc(latest.transaction_id)} / <span class="mono">${esc(latest.ulpin)}</span></div>
              </div>
              <div class="kv-item">
                <div class="kv-label">Transaction ID (TxID)</div>
                <div class="kv-value mono">${esc(latest.ledger_tx_id || "Pending dual-office endorsement")}</div>
              </div>
              <div class="kv-item">
                <div class="kv-label">Current state</div>
                <div class="kv-value">${txStatusBadge(latest.status)} ${latest.block_number != null ? `in Block #${esc(latest.block_number)}` : ""}</div>
              </div>
              <div class="kv-item">
                <div class="kv-label">Commit / Update timestamp</div>
                <div class="kv-value">${esc(fmtDate(latest.time))}</div>
              </div>
              <div class="kv-item">
                <div class="kv-label">Participant X.509 Cert Serial</div>
                <div class="kv-value mono">${esc(state.user.certSerial)}</div>
              </div>
            </div>
          `
              : `<p style="color:var(--text-muted);">Select or submit a transfer request to inspect its ledger receipt.</p>`
          }
        </div>
      </div>
    `;

    const btnNew = document.getElementById("btn-new-req");
    if (btnNew) {
      btnNew.addEventListener("click", () => {
        state.wizardStep = 1;
        state.wizard.documents = [];
        state.wizard.declarationConfirmed = false;
        state.wizard.sellerRef = state.user.identityRef;
        navigate("wizard");
      });
    }
    document.getElementById("btn-go-parcels").addEventListener("click", () => navigate("parcels"));

    root.querySelectorAll(".btn-inspect-tx").forEach((b) => {
      b.addEventListener("click", () => navigate("scrutiny", { txId: b.dataset.tx }));
    });
    root.querySelectorAll(".btn-resubmit-tx").forEach((b) => {
      b.addEventListener("click", async () => {
        try {
          await ApiClient.resubmitTransaction(b.dataset.tx, "Corrected KYC and deed documents attached.");
          toast(`Request ${b.dataset.tx} resubmitted to Sub-Registrar queue.`, "success");
          await renderCitizenDashboard(root);
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
  }

  // -------------------------------------------------------------------
  // SCREENS 2, 3, 4: Transfer Initiation, Deed Upload & Party Declaration
  // -------------------------------------------------------------------
  async function lookupWizardParcel(ulpin) {
    state.wizard.ulpin = ulpin;
    state.wizard.parcelError = "";
    state.wizard.parcelState = null;
    if (state.wizard.type === "Initial registration") {
      return;
    }
    if (!/^\d{14}$/.test(ulpin)) {
      state.wizard.parcelError = "ULPIN must be exactly 14 digits.";
      return;
    }
    try {
      const detail = await ApiClient.getParcel(ulpin);
      state.wizard.parcelState = detail;
      state.wizard.surveyNo = detail.worldState.surveyNumber || "";
      state.wizard.district = detail.worldState.district || "";
      if (detail.currentOwner && state.user.role === "Citizen") {
        state.wizard.sellerRef = state.user.identityRef;
      } else if (detail.currentOwner) {
        state.wizard.sellerRef = detail.currentOwner.identity_ref;
      }
    } catch (err) {
      state.wizard.parcelError = err.message;
    }
  }

  async function renderTransferWizard(root) {
    if (!state.wizard.parcelState && !state.wizard.parcelError && state.wizard.type !== "Initial registration") {
      await lookupWizardParcel(state.wizard.ulpin);
    }
    const w = state.wizard;
    const step = state.wizardStep;

    const pDetail = w.parcelState;
    const ws = pDetail ? pDetail.worldState : null;
    const pendingMut = pDetail ? pDetail.pendingMutation : null;

    root.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">${step === 1 ? "Transfer initiation" : step === 2 ? "Deed upload panel" : "Party declaration"}</h1>
          <p class="page-subtitle">Land records portal | 3-step statutory request &amp; smart-contract precondition check</p>
        </div>
      </div>

      <div class="stepper">
        <div class="step-pill ${step === 1 ? "active" : step > 1 ? "done" : ""}" data-step="1">1. Transfer Initiation (ULPIN Lookup)</div>
        <div class="step-pill ${step === 2 ? "active" : step > 2 ? "done" : ""}" data-step="2">2. Deed Upload &amp; SHA-256 Vault</div>
        <div class="step-pill ${step === 3 ? "active" : ""}" data-step="3">3. Party Declaration &amp; Submit</div>
      </div>

      <div class="split-grid">
        <div class="card" id="wizard-left"></div>

        <div class="card">
          <h2 class="card-title">Request overview</h2>
          <div class="kv-list">
            <div class="kv-item">
              <div class="kv-label">Parcel ULPIN</div>
              <div class="kv-value mono">${esc(w.ulpin || "-")}</div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Parcel state</div>
              <div class="kv-value">
                ${
                  w.type === "Initial registration"
                    ? `<span class="badge badge-info">New ULPIN Registration</span>`
                    : ws
                    ? `<span class="badge badge-clear">Parcel found (${esc(ws.surveyNumber)}, ${esc(ws.district)})</span>`
                    : `<span class="badge badge-danger">${esc(w.parcelError || "Not found")}</span>`
                }
              </div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Active encumbrance / Court stay</div>
              <div class="kv-value">${ws ? encumbranceBadge(ws.encumbranceStatus) : "-"}</div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Open mutation / Duplicate lock</div>
              <div class="kv-value">
                ${
                  pendingMut
                    ? `<span class="badge badge-danger">Locked by ${esc(pendingMut.transaction_id)} (${esc(pendingMut.status)})</span>`
                    : `<span class="badge badge-clear">None (Eligible)</span>`
                }
              </div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Uploaded off-chain documents</div>
              <div class="kv-value">${w.documents.length} PDF(s) encrypted</div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Digest preview</div>
              <div class="kv-value mono">
                ${w.documents.length ? `SHA-256: ${esc(CryptoUtils.shortHash(w.documents[0].contentHash, 12, 10))}` : "Awaiting upload"}
              </div>
            </div>
          </div>
        </div>
      </div>
    `;

    root.querySelectorAll(".step-pill").forEach((el) => {
      el.addEventListener("click", () => {
        state.wizardStep = Number(el.dataset.step);
        renderTransferWizard(root);
      });
    });

    const left = document.getElementById("wizard-left");

    if (step === 1) {
      left.innerHTML = `
        <h2 class="card-title">New transfer request</h2>
        <div class="field-group">
          <label class="field-label">Quick Test Parcels</label>
          <div class="btn-row">
            <button type="button" class="btn btn-sm preset-ulpin" data-ulpin="27140900123456">27140900123456 (Clear)</button>
            <button type="button" class="btn btn-sm preset-ulpin" data-ulpin="27140900654321">27140900654321 (Clear · 3x History)</button>
            <button type="button" class="btn btn-sm preset-ulpin" data-ulpin="27140900987654">27140900987654 (Pending Lock)</button>
            <button type="button" class="btn btn-sm preset-ulpin" data-ulpin="27140900112233">27140900112233 (Mortgage Lock)</button>
            <button type="button" class="btn btn-sm preset-ulpin" data-ulpin="27140900445566">27140900445566 (Court Stay)</button>
          </div>
        </div>

        <div class="field-group">
          <label class="field-label" for="wiz-ulpin">14-digit ULPIN (Bhu-Aadhaar)</label>
          <div style="display:flex;gap:8px;">
            <input class="input mono" id="wiz-ulpin" value="${esc(w.ulpin)}" maxlength="14" placeholder="14-digit ULPIN" />
            <button type="button" class="btn" id="btn-lookup-ulpin">Lookup ULPIN</button>
          </div>
        </div>
        <div class="grid-2">
          <div class="field-group">
            <label class="field-label" for="wiz-survey">Survey number</label>
            <input class="input" id="wiz-survey" value="${esc(w.surveyNo)}" />
          </div>
          <div class="field-group">
            <label class="field-label" for="wiz-type">Transaction type</label>
            <select class="select" id="wiz-type">
              ${[
                "Ownership transfer",
                "Initial registration",
                "Mortgage / lien lock",
                "Court stay tag",
                "Clear encumbrance",
              ]
                .map((t) => `<option value="${esc(t)}" ${w.type === t ? "selected" : ""}>${esc(t)}</option>`)
                .join("")}
            </select>
          </div>
        </div>
        ${
          w.type === "Initial registration"
            ? `<div class="grid-3">
                <div class="field-group"><label class="field-label">District</label><input class="input" id="wiz-dist" value="${esc(w.district)}" /></div>
                <div class="field-group"><label class="field-label">Taluka</label><input class="input" id="wiz-tal" value="${esc(w.taluka)}" /></div>
                <div class="field-group"><label class="field-label">Area</label><input class="input" id="wiz-area" value="${esc(w.area)}" /></div>
              </div>`
            : ""
        }
        <div class="btn-row" style="margin-top:8px;">
          <button type="button" class="btn btn-primary" id="btn-step1-next">Continue to Deed Upload &rarr;</button>
        </div>
      `;

      left.querySelectorAll(".preset-ulpin").forEach((b) => {
        b.addEventListener("click", async () => {
          await lookupWizardParcel(b.dataset.ulpin);
          renderTransferWizard(root);
        });
      });

      document.getElementById("btn-lookup-ulpin").addEventListener("click", async () => {
        w.type = document.getElementById("wiz-type").value;
        await lookupWizardParcel(document.getElementById("wiz-ulpin").value.trim());
        renderTransferWizard(root);
      });

      document.getElementById("wiz-type").addEventListener("change", async (e) => {
        w.type = e.target.value;
        await lookupWizardParcel(document.getElementById("wiz-ulpin").value.trim());
        renderTransferWizard(root);
      });

      document.getElementById("btn-step1-next").addEventListener("click", async () => {
        w.ulpin = document.getElementById("wiz-ulpin").value.trim();
        w.surveyNo = document.getElementById("wiz-survey").value.trim();
        w.type = document.getElementById("wiz-type").value;
        if (w.type === "Initial registration") {
          w.district = document.getElementById("wiz-dist").value.trim();
          w.taluka = document.getElementById("wiz-tal").value.trim();
          w.area = document.getElementById("wiz-area").value.trim();
        }
        state.wizardStep = 2;
        renderTransferWizard(root);
      });
    } else if (step === 2) {
      left.innerHTML = `
        <h2 class="card-title">Choose one or more PDFs (Encrypted Off-Chain Vault)</h2>
        <div class="grid-2">
          <div class="field-group">
            <label class="field-label" for="doc-cat">Document category tag</label>
            <select class="select" id="doc-cat">
              <option value="Sale Deed">Sale Deed</option>
              <option value="Tax Receipt">Tax Receipt</option>
              <option value="Encumbrance Certificate">Encumbrance Certificate (EC)</option>
              <option value="7/12 Extract">7/12 Extract</option>
            </select>
          </div>
          <div class="field-group">
            <label class="field-label" for="doc-file">Upload PDF file</label>
            <input class="input" type="file" id="doc-file" accept=".pdf,application/pdf" />
          </div>
        </div>
        <div class="btn-row" style="margin-bottom:16px;">
          <button type="button" class="btn btn-primary" id="btn-upload-pdf">Encrypt &amp; Anchor SHA-256</button>
          <button type="button" class="btn" id="btn-gen-sample-pdf">Generate &amp; Upload Sample Deed PDF</button>
        </div>

        <div class="field-label">Uploaded &amp; Encrypted Documents</div>
        ${
          w.documents.length === 0
            ? `<div class="card-subtle" style="color:var(--text-muted);">No documents uploaded yet. Full PDFs stay encrypted off-chain; only SHA-256 digests and IPFS URIs are anchored on-chain.</div>`
            : `
          <div class="table-wrap">
            <table>
              <thead>
                <tr><th>Category / File</th><th>SHA-256 Digest</th><th>Off-Chain Storage URI</th></tr>
              </thead>
              <tbody>
                ${w.documents
                  .map(
                    (d) => `
                  <tr>
                    <td><strong>${esc(d.category)}</strong><br/>${esc(d.filename)}</td>
                    <td class="mono">${esc(d.contentHash)}</td>
                    <td class="mono">${esc(d.storageURI)}</td>
                  </tr>
                `
                  )
                  .join("")}
              </tbody>
            </table>
          </div>`
        }

        <div class="btn-row" style="margin-top:16px;">
          <button type="button" class="btn" id="btn-step2-back">&larr; Back</button>
          <button type="button" class="btn btn-primary" id="btn-step2-next">Continue to Party Declaration &rarr;</button>
        </div>
      `;

      document.getElementById("btn-upload-pdf").addEventListener("click", async () => {
        const fileEl = document.getElementById("doc-file");
        const cat = document.getElementById("doc-cat").value;
        if (!fileEl.files || !fileEl.files[0]) {
          toast("Select a PDF file first or click Generate Sample Deed PDF.", "error");
          return;
        }
        try {
          const file = fileEl.files[0];
          const clientHash = await CryptoUtils.sha256File(file);
          const fd = new FormData();
          fd.append("file", file);
          fd.append("category", cat);
          const uploaded = await ApiClient.uploadDocument(fd);
          uploaded.clientWebCryptoHash = clientHash;
          w.documents.push(uploaded);
          toast(`Encrypted ${file.name} off-chain. SHA-256 verified: ${CryptoUtils.shortHash(uploaded.contentHash)}`, "success");
          renderTransferWizard(root);
        } catch (err) {
          toast(err.message, "error");
        }
      });

      document.getElementById("btn-gen-sample-pdf").addEventListener("click", async () => {
        try {
          const cat = document.getElementById("doc-cat").value;
          const uploaded = await ApiClient.uploadDocument({
            filename: `${cat.toLowerCase().replace(/\s+/g, "-")}-${w.ulpin}.pdf`,
            textContent: `${cat} for ULPIN ${w.ulpin} (Survey ${w.surveyNo}) - Submitted by ${state.user.name}`,
          });
          uploaded.category = cat;
          w.documents.push(uploaded);
          toast(`Generated & encrypted ${uploaded.filename}`, "success");
          renderTransferWizard(root);
        } catch (err) {
          toast(err.message, "error");
        }
      });

      document.getElementById("btn-step2-back").addEventListener("click", () => {
        state.wizardStep = 1;
        renderTransferWizard(root);
      });
      document.getElementById("btn-step2-next").addEventListener("click", () => {
        if (!w.documents.length) {
          toast("Please upload at least one supporting deed PDF first.", "error");
          return;
        }
        state.wizardStep = 3;
        renderTransferWizard(root);
      });
    } else {
      left.innerHTML = `
        <h2 class="card-title">Declare transfer parties</h2>
        <div class="field-group">
          <label class="field-label" for="wiz-seller">Seller / Current holder identity reference</label>
          <input class="input" id="wiz-seller" value="${esc(w.sellerRef)}" />
        </div>
        <div class="grid-2">
          <div class="field-group">
            <label class="field-label" for="wiz-buyer">Buyer / Counterparty identity reference</label>
            <input class="input" id="wiz-buyer" value="${esc(w.buyerRef)}" placeholder="e.g. AADHAAR-XXXX-7394" />
          </div>
          <div class="field-group">
            <label class="field-label" for="wiz-share">Ownership share (%)</label>
            <input class="input" type="number" min="1" max="100" id="wiz-share" value="${esc(w.sharePct)}" />
          </div>
        </div>
        <label class="check-row">
          <input type="checkbox" id="wiz-decl" ${w.declarationConfirmed ? "checked" : ""} />
          <span>I confirm under the Registration Act, 1908 that the transfer metadata and uploaded deeds are authentic and free of undisclosed encumbrances.</span>
        </label>

        <div class="btn-row" style="margin-top:14px;">
          <button type="button" class="btn" id="btn-step3-back">&larr; Back</button>
          <button type="button" class="btn btn-primary" id="btn-submit-transfer">Submit Transfer Request to Sub-Registrar</button>
        </div>
      `;

      document.getElementById("btn-step3-back").addEventListener("click", () => {
        state.wizardStep = 2;
        renderTransferWizard(root);
      });

      document.getElementById("btn-submit-transfer").addEventListener("click", async () => {
        w.sellerRef = document.getElementById("wiz-seller").value.trim();
        w.buyerRef = document.getElementById("wiz-buyer").value.trim();
        w.sharePct = Number(document.getElementById("wiz-share").value || 100);
        w.declarationConfirmed = document.getElementById("wiz-decl").checked;

        try {
          const res = await ApiClient.createTransaction({
            ulpin: w.ulpin,
            surveyNo: w.surveyNo,
            district: w.district,
            taluka: w.taluka,
            village: w.village,
            area: w.area,
            type: w.type,
            sellerRef: w.sellerRef,
            buyerRef: w.buyerRef,
            sharePct: w.sharePct,
            declarationConfirmed: w.declarationConfirmed,
            documents: w.documents,
          });
          toast(`Request ${res.transaction.transaction_id} submitted to Sub-Registrar queue!`, "success");
          w.documents = [];
          w.declarationConfirmed = false;
          state.wizardStep = 1;
          await navigate(state.user.role === "Citizen" ? "citizen-dashboard" : "review-queue");
        } catch (err) {
          toast(`Smart Contract / Validation Blocked: ${err.message}`, "error");
        }
      });
    }
  }

  // -------------------------------------------------------------------
  // SCREEN 7: Parcel Record View (Figure 13)
  // -------------------------------------------------------------------
  async function renderParcelsView(root) {
    const listData = await ApiClient.getParcels();
    state.parcels = listData.parcels || [];
    if (!state.selectedUlpin && state.parcels.length) {
      state.selectedUlpin = state.parcels[0].ulpin;
    }
    try {
      state.parcelDetail = await ApiClient.getParcel(state.selectedUlpin);
    } catch {
      state.parcelDetail = null;
    }

    const d = state.parcelDetail;
    const ws = d ? d.worldState : null;
    const rel = d ? d.relational : null;
    const owner = d ? d.currentOwner : null;
    const latestDoc = d ? d.latestDeedDocument : null;

    root.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">Parcel record view</h1>
          <p class="page-subtitle">Authoritative CouchDB World State &amp; 14-digit ULPIN registry</p>
        </div>
        <div class="btn-row">
          <input class="input mono" id="parcel-search" placeholder="Search ULPIN / Survey / District..." style="width:260px;" />
          <button class="btn" id="btn-parcel-search">Query CouchDB</button>
        </div>
      </div>

      <div class="card" style="margin-bottom:20px;">
        <h2 class="card-title">Registered ULPIN Parcels (${state.parcels.length})</h2>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>14-Digit ULPIN</th>
                <th>Survey / Location</th>
                <th>Recorded Holder</th>
                <th>Encumbrance</th>
                <th>Endorsed By</th>
                <th>Select</th>
              </tr>
            </thead>
            <tbody id="parcels-tbody">
              ${state.parcels
                .map(
                  (p) => `
                <tr>
                  <td class="mono"><strong>${esc(p.ulpin)}</strong></td>
                  <td>Survey ${esc(p.surveyNumber)}<br/><span style="font-size:11px;color:var(--text-muted);">${esc(p.village)}, ${esc(p.taluka)}, ${esc(p.district)} (${esc(p.area)})</span></td>
                  <td>${esc(p.ownerName)}<br/><span class="mono" style="font-size:11px;color:var(--text-muted);">${esc(CryptoUtils.shortHash(p.currentOwnerHash, 8, 6))}</span></td>
                  <td>
                    ${encumbranceBadge(p.encumbranceStatus)}
                    ${p.pendingMutation ? `<div style="margin-top:4px;"><span class="badge badge-info">Pending: ${esc(p.pendingMutation.transactionId)}</span></div>` : ""}
                  </td>
                  <td class="mono" style="font-size:11px;">${esc((p.endorsedBy || []).join(", "))}</td>
                  <td><button class="btn btn-sm btn-select-ulpin" data-ulpin="${esc(p.ulpin)}">View Record</button></td>
                </tr>
              `
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>

      ${
        ws
          ? `
      <div class="split-grid">
        <div class="card">
          <h2 class="card-title">Current parcel summary</h2>
          <div class="kv-list">
            <div class="kv-item">
              <div class="kv-label">ULPIN / Survey number</div>
              <div class="kv-value mono">${esc(ws.ulpin)} / ${esc(ws.surveyNumber)} (${esc(rel ? rel.location : ws.district)})</div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Current recorded owner &amp; SHA-256 owner hash</div>
              <div class="kv-value">${esc(owner ? `${owner.name} (${owner.identity_ref})` : "Masked")}</div>
              <div class="mono" style="color:var(--text-secondary);margin-top:4px;">${esc(ws.currentOwnerHash)}</div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Encumbrance / Dispute status</div>
              <div class="kv-value">${encumbranceBadge(ws.encumbranceStatus)}</div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Deed SHA-256 Digest &amp; Off-Chain URI</div>
              <div class="mono">${esc(ws.deedSha256Hash)}</div>
              <div class="mono" style="color:var(--text-muted);margin-top:4px;">${esc(ws.offChainStorageUri)}</div>
            </div>
          </div>
          <div class="btn-row" style="margin-top:16px;">
            <button class="btn btn-primary" id="btn-go-lineage">View Title Lineage Timeline</button>
            <button class="btn" id="btn-go-verify">Verify Deed SHA-256</button>
            ${
              latestDoc
                ? `<a class="btn" href="/api/documents/${esc(latestDoc.document_id)}/download?download=1&token=${encodeURIComponent(ApiClient.getToken())}">Download Anchored PDF</a>`
                : ""
            }
          </div>
        </div>

        <div class="card">
          <h2 class="card-title">Request overview &amp; CouchDB World State JSON</h2>
          <div class="kv-list" style="margin-bottom:14px;">
            <div class="kv-item">
              <div class="kv-label">Previous Transaction ID</div>
              <div class="kv-value mono">${esc(ws.previousTxId)}</div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Block commit timestamp</div>
              <div class="kv-value">${esc(fmtDate(ws.committedAt))}</div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Endorsing MSP Offices</div>
              <div class="kv-value mono">${esc((ws.endorsedBy || []).join(" + "))}</div>
            </div>
          </div>
          <div class="field-label">CouchDB JSON Document (Section 6.5)</div>
          <pre class="json-box">${esc(JSON.stringify(ws, null, 2))}</pre>
        </div>
      </div>`
          : ""
      }
    `;

    root.querySelectorAll(".btn-select-ulpin").forEach((b) => {
      b.addEventListener("click", () => {
        state.selectedUlpin = b.dataset.ulpin;
        renderParcelsView(root);
      });
    });

    document.getElementById("btn-parcel-search").addEventListener("click", async () => {
      const q = document.getElementById("parcel-search").value.trim();
      const filtered = await ApiClient.getParcels(q);
      state.parcels = filtered.parcels || [];
      if (state.parcels.length) state.selectedUlpin = state.parcels[0].ulpin;
      renderParcelsView(root);
    });

    const btnLin = document.getElementById("btn-go-lineage");
    if (btnLin) btnLin.addEventListener("click", () => navigate("lineage", { ulpin: state.selectedUlpin }));
    const btnVer = document.getElementById("btn-go-verify");
    if (btnVer) {
      btnVer.addEventListener("click", () => {
        state.verifier.ulpin = state.selectedUlpin;
        navigate("verifier", { ulpin: state.selectedUlpin });
      });
    }
  }

  // -------------------------------------------------------------------
  // SCREEN 8: Title Lineage Timeline (Figure 14)
  // -------------------------------------------------------------------
  async function renderLineageView(root) {
    if (!state.parcels.length) {
      state.parcels = (await ApiClient.getParcels()).parcels || [];
    }
    const ulpin = state.selectedUlpin || "27140900654321";
    const histData = await ApiClient.getParcelHistory(ulpin);
    const history = histData.history || [];
    const latest = history[history.length - 1] || {};

    root.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">Title lineage timeline</h1>
          <p class="page-subtitle">GetHistoryForKey('${esc(ulpin)}') — Chronological immutable provenance across blocks</p>
        </div>
        <div class="btn-row">
          <select class="select mono" id="lineage-ulpin-select" style="width:240px;">
            ${state.parcels
              .map(
                (p) =>
                  `<option value="${esc(p.ulpin)}" ${p.ulpin === ulpin ? "selected" : ""}>${esc(p.ulpin)} (${esc(p.surveyNumber)})</option>`
              )
              .join("")}
          </select>
        </div>
      </div>

      <div class="split-grid">
        <div class="card">
          <h2 class="card-title">Chronological transfers (${history.length} commits)</h2>
          <div class="timeline">
            ${history
              .map(
                (h) => `
              <div class="timeline-node">
                <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
                  <strong>Block #${esc(h.blockNumber)} · ${esc(h.function)}</strong>
                  ${encumbranceBadge(h.encumbranceStatus)}
                </div>
                <div class="mono" style="color:var(--accent-hover);margin-top:4px;">TxID: ${esc(h.txId)}</div>
                <div style="font-size:12px;color:var(--text-secondary);margin-top:6px;">
                  <strong>Recorded Owner:</strong> ${esc(h.ownerDisplay)} (${esc(h.ownerRef)})<br/>
                  <strong>Endorsed By:</strong> <span class="mono">${esc((h.endorsedBy || []).join(" + "))}</span><br/>
                  <strong>Deed SHA-256:</strong> <span class="mono">${esc(CryptoUtils.shortHash(h.deedSha256Hash, 14, 12))}</span><br/>
                  <strong>Timestamp:</strong> ${esc(fmtDate(h.timestamp))}
                </div>
              </div>
            `
              )
              .join("")}
          </div>
        </div>

        <div class="card">
          <h2 class="card-title">Request overview</h2>
          <div class="kv-list">
            <div class="kv-item">
              <div class="kv-label">Parcel ULPIN</div>
              <div class="kv-value mono">${esc(ulpin)}</div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Total on-chain commits</div>
              <div class="kv-value">${history.length} block transitions</div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Latest commit</div>
              <div class="kv-value">${esc(fmtDate(latest.timestamp))}</div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Latest Block Hash</div>
              <div class="kv-value mono">${esc(latest.blockHash || "-")}</div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Auditability scope</div>
              <div class="kv-value">Read-only provenance verification for citizens, banks &amp; courts</div>
            </div>
          </div>
        </div>
      </div>
    `;

    document.getElementById("lineage-ulpin-select").addEventListener("change", (e) => {
      state.selectedUlpin = e.target.value;
      renderLineageView(root);
    });
  }

  // -------------------------------------------------------------------
  // SCREEN 9: Hash Integrity Verifier (Figure 15 + Web Crypto API)
  // -------------------------------------------------------------------
  async function renderVerifierView(root) {
    if (!state.parcels.length) {
      state.parcels = (await ApiClient.getParcels()).parcels || [];
    }
    const ulpin = state.verifier.ulpin || state.selectedUlpin || "27140900123456";
    state.verifier.ulpin = ulpin;
    const pDetail = await ApiClient.getParcel(ulpin);
    const ws = pDetail.worldState;
    const latestDoc = pDetail.latestDeedDocument;
    state.verifier.recordedSha256 = ws.deedSha256Hash;
    const res = state.verifier.result;

    root.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">Hash integrity verifier</h1>
          <p class="page-subtitle">Browser Web Crypto API SHA-256 verification against on-chain ledger digest (Section 8.4)</p>
        </div>
      </div>

      <div class="split-grid">
        <div class="card">
          <h2 class="card-title">Drop or select a deed PDF</h2>
          <div class="field-group">
            <label class="field-label" for="ver-ulpin">Target parcel ULPIN</label>
            <select class="select mono" id="ver-ulpin">
              ${state.parcels
                .map(
                  (p) =>
                    `<option value="${esc(p.ulpin)}" ${p.ulpin === ulpin ? "selected" : ""}>${esc(p.ulpin)} — Survey ${esc(p.surveyNumber)} (${esc(p.district)})</option>`
                )
                .join("")}
            </select>
          </div>

          <div class="dropzone" id="ver-dropzone">
            <strong>Click to choose a PDF file</strong> or drag &amp; drop here<br/>
            <span style="font-size:12px;color:var(--text-muted);">SHA-256 is computed locally inside your browser using Web Crypto API</span>
            <input type="file" id="ver-file-input" accept=".pdf,application/pdf" style="display:none;" />
          </div>

          ${
            latestDoc
              ? `
          <div class="btn-row" style="margin-top:12px;">
            <a class="btn btn-sm" href="/api/documents/${esc(latestDoc.document_id)}/download?download=1&token=${encodeURIComponent(ApiClient.getToken())}">Download Authentic Deed PDF</a>
            <a class="btn btn-sm btn-warning" href="/api/documents/${esc(latestDoc.document_id)}/download?tamper=1&download=1&token=${encodeURIComponent(ApiClient.getToken())}">Download 1-Byte Tampered PDF (Demo)</a>
          </div>`
              : ""
          }

          <div class="kv-list" style="margin-top:16px;">
            <div class="kv-item">
              <div class="kv-label">Selected file</div>
              <div class="kv-value">${esc(state.verifier.filename || "None selected yet")}</div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Local SHA-256 (Browser Web Crypto API)</div>
              <div class="kv-value mono">${esc(state.verifier.localSha256 || "-")}</div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Recorded On-Chain SHA-256</div>
              <div class="kv-value mono">${esc(ws.deedSha256Hash)}</div>
            </div>
          </div>
        </div>

        <div class="card">
          <h2 class="card-title">Request overview</h2>
          <div class="kv-list">
            <div class="kv-item">
              <div class="kv-label">Comparison result</div>
              <div class="kv-value">
                ${
                  !res
                    ? `<span class="badge badge-info">Awaiting PDF Selection</span>`
                    : res.match
                    ? `<span class="badge badge-clear">VERIFIED MATCH — File is Untampered</span>`
                    : `<span class="badge badge-danger">TAMPER DETECTED — SHA-256 Mismatch!</span>`
                }
              </div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Parcel / Reference</div>
              <div class="kv-value mono">${esc(ws.ulpin)} / ${esc(ws.previousTxId)}</div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Commit timestamp</div>
              <div class="kv-value">${esc(fmtDate(ws.committedAt))}</div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Off-Chain Encrypted URI</div>
              <div class="kv-value mono">${esc(ws.offChainStorageUri)}</div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Verification scope</div>
              <div class="kv-value">Cryptographic file integrity only (H_curr == H_orig)</div>
            </div>
          </div>
        </div>
      </div>
    `;

    document.getElementById("ver-ulpin").addEventListener("change", (e) => {
      state.verifier.ulpin = e.target.value;
      state.verifier.result = null;
      state.verifier.localSha256 = "";
      state.verifier.filename = "";
      renderVerifierView(root);
    });

    const dz = document.getElementById("ver-dropzone");
    const fi = document.getElementById("ver-file-input");

    async function handleFileCheck(file) {
      if (!file) return;
      const localHash = await CryptoUtils.sha256File(file);
      state.verifier.filename = file.name;
      state.verifier.localSha256 = localHash;
      const fd = new FormData();
      fd.append("ulpin", state.verifier.ulpin);
      fd.append("sha256", localHash);
      fd.append("filename", file.name);
      state.verifier.result = await ApiClient.verifyDocument(fd);
      toast(
        state.verifier.result.match
          ? "SHA-256 MATCH: Document matches on-chain digest!"
          : "TAMPER DETECTED: SHA-256 digest does NOT match on-chain record!",
        state.verifier.result.match ? "success" : "error"
      );
      renderVerifierView(root);
    }

    dz.addEventListener("click", () => fi.click());
    fi.addEventListener("change", () => handleFileCheck(fi.files[0]));
    dz.addEventListener("dragover", (e) => {
      e.preventDefault();
      dz.classList.add("dragover");
    });
    dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
    dz.addEventListener("drop", (e) => {
      e.preventDefault();
      dz.classList.remove("dragover");
      handleFileCheck(e.dataTransfer.files[0]);
    });
  }

  // -------------------------------------------------------------------
  // SCREEN 10: Official Review Queue (Figure 16)
  // -------------------------------------------------------------------
  async function renderReviewQueue(root) {
    const queueData = await ApiClient.getTransactions("queue");
    const allData = await ApiClient.getTransactions();
    const queue = queueData.transactions || [];
    const allTxs = allData.transactions || [];
    const selected = queue[0] || allTxs[0] || null;

    root.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">Official review queue</h1>
          <p class="page-subtitle">Pending scrutiny queue, SLA timers &amp; cross-departmental endorsement indicators</p>
        </div>
      </div>

      <div class="split-grid">
        <div class="card">
          <h2 class="card-title">Pending scrutiny for ${esc(state.user.role)} (${queue.length})</h2>
          ${
            queue.length === 0
              ? `<p style="color:var(--text-muted);">No pending items in your stage queue right now.</p>`
              : `
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Request / Parcel</th>
                  <th>Queue Stage &amp; SLA</th>
                  <th>Endorsement Status</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                ${queue
                  .map(
                    (tx) => `
                  <tr>
                    <td>
                      <strong>${esc(tx.transaction_id)}</strong><br/>
                      <span class="mono">${esc(tx.ulpin)}</span><br/>
                      <span style="font-size:11px;color:var(--text-muted);">${esc(tx.type)}</span>
                    </td>
                    <td>
                      ${txStatusBadge(tx.status)}
                      <div style="font-size:11px;color:var(--warning);margin-top:4px;">${esc(slaRemainingText(tx.sla_deadline))}</div>
                    </td>
                    <td>
                      <div style="font-size:12px;">Registrar: ${tx.registrar_endorsed ? '<span class="badge badge-clear">Endorsed</span>' : '<span class="badge badge-warn">Pending</span>'}</div>
                      <div style="font-size:12px;margin-top:4px;">Revenue: ${tx.revenue_endorsed ? '<span class="badge badge-clear">Endorsed</span>' : '<span class="badge badge-warn">Pending</span>'}</div>
                    </td>
                    <td>
                      <button class="btn btn-sm btn-primary btn-open-scrutiny" data-tx="${esc(tx.transaction_id)}">Open Request</button>
                    </td>
                  </tr>
                `
                  )
                  .join("")}
              </tbody>
            </table>
          </div>`
          }

          <h3 class="card-title" style="margin-top:22px;">All Departmental Applications (${allTxs.length})</h3>
          <div class="table-wrap">
            <table>
              <thead>
                <tr><th>Request</th><th>ULPIN</th><th>Type</th><th>Status</th><th>Inspect</th></tr>
              </thead>
              <tbody>
                ${allTxs
                  .map(
                    (tx) => `
                  <tr>
                    <td><strong>${esc(tx.transaction_id)}</strong></td>
                    <td class="mono">${esc(tx.ulpin)}</td>
                    <td>${esc(tx.type)}</td>
                    <td>${txStatusBadge(tx.status)}</td>
                    <td><button class="btn btn-sm btn-open-scrutiny" data-tx="${esc(tx.transaction_id)}">View</button></td>
                  </tr>
                `
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
        </div>

        <div class="card">
          <h2 class="card-title">Request overview</h2>
          ${
            selected
              ? `
          <div class="kv-list">
            <div class="kv-item">
              <div class="kv-label">Selected request / parcel</div>
              <div class="kv-value">${esc(selected.transaction_id)} / <span class="mono">${esc(selected.ulpin)}</span></div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Registrar (SubRegistrarMSP)</div>
              <div class="kv-value">${selected.registrar_endorsed ? `<span class="badge badge-clear">Endorsed (SRO_PUNE_04)</span>` : `<span class="badge badge-warn">Pending Review</span>`}</div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Revenue Office (RevenueDeptMSP)</div>
              <div class="kv-value">${selected.revenue_endorsed ? `<span class="badge badge-clear">Endorsed (TEHSILDAR_HAVELI)</span>` : `<span class="badge badge-warn">Endorsement Pending</span>`}</div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Ledger Commit</div>
              <div class="kv-value mono">${selected.ledger_tx_id ? `${esc(selected.ledger_tx_id)} (Blk #${esc(selected.block_number)})` : "Not yet submitted to Raft orderer"}</div>
            </div>
          </div>`
              : `<p style="color:var(--text-muted);">No transactions found.</p>`
          }
        </div>
      </div>
    `;

    root.querySelectorAll(".btn-open-scrutiny").forEach((b) => {
      b.addEventListener("click", () => navigate("scrutiny", { txId: b.dataset.tx }));
    });
  }

  // -------------------------------------------------------------------
  // SCREEN 5: Official Scrutiny View (Figure 11)
  // -------------------------------------------------------------------
  async function renderScrutinyView(root) {
    if (!state.selectedTxId) {
      const list = (await ApiClient.getTransactions()).transactions || [];
      if (list.length) state.selectedTxId = list[0].transaction_id;
    }
    const data = await ApiClient.getTransaction(state.selectedTxId);
    const tx = data.transaction;
    const primaryDoc = tx.documents && tx.documents[0];
    const tokenParam = encodeURIComponent(ApiClient.getToken());
    const canAct =
      (state.user.role === "Registrar" && (tx.status === "SUBMITTED" || tx.status === "UNDER_REGISTRAR_REVIEW")) ||
      (state.user.role === "Revenue" && tx.status === "REGISTRAR_ENDORSED");

    root.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">Official scrutiny view</h1>
          <p class="page-subtitle">Request ${esc(tx.transaction_id)} · ULPIN ${esc(tx.ulpin)} · Dual-MSP Verification Gatekeeper</p>
        </div>
        <button class="btn" id="btn-back-queue">&larr; Back</button>
      </div>

      <div class="split-grid">
        <div class="card">
          <h2 class="card-title">Verification checklist &amp; MSP Sign-Off</h2>
          <div style="margin-bottom:14px;">${stageProgressHtml(tx)}</div>

          <label class="check-row">
            <input type="checkbox" id="chk-id" ${tx.registrar_endorsed ? "checked" : ""} />
            <span>Identity / ownership &amp; seller hash checked against 7/12 and ULPIN</span>
          </label>
          <label class="check-row">
            <input type="checkbox" id="chk-deed" ${tx.registrar_endorsed ? "checked" : ""} />
            <span>Supporting evidence (Sale deed, tax receipt &amp; stamp duty) reviewed</span>
          </label>
          <label class="check-row">
            <input type="checkbox" id="chk-enc" ${tx.revenue_endorsed ? "checked" : ""} />
            <span>No undisclosed court stays, liens, or duplicate mutation conflicts</span>
          </label>

          <div class="field-group" style="margin-top:12px;">
            <label class="field-label" for="scrutiny-remarks">Officer remarks</label>
            <textarea class="textarea" id="scrutiny-remarks" placeholder="Enter statutory verification or return remarks...">${esc(
              state.user.role === "Revenue" ? tx.revenue_remarks || "" : tx.registrar_remarks || ""
            )}</textarea>
          </div>

          ${
            canAct
              ? `
          <div class="btn-row">
            <button class="btn btn-success" id="btn-endorse-approve">
              ${state.user.role === "Revenue" ? "Co-Endorse &amp; Commit to Blockchain" : "Endorse &amp; Sign (SubRegistrarMSP)"}
            </button>
            <button class="btn btn-warning" id="btn-endorse-return">Return for Correction</button>
            <button class="btn btn-danger" id="btn-endorse-reject">Reject Off-Chain</button>
          </div>`
              : `<div class="card-subtle" style="color:var(--text-secondary);">
                  ${
                    tx.status === "COMMITTED"
                      ? `Committed to Block #${esc(tx.block_number)} (TxID: <span class="mono">${esc(tx.ledger_tx_id)}</span>).`
                      : `Viewing as ${esc(state.user.role)} — action currently locked for stage <strong>${esc(tx.status)}</strong>.`
                  }
                </div>`
          }

          <h3 class="card-title" style="margin-top:20px;">Off-Chain Audit Trail</h3>
          <div class="table-wrap">
            <table>
              <thead><tr><th>Time</th><th>Actor</th><th>Action</th><th>Details</th></tr></thead>
              <tbody>
                ${(tx.auditEvents || [])
                  .map(
                    (ev) => `
                  <tr>
                    <td style="font-size:11px;">${esc(fmtDate(ev.event_time))}</td>
                    <td>${esc(ev.actor_id)} (${esc(ev.actor_role)})</td>
                    <td><strong>${esc(ev.action)}</strong></td>
                    <td>${esc(ev.details)}</td>
                  </tr>
                `
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
        </div>

        <div class="card">
          <h2 class="card-title">Request overview &amp; Side-by-Side Deed Preview</h2>
          <div class="kv-list" style="margin-bottom:14px;">
            <div class="kv-item">
              <div class="kv-label">Seller &rarr; Buyer (Share)</div>
              <div class="kv-value">${esc(tx.seller_ref)} &rarr; ${esc(tx.buyer_ref)} (${esc(tx.share_pct)}%)</div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Anchored SHA-256 Digest</div>
              <div class="kv-value mono">${primaryDoc ? esc(primaryDoc.content_hash) : "-"}</div>
            </div>
            <div class="kv-item">
              <div class="kv-label">Endorsement status</div>
              <div class="kv-value">
                Registrar: ${tx.registrar_endorsed ? '<span class="badge badge-clear">Endorsed</span>' : '<span class="badge badge-warn">Pending</span>'} ·
                Revenue: ${tx.revenue_endorsed ? '<span class="badge badge-clear">Endorsed</span>' : '<span class="badge badge-warn">Pending</span>'}
              </div>
            </div>
          </div>
          ${
            primaryDoc
              ? `
            <div class="field-label">Decrypted Off-Chain PDF Preview (${esc(primaryDoc.filename)})</div>
            <iframe class="pdf-frame" src="/api/documents/${esc(primaryDoc.document_id)}/download?token=${tokenParam}" title="Deed PDF Preview"></iframe>
          `
              : `<p style="color:var(--text-muted);">No PDF document attached.</p>`
          }
        </div>
      </div>
    `;

    document.getElementById("btn-back-queue").addEventListener("click", () => {
      navigate(state.user.role === "Registrar" || state.user.role === "Revenue" ? "review-queue" : "citizen-dashboard");
    });

    async function submitDecision(decision) {
      const remarks = document.getElementById("scrutiny-remarks").value.trim();
      if (decision === "ENDORSED") {
        if (!document.getElementById("chk-id").checked || !document.getElementById("chk-deed").checked) {
          toast("Please confirm identity and deed verification checkboxes before endorsing.", "error");
          return;
        }
      }
      try {
        const res = await ApiClient.endorseTransaction(tx.transaction_id, { decision, remarks });
        if (res.ledgerCommitted) {
          toast(`Dual endorsement complete! Committed to Block #${res.commitResult.blockNumber} (${res.commitResult.commitLatencyMs} ms).`, "success");
        } else {
          toast(`Application updated to ${res.transaction.status}.`, "success");
        }
        renderScrutinyView(root);
      } catch (err) {
        toast(err.message, "error");
      }
    }

    const btnApp = document.getElementById("btn-endorse-approve");
    const btnRet = document.getElementById("btn-endorse-return");
    const btnRej = document.getElementById("btn-endorse-reject");
    if (btnApp) btnApp.addEventListener("click", () => submitDecision("ENDORSED"));
    if (btnRet) btnRet.addEventListener("click", () => submitDecision("RETURNED"));
    if (btnRej) btnRej.addEventListener("click", () => submitDecision("REJECTED"));
  }

  // -------------------------------------------------------------------
  // BONUS SCREEN: Blockchain Explorer, ER Schema & Architecture Models
  // -------------------------------------------------------------------
  async function renderExplorerView(root) {
    const [blocksData, schemaData] = await Promise.all([ApiClient.getBlocks(), ApiClient.getSchemaOverview()]);
    state.blocksData = blocksData;
    state.schemaData = schemaData;

    root.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">Blockchain, ER Schema &amp; System Models</h1>
          <p class="page-subtitle">Live Raft-ordered blocks, CouchDB World State, 6-table ER model &amp; 4-layer architecture</p>
        </div>
        <span class="badge ${blocksData.integrity.valid ? "badge-clear" : "badge-danger"}">
          Chain Integrity: ${blocksData.integrity.valid ? `VERIFIED (${blocksData.integrity.checkedBlocks} blocks)` : esc(blocksData.integrity.error)}
        </span>
      </div>

      <div class="grid-4" style="margin-bottom:20px;">
        <div class="kpi-box"><div class="kv-label">Consensus Protocol</div><div class="kpi-num" style="font-size:17px;">${esc(blocksData.orderingProtocol)}</div></div>
        <div class="kpi-box"><div class="kv-label">Committed Blocks</div><div class="kpi-num">${esc(blocksData.totalBlocks)}</div></div>
        <div class="kpi-box"><div class="kv-label">CouchDB ULPIN Assets</div><div class="kpi-num">${esc(blocksData.worldStateCount)}</div></div>
        <div class="kpi-box"><div class="kv-label">Endorsement Policy</div><div class="kpi-num mono" style="font-size:12px;">${esc(blocksData.endorsementPolicy)}</div></div>
      </div>

      <div class="grid-2" style="margin-bottom:20px;">
        <div class="card">
          <h2 class="card-title">4-Layer Architecture &amp; 5 Conceptual Classes (Figures 1 &amp; 6)</h2>
          <div class="kv-list">
            <div class="kv-item"><div class="kv-label">Layer 1 · Web Interface</div><div class="kv-value">Role-based SPA (Citizen, Registrar, Revenue, Auditor) + Web Crypto SHA-256</div></div>
            <div class="kv-item"><div class="kv-label">Layer 2 · Application Logic</div><div class="kv-value">Transfer Orchestrator, HS256 JWT + X.509 MSP Gateway, RBAC Enforcement</div></div>
            <div class="kv-item"><div class="kv-label">Layer 3 · Off-Chain Encrypted Vault</div><div class="kv-value">Authenticated encrypted PDF storage + IPFS content-addressed URIs + SHA-256</div></div>
            <div class="kv-item"><div class="kv-label">Layer 4 · Permissioned Blockchain</div><div class="kv-value">Hyperledger Fabric Chaincode + Raft Ordering + CouchDB World State</div></div>
            <div class="kv-item"><div class="kv-label">Conceptual Classes</div><div class="kv-value mono">User · LandParcel · LandTransaction · Document · SmartContract</div></div>
          </div>
        </div>

        <div class="card">
          <h2 class="card-title">Live 6-Table ER Relational Schema (Figure 5)</h2>
          <div class="table-wrap">
            <table>
              <thead><tr><th>ER Entity Table</th><th>Live Rows</th><th>Primary Key &amp; Role</th></tr></thead>
              <tbody>
                ${[
                  ["LAND_PARCEL", "parcel_id (PK) · ULPIN, survey_no, district, area"],
                  ["PERSON", "person_id (PK) · name, identity_ref, identity_hash, msp_id"],
                  ["OWNERSHIP", "ownership_id (PK) · parcel_id (FK), person_id (FK), valid_from/to"],
                  ["TRANSACTION", "transaction_id (PK) · parcel_id (FK), status, dual signatures"],
                  ["DOCUMENT", "document_id (PK) · transaction_id (FK), storage_uri, content_hash"],
                  ["AUDIT_EVENT", "event_id (PK) · transaction_id (FK), ledger_tx_hash, event_time"],
                ]
                  .map(
                    ([tbl, desc]) => `
                  <tr>
                    <td class="mono"><strong>${tbl}</strong></td>
                    <td><strong>${esc(schemaData.erTables[tbl].count)}</strong></td>
                    <td style="font-size:12px;color:var(--text-secondary);">${esc(desc)}</td>
                  </tr>
                `
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <div class="card">
        <h2 class="card-title">Hash-Linked Raft Block Explorer (${blocksData.blocks.length} blocks, newest first)</h2>
        <div class="table-wrap">
          <table>
            <thead>
              <tr><th>Block #</th><th>Function / ULPIN</th><th>Block Hash &amp; Prev Hash</th><th>Endorsements &amp; Timestamp</th></tr>
            </thead>
            <tbody>
              ${blocksData.blocks
                .map((b) => {
                  const tx = (b.transactions && b.transactions[0]) || {};
                  const ends = (tx.endorsements || []).map((e) => `${e.mspId} (${e.officeCode})`).join(", ");
                  return `
                  <tr>
                    <td><strong>#${esc(b.blockNumber)}</strong></td>
                    <td>
                      <strong>${esc(tx.function || "-")}</strong><br/>
                      <span class="mono">${esc(tx.ulpin || "-")}</span><br/>
                      <span class="mono" style="font-size:11px;color:var(--text-muted);">Tx: ${esc(tx.txId || "-")}</span>
                    </td>
                    <td class="mono" style="font-size:11px;">
                      <div>Hash: ${esc(CryptoUtils.shortHash(b.blockHash, 14, 12))}</div>
                      <div style="color:var(--text-muted);">Prev: ${esc(CryptoUtils.shortHash(b.previousBlockHash, 14, 12))}</div>
                    </td>
                    <td>
                      <div style="font-size:12px;">${esc(ends || "-")}</div>
                      <div style="font-size:11px;color:var(--text-muted);">${esc(fmtDate(b.timestamp))}</div>
                    </td>
                  </tr>`;
                })
                .join("")}
            </tbody>
          </table>
        </div>
      </div>
    `;
  }

  // -------------------------------------------------------------------
  // BONUS SCREEN: Verification & System Testing Matrix (Table 8, Page 31)
  // -------------------------------------------------------------------
  async function renderMatrixView(root) {
    const res = state.matrixResults;
    root.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">Verification &amp; System Testing Matrix (Table 8)</h1>
          <p class="page-subtitle">Run all 8 security, endorsement, duplicate-lock, hash-tamper &amp; provenance test cases live</p>
        </div>
        <button class="btn btn-primary" id="btn-run-matrix">Run All 8 Verification Tests</button>
      </div>

      <div class="card">
        ${
          !res
            ? `<p style="color:var(--text-secondary);">Click <strong>Run All 8 Verification Tests</strong> to execute every scenario from Section 8.5 (Table 8) in an isolated test ledger &amp; database sandbox.</p>`
            : `
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px;">
            <strong>Suite Summary: ${res.passed} / ${res.total} Passed</strong>
            <span class="badge ${res.passed === res.total ? "badge-clear" : "badge-danger"}">${res.passed === res.total ? "ALL CHECKS PASSED" : "FAILURES DETECTED"}</span>
          </div>
          <div class="table-wrap">
            <table>
              <thead>
                <tr><th>#</th><th>Test Category</th><th>Test Scenario</th><th>Observed Result</th><th>Time</th><th>Status</th></tr>
              </thead>
              <tbody>
                ${res.results
                  .map(
                    (r) => `
                  <tr>
                    <td>${esc(r.srNo)}</td>
                    <td><strong>${esc(r.category)}</strong></td>
                    <td>${esc(r.scenario)}<div style="font-size:11px;color:var(--text-muted);margin-top:3px;">Expected: ${esc(r.expected)}</div></td>
                    <td class="mono" style="font-size:11px;">${esc(r.observed)}</td>
                    <td>${esc(r.durationMs)} ms</td>
                    <td>${r.passed ? '<span class="badge badge-clear">PASS</span>' : '<span class="badge badge-danger">FAIL</span>'}</td>
                  </tr>
                `
                  )
                  .join("")}
              </tbody>
            </table>
          </div>`
        }
      </div>
    `;

    document.getElementById("btn-run-matrix").addEventListener("click", async () => {
      const btn = document.getElementById("btn-run-matrix");
      btn.disabled = true;
      btn.textContent = "Running 8 Verification Scenarios...";
      try {
        state.matrixResults = await ApiClient.runVerificationMatrix();
        toast(`Verification Matrix complete: ${state.matrixResults.passed}/${state.matrixResults.total} passed`, "success");
        renderMatrixView(root);
      } catch (err) {
        toast(err.message, "error");
        btn.disabled = false;
        btn.textContent = "Run All 8 Verification Tests";
      }
    });
  }

  // Boot
  document.getElementById("brand-home").addEventListener("click", () => {
    navigate(state.user ? (state.user.role === "Citizen" ? "citizen-dashboard" : "parcels") : "login");
  });

  if (state.user) {
    state.wizard.sellerRef = state.user.identityRef;
    if (state.user.role === "Registrar" || state.user.role === "Revenue") {
      navigate("review-queue");
    } else if (state.user.role === "Auditor") {
      navigate("parcels");
    } else {
      navigate("citizen-dashboard");
    }
  } else {
    navigate("login");
  }
})();
