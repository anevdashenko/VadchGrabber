(() => {
  const addBtn = document.getElementById("add-btn");
  const updateAllBtn = document.getElementById("update-all-btn");
  const settingsBtn = document.getElementById("settings-btn");
  const cancelBtn = document.getElementById("cancel-btn");
  const dialog = document.getElementById("add-dialog");
  const form = document.getElementById("add-form");
  const dialogTitle = document.getElementById("entry-dialog-title");
  const dialogDesc = document.getElementById("entry-dialog-desc");
  const urlInput = document.getElementById("url-input");
  const lookbackInput = document.getElementById("lookback-input");
  const pathModeInput = document.getElementById("path-mode-input");
  const formError = document.getElementById("form-error");
  const errorBanner = document.getElementById("error-banner");
  const entryList = document.getElementById("entry-list");
  const emptyState = document.getElementById("empty-state");
  const emptyTitle = document.getElementById("empty-title");
  const emptyHint = document.getElementById("empty-hint");
  const countLabel = document.getElementById("count-label");
  const domainFilter = document.getElementById("domain-filter");
  const settingsDialog = document.getElementById("settings-dialog");
  const settingsForm = document.getElementById("settings-form");
  const settingsCancelBtn = document.getElementById("settings-cancel-btn");
  const settingsError = document.getElementById("settings-error");
  const uaInput = document.getElementById("ua-input");
  const useBrowserUaBtn = document.getElementById("use-browser-ua-btn");
  const grabberDelayInput = document.getElementById("grabber-delay-input");
  const settingsSaveBtn = document.getElementById("settings-save-btn");
  const FORM_PREFS_KEY = "vachgrabber.entryFormPrefs";

  let config = {
    default_lookback_hours: 24,
    min_lookback_hours: 1,
    max_lookback_hours: 8760,
  };

  /** @type {string | null} */
  let editingEntryId = null;
  /** @type {any[]} */
  let allEntries = [];
  /** @type {Record<string, any>} */
  const entriesById = {};
  /** @type {Record<string, string>} */
  const pollingJobs = {};
  /** @type {Record<string, any>} */
  const jobByEntry = {};

  async function api(path, options = {}) {
    let response;
    try {
      response = await fetch(path, {
        headers: {
          "Content-Type": "application/json",
          ...(options.headers || {}),
        },
        ...options,
      });
    } catch (err) {
      const detail = (err && err.message) || "network error";
      throw new Error(
        `Сервер недоступен (${detail}). Проверь, что vachGrabber запущен.`
      );
    }

    let data = null;
    const text = await response.text();
    if (text) {
      try {
        data = JSON.parse(text);
      } catch {
        data = { error: text };
      }
    }

    if (!response.ok) {
      const message = (data && data.error) || `HTTP ${response.status}`;
      throw new Error(message);
    }

    return data;
  }

  function showBanner(message) {
    if (!message) {
      errorBanner.classList.add("hidden");
      errorBanner.textContent = "";
      return;
    }
    errorBanner.textContent = message;
    errorBanner.classList.remove("hidden");
  }

  function showFormError(message) {
    if (!message) {
      formError.classList.add("hidden");
      formError.textContent = "";
      return;
    }
    formError.textContent = message;
    formError.classList.remove("hidden");
  }

  function entryDomain(url) {
    try {
      let host = new URL(url).hostname.toLowerCase();
      if (host.startsWith("www.")) {
        host = host.slice(4);
      }
      return host;
    } catch {
      return "";
    }
  }

  function rebuildDomainFilter(entries) {
    const selected = domainFilter.value;
    const domains = Array.from(
      new Set(
        entries
          .map((entry) => entryDomain(entry.url))
          .filter(Boolean)
      )
    ).sort((a, b) => a.localeCompare(b));

    domainFilter.innerHTML = "";
    const allOption = document.createElement("option");
    allOption.value = "";
    allOption.textContent = "Все";
    domainFilter.append(allOption);

    for (const domain of domains) {
      const option = document.createElement("option");
      option.value = domain;
      option.textContent = domain;
      domainFilter.append(option);
    }

    domainFilter.value = domains.includes(selected) ? selected : "";
  }

  function getFilteredEntries() {
    const selected = domainFilter.value;
    if (!selected) {
      return allEntries.slice();
    }
    return allEntries.filter((entry) => entryDomain(entry.url) === selected);
  }

  function setEntries(entries) {
    allEntries = Array.isArray(entries) ? entries.slice() : [];
    rebuildDomainFilter(allEntries);
    renderEntries(getFilteredEntries());
  }

  function formatJobProgress(job) {
    if (!job) {
      return "";
    }
    const phase = job.phase || "";
    const status = job.status || "";
    const parts = [
      `found ${job.found || 0}`,
      `queued ${job.queued || 0}`,
      `downloaded ${job.downloaded || 0}`,
      `skipped ${job.skipped || 0}`,
      `failed ${job.failed || 0}`,
    ];
    const counters = parts.join(", ");
    if (status === "running") {
      return `${phase}… — ${counters}`;
    }
    if (status === "error") {
      return `error — ${job.message || "failed"} (${counters})`;
    }
    return `${status} — ${job.message || counters}`;
  }

  function renderEntries(entries) {
    entryList.innerHTML = "";
    countLabel.textContent = String(entries.length);
    for (const key of Object.keys(entriesById)) {
      delete entriesById[key];
    }
    for (const entry of allEntries) {
      entriesById[entry.id] = entry;
    }

    if (!entries.length) {
      if (!allEntries.length) {
        emptyTitle.textContent = "Пока нет входных точек.";
        emptyHint.textContent =
          "Нажмите Add, чтобы добавить URL и интервал в часах.";
        emptyHint.classList.remove("hidden");
      } else {
        emptyTitle.textContent = "Нет точек для выбранного домена.";
        emptyHint.textContent = "";
        emptyHint.classList.add("hidden");
      }
      emptyState.classList.remove("hidden");
      return;
    }

    emptyState.classList.add("hidden");

    for (const entry of entries) {
      const item = document.createElement("li");
      item.className = "entry-item";
      item.dataset.entryId = entry.id;

      const info = document.createElement("div");
      const url = document.createElement("p");
      url.className = "entry-url";
      url.textContent = entry.url;

      const meta = document.createElement("p");
      meta.className = "entry-meta";
      const pathMode = entry.path_mode || "nested";
      const pathLabel =
        pathMode === "flat_by_scan_date"
          ? "путь: сайт/дата"
          : "путь: nested";
      meta.textContent = `Интервал: ${entry.lookback_hours} ч · ${pathLabel}`;

      const progress = document.createElement("p");
      progress.className = "entry-progress";
      progress.dataset.role = "progress";

      const job = jobByEntry[entry.id] || entry.active_job || null;
      if (job) {
        jobByEntry[entry.id] = job;
        progress.textContent = formatJobProgress(job);
        progress.classList.remove("hidden");
      } else {
        progress.classList.add("hidden");
      }

      info.append(url, meta, progress);

      const actions = document.createElement("div");
      actions.className = "entry-actions";

      const updateBtn = document.createElement("button");
      updateBtn.type = "button";
      updateBtn.className = "btn btn-ghost";
      updateBtn.textContent = "Update";
      updateBtn.dataset.role = "update";
      const running = job && job.status === "running";
      updateBtn.disabled = Boolean(running);
      updateBtn.addEventListener("click", () => startUpdate(entry.id, updateBtn));

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-ghost";
      editBtn.textContent = "Edit";
      editBtn.addEventListener("click", () => openEditDialog(entry.id));

      const removeBtn = document.createElement("button");
      removeBtn.type = "button";
      removeBtn.className = "btn btn-danger";
      removeBtn.textContent = "Delete";
      removeBtn.addEventListener("click", () => deleteEntry(entry.id));

      actions.append(updateBtn, editBtn, removeBtn);
      item.append(info, actions);
      entryList.append(item);

      if (running && job.id && !pollingJobs[entry.id]) {
        pollJob(entry.id, job.id);
      }
    }
  }

  function updateEntryProgress(entryId, job) {
    jobByEntry[entryId] = job;
    const item = entryList.querySelector(`[data-entry-id="${entryId}"]`);
    if (!item) {
      syncUpdateAllButton();
      return;
    }
    const progress = item.querySelector('[data-role="progress"]');
    const updateBtn = item.querySelector('[data-role="update"]');
    if (progress) {
      progress.textContent = formatJobProgress(job);
      progress.classList.toggle("hidden", !job);
    }
    if (updateBtn) {
      updateBtn.disabled = job && job.status === "running";
    }
    syncUpdateAllButton();
  }

  async function loadEntries() {
    try {
      const data = await api("/api/entry-points");
      for (const entry of data.entry_points || []) {
        if (entry.active_job) {
          jobByEntry[entry.id] = entry.active_job;
        }
      }
      setEntries(data.entry_points || []);
      syncUpdateAllButton();
      showBanner("");
    } catch (err) {
      showBanner(err.message || "Не удалось загрузить список");
    }
  }

  async function loadConfig() {
    try {
      config = await api("/api/config");
      lookbackInput.min = String(config.min_lookback_hours);
      lookbackInput.max = String(config.max_lookback_hours);
      lookbackInput.value = String(config.default_lookback_hours);
      fillSettingsForm();
    } catch (err) {
      showBanner(err.message || "Не удалось загрузить конфиг");
    }
  }

  function fillSettingsForm() {
    uaInput.value = config.http_user_agent || "";
    grabberDelayInput.value = String(config.request_delay_ms ?? 0);
  }

  function showSettingsError(message) {
    if (!message) {
      settingsError.classList.add("hidden");
      settingsError.textContent = "";
      return;
    }
    settingsError.textContent = message;
    settingsError.classList.remove("hidden");
  }

  function openSettings() {
    showSettingsError("");
    fillSettingsForm();
    settingsDialog.showModal();
    uaInput.focus();
  }

  function closeSettings() {
    showSettingsError("");
    settingsSaveBtn.disabled = false;
    settingsDialog.close();
  }

  function readFormPrefs() {
    try {
      const raw = window.localStorage.getItem(FORM_PREFS_KEY);
      if (!raw) {
        return {};
      }
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed === "object" ? parsed : {};
    } catch {
      return {};
    }
  }

  function writeFormPrefs({ lookbackHours, pathMode }) {
    try {
      window.localStorage.setItem(
        FORM_PREFS_KEY,
        JSON.stringify({ lookbackHours, pathMode })
      );
    } catch {
      // Ignore quota / private-mode storage errors.
    }
  }

  function lastLookbackHours() {
    const prefs = readFormPrefs();
    const hours = Number(prefs.lookbackHours);
    if (!Number.isInteger(hours)) {
      return config.default_lookback_hours;
    }
    if (
      hours < config.min_lookback_hours ||
      hours > config.max_lookback_hours
    ) {
      return config.default_lookback_hours;
    }
    return hours;
  }

  function lastPathMode() {
    const prefs = readFormPrefs();
    return prefs.pathMode === "flat_by_scan_date" ? "flat_by_scan_date" : "nested";
  }

  function closeDialog() {
    showFormError("");
    editingEntryId = null;
    dialog.close();
  }

  function setDialogMode(mode) {
    if (mode === "edit") {
      dialogTitle.textContent = "Редактировать входную точку";
      dialogDesc.textContent =
        "Измените URL, интервал lookback или путь сохранения.";
    } else {
      dialogTitle.textContent = "Добавить входную точку";
      dialogDesc.textContent =
        "Укажите URL и интервал lookback от текущего времени (в часах).";
    }
  }

  async function deleteEntry(id) {
    const confirmed = window.confirm("Удалить эту входную точку?");
    if (!confirmed) {
      return;
    }

    try {
      await api(`/api/entry-points/${encodeURIComponent(id)}`, {
        method: "DELETE",
      });
      delete jobByEntry[id];
      delete pollingJobs[id];
      delete entriesById[id];
      await loadEntries();
    } catch (err) {
      showBanner(err.message || "Не удалось удалить");
    }
  }

  async function startUpdate(entryId, button) {
    button.disabled = true;
    try {
      const job = await api(`/api/entry-points/${encodeURIComponent(entryId)}/update`, {
        method: "POST",
        body: "{}",
      });
      updateEntryProgress(entryId, job);
      pollJob(entryId, job.id);
      showBanner("");
    } catch (err) {
      button.disabled = false;
      showBanner(err.message || "Не удалось запустить Update");
    }
  }

  function syncUpdateAllButton() {
    updateAllBtn.disabled = allEntries.length === 0;
  }

  async function startUpdateAll() {
    updateAllBtn.disabled = true;
    try {
      const result = await api("/api/entry-points/update-all", {
        method: "POST",
        body: "{}",
      });

      for (const job of result.started || []) {
        updateEntryProgress(job.entry_point_id, job);
        pollJob(job.entry_point_id, job.id);
      }

      const parts = [];
      if (result.started_count) {
        parts.push(`started ${result.started_count}`);
      }
      if (result.skipped_count) {
        parts.push(`skipped ${result.skipped_count}`);
      }
      if (result.error_count) {
        parts.push(`errors ${result.error_count}`);
      }

      if (result.error_count) {
        const firstError =
          (result.errors && result.errors[0] && result.errors[0].error) || "";
        showBanner(
          `Update All: ${parts.join(", ")}${firstError ? ` — ${firstError}` : ""}`
        );
      } else if (!result.started_count && !result.skipped_count) {
        showBanner("Нет входных точек для Update All");
      } else {
        showBanner("");
      }

      await loadEntries();
    } catch (err) {
      showBanner(err.message || "Не удалось запустить Update All");
      syncUpdateAllButton();
    }
  }

  function pollJob(entryId, jobId) {
    if (pollingJobs[entryId] === jobId) {
      return;
    }
    pollingJobs[entryId] = jobId;

    const tick = async () => {
      if (pollingJobs[entryId] !== jobId) {
        return;
      }
      try {
        const job = await api(`/api/jobs/${encodeURIComponent(jobId)}`);
        updateEntryProgress(entryId, job);
        if (job.status === "running") {
          window.setTimeout(tick, 1000);
          return;
        }
        delete pollingJobs[entryId];
      } catch (err) {
        delete pollingJobs[entryId];
        showBanner(err.message || "Ошибка опроса job");
      }
    };

    window.setTimeout(tick, 800);
  }

  function openDialog() {
    showFormError("");
    editingEntryId = null;
    setDialogMode("add");
    form.reset();
    lookbackInput.min = String(config.min_lookback_hours);
    lookbackInput.max = String(config.max_lookback_hours);
    lookbackInput.value = String(lastLookbackHours());
    pathModeInput.value = lastPathMode();
    dialog.showModal();
    urlInput.focus();
  }

  function openEditDialog(entryId) {
    const entry = entriesById[entryId];
    if (!entry) {
      showBanner("Входная точка не найдена");
      return;
    }

    showFormError("");
    editingEntryId = entryId;
    setDialogMode("edit");
    lookbackInput.min = String(config.min_lookback_hours);
    lookbackInput.max = String(config.max_lookback_hours);
    urlInput.value = entry.url || "";
    lookbackInput.value = String(entry.lookback_hours ?? config.default_lookback_hours);
    pathModeInput.value = entry.path_mode || "nested";
    dialog.showModal();
    urlInput.focus();
  }

  domainFilter.addEventListener("change", () => {
    renderEntries(getFilteredEntries());
    syncUpdateAllButton();
  });

  addBtn.addEventListener("click", openDialog);
  updateAllBtn.addEventListener("click", startUpdateAll);
  settingsBtn.addEventListener("click", openSettings);
  settingsCancelBtn.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopPropagation();
    closeSettings();
  });
  cancelBtn.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopPropagation();
    closeDialog();
  });
  useBrowserUaBtn.addEventListener("click", () => {
    uaInput.value = navigator.userAgent || "";
    uaInput.focus();
  });

  // Escape closes dialogs (backdrop click still ignored).
  dialog.addEventListener("cancel", () => {
    showFormError("");
    editingEntryId = null;
  });
  settingsDialog.addEventListener("cancel", () => {
    showSettingsError("");
    settingsSaveBtn.disabled = false;
  });

  settingsForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    showSettingsError("");

    const userAgent = uaInput.value.trim();
    const grabberDelay = Number(grabberDelayInput.value);

    if (!userAgent) {
      showSettingsError("Укажите User-Agent");
      return;
    }
    if (!Number.isInteger(grabberDelay) || grabberDelay < 0) {
      showSettingsError("Request delay должен быть целым числом >= 0");
      return;
    }
    settingsSaveBtn.disabled = true;
    try {
      config = await api("/api/config", {
        method: "PUT",
        body: JSON.stringify({
          http_user_agent: userAgent,
          request_delay_ms: grabberDelay,
        }),
      });
      fillSettingsForm();
      closeSettings();
      showBanner("");
    } catch (err) {
      showSettingsError(err.message || "Не удалось сохранить settings");
    } finally {
      settingsSaveBtn.disabled = false;
    }
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    showFormError("");

    const url = urlInput.value.trim();
    const lookbackHours = Number(lookbackInput.value);
    const pathMode = pathModeInput.value || "nested";

    if (!url) {
      showFormError("Укажите URL");
      return;
    }

    if (!Number.isInteger(lookbackHours)) {
      showFormError("Интервал должен быть целым числом часов");
      return;
    }

    const saveBtn = document.getElementById("save-btn");
    saveBtn.disabled = true;

    const payload = {
      url,
      lookback_hours: lookbackHours,
      path_mode: pathMode,
    };

    try {
      if (editingEntryId) {
        await api(`/api/entry-points/${encodeURIComponent(editingEntryId)}`, {
          method: "PUT",
          body: JSON.stringify(payload),
        });
      } else {
        await api("/api/entry-points", {
          method: "POST",
          body: JSON.stringify(payload),
        });
      }
      writeFormPrefs({ lookbackHours, pathMode });
      closeDialog();
      await loadEntries();
    } catch (err) {
      showFormError(err.message || "Не удалось сохранить");
    } finally {
      saveBtn.disabled = false;
    }
  });

  dialog.addEventListener("click", (event) => {
    // Keep backdrop non-closing; only buttons/Escape close.
    if (event.target === dialog) {
      event.stopPropagation();
    }
  });

  settingsDialog.addEventListener("click", (event) => {
    if (event.target === settingsDialog) {
      event.stopPropagation();
    }
  });

  Promise.all([loadConfig(), loadEntries()]);
})();
