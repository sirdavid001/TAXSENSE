const CONNECTION_STORAGE_KEY = "taxsense.ui.connection.v1";
const RECENT_ACTIVITY_STORAGE_KEY = "taxsense.ui.recents.v1";
const POLL_INTERVAL_MS = 2000;
const MAX_RECENTS = 8;

const SOURCE_FORMATS = ["AUTO", "CSV", "PDF"];
const TAXPAYER_TYPES = ["COMPANY", "INDIVIDUAL"];
const UPLOAD_STATUSES = ["queued", "processing", "completed", "completed_with_errors", "failed"];
const JOB_STATUSES = ["queued", "running", "completed", "completed_with_errors", "failed"];
const RESIDENCY_STATUSES = ["RESIDENT", "NON_RESIDENT"];
const REPORT_STATUSES = ["complete", "incomplete", "failed"];
const CLASSIFICATION_LABELS = [
  "INCOME",
  "BUSINESS_EXPENSE",
  "PERSONAL_EXPENSE",
  "RENT",
  "PROFESSIONAL_FEES",
  "CONSULTANCY",
  "TRANSPORT",
  "UTILITIES",
  "FOOD",
  "ENTERTAINMENT",
  "TRANSFER_INTERNAL",
  "LOAN",
  "OWNER_DRAWING",
  "OWNER_INJECTION",
  "SALARY",
  "CAPITAL_GAIN",
  "INVESTMENT",
  "TAX_PAYMENT",
  "VATABLE_SUPPLY",
  "NON_TAXABLE",
  "UNKNOWN",
];
const CLASSIFICATION_TYPES = ["INCOME", "EXPENSE", "NEUTRAL"];
const TAX_TAGS = [
  "TAXABLE",
  "NON_TAXABLE",
  "WITHHOLDING_TAX",
  "VAT_APPLICABLE",
  "CAPITAL_GAIN",
  "UNKNOWN",
];
const TERMINAL_JOB_STATUSES = new Set(["completed", "completed_with_errors", "failed"]);
const TERMINAL_EXPORT_STATUSES = new Set(["completed", "failed"]);

const state = {
  meta: null,
  connection: loadJson(CONNECTION_STORAGE_KEY, {
    base_url: "",
    auth_mode: "internal_api_key",
    api_key: "",
    bearer_token: "",
    actor_id: "",
    request_prefix: "ops-ui",
  }),
  recents: loadJson(RECENT_ACTIVITY_STORAGE_KEY, {
    uploads: [],
    jobs: [],
    reports: [],
    exports: [],
  }),
  selected: {
    profileId: "",
    reportId: "",
    exportId: "",
    uploadId: "",
    jobId: "",
    transactionId: "",
  },
  pollers: {
    job: null,
    export: null,
  },
};

document.addEventListener("DOMContentLoaded", () => {
  void initApp();
});

async function initApp() {
  populateStaticSelects();
  bindTabs();
  bindConnectionForm();
  bindUploads();
  bindReview();
  bindProfiles();
  bindReports();
  bindSupplemental();
  bindExports();
  bindGlobalActions();
  renderConnectionForm();
  renderRecents();
  renderSelectionSummary();
  try {
    const meta = await fetchUiMeta();
    state.meta = meta;
    applyMeta(meta);
  } catch (error) {
    showToast(`UI metadata could not be loaded: ${error.message}`);
  }
}

function populateStaticSelects() {
  fillSelect("upload-source-format", SOURCE_FORMATS);
  fillSelect("upload-list-status", ["", ...UPLOAD_STATUSES], {
    labels: { "": "All upload statuses" },
  });
  fillSelect("job-list-status", ["", ...JOB_STATUSES], {
    labels: { "": "All job statuses" },
  });
  fillSelect("profile-taxpayer-type", TAXPAYER_TYPES);
  fillSelect("profile-residency-status", RESIDENCY_STATUSES);
  fillSelect("profile-update-residency-status", ["", ...RESIDENCY_STATUSES], {
    labels: { "": "Keep current value" },
  });
  fillSelect("profile-list-taxpayer-type", ["", ...TAXPAYER_TYPES], {
    labels: { "": "All taxpayer types" },
  });
  fillSelect("report-list-status", ["", ...REPORT_STATUSES], {
    labels: { "": "All statuses" },
  });
  fillSelect("review-override-classification-label", CLASSIFICATION_LABELS);
  fillSelect("review-override-type", CLASSIFICATION_TYPES);
  fillSelect("review-override-tax-tag", TAX_TAGS);
}

function bindTabs() {
  document.querySelectorAll(".tab-button").forEach((button) => {
    button.addEventListener("click", () => {
      const tabName = button.dataset.tab;
      setActiveTab(tabName);
    });
  });
}

function bindConnectionForm() {
  const form = byId("connection-form");
  const clearButton = byId("clear-connection-button");
  const healthButton = byId("check-health-button");
  const readyButton = byId("check-ready-button");
  const authMode = byId("connection-auth-mode");

  authMode.addEventListener("change", () => {
    syncAuthModeFields();
  });

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    state.connection = readConnectionForm();
    saveJson(CONNECTION_STORAGE_KEY, state.connection);
    showToast("Connection settings saved locally.");
  });

  clearButton.addEventListener("click", () => {
    state.connection = {
      base_url: state.meta?.default_api_base_url || "",
      auth_mode: "internal_api_key",
      api_key: "",
      bearer_token: "",
      actor_id: "",
      request_prefix: "ops-ui",
    };
    saveJson(CONNECTION_STORAGE_KEY, state.connection);
    renderConnectionForm();
    showToast("Connection settings cleared.");
  });

  healthButton.addEventListener("click", async () => {
    await runQuickCheck("/health", "health-result", "Health");
  });

  readyButton.addEventListener("click", async () => {
    await runQuickCheck("/ready", "ready-result", "Readiness");
  });
}

function bindUploads() {
  byId("upload-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const fileInput = byId("upload-file");
    if (!fileInput.files || !fileInput.files[0]) {
      renderErrorCard("upload-create-result", {
        message: "Choose a statement file before submitting.",
      });
      return;
    }
    const formData = new FormData();
    formData.append("file", fileInput.files[0]);
    formData.append("source_format", byId("upload-source-format").value || "AUTO");
    appendIfValue(formData, "statement_reference", byId("upload-statement-reference").value);
    appendIfValue(formData, "account_hint", byId("upload-account-hint").value);

    await withButton(form.querySelector("button[type='submit']"), async () => {
      const response = await apiRequest("/internal/uploads", {
        method: "POST",
        body: formData,
      });
      rememberRecent("uploads", response.data.upload_id, "upload");
      rememberRecent("jobs", response.data.job_id, "job");
      setSelected("uploadId", response.data.upload_id);
      setSelected("jobId", response.data.job_id);
      byId("upload-lookup-id").value = response.data.upload_id;
      byId("job-lookup-id").value = response.data.job_id;
      renderUploadCreate(response.data);
      await loadUploadDetail(response.data.upload_id);
      startJobPolling(response.data.job_id);
    });
  });

  byId("load-upload-button").addEventListener("click", async () => {
    await loadUploadDetail(byId("upload-lookup-id").value.trim());
  });

  byId("load-transactions-button").addEventListener("click", async () => {
    await loadUploadTransactions(byId("upload-lookup-id").value.trim());
  });

  byId("load-job-button").addEventListener("click", async () => {
    await loadJobDetail(byId("job-lookup-id").value.trim());
  });

  byId("poll-job-button").addEventListener("click", () => {
    startJobPolling(byId("job-lookup-id").value.trim());
  });

  byId("upload-list-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    await loadUploadList();
  });

  byId("job-list-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    await loadJobList();
  });
}

function bindReview() {
  byId("review-filter-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    await loadReviewIssues();
  });

  byId("approve-review-button").addEventListener("click", async () => {
    const transactionId = byId("review-selected-transaction-id").value.trim();
    if (!transactionId) {
      renderErrorCard("review-action-result", { message: "Choose a transaction before approving." });
      return;
    }
    await mutateReview(transactionId, {
      action: "APPROVE_AS_IS",
    });
  });

  byId("review-override-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const transactionId = byId("review-selected-transaction-id").value.trim();
    if (!transactionId) {
      renderErrorCard("review-action-result", { message: "Choose a transaction before overriding." });
      return;
    }
    const payload = {
      action: "OVERRIDE",
      note: byId("review-override-note").value.trim(),
      override: {
        classification_label: byId("review-override-classification-label").value,
        type: byId("review-override-type").value,
        tax_tag: byId("review-override-tax-tag").value,
        vat_flag: byId("review-override-vat-flag").value === "true",
        wht_applicable: byId("review-override-wht-applicable").value === "true",
        why_classified: byId("review-override-why").value.trim(),
      },
    };
    await mutateReview(transactionId, payload);
  });

  byId("load-review-history-button").addEventListener("click", async () => {
    const transactionId = byId("review-history-transaction-id").value.trim();
    if (!transactionId) {
      renderErrorCard("review-history-result", { message: "Enter a transaction ID to load review history." });
      return;
    }
    try {
      const response = await apiRequest(`/internal/transactions/${transactionId}/review-history`, {
        actorRequired: true,
      });
      renderReviewHistory(response.data);
    } catch (error) {
      renderErrorCard("review-history-result", normalizeError(error));
    }
  });
}

function bindProfiles() {
  byId("profile-create-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const payload = {
      display_name: byId("profile-display-name").value.trim(),
      taxpayer_type: byId("profile-taxpayer-type").value,
      residency_status: byId("profile-residency-status").value,
      tin: emptyToNull(byId("profile-tin").value),
      base_currency: byId("profile-base-currency").value.trim() || "NGN",
    };
    await withButton(event.currentTarget.querySelector("button[type='submit']"), async () => {
      const response = await apiRequest("/internal/taxpayer-profiles", {
        method: "POST",
        body: payload,
      });
      setSelected("profileId", response.data.id);
      byId("report-create-profile-id").value = response.data.id;
      byId("profile-update-id").value = response.data.id;
      renderProfileCard("profile-create-result", "Created profile", response.data);
      await loadProfiles();
    });
  });

  byId("profile-update-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const profileId = byId("profile-update-id").value.trim();
    if (!profileId) {
      renderErrorCard("profile-update-result", { message: "Enter a profile ID to update." });
      return;
    }
    const payload = pruneEmpty({
      display_name: byId("profile-update-display-name").value.trim(),
      residency_status: byId("profile-update-residency-status").value,
      tin: byId("profile-update-tin").value.trim(),
      base_currency: byId("profile-update-base-currency").value.trim(),
    });
    await withButton(event.currentTarget.querySelector("button[type='submit']"), async () => {
      const response = await apiRequest(`/internal/taxpayer-profiles/${profileId}`, {
        method: "PATCH",
        body: payload,
      });
      setSelected("profileId", response.data.id);
      renderProfileCard("profile-update-result", "Updated profile", response.data);
      await loadProfiles();
    });
  });

  byId("profile-list-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    await loadProfiles();
  });
}

function bindReports() {
  byId("report-create-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const uploadIds = parseUuidList(byId("report-create-upload-ids").value);
    if (!uploadIds.length) {
      renderErrorCard("report-create-result", { message: "Provide at least one upload ID." });
      return;
    }
    const payload = {
      profile_id: byId("report-create-profile-id").value.trim(),
      tax_year: Number(byId("report-create-tax-year").value),
      upload_ids: uploadIds,
      policy_code: emptyToNull(byId("report-create-policy-code").value),
      supplemental_inputs_json: {},
    };
    await withButton(event.currentTarget.querySelector("button[type='submit']"), async () => {
      const response = await apiRequest("/internal/tax-reports", {
        method: "POST",
        body: payload,
      });
      rememberRecent("reports", response.data.id, "report");
      setCurrentReport(response.data);
      renderReportCard("report-create-result", "Created report", response.data);
      renderReportCard("report-detail-result", "Report detail", response.data);
      await loadReports();
    });
  });

  byId("report-list-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    await loadReports();
  });

  byId("load-report-button").addEventListener("click", async () => {
    await loadReportDetail(byId("report-lookup-id").value.trim());
  });

  byId("recompute-report-button").addEventListener("click", async () => {
    const reportId = byId("report-lookup-id").value.trim();
    if (!reportId) {
      renderErrorCard("report-detail-result", { message: "Enter a report ID before recomputing." });
      return;
    }
    try {
      const response = await apiRequest(`/internal/tax-reports/${reportId}/recompute`, {
        method: "POST",
        body: {
          supplemental_inputs_json: {},
        },
      });
      rememberRecent("reports", response.data.id, "report");
      setCurrentReport(response.data);
      renderReportCard("report-detail-result", "Recomputed report", response.data);
      renderReportCard("report-create-result", "Recomputed report", response.data);
      await loadReports();
    } catch (error) {
      renderErrorCard("report-detail-result", normalizeError(error));
    }
  });
}

function bindSupplemental() {
  byId("load-supplemental-button").addEventListener("click", async () => {
    await loadSupplementalDefinitions(byId("supplemental-report-id").value.trim());
  });

  byId("supplemental-submit-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const reportId = byId("supplemental-report-id").value.trim();
    if (!reportId) {
      renderErrorCard("supplemental-submit-result", { message: "Enter a report ID before submitting." });
      return;
    }
    const payload = {
      currency: byId("supplemental-currency").value.trim(),
    };
    document.querySelectorAll(".supplemental-field-input").forEach((input) => {
      const key = input.dataset.key;
      const clearToggle = document.querySelector(`.supplemental-clear-toggle[data-key="${key}"]`);
      if (clearToggle && clearToggle.checked) {
        payload[key] = null;
        return;
      }
      const value = input.value.trim();
      if (value) {
        payload[key] = value;
      }
    });
    try {
      const response = await apiRequest(`/internal/tax-reports/${reportId}/supplemental-inputs`, {
        method: "POST",
        body: payload,
      });
      rememberRecent("reports", response.data.report.id, "report");
      setCurrentReport(response.data.report);
      renderSupplementalSubmit(response.data);
      renderReportCard("report-detail-result", "Report detail", response.data.report);
      await loadSupplementalDefinitions(response.data.report.id);
      await loadReports();
    } catch (error) {
      renderErrorCard("supplemental-submit-result", normalizeError(error));
    }
  });
}

function bindExports() {
  byId("export-create-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const reportId = byId("export-report-id").value.trim();
    if (!reportId) {
      renderErrorCard("export-create-result", { message: "Enter a report ID before creating an export." });
      return;
    }
    await withButton(event.currentTarget.querySelector("button[type='submit']"), async () => {
      const response = await apiRequest(`/internal/tax-reports/${reportId}/exports`, {
        method: "POST",
        actorRequired: true,
      });
      rememberRecent("exports", response.data.id, "export");
      setSelected("exportId", response.data.id);
      byId("export-id").value = response.data.id;
      renderExportStatus("export-create-result", "Export request", response.data);
      renderExportStatus("export-status-result", "Export status", response.data);
      startExportPolling(response.data.id);
    });
  });

  byId("load-export-button").addEventListener("click", async () => {
    await loadExportStatus(byId("export-id").value.trim());
  });

  byId("poll-export-button").addEventListener("click", () => {
    startExportPolling(byId("export-id").value.trim());
  });

  byId("download-export-button").addEventListener("click", async () => {
    const exportId = byId("export-id").value.trim();
    if (!exportId) {
      renderErrorCard("export-download-result", { message: "Enter an export ID before downloading." });
      return;
    }
    try {
      const response = await apiRequest(`/internal/tax-report-exports/${exportId}/download`, {
        responseType: "blob",
        actorRequired: true,
      });
      const fileName = parseDispositionFilename(response.headers["content-disposition"]) || `${exportId}.zip`;
      const href = URL.createObjectURL(response.data);
      const anchor = document.createElement("a");
      anchor.href = href;
      anchor.download = fileName;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(href);
      renderDownloadResult(fileName, response);
    } catch (error) {
      renderErrorCard("export-download-result", normalizeError(error));
    }
  });
}

function bindGlobalActions() {
  document.addEventListener("click", async (event) => {
    const copyTarget = event.target.closest("[data-copy-value]");
    if (copyTarget) {
      await copyToClipboard(copyTarget.dataset.copyValue);
      return;
    }

    const recentTarget = event.target.closest("[data-recent-kind]");
    if (recentTarget) {
      const kind = recentTarget.dataset.recentKind;
      const id = recentTarget.dataset.recentId;
      handleRecentNavigation(kind, id);
      return;
    }

    const reviewSelect = event.target.closest("[data-review-select]");
    if (reviewSelect) {
      populateSelectedTransaction(reviewSelect.dataset.reviewSelect);
      return;
    }

    const reviewApprove = event.target.closest("[data-review-approve]");
    if (reviewApprove) {
      await mutateReview(reviewApprove.dataset.reviewApprove, { action: "APPROVE_AS_IS" });
      return;
    }

    const profileUse = event.target.closest("[data-profile-use]");
    if (profileUse) {
      applyProfileSelection(profileUse.dataset.profileUse);
      return;
    }

    const reportUse = event.target.closest("[data-report-use]");
    if (reportUse) {
      await loadReportDetail(reportUse.dataset.reportUse);
      setActiveTab("reports");
      return;
    }

    const uploadUse = event.target.closest("[data-upload-use]");
    if (uploadUse) {
      setActiveTab("uploads");
      byId("upload-lookup-id").value = uploadUse.dataset.uploadUse;
      await loadUploadDetail(uploadUse.dataset.uploadUse);
      return;
    }

    const jobUse = event.target.closest("[data-job-use]");
    if (jobUse) {
      setActiveTab("uploads");
      byId("job-lookup-id").value = jobUse.dataset.jobUse;
      await loadJobDetail(jobUse.dataset.jobUse);
      return;
    }

    const retryPoll = event.target.closest("[data-retry-poll]");
    if (retryPoll) {
      const kind = retryPoll.dataset.retryPoll;
      const id = retryPoll.dataset.retryId;
      if (kind === "job") {
        startJobPolling(id);
      } else if (kind === "export") {
        startExportPolling(id);
      }
    }
  });
}

async function fetchUiMeta() {
  const response = await fetch("/ui/meta.json", { headers: { Accept: "application/json" } });
  if (!response.ok) {
    throw new Error(`UI metadata request failed with status ${response.status}`);
  }
  return response.json();
}

function applyMeta(meta) {
  const banner = byId("environment-banner");
  const bannerValue = byId("environment-banner-value");
  const env = (meta.app_env || "unknown").toLowerCase();
  banner.classList.remove(
    "environment-development",
    "environment-staging",
    "environment-production",
    "environment-unknown",
  );
  banner.classList.add(`environment-${["development", "staging", "production"].includes(env) ? env : "unknown"}`);
  bannerValue.textContent = env.toUpperCase();
  if (!state.connection.base_url) {
    state.connection.base_url = meta.default_api_base_url;
    renderConnectionForm();
  }
}

function renderConnectionForm() {
  byId("connection-base-url").value = state.connection.base_url || state.meta?.default_api_base_url || "";
  byId("connection-auth-mode").value = state.connection.auth_mode || "internal_api_key";
  byId("connection-api-key").value = state.connection.api_key || "";
  byId("connection-bearer-token").value = state.connection.bearer_token || "";
  byId("connection-actor-id").value = state.connection.actor_id || "";
  byId("connection-request-prefix").value = state.connection.request_prefix || "ops-ui";
  syncAuthModeFields();
}

function readConnectionForm() {
  return {
    base_url: byId("connection-base-url").value.trim(),
    auth_mode: byId("connection-auth-mode").value || "internal_api_key",
    api_key: byId("connection-api-key").value.trim(),
    bearer_token: byId("connection-bearer-token").value.trim(),
    actor_id: byId("connection-actor-id").value.trim(),
    request_prefix: byId("connection-request-prefix").value.trim() || "ops-ui",
  };
}

function syncAuthModeFields() {
  const authMode = byId("connection-auth-mode").value || "internal_api_key";
  const apiKeyInput = byId("connection-api-key");
  const bearerTokenInput = byId("connection-bearer-token");
  const actorIdInput = byId("connection-actor-id");
  const usingBearer = authMode === "bearer_jwt";
  apiKeyInput.disabled = usingBearer;
  bearerTokenInput.disabled = !usingBearer;
  actorIdInput.placeholder = usingBearer ? "Optional override display only" : "ops-reviewer-1";
}

function setActiveTab(tabName) {
  document.querySelectorAll(".tab-button").forEach((button) => {
    button.classList.toggle("is-active", button.dataset.tab === tabName);
  });
  document.querySelectorAll(".workspace-section").forEach((section) => {
    section.classList.toggle("is-active", section.id === `workspace-${tabName}`);
  });
}

async function runQuickCheck(path, containerId, title) {
  try {
    const response = await apiRequest(path, {
      includeAuth: false,
    });
    renderStatusCard(containerId, title, response.data, "success");
  } catch (error) {
    renderErrorCard(containerId, normalizeError(error), title);
  }
}

async function loadUploadDetail(uploadId) {
  if (!uploadId) {
    renderErrorCard("upload-detail-result", { message: "Enter an upload ID to load upload detail." });
    return;
  }
  try {
    const response = await apiRequest(`/internal/uploads/${uploadId}`);
    setSelected("uploadId", response.data.id);
    byId("upload-lookup-id").value = response.data.id;
    renderUploadDetail(response.data);
  } catch (error) {
    renderErrorCard("upload-detail-result", normalizeError(error));
  }
}

async function loadUploadTransactions(uploadId) {
  if (!uploadId) {
    renderErrorCard("upload-transactions-result", { message: "Enter an upload ID to load transactions." });
    return;
  }
  try {
    const response = await apiRequest(`/internal/uploads/${uploadId}/transactions?limit=100&offset=0`);
    renderTransactions(response.data);
  } catch (error) {
    renderErrorCard("upload-transactions-result", normalizeError(error));
  }
}

async function loadJobDetail(jobId) {
  if (!jobId) {
    renderErrorCard("upload-job-result", { message: "Enter a job ID to load job status." });
    return;
  }
  try {
    const response = await apiRequest(`/internal/jobs/${jobId}`);
    setSelected("jobId", response.data.id);
    byId("job-lookup-id").value = response.data.id;
    renderJobStatus(response.data);
    return response.data;
  } catch (error) {
    renderErrorCard("upload-job-result", normalizeError(error));
    return null;
  }
}

async function loadUploadList() {
  const query = new URLSearchParams();
  appendQuery(query, "status", byId("upload-list-status").value);
  query.set("limit", "20");
  query.set("offset", "0");
  try {
    const response = await apiRequest(`/internal/uploads?${query.toString()}`);
    renderUploadList(response.data);
  } catch (error) {
    renderErrorCard("upload-list-result", normalizeError(error));
  }
}

async function loadJobList() {
  const query = new URLSearchParams();
  appendQuery(query, "status", byId("job-list-status").value);
  appendQuery(query, "upload_id", byId("job-list-upload-id").value);
  query.set("limit", "20");
  query.set("offset", "0");
  try {
    const response = await apiRequest(`/internal/jobs?${query.toString()}`);
    renderJobList(response.data);
  } catch (error) {
    renderErrorCard("job-list-result", normalizeError(error));
  }
}

function startJobPolling(jobId) {
  if (!jobId) {
    renderErrorCard("upload-job-result", { message: "Enter a job ID before polling." });
    return;
  }
  stopPoller("job");
  renderInfoMessage("upload-job-result", `Polling job ${jobId} every 2 seconds.`, "warning");
  const tick = async () => {
    try {
      const job = await loadJobDetail(jobId);
      if (!job) {
        return;
      }
      if (TERMINAL_JOB_STATUSES.has((job.status || "").toLowerCase())) {
        stopPoller("job");
        renderJobStatus(job, "Polling complete");
        await loadUploadDetail(job.upload_id);
      }
    } catch (error) {
      stopPoller("job");
      renderPollingError("upload-job-result", "job", jobId, error);
    }
  };
  state.pollers.job = window.setInterval(() => {
    void tick();
  }, POLL_INTERVAL_MS);
  void tick();
}

async function loadReviewIssues() {
  const query = new URLSearchParams();
  appendQuery(query, "upload_id", byId("review-filter-upload-id").value);
  appendQuery(query, "date_from", byId("review-filter-date-from").value);
  appendQuery(query, "date_to", byId("review-filter-date-to").value);
  try {
    const response = await apiRequest(`/internal/review-issues?${query.toString()}`, {
      actorRequired: true,
    });
    renderReviewIssues(response.data);
  } catch (error) {
    renderErrorCard("review-issues-result", normalizeError(error));
  }
}

function populateSelectedTransaction(transactionId) {
  byId("review-selected-transaction-id").value = transactionId || "";
  byId("review-history-transaction-id").value = transactionId || "";
  setSelected("transactionId", transactionId || "");
  showToast("Selected transaction loaded into review actions.");
}

async function mutateReview(transactionId, payload) {
  try {
    const response = await apiRequest(`/internal/transactions/${transactionId}/review`, {
      method: "POST",
      body: payload,
      actorRequired: true,
    });
    renderReviewMutation(response.data);
    await loadReviewIssues();
    byId("review-history-transaction-id").value = transactionId;
    const history = await apiRequest(`/internal/transactions/${transactionId}/review-history`, {
      actorRequired: true,
    });
    renderReviewHistory(history.data);
  } catch (error) {
    renderErrorCard("review-action-result", normalizeError(error));
  }
}

async function loadProfiles() {
  const type = byId("profile-list-taxpayer-type").value;
  const query = new URLSearchParams();
  appendQuery(query, "taxpayer_type", type);
  query.set("limit", "50");
  query.set("offset", "0");
  try {
    const response = await apiRequest(`/internal/taxpayer-profiles?${query.toString()}`);
    renderProfileList(response.data);
  } catch (error) {
    renderErrorCard("profile-list-result", normalizeError(error));
  }
}

function applyProfileSelection(profileId) {
  setSelected("profileId", profileId);
  byId("profile-update-id").value = profileId;
  byId("report-create-profile-id").value = profileId;
  setActiveTab("profiles");
  showToast("Profile ID copied into update and report forms.");
  renderSelectionSummary();
}

async function loadReports() {
  const query = new URLSearchParams();
  appendQuery(query, "profile_id", byId("report-list-profile-id").value);
  appendQuery(query, "tax_year", byId("report-list-tax-year").value);
  appendQuery(query, "status", byId("report-list-status").value);
  query.set("latest_only", String(byId("report-list-latest-only").checked));
  query.set("limit", "50");
  query.set("offset", "0");
  try {
    const response = await apiRequest(`/internal/tax-reports?${query.toString()}`);
    renderReportList(response.data);
  } catch (error) {
    renderErrorCard("report-list-result", normalizeError(error));
  }
}

async function loadReportDetail(reportId) {
  if (!reportId) {
    renderErrorCard("report-detail-result", { message: "Enter a report ID to load report detail." });
    return;
  }
  try {
    const response = await apiRequest(`/internal/tax-reports/${reportId}`);
    setCurrentReport(response.data);
    renderReportCard("report-detail-result", "Report detail", response.data);
    return response.data;
  } catch (error) {
    renderErrorCard("report-detail-result", normalizeError(error));
    return null;
  }
}

async function loadSupplementalDefinitions(reportId) {
  if (!reportId) {
    renderErrorCard("supplemental-discovery-result", { message: "Enter a report ID to load supplemental inputs." });
    return;
  }
  try {
    const response = await apiRequest(`/internal/tax-reports/${reportId}/supplemental-inputs`);
    setSelected("reportId", response.data.report_id);
    byId("supplemental-report-id").value = response.data.report_id;
    byId("supplemental-currency").value = response.data.expected_currency || "";
    renderSupplementalDiscovery(response.data);
    renderSupplementalFields(response.data);
  } catch (error) {
    renderErrorCard("supplemental-discovery-result", normalizeError(error));
  }
}

async function loadExportStatus(exportId) {
  if (!exportId) {
    renderErrorCard("export-status-result", { message: "Enter an export ID to load export status." });
    return;
  }
  try {
    const response = await apiRequest(`/internal/tax-report-exports/${exportId}`, {
      actorRequired: true,
    });
    setSelected("exportId", response.data.id);
    byId("export-id").value = response.data.id;
    renderExportStatus("export-status-result", "Export status", response.data);
    return response.data;
  } catch (error) {
    renderErrorCard("export-status-result", normalizeError(error));
    return null;
  }
}

function startExportPolling(exportId) {
  if (!exportId) {
    renderErrorCard("export-status-result", { message: "Enter an export ID before polling." });
    return;
  }
  stopPoller("export");
  renderInfoMessage("export-status-result", `Polling export ${exportId} every 2 seconds.`, "warning");
  const tick = async () => {
    try {
      const exportRecord = await loadExportStatus(exportId);
      if (!exportRecord) {
        return;
      }
      if (TERMINAL_EXPORT_STATUSES.has((exportRecord.status || "").toLowerCase())) {
        stopPoller("export");
        renderExportStatus("export-status-result", "Export status", exportRecord, "Polling complete");
      }
    } catch (error) {
      stopPoller("export");
      renderPollingError("export-status-result", "export", exportId, error);
    }
  };
  state.pollers.export = window.setInterval(() => {
    void tick();
  }, POLL_INTERVAL_MS);
  void tick();
}

function stopPoller(kind) {
  if (state.pollers[kind] !== null) {
    window.clearInterval(state.pollers[kind]);
    state.pollers[kind] = null;
  }
}

async function apiRequest(path, options = {}) {
  const {
    method = "GET",
    body = undefined,
    responseType = "json",
    includeAuth = true,
    actorRequired = false,
  } = options;
  const connection = readConnectionForm();
  const baseUrl = normalizeBaseUrl(connection.base_url || state.meta?.default_api_base_url || window.location.origin);
  const requestId = buildRequestId(connection.request_prefix || "ops-ui");
  const headers = new Headers(options.headers || {});
  headers.set("Accept", responseType === "blob" ? "application/zip, application/json" : "application/json");
  headers.set("X-Request-ID", requestId);
  if (includeAuth) {
    if ((connection.auth_mode || "internal_api_key") === "bearer_jwt") {
      if (!connection.bearer_token) {
        throw new ApiRequestError("Bearer token is required for this action.", {
          status: 0,
          payload: { message: "Bearer token is required for this action." },
          requestId,
        });
      }
      headers.set("Authorization", `Bearer ${connection.bearer_token}`);
    } else if (connection.api_key) {
      headers.set("X-Internal-API-Key", connection.api_key);
    } else {
      throw new ApiRequestError("Internal API key is required for this action.", {
        status: 0,
        payload: { message: "Internal API key is required for this action." },
        requestId,
      });
    }
  }
  if (connection.actor_id) {
    headers.set("X-Actor-ID", connection.actor_id);
  }
  if (actorRequired && (connection.auth_mode || "internal_api_key") !== "bearer_jwt" && !connection.actor_id) {
    throw new ApiRequestError("Actor ID is required for this action.", {
      status: 0,
      payload: { message: "Actor ID is required for this action." },
      requestId,
    });
  }

  const fetchOptions = { method, headers };
  if (body instanceof FormData) {
    fetchOptions.body = body;
  } else if (body !== undefined) {
    headers.set("Content-Type", "application/json");
    fetchOptions.body = JSON.stringify(body);
  }

  const response = await fetch(`${baseUrl}${path}`, fetchOptions);
  const headerMap = Object.fromEntries(response.headers.entries());
  const contentType = response.headers.get("content-type") || "";
  if (responseType === "blob") {
    const blob = await response.blob();
    if (!response.ok) {
      const rawBody = await blob.text();
      throw buildApiError(response, rawBody, requestId, headerMap);
    }
    return {
      data: blob,
      headers: headerMap,
      requestId,
      status: response.status,
      rawBody: null,
    };
  }

  const rawBody = await response.text();
  const data = parsePayload(rawBody, contentType);
  if (!response.ok) {
    throw buildApiError(response, rawBody, requestId, headerMap, data);
  }
  return {
    data,
    headers: headerMap,
    requestId,
    status: response.status,
    rawBody,
  };
}

class ApiRequestError extends Error {
  constructor(message, details) {
    super(message);
    this.name = "ApiRequestError";
    this.status = details.status;
    this.payload = details.payload || null;
    this.rawBody = details.rawBody || null;
    this.headers = details.headers || {};
    this.requestId = details.requestId || null;
  }
}

function buildApiError(response, rawBody, requestId, headers, parsedPayload = null) {
  const payload = parsedPayload ?? parsePayload(rawBody, response.headers.get("content-type") || "");
  const message =
    payload?.message ||
    payload?.error ||
    payload?.detail ||
    `Request failed with status ${response.status}`;
  return new ApiRequestError(message, {
    status: response.status,
    payload,
    rawBody,
    headers,
    requestId,
  });
}

function parsePayload(rawBody, contentType) {
  if (!rawBody) {
    return null;
  }
  if (contentType.includes("application/json")) {
    try {
      return JSON.parse(rawBody);
    } catch (_error) {
      return rawBody;
    }
  }
  try {
    return JSON.parse(rawBody);
  } catch (_error) {
    return rawBody;
  }
}

function normalizeError(error) {
  if (error instanceof ApiRequestError) {
    return {
      title: `Request failed (${error.status || "client"})`,
      message: error.message,
      status: error.status,
      rawData: error.payload ?? error.rawBody,
      rawBody: error.rawBody,
      requestId: error.requestId,
    };
  }
  return {
    title: "Unexpected error",
    message: error?.message || "Something went wrong.",
    rawData: null,
    rawBody: null,
    requestId: null,
  };
}

function renderUploadCreate(data) {
  renderResultCard("upload-create-result", {
    title: "Upload accepted",
    badge: renderBadge(data.status, data.status),
    metadata: [
      idMeta("Upload ID", data.upload_id),
      idMeta("Job ID", data.job_id),
      { label: "Source format", value: data.source_format },
      { label: "Duplicate check", value: data.is_possible_duplicate ? "Possible duplicate" : "New upload" },
    ],
    body: `<p class="helper-text">The upload is stored and the ingestion job has been queued.</p>`,
    rawData: data,
  });
}

function renderUploadDetail(data) {
  renderResultCard("upload-detail-result", {
    title: data.file_name,
    badge: renderBadge(data.status, data.status),
    metadata: [
      idMeta("Upload ID", data.id),
      { label: "Rows", value: `${data.classified_rows}/${data.total_rows} classified` },
      { label: "Review required", value: String(data.review_required_rows_count) },
      { label: "Warnings", value: String(data.warning_count) },
    ],
    body: `<p class="helper-text">Statement reference: ${escapeHtml(data.statement_reference || "Not set")}<br />Account hint: ${escapeHtml(data.account_hint || "Not set")}</p>`,
    rawData: data,
  });
}

function renderJobStatus(data, note = "") {
  const lastChecked = new Date().toLocaleTimeString();
  renderResultCard("upload-job-result", {
    title: "Ingestion job",
    badge: renderBadge(data.status, data.status),
    metadata: [
      idMeta("Job ID", data.id),
      idMeta("Upload ID", data.upload_id),
      { label: "Processed rows", value: `${data.processed_rows}/${data.total_rows}` },
      { label: "Last checked", value: lastChecked },
    ],
    body: `
      <p class="helper-text">Current step: ${escapeHtml(data.current_step || "Not reported yet")}</p>
      ${note ? `<p class="status-note success">${escapeHtml(note)}</p>` : ""}
    `,
    rawData: data,
  });
}

function renderTransactions(data) {
  const rows = (data.items || [])
    .slice(0, 30)
    .map((item) => {
      const classification = item.classification?.classification_label || "Unclassified";
      return `
        <tr>
          <td>${escapeHtml(item.transaction_date)}</td>
          <td>${escapeHtml(item.description_masked)}</td>
          <td>${escapeHtml(item.amount)}</td>
          <td>${escapeHtml(classification)}</td>
          <td>${item.review_required ? renderBadge("review required", "warning") : renderBadge("clear", "ok")}</td>
        </tr>
      `;
    })
    .join("");
  const table = rows
    ? `
      <table class="data-table">
        <thead>
          <tr><th>Date</th><th>Description</th><th>Amount</th><th>Classification</th><th>Review</th></tr>
        </thead>
        <tbody>${rows}</tbody>
      </table>
    `
    : `<p class="helper-text">No transactions returned.</p>`;
  renderResultCard("upload-transactions-result", {
    title: "Upload transactions",
    metadata: [
      { label: "Returned rows", value: String((data.items || []).length) },
      { label: "Limit", value: String(data.limit) },
      { label: "Offset", value: String(data.offset) },
    ],
    body: table,
    rawData: data,
  });
}

function renderUploadList(data) {
  const rows = (data.items || [])
    .map(
      (item) => `
        <tr>
          <td>${escapeHtml(item.file_name)}</td>
          <td>${renderBadge(item.status, item.status)}</td>
          <td>${escapeHtml(item.source_format)}</td>
          <td>${escapeHtml(item.created_at)}</td>
          <td class="action-cluster">
            <button type="button" class="copy-button" data-upload-use="${escapeHtml(item.id)}">Open</button>
            <button type="button" class="copy-button" data-copy-value="${escapeHtml(item.id)}">Copy ID</button>
          </td>
        </tr>
      `,
    )
    .join("");
  renderResultCard("upload-list-result", {
    title: "Uploads",
    metadata: [{ label: "Count", value: String((data.items || []).length) }],
    body: rows
      ? `<table class="data-table"><thead><tr><th>File</th><th>Status</th><th>Format</th><th>Created</th><th>Actions</th></tr></thead><tbody>${rows}</tbody></table>`
      : `<p class="helper-text">No uploads matched the current filter.</p>`,
    rawData: data,
  });
}

function renderJobList(data) {
  const rows = (data.items || [])
    .map(
      (item) => `
        <tr>
          <td>${renderBadge(item.status, item.status)}</td>
          <td>${escapeHtml(item.current_step || "Not reported")}</td>
          <td>${escapeHtml(item.created_at)}</td>
          <td class="action-cluster">
            <button type="button" class="copy-button" data-job-use="${escapeHtml(item.id)}">Open</button>
            <button type="button" class="copy-button" data-copy-value="${escapeHtml(item.id)}">Copy ID</button>
          </td>
        </tr>
      `,
    )
    .join("");
  renderResultCard("job-list-result", {
    title: "Jobs",
    metadata: [{ label: "Count", value: String((data.items || []).length) }],
    body: rows
      ? `<table class="data-table"><thead><tr><th>Status</th><th>Step</th><th>Created</th><th>Actions</th></tr></thead><tbody>${rows}</tbody></table>`
      : `<p class="helper-text">No jobs matched the current filter.</p>`,
    rawData: data,
  });
}

function renderReviewIssues(data) {
  const rows = (data.items || [])
    .map((item) => {
      const classification = item.classification?.classification_label || "Unknown";
      return `
        <tr>
          <td>${escapeHtml(item.transaction_date)}</td>
          <td>${escapeHtml(item.description_masked)}</td>
          <td>${escapeHtml(item.amount)} ${escapeHtml(item.currency)}</td>
          <td>${escapeHtml(classification)}</td>
          <td class="action-cluster">
            <button type="button" class="copy-button" data-review-select="${escapeHtml(item.transaction_id)}">Select</button>
            <button type="button" class="copy-button" data-review-approve="${escapeHtml(item.transaction_id)}">Approve</button>
          </td>
        </tr>
      `;
    })
    .join("");
  renderResultCard("review-issues-result", {
    title: "Review issues",
    metadata: [
      { label: "Count", value: String((data.items || []).length) },
      { label: "Limit", value: String(data.limit) },
      { label: "Offset", value: String(data.offset) },
    ],
    body: rows
      ? `<table class="data-table"><thead><tr><th>Date</th><th>Description</th><th>Amount</th><th>Classification</th><th>Actions</th></tr></thead><tbody>${rows}</tbody></table>`
      : `<p class="helper-text">No review issues matched the current filter.</p>`,
    rawData: data,
  });
}

function renderReviewMutation(data) {
  const item = data.item;
  renderResultCard("review-action-result", {
    title: "Review applied",
    badge: data.idempotent ? renderBadge("idempotent", "ok") : renderBadge(item.action, "complete"),
    metadata: [
      idMeta("Transaction ID", item.transaction_id),
      idMeta("Upload ID", item.upload_id),
      { label: "Action", value: item.action },
      { label: "Classification", value: item.classification.classification_label },
    ],
    body: `<p class="helper-text">The selected transaction has been updated and downstream stale reports were handled by the backend.</p>`,
    rawData: data,
  });
}

function renderReviewHistory(data) {
  const rows = (data.items || [])
    .map(
      (item) => `
        <tr>
          <td>${escapeHtml(item.created_at)}</td>
          <td>${escapeHtml(item.action)}</td>
          <td>${escapeHtml(item.actor_id)}</td>
          <td>${escapeHtml(item.resulting_classification.classification_label)}</td>
          <td>${escapeHtml(item.note || "")}</td>
        </tr>
      `,
    )
    .join("");
  renderResultCard("review-history-result", {
    title: "Review history",
    metadata: [idMeta("Transaction ID", data.transaction_id), { label: "Events", value: String((data.items || []).length) }],
    body: rows
      ? `<table class="data-table"><thead><tr><th>Created</th><th>Action</th><th>Actor</th><th>Classification</th><th>Note</th></tr></thead><tbody>${rows}</tbody></table>`
      : `<p class="helper-text">No review history found for this transaction.</p>`,
    rawData: data,
  });
}

function renderProfileCard(containerId, title, data) {
  renderResultCard(containerId, {
    title,
    metadata: [
      idMeta("Profile ID", data.id),
      { label: "Display name", value: data.display_name },
      { label: "Type", value: data.taxpayer_type },
      { label: "Base currency", value: data.base_currency },
    ],
    body: `<p class="helper-text">Residency: ${escapeHtml(data.residency_status)}<br />TIN: ${escapeHtml(data.tin || "Not set")}</p>`,
    rawData: data,
  });
}

function renderProfileList(data) {
  const rows = (data.items || [])
    .map(
      (item) => `
        <tr>
          <td>${escapeHtml(item.display_name)}</td>
          <td>${escapeHtml(item.taxpayer_type)}</td>
          <td>${escapeHtml(item.base_currency)}</td>
          <td class="action-cluster">
            <button type="button" class="copy-button" data-profile-use="${escapeHtml(item.id)}">Use</button>
            <button type="button" class="copy-button" data-copy-value="${escapeHtml(item.id)}">Copy ID</button>
          </td>
        </tr>
      `,
    )
    .join("");
  renderResultCard("profile-list-result", {
    title: "Taxpayer profiles",
    metadata: [{ label: "Count", value: String((data.items || []).length) }],
    body: rows
      ? `<table class="data-table"><thead><tr><th>Display name</th><th>Type</th><th>Currency</th><th>Actions</th></tr></thead><tbody>${rows}</tbody></table>`
      : `<p class="helper-text">No profiles found.</p>`,
    rawData: data,
  });
}

function renderReportCard(containerId, title, data) {
  const missingInputs = (data.missing_inputs || []).map((item) => `<span class="pill">${escapeHtml(item.code)}</span>`).join("");
  renderResultCard(containerId, {
    title,
    badge: renderBadge(data.status, data.is_stale ? "stale" : data.status),
    metadata: [
      idMeta("Report ID", data.id),
      idMeta("Profile ID", data.profile_id),
      { label: "Tax year", value: String(data.tax_year) },
      { label: "Total tax payable", value: displayValue(data.total_tax_payable) },
    ],
    body: `
      <div class="badge-list">
        ${data.is_latest ? renderBadge("latest", "ready") : renderBadge("historical", "warning")}
        ${data.is_stale ? renderBadge(data.stale_reason || "stale", "stale") : ""}
      </div>
      <div class="result-metadata">
        ${metadataMarkup([
          { label: "Total income", value: displayValue(data.total_income) },
          { label: "Allowable expenses", value: displayValue(data.allowable_expenses) },
          { label: "VAT payable", value: displayValue(data.vat_payable) },
          { label: "WHT credit", value: displayValue(data.wht_credit) },
        ])}
      </div>
      <div>
        <p class="helper-text">Upload IDs</p>
        <div class="pill-list">${(data.upload_ids || []).map((value) => `<span class="pill">${escapeHtml(value)}</span>`).join("") || "<span class='pill'>No uploads</span>"}</div>
      </div>
      <div>
        <p class="helper-text">Missing inputs</p>
        <div class="pill-list">${missingInputs || "<span class='pill'>None</span>"}</div>
      </div>
      <div class="text-block">${escapeHtml(data.explanation_markdown || "No explanation returned.")}</div>
    `,
    rawData: data,
  });
}

function renderReportList(data) {
  const rows = (data.items || [])
    .map(
      (item) => `
        <tr>
          <td>${escapeHtml(item.profile_display_name)}</td>
          <td>${escapeHtml(item.tax_year)}</td>
          <td>${renderBadge(item.status, item.is_stale ? "stale" : item.status)}</td>
          <td>${displayValue(item.total_tax_payable)}</td>
          <td class="action-cluster">
            <button type="button" class="copy-button" data-report-use="${escapeHtml(item.id)}">Open</button>
            <button type="button" class="copy-button" data-copy-value="${escapeHtml(item.id)}">Copy ID</button>
          </td>
        </tr>
      `,
    )
    .join("");
  renderResultCard("report-list-result", {
    title: "Tax reports",
    metadata: [{ label: "Count", value: String((data.items || []).length) }],
    body: rows
      ? `<table class="data-table"><thead><tr><th>Profile</th><th>Year</th><th>Status</th><th>Total tax</th><th>Actions</th></tr></thead><tbody>${rows}</tbody></table>`
      : `<p class="helper-text">No reports matched the current filters.</p>`,
    rawData: data,
  });
}

function renderSupplementalDiscovery(data) {
  const inputRows = (data.inputs || [])
    .map(
      (item) => `
        <tr>
          <td>${escapeHtml(item.label)}</td>
          <td>${item.applicable ? renderBadge("applicable", "ok") : renderBadge("not applicable", "warning")}</td>
          <td>${item.required ? renderBadge("required", "warning") : renderBadge("optional", "ok")}</td>
          <td>${escapeHtml(item.current_value || "")}</td>
        </tr>
      `,
    )
    .join("");
  renderResultCard("supplemental-discovery-result", {
    title: "Supplemental input discovery",
    badge: data.submission_allowed ? renderBadge("submission allowed", "ok") : renderBadge("blocked", "failed"),
    metadata: [
      idMeta("Report ID", data.report_id),
      idMeta("Latest report ID", data.latest_report_id),
      { label: "Expected currency", value: data.expected_currency },
      { label: "Blocking codes", value: (data.blocking_missing_input_codes || []).join(", ") || "None" },
    ],
    body: inputRows
      ? `<table class="data-table"><thead><tr><th>Input</th><th>Applicable</th><th>Required</th><th>Current value</th></tr></thead><tbody>${inputRows}</tbody></table>`
      : `<p class="helper-text">No supplemental input definitions returned.</p>`,
    rawData: data,
  });
}

function renderSupplementalFields(data) {
  const container = byId("supplemental-input-fields");
  const items = (data.inputs || []).map((item) => {
    const resolverCodes = item.resolver_missing_input_codes?.join(", ") || "No direct resolver codes";
    return `
      <div class="dynamic-field">
        <header>
          <div>
            <div class="dynamic-field-title">${escapeHtml(item.label)}</div>
            <div class="dynamic-field-helper">${escapeHtml(resolverCodes)}</div>
          </div>
          <div class="badge-list">
            ${item.applicable ? renderBadge("applicable", "ok") : renderBadge("not applicable", "warning")}
            ${item.required ? renderBadge("required", "warning") : renderBadge("optional", "ok")}
          </div>
        </header>
        <label>
          <span>Value</span>
          <input class="supplemental-field-input" data-key="${escapeHtml(item.key)}" type="text" value="${escapeHtml(item.current_value || "")}" />
        </label>
        <label class="checkbox-row">
          <input class="supplemental-clear-toggle" data-key="${escapeHtml(item.key)}" type="checkbox" />
          <span>Clear existing value</span>
        </label>
      </div>
    `;
  });
  container.innerHTML = items.join("") || `<p class="helper-text">No supplemental inputs available for this report.</p>`;
}

function renderSupplementalSubmit(data) {
  renderResultCard("supplemental-submit-result", {
    title: "Supplemental inputs submitted",
    badge: data.idempotent ? renderBadge("idempotent", "ok") : renderBadge("new snapshot", "complete"),
    metadata: [
      idMeta("Report ID", data.report.id),
      { label: "Status", value: data.report.status },
      { label: "Currency", value: data.report.profile_base_currency },
      { label: "Total tax payable", value: displayValue(data.report.total_tax_payable) },
    ],
    body: `<p class="helper-text">${data.idempotent ? "No new report snapshot was created because the effective supplemental inputs were unchanged." : "A new latest report snapshot was created immediately through the existing recompute path."}</p>`,
    rawData: data,
  });
}

function renderExportStatus(containerId, title, data, note = "") {
  renderResultCard(containerId, {
    title,
    badge: renderBadge(data.status, data.status),
    metadata: [
      idMeta("Export ID", data.id),
      idMeta("Report ID", data.report_id),
      { label: "Version", value: data.export_version },
      { label: "Bundle size", value: data.bundle_size_bytes ? `${data.bundle_size_bytes} bytes` : "Pending" },
    ],
    body: `
      <p class="helper-text">Filename: ${escapeHtml(data.bundle_filename || "Pending")}<br />SHA-256: ${escapeHtml(data.bundle_sha256 || "Pending")}</p>
      ${note ? `<p class="status-note success">${escapeHtml(note)}</p>` : ""}
      ${data.error_message ? `<p class="status-note error">${escapeHtml(data.error_message)}</p>` : ""}
    `,
    rawData: data,
  });
}

function renderDownloadResult(fileName, response) {
  const metadata = {
    file_name: fileName,
    content_length: response.headers["content-length"] || "Missing",
    etag: response.headers.etag || "Missing",
    size_bytes: response.data.size,
  };
  renderResultCard("export-download-result", {
    title: "Export download",
    badge: renderBadge("downloaded", "ok"),
    metadata: [
      { label: "File name", value: fileName },
      { label: "Content-Length", value: metadata.content_length },
      { label: "ETag", value: metadata.etag },
      { label: "Blob size", value: `${metadata.size_bytes} bytes` },
    ],
    body: `<p class="helper-text">The export bundle was downloaded successfully and the response headers are shown above for operator verification.</p>`,
    rawData: metadata,
  });
}

function renderStatusCard(containerId, title, data, tone = "success") {
  renderResultCard(containerId, {
    title,
    badge: renderBadge(data.status || "ok", data.status || tone),
    metadata: Object.entries(data.checks || {}).map(([key, value]) => ({
      label: key,
      value: value.status + (value.error ? ` (${value.error.code})` : ""),
    })),
    body: `<p class="helper-text">Request completed successfully.</p>`,
    rawData: data,
  });
}

function renderInfoMessage(containerId, message, tone = "warning") {
  renderResultCard(containerId, {
    title: "Polling status",
    badge: renderBadge("in progress", tone),
    metadata: [{ label: "Last updated", value: new Date().toLocaleTimeString() }],
    body: `<p class="status-note ${tone}">${escapeHtml(message)}</p>`,
    rawData: { message },
  });
}

function renderPollingError(containerId, kind, id, error) {
  const normalized = normalizeError(error);
  renderResultCard(containerId, {
    title: normalized.title || "Polling stopped",
    badge: renderBadge("retry available", "failed"),
    metadata: [
      { label: "Request ID", value: normalized.requestId || "Unavailable" },
      { label: "Status", value: normalized.status || "Unavailable" },
    ],
    body: `
      <p class="status-note error">${escapeHtml(normalized.message)}</p>
      <div class="button-row">
        <button type="button" class="button button-secondary" data-retry-poll="${escapeHtml(kind)}" data-retry-id="${escapeHtml(id)}">Retry now</button>
      </div>
    `,
    rawData: normalized.rawData || normalized.rawBody,
  });
}

function renderErrorCard(containerId, error, title = null) {
  renderResultCard(containerId, {
    title: title || error.title || "Request failed",
    badge: renderBadge(String(error.status || "error"), "failed"),
    metadata: error.requestId ? [{ label: "Request ID", value: error.requestId }] : [],
    body: `<p class="status-note error">${escapeHtml(error.message || "Something went wrong.")}</p>`,
    rawData: error.rawData || error.rawBody || error,
  });
}

function renderResultCard(containerId, config) {
  const container = byId(containerId);
  const metadata = config.metadata?.length ? `<div class="result-metadata">${metadataMarkup(config.metadata)}</div>` : "";
  container.innerHTML = `
    <article class="result-card">
      <header class="result-card-header">
        <div>
          <div class="result-card-title">${escapeHtml(config.title)}</div>
        </div>
        ${config.badge || ""}
      </header>
      <div class="result-body">
        ${metadata}
        ${config.body || ""}
      </div>
    </article>
    <details class="json-debug-toggle">
      <summary>Show JSON</summary>
      <pre>${escapeHtml(formatJson(config.rawData))}</pre>
    </details>
  `;
}

function metadataMarkup(items) {
  return items
    .map((item) => {
      const label = escapeHtml(item.label);
      const value = item.copyValue
        ? `<span>${escapeHtml(String(item.value))}</span> <button type="button" class="copy-button" data-copy-value="${escapeHtml(item.copyValue)}">Copy</button>`
        : `<span>${escapeHtml(String(item.value))}</span>`;
      return `
        <div class="metadata-item">
          <span class="metadata-label">${label}</span>
          <div class="metadata-value">${value}</div>
        </div>
      `;
    })
    .join("");
}

function idMeta(label, value) {
  return {
    label,
    value,
    copyValue: value,
  };
}

function renderBadge(label, tone) {
  const toneClass = badgeToneClass(tone);
  return `<span class="badge ${toneClass}">${escapeHtml(String(label).toUpperCase())}</span>`;
}

function badgeToneClass(value) {
  const normalized = String(value || "").toLowerCase();
  if (["ok", "complete", "completed", "ready", "success", "idempotent", "downloaded"].includes(normalized)) {
    return "badge-ok";
  }
  if (["warning", "warn", "running", "processing", "queued", "incomplete"].includes(normalized)) {
    return "badge-warn";
  }
  if (["failed", "error", "not_ready", "stale"].includes(normalized)) {
    return "badge-error";
  }
  return "badge-ready";
}

function rememberRecent(kind, id, label) {
  const collection = Array.isArray(state.recents[kind]) ? state.recents[kind] : [];
  const next = [
    { id, label, saved_at: new Date().toISOString() },
    ...collection.filter((item) => item.id !== id),
  ].slice(0, MAX_RECENTS);
  state.recents[kind] = next;
  saveJson(RECENT_ACTIVITY_STORAGE_KEY, state.recents);
  renderRecents();
}

function renderRecents() {
  renderRecentList("recent-uploads", state.recents.uploads, "uploads");
  renderRecentList("recent-jobs", state.recents.jobs, "jobs");
  renderRecentList("recent-reports", state.recents.reports, "reports");
  renderRecentList("recent-exports", state.recents.exports, "exports");
}

function renderRecentList(containerId, items, kind) {
  const container = byId(containerId);
  if (!items || !items.length) {
    container.innerHTML = `<div class="empty-recent">Nothing saved yet.</div>`;
    return;
  }
  container.innerHTML = items
    .map(
      (item) => `
        <button type="button" class="recent-button" data-recent-kind="${escapeHtml(kind)}" data-recent-id="${escapeHtml(item.id)}">
          <span>${escapeHtml(item.label || kind.slice(0, -1))}</span>
          <small>${escapeHtml(item.id)}</small>
        </button>
      `,
    )
    .join("");
}

function handleRecentNavigation(kind, id) {
  if (kind === "uploads") {
    setActiveTab("uploads");
    byId("upload-lookup-id").value = id;
    void loadUploadDetail(id);
  } else if (kind === "jobs") {
    setActiveTab("uploads");
    byId("job-lookup-id").value = id;
    void loadJobDetail(id);
  } else if (kind === "reports") {
    setActiveTab("reports");
    byId("report-lookup-id").value = id;
    void loadReportDetail(id);
  } else if (kind === "exports") {
    setActiveTab("exports");
    byId("export-id").value = id;
    void loadExportStatus(id);
  }
}

function setCurrentReport(report) {
  setSelected("reportId", report.id);
  setSelected("profileId", report.profile_id);
  byId("report-lookup-id").value = report.id;
  byId("supplemental-report-id").value = report.id;
  byId("export-report-id").value = report.id;
  byId("report-create-profile-id").value = report.profile_id;
  renderSelectionSummary();
}

function setSelected(key, value) {
  state.selected[key] = value || "";
  renderSelectionSummary();
}

function renderSelectionSummary() {
  byId("selection-summary").innerHTML = [
    state.selected.profileId
      ? `<span class="selection-chip">PROFILE ${escapeHtml(shortId(state.selected.profileId))}</span>`
      : `<span class="selection-chip">No profile selected</span>`,
    state.selected.reportId
      ? `<span class="selection-chip">REPORT ${escapeHtml(shortId(state.selected.reportId))}</span>`
      : `<span class="selection-chip">No report selected</span>`,
    state.selected.exportId
      ? `<span class="selection-chip">EXPORT ${escapeHtml(shortId(state.selected.exportId))}</span>`
      : `<span class="selection-chip">No export selected</span>`,
  ].join("");
}

function appendIfValue(formData, key, value) {
  if (value && value.trim()) {
    formData.append(key, value.trim());
  }
}

function appendQuery(query, key, value) {
  if (value && value.trim()) {
    query.set(key, value.trim());
  }
}

function parseUuidList(value) {
  return value
    .split(/[\n,]+/)
    .map((item) => item.trim())
    .filter(Boolean);
}

function pruneEmpty(payload) {
  const next = {};
  for (const [key, value] of Object.entries(payload)) {
    if (value !== undefined && value !== null && String(value).trim() !== "") {
      next[key] = value;
    }
  }
  return next;
}

function emptyToNull(value) {
  const trimmed = value?.trim();
  return trimmed ? trimmed : null;
}

function normalizeBaseUrl(value) {
  return value.replace(/\/+$/, "");
}

function buildRequestId(prefix) {
  const cleanPrefix = prefix.replace(/\s+/g, "-").replace(/[^a-zA-Z0-9_-]/g, "") || "ops-ui";
  const timestamp = new Date().toISOString().replace(/[-:.TZ]/g, "").slice(0, 14);
  const suffix = typeof crypto !== "undefined" && crypto.randomUUID
    ? crypto.randomUUID().slice(0, 8)
    : Math.random().toString(16).slice(2, 10);
  return `${cleanPrefix}-${timestamp}-${suffix}`;
}

async function withButton(button, task) {
  const original = button.textContent;
  button.disabled = true;
  button.textContent = "Working...";
  try {
    await task();
  } finally {
    button.disabled = false;
    button.textContent = original;
  }
}

function fillSelect(selectId, values, options = {}) {
  const select = byId(selectId);
  const labels = options.labels || {};
  select.innerHTML = values
    .map((value) => `<option value="${escapeHtml(value)}">${escapeHtml(labels[value] || value || "Select")}</option>`)
    .join("");
}

function parseDispositionFilename(headerValue) {
  if (!headerValue) {
    return null;
  }
  const match = /filename=\"?([^\";]+)\"?/i.exec(headerValue);
  return match ? match[1] : null;
}

function displayValue(value) {
  if (value === null || value === undefined || value === "") {
    return "Not available";
  }
  return String(value);
}

function formatJson(data) {
  if (data === null || data === undefined) {
    return "Waiting for data.";
  }
  if (typeof data === "string") {
    return data;
  }
  return JSON.stringify(data, null, 2);
}

function byId(id) {
  return document.getElementById(id);
}

function shortId(value) {
  return String(value).slice(0, 8);
}

function loadJson(key, fallback) {
  try {
    const value = window.localStorage.getItem(key);
    return value ? JSON.parse(value) : fallback;
  } catch (_error) {
    return fallback;
  }
}

function saveJson(key, value) {
  window.localStorage.setItem(key, JSON.stringify(value));
}

async function copyToClipboard(value) {
  try {
    await navigator.clipboard.writeText(value);
    showToast(`Copied ${shortId(value)} to clipboard.`);
  } catch (_error) {
    showToast("Clipboard access is unavailable in this browser.");
  }
}

function showToast(message) {
  const toast = byId("toast");
  toast.textContent = message;
  toast.hidden = false;
  window.clearTimeout(showToast.timeoutId);
  showToast.timeoutId = window.setTimeout(() => {
    toast.hidden = true;
  }, 2500);
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}
