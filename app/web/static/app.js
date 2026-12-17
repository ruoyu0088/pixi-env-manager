(() => {
  "use strict";

  const boot = window.PIXI_BOOT || {};
  const csrf = boot.csrf || "";
  const state = {
    language: boot.language || "zh",
    theme: boot.theme || "light",
    messages: {},
    data: null,
    selectedPackage: null,
    activeJob: null,
    jobs: new Map(),
    pollTimer: null,
    activeTab: "overview",
    editorManifest: "",
    commandSpecs: [],
    commandContext: null,
    activeCommandKey: "",
    commandPreviewTimer: null,
  };

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

  function t(text, ...args) {
    let value = state.messages[text] || text;
    if (args.length) {
      let index = 0;
      value = value.replace(/\{\}/g, () => String(args[index++] ?? ""));
    }
    return value;
  }

  function toast(message, kind = "info") {
    const root = $("#toast-root");
    const node = document.createElement("div");
    node.className = "toast" + (kind === "error" ? " error" : "");
    node.textContent = message;
    root.appendChild(node);
    setTimeout(() => node.remove(), 4200);
  }

  async function api(path, options = {}) {
    const opts = { ...options, headers: { ...(options.headers || {}) } };
    if (opts.body && typeof opts.body !== "string") {
      opts.body = JSON.stringify(opts.body);
      opts.headers["Content-Type"] = "application/json";
    }
    if (opts.method && opts.method !== "GET") {
      opts.headers["X-CSRF-Token"] = csrf;
    }
    const response = await fetch(path, opts);
    if (response.status === 401) {
      window.location.href = "/login";
      throw new Error("Not authenticated");
    }
    let payload = null;
    const contentType = response.headers.get("content-type") || "";
    if (contentType.includes("application/json")) payload = await response.json();
    if (!response.ok) {
      throw new Error(payload?.error || `HTTP ${response.status}`);
    }
    return payload;
  }

  async function loadLanguage(language, persist = true) {
    state.language = language;
    try {
      const payload = await api(`/api/i18n/${encodeURIComponent(language)}`);
      state.messages = payload.messages || {};
    } catch {
      state.messages = {};
    }
    document.documentElement.lang = language;
    $$("[data-i18n]").forEach((node) => {
      node.textContent = t(node.dataset.i18n);
    });
    $$("[data-i18n-placeholder]").forEach((node) => {
      node.placeholder = t(node.dataset.i18nPlaceholder);
    });
    $("#language-select").value = language;
    applyTheme(state.theme, false);
    renderAll();
    if (persist) {
      try {
        await api("/api/settings", {
          method: "POST",
          body: { language },
        });
      } catch (error) {
        toast(error.message, "error");
      }
    }
  }

  function scopeLabel(scope) {
    if (!scope || scope === "transitive") return t("Transitive");
    if (scope === "base") return t("Base");
    if (scope.startsWith("feature:")) return `${t("feature:")} ${scope.slice(8)}`;
    if (scope.startsWith("env:")) return `${t("Environment:")} ${scope.slice(4)}`;
    return scope;
  }

  function typeLabel(kind) {
    return kind === "pypi" ? "PyPI" : "Conda";
  }

  function formatSize(bytes) {
    let value = Number(bytes || 0);
    if (!value) return "";
    const units = ["B", "KB", "MB", "GB"];
    let index = 0;
    while (value >= 1024 && index < units.length - 1) {
      value /= 1024;
      index += 1;
    }
    return `${value.toFixed(index === 0 ? 0 : 1)} ${units[index]}`;
  }

  function renderAll() {
    renderWorkspace();
    renderRecent();
    renderSidebarTasks();
    renderSidebarPython();
    renderOverview();
    renderPackages();
    renderTasks();
    renderEditorPath();
  }

  function renderWorkspace() {
    const data = state.data;
    const name = $("#workspace-name");
    const manifest = $("#workspace-manifest");
    const envSelect = $("#environment-select");
    if (!data?.opened) {
      name.textContent = t("No workspace");
      manifest.textContent = "";
      envSelect.innerHTML = "";
      return;
    }
    name.textContent = data.name || t("Workspace");
    manifest.textContent = data.manifest || "";
    $("#workspace-path").value = data.manifest || "";
    const options = [];
    if (data.base_mode) {
      options.push(`<option value="__base__" selected>${escapeHtml(t("Base dependencies"))}</option>`);
    } else {
      options.push(`<option value="__base__">${escapeHtml(t("Base dependencies"))}</option>`);
    }
    for (const env of data.envs || []) {
      const selected = !data.base_mode && env.name === data.environment ? " selected" : "";
      options.push(`<option value="${escapeAttr(env.name)}"${selected}>${escapeHtml(env.name)}</option>`);
    }
    envSelect.innerHTML = options.join("");
    envSelect.onchange = () => setEnvironment(envSelect.value);
    $("#pixi-version").textContent = data.pixi ? `Pixi ${data.pixi}` : "Pixi";
  }

  function renderRecent() {
    const select = $("#recent-workspaces");
    const recent = state.data?.recent || [];
    select.innerHTML = `<option value="">${escapeHtml(t("Recent workspaces"))}</option>` +
      recent.map((item) => `<option value="${escapeAttr(item.manifest)}" data-environment="${escapeAttr(item.environment || "")}">${escapeHtml(item.name || item.manifest)} [${escapeHtml(item.environment || "")}]</option>`).join("");
    if (state.data?.opened) {
      const match = recent.find((item) =>
        item.manifest === state.data.manifest &&
        String(item.environment || "") === String(state.data.environment || "")
      );
      if (match) select.value = match.manifest;
    }
    select.onchange = () => {
      const option = select.selectedOptions[0];
      if (select.value) {
        openWorkspace(select.value, option?.dataset.environment || "");
      }
    };
  }

  function renderSidebarTasks() {
    const root = $("#quick-tasks");
    const tasks = state.data?.tasks || [];
    $("#task-count").textContent = String(tasks.length);
    if (!tasks.length) {
      root.innerHTML = `<div class="muted">${escapeHtml(t("No tasks in this environment"))}</div>`;
      return;
    }
    root.innerHTML = tasks.map((task) => `
      <div class="quick-row">
        <button class="run-btn" data-task="${escapeAttr(task.name)}" data-terminal="0" title="${escapeAttr(t("Run"))}">▶</button>
        <button class="run-btn terminal" data-task="${escapeAttr(task.name)}" data-terminal="1" title="${escapeAttr(t("Run in Terminal"))}">&gt;_</button>
        <div class="quick-text">
          <div class="quick-name">${escapeHtml(task.name)}</div>
          <div class="quick-sub">${escapeHtml(task.cmd || "")}</div>
        </div>
      </div>`).join("");
    root.querySelectorAll("[data-task]").forEach((button) => {
      button.onclick = () => runTask(button.dataset.task, button.dataset.terminal === "1");
    });
  }

  function renderSidebarPython() {
    const root = $("#python-programs");
    const runs = state.data?.python_runs || [];
    $("#python-count").textContent = String(runs.length);
    if (!runs.length) {
      root.innerHTML = `<div class="muted">${escapeHtml(t("No Python programs in this environment"))}</div>`;
      return;
    }
    root.innerHTML = runs.map((run, index) => {
      const name = String(run.script || "").split(/[\\/]/).pop() || "";
      return `<div class="quick-row" data-python-row="${index}">
        <button class="run-btn" data-python="${index}" data-terminal="0" title="${escapeAttr(t("Run"))}">▶</button>
        <button class="run-btn terminal" data-python="${index}" data-terminal="1" title="${escapeAttr(t("Run in Terminal"))}">&gt;_</button>
        <div class="quick-text">
          <div class="quick-name">${escapeHtml(name)}</div>
          <div class="quick-sub">${escapeHtml(run.args || "")}</div>
        </div>
      </div>`;
    }).join("");
    root.querySelectorAll("[data-python]").forEach((button) => {
      button.onclick = () => {
        const run = runs[Number(button.dataset.python)];
        if (!run) return;
        runPythonEntry(run, button.dataset.terminal === "1");
      };
    });
    root.querySelectorAll("[data-python-row] .quick-text").forEach((node) => {
      node.onclick = () => {
        const run = runs[Number(node.parentElement.dataset.pythonRow)];
        if (!run) return;
        loadPythonForm(run);
        setTab("python");
      };
    });
  }

  function loadPythonForm(run) {
    $("#python-script").value = run.script || "";
    $("#python-args").value = run.args || "";
    $("#python-cwd").value = run.cwd || "";
  }

  async function runPythonEntry(run, terminal) {
    if (!run?.script) return;
    try {
      const job = await api("/api/jobs", {
        method: "POST",
        body: {
          kind: "python",
          script: run.script,
          args: run.args || "",
          cwd: run.cwd || "",
          terminal,
        },
      });
      if (terminal) toast(t("Terminal opened."));
      else addJob(job);
    } catch (error) {
      toast(error.message, "error");
    }
  }

  function renderOverview() {
    const root = $("#overview-cards");
    const data = state.data;
    if (!data?.opened) {
      root.innerHTML = `<div class="stat-card"><div class="stat-label">${escapeHtml(t("Workspace"))}</div><div class="stat-value">${escapeHtml(t("No workspace"))}</div></div>`;
      $("#overview-environments").innerHTML = "";
      const noLinks = $("#workspace-no-links");
      noLinks.checked = false;
      noLinks.disabled = true;
      return;
    }
    const noLinks = $("#workspace-no-links");
    noLinks.checked = Boolean(data.no_links);
    noLinks.disabled = false;
    const installed = (data.envs || []).filter((env) => env.installed).length;
    root.innerHTML = `
      <div class="stat-card"><div class="stat-label">${escapeHtml(t("Packages"))}</div><div class="stat-value">${data.package_count || 0}</div></div>
      <div class="stat-card"><div class="stat-label">${escapeHtml(t("Task"))}</div><div class="stat-value">${(data.tasks || []).length}</div></div>
      <div class="stat-card"><div class="stat-label">${escapeHtml(t("Environments"))}</div><div class="stat-value">${(data.envs || []).length}</div></div>
      <div class="stat-card"><div class="stat-label">${escapeHtml(t("Lock file"))}</div><div class="stat-value">${escapeHtml(data.lock_state || "")}</div></div>
      <div class="stat-card"><div class="stat-label">${escapeHtml(t("Platform"))}</div><div class="stat-value">${escapeHtml(data.platform || "")}</div></div>`;
    $("#overview-environments").innerHTML = (data.envs || []).map((env) => `
      <div class="env-card ${env.name === data.environment && !data.base_mode ? "current" : ""}">
        <strong>${escapeHtml(env.name)}</strong>
        <div class="muted">${escapeHtml((env.features || []).join(", "))}</div>
        <div class="muted">${env.installed ? escapeHtml(t("Installed")) : escapeHtml(t("Not installed"))} · ${escapeHtml(env.prefix || "")}</div>
      </div>`).join("");
  }

  async function setWorkspaceNoLinks(enabled) {
    try {
      await api("/api/workspace/config", {
        method: "POST",
        body: { no_links: enabled },
      });
      state.data.no_links = enabled;
      toast(
        enabled
          ? t("No-link mode enabled for all environments. Existing environments require reinstall to replace links.")
          : t("No-link mode disabled for all environments.")
      );
    } catch (error) {
      $("#workspace-no-links").checked = Boolean(state.data?.no_links);
      toast(error.message, "error");
    }
  }

  function filteredPackages() {
    const data = state.data;
    if (!data?.opened) return [];
    const filter = document.querySelector('input[name="package-filter"]:checked')?.value || "user";
    const query = ($("#package-search").value || "").trim().toLowerCase();
    const kind = $("#package-kind").value;
    return (data.packages || []).filter((pkg) => {
      if (filter === "local") {
        if (!pkg.is_local) return false;
      } else if (filter === "user" && !pkg.is_explicit) {
        return false;
      }
      if (kind && String(pkg.kind).toLowerCase() !== kind) return false;
      if (query) {
        const hay = `${pkg.name} ${pkg.version} ${pkg.requested_spec} ${pkg.source} ${pkg.license} ${pkg.local_path || ""}`.toLowerCase();
        if (!hay.includes(query)) return false;
      }
      return true;
    });
  }

  function renderPackages() {
    const rows = $("#package-rows");
    const data = state.data;
    const allPackages = data?.packages || [];
    const localCount = allPackages.filter((p) => p.is_local).length;
    const localLabel = $("#package-local-label");
    if (localLabel) {
      localLabel.textContent = `${t("Local")} (${localCount})`;
    }
    const packages = filteredPackages();
    if (!data?.opened) {
      rows.innerHTML = "";
      $("#package-status").textContent = t("Open a workspace first.");
      return;
    }
    const allCount = allPackages.length;
    $("#package-status").textContent = `${packages.length} / ${allCount} · ${t("Explicit dependencies")}: ${allPackages.filter((p) => p.is_explicit).length} · ${t("Local")}: ${localCount}`;
    rows.innerHTML = packages.map((pkg) => {
      const classes = [];
      if (state.selectedPackage === pkg.name) classes.push("selected");
      if (pkg.is_local) classes.push("pkg-local");
      const clsAttr = classes.length ? ` class="${classes.join(" ")}"` : "";
      const tag = pkg.latest_error ? "error" : pkg.status_level === "update" ? "update" : pkg.status_level === "ok" ? "ok" : "";
      const scope = String(pkg.scope || "").split(":")[0];
      const status = pkg.installed === false
        ? t("Not installed")
        : pkg.latest_error
          ? pkg.latest_error
          : pkg.status_level === "update"
            ? t("Update available")
            : pkg.status_level === "ok"
              ? t("Up to date")
              : t("Not checked");
      const kindCls = pkg.is_local ? "local" : (pkg.kind === "pypi" ? "pypi" : "");
      const kindTxt = pkg.is_local ? (pkg.is_editable ? "Local (e)" : "Local") : typeLabel(pkg.kind);
      return `<tr data-package="${escapeAttr(pkg.name)}"${clsAttr}>
        <td><strong>${escapeHtml(pkg.name)}</strong></td>
        <td>${escapeHtml(pkg.version || "—")}</td>
        <td>${escapeHtml(pkg.latest || "")}</td>
        <td><span class="tag ${tag}">${escapeHtml(status)}</span></td>
        <td><span class="tag ${kindCls}">${escapeHtml(kindTxt)}</span></td>
        <td><span class="scope-${escapeAttr(scope)}">${escapeHtml(scopeLabel(pkg.scope))}</span></td>
        <td>${escapeHtml(pkg.requested_spec || "")}</td>
        <td>${escapeHtml(pkg.source || "")}</td>
        <td>${escapeHtml(pkg.license || "—")}</td>
        <td class="num">${escapeHtml(formatSize(pkg.size))}</td>
      </tr>`;
    }).join("");
    rows.querySelectorAll("tr[data-package]").forEach((row) => {
      row.onclick = () => {
        state.selectedPackage = row.dataset.package;
        renderPackages();
      };
    });
  }

  function selectedPackage() {
    return (state.data?.packages || []).find((pkg) => pkg.name === state.selectedPackage);
  }

  async function setEnvironment(environment) {
    try {
      state.data = await api("/api/environment", { method: "POST", body: { environment } });
      state.selectedPackage = null;
      renderAll();
      await refreshCommandContext();
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function openWorkspace(path, environment = "") {
    if (!path) return;
    try {
      state.data = await api("/api/workspace/open", {
        method: "POST",
        body: { path, environment },
      });
      state.selectedPackage = null;
      state.editorManifest = "";
      $("#editor-text").value = "";
      renderAll();
      if (state.activeTab === "editor") loadEditor();
      await refreshCommandContext();
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function refreshWorkspace() {
    try {
      state.data = await api("/api/workspace/refresh", { method: "POST", body: {} });
      renderAll();
      await refreshCommandContext();
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function refreshCommandContext() {
    if (state.commandSpecs.length) {
      await loadCommandCenter();
    }
  }

  async function runTask(name, terminal) {
    try {
      const job = await api("/api/jobs", {
        method: "POST",
        body: { kind: "task", name, args: "", terminal },
      });
      if (terminal) toast(t("Terminal opened."));
      else addJob(job);
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function runPython(terminal) {
    const script = $("#python-script").value.trim();
    if (!script) {
      toast(t("Specify a script first."), "error");
      return;
    }
    try {
      const job = await api("/api/jobs", {
        method: "POST",
        body: {
          kind: "python",
          script,
          args: $("#python-args").value,
          cwd: $("#python-cwd").value,
          terminal,
        },
      });
      if (terminal) toast(t("Terminal opened."));
      else addJob(job);
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function runCommand(terminal) {
    const command = $("#manual-command").value.trim();
    if (!command) return;
    try {
      const job = await api("/api/jobs", {
        method: "POST",
        body: {
          kind: "command",
          command,
          terminal,
          use_manifest: $("#manual-auto-manifest")?.checked ?? true,
        },
      });
      if (terminal) toast(t("Terminal opened."));
      else addJob(job);
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function installEnvironment() {
    try {
      addJob(await api("/api/jobs", { method: "POST", body: { kind: "install" } }));
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function queryLatest() {
    const pkg = selectedPackage();
    if (!pkg) {
      toast(t("Select a package first."), "error");
      return;
    }
    try {
      const updated = await api("/api/packages/latest", {
        method: "POST",
        body: { name: pkg.name },
      });
      const index = (state.data.packages || []).findIndex((item) => item.name === pkg.name);
      if (index >= 0) state.data.packages[index] = updated;
      renderPackages();
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function checkCompatible() {
    try {
      const result = await api("/api/packages/compatible", { method: "POST", body: {} });
      const count = Object.keys(result.updates || {}).length;
      state.data.packages = (state.data.packages || []).map((pkg) => ({
        ...pkg,
        compatible_to: result.updates[pkg.name] || null,
      }));
      renderPackages();
      toast(t("{} compatible updates found", count));
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function updateSelected(upgrade) {
    const pkg = selectedPackage();
    if (!pkg) {
      toast(t("Select a package first."), "error");
      return;
    }
    try {
      addJob(await api("/api/jobs", {
        method: "POST",
        body: { kind: "update", name: pkg.name, upgrade },
      }));
    } catch (error) {
      toast(error.message, "error");
    }
  }

  function openAddPackage() {
    const base = state.data?.base_mode;
    const modal = openModal(`
      <h2>${escapeHtml(t("Add Package"))}</h2>
      <div class="form-grid">
        <label>${escapeHtml(t("Package specification"))}</label>
        <input id="modal-specs" type="text" placeholder="numpy pandas">
        <label>${escapeHtml(t("Target"))}</label>
        <div>${escapeHtml(base ? t("Base dependencies") : state.data?.environment || "")}</div>
        <label>${escapeHtml(t("Feature"))}</label>
        <input id="modal-feature" type="text" placeholder="default">
        <label>${escapeHtml(t("Use PyPI"))}</label>
        <input id="modal-pypi" type="checkbox">
        <label>${escapeHtml(t("Only update manifest"))}</label>
        <input id="modal-no-install" type="checkbox">
      </div>
      <div class="modal-actions">
        <button class="button" data-close>${escapeHtml(t("Cancel"))}</button>
        <button class="button button-primary" id="modal-run">${escapeHtml(t("Run"))}</button>
      </div>`);
    $("#modal-run", modal).onclick = async () => {
      const specs = $("#modal-specs", modal).value.split(/\s+/).filter(Boolean);
      if (!specs.length) return;
      try {
        addJob(await api("/api/jobs", {
          method: "POST",
          body: {
            kind: "add",
            specs,
            pypi: $("#modal-pypi", modal).checked,
            feature: $("#modal-feature", modal).value.trim(),
            no_install: $("#modal-no-install", modal).checked,
            environment: base ? "" : (state.data?.environment || ""),
          },
        }));
        closeModal(modal);
      } catch (error) {
        toast(error.message, "error");
      }
    };
  }

  function openInstallLocalPackage(initialPath = "", initialName = "") {
    const modal = openModal(`
      <h2>${escapeHtml(t("Install Local Package"))}</h2>
      <div class="form-grid">
        <label>${escapeHtml(t("Local package directory"))}</label>
        <div style="display:flex;gap:6px;">
          <input id="local-path" type="text" value="${escapeAttr(initialPath)}" placeholder="C:\\path\\to\\package" style="flex:1;">
          <button class="button" id="local-detect" type="button">${escapeHtml(t("Refresh"))}</button>
        </div>
        <label>${escapeHtml(t("Package name"))}</label>
        <input id="local-name" type="text" value="${escapeAttr(initialName)}" placeholder="my-package">
        <label>${escapeHtml(t("Editable (--editable)"))}</label>
        <input id="local-editable" type="checkbox" checked>
        <label>${escapeHtml(t("Use absolute path"))}</label>
        <input id="local-absolute" type="checkbox" checked>
        <label>${escapeHtml(t("Target feature"))}</label>
        <input id="local-feature" type="text" placeholder="default">
      </div>
      <p class="muted" id="local-detect-msg"></p>
      <div class="modal-actions">
        <button class="button" data-close>${escapeHtml(t("Cancel"))}</button>
        <button class="button button-primary" id="local-install">${escapeHtml(t("Install"))}</button>
      </div>`);
    const detect = async () => {
      const p = $("#local-path", modal).value.trim();
      if (!p) return;
      try {
        const info = await api("/api/packages/local/inspect", { method: "POST", body: { path: p } });
        if (info.name) $("#local-name", modal).value = info.name;
        $("#local-detect-msg", modal).textContent = info.valid
          ? `${info.manifest_file}: ${info.name}${info.version ? " " + info.version : ""}`
          : t("No pyproject.toml / setup.py / setup.cfg found in this folder.");
      } catch (error) {
        $("#local-detect-msg", modal).textContent = error.message;
      }
    };
    $("#local-detect", modal).onclick = detect;
    $("#local-path", modal).addEventListener("blur", detect);
    if (initialPath && !initialName) detect();
    $("#local-install", modal).onclick = async () => {
      const path = $("#local-path", modal).value.trim();
      const name = $("#local-name", modal).value.trim();
      if (!path || !name) {
        toast(t("Choose a local package folder."), "error");
        return;
      }
      try {
        addJob(await api("/api/packages/local/add", {
          method: "POST",
          body: {
            name,
            path,
            editable: $("#local-editable", modal).checked,
            absolute_path: $("#local-absolute", modal).checked,
            feature: $("#local-feature", modal).value.trim(),
          },
        }));
        closeModal(modal);
      } catch (error) {
        toast(error.message, "error");
      }
    };
  }

  async function openSettings() {
    let settings = { terminal: "" };
    try {
      settings = await api("/api/settings");
    } catch {
      // Keep the modal usable even if the state file is temporarily unavailable.
    }
    const modal = openModal(`
      <h2>${escapeHtml(t("Settings"))}</h2>
      <div class="form-grid">
        <label>${escapeHtml(t("Terminal (optional)"))}</label>
        <input id="settings-terminal" type="text" value="${escapeAttr(settings.terminal || "")}" placeholder="powershell.exe / cmd.exe / wt.exe">
      </div>
      <p class="muted">${escapeHtml(t("Leave empty for PowerShell. HTTP Web UI has no TLS; use only on a trusted LAN."))}</p>
      <div class="modal-actions">
        <button class="button" data-close>${escapeHtml(t("Cancel"))}</button>
        <button class="button button-primary" id="settings-save">${escapeHtml(t("Save"))}</button>
      </div>`);
    $("#settings-save", modal).onclick = async () => {
      try {
        await api("/api/settings", {
          method: "POST",
          body: { terminal: $("#settings-terminal", modal).value },
        });
        toast(t("Saved"));
        closeModal(modal);
      } catch (error) {
        toast(error.message, "error");
      }
    };
  }

  async function openEnvironmentManager() {
    let features = [];
    try {
      features = (await api("/api/environments/features")).features || [];
    } catch {
      features = ["default"];
    }
    const current = state.data?.base_mode ? "" : (state.data?.environment || "");
    const canRemove = current && current !== "default";
    const modal = openModal(`
      <h2>${escapeHtml(t("Manage Environments"))}</h2>
      <div class="form-grid">
        <label>${escapeHtml(t("Environment name"))}</label>
        <input id="env-name" type="text">
        <label>${escapeHtml(t("Features"))}</label>
        <input id="env-features" type="text" placeholder="${escapeAttr((features || []).filter((x) => x !== "default").join(", "))}">
        <label>${escapeHtml(t("Solve group"))}</label>
        <input id="env-solve" type="text">
        <label>${escapeHtml(t("Include default feature"))}</label>
        <input id="env-default" type="checkbox" checked>
        <label>${escapeHtml(t("Install after creation"))}</label>
        <input id="env-install" type="checkbox" checked>
        <label>${escapeHtml(t("Clean environment directory"))}</label>
        <input id="env-cleanup" type="checkbox">
      </div>
      <div class="modal-actions">
        <button class="button button-danger" id="env-remove" ${canRemove ? "" : "disabled"}>${escapeHtml(t("Remove Current Environment"))}</button>
        <button class="button" data-close>${escapeHtml(t("Cancel"))}</button>
        <button class="button button-primary" id="env-add">${escapeHtml(t("Add Environment"))}</button>
      </div>`);
    $("#env-add", modal).onclick = async () => {
      try {
        const job = await api("/api/jobs", {
          method: "POST",
          body: {
            kind: "add_environment",
            name: $("#env-name", modal).value.trim(),
            features: $("#env-features", modal).value.split(/[,;\s]+/).filter(Boolean),
            solve_group: $("#env-solve", modal).value.trim(),
            use_default: $("#env-default", modal).checked,
            install: $("#env-install", modal).checked,
          },
        });
        addJob(job);
        closeModal(modal);
      } catch (error) {
        toast(error.message, "error");
      }
    };
    $("#env-remove", modal).onclick = async () => {
      if (!canRemove || !confirm(t("Remove environment {}?", current))) return;
      try {
        const job = await api("/api/jobs", {
          method: "POST",
          body: {
            kind: "remove_environment",
            name: current,
            cleanup: $("#env-cleanup", modal).checked,
          },
        });
        addJob(job);
        closeModal(modal);
      } catch (error) {
        toast(error.message, "error");
      }
    };
  }

  async function removeSelected() {
    const pkg = selectedPackage();
    if (!pkg) {
      toast(t("Select a package first."), "error");
      return;
    }
    if (pkg.is_local) {
      if (!pkg.local_managed) {
        openInstallLocalPackage(pkg.local_path || "", pkg.name);
        return;
      }
      const feature = String(pkg.scope).startsWith("feature:") ? pkg.scope.slice(8) : "";
      if (!confirm(t("Remove {}?", pkg.name))) return;
      try {
        addJob(await api("/api/packages/local/remove", {
          method: "POST",
          body: { name: pkg.name, feature },
        }));
      } catch (error) {
        toast(error.message, "error");
      }
      return;
    }
    let environment = "";
    let feature = "";
    if (String(pkg.scope).startsWith("env:")) environment = pkg.scope.slice(4);
    else if (String(pkg.scope).startsWith("feature:")) feature = pkg.scope.slice(8);
    else if (pkg.scope === "base") environment = "";
    else {
      toast(t("Transitive dependencies cannot be removed."), "error");
      return;
    }
    if (!confirm(t("Remove {}?", pkg.name))) return;
    try {
      addJob(await api("/api/jobs", {
        method: "POST",
        body: { kind: "remove", specs: [pkg.name], environment, feature },
      }));
    } catch (error) {
      toast(error.message, "error");
    }
  }

  function renderTasks() {
    const root = $("#task-list");
    const tasks = state.data?.tasks || [];
    $("#task-hint").textContent = state.data?.opened
      ? `${state.data.environment}`
      : t("Open a workspace first.");
    if (!tasks.length) {
      root.innerHTML = `<div class="muted">${escapeHtml(t("No tasks in this environment"))}</div>`;
      return;
    }
    root.innerHTML = tasks.map((task) => `
      <div class="task-card">
        <div class="task-main">
          <strong>${escapeHtml(task.name)}</strong>
          <code>${escapeHtml(task.cmd || "")}</code>
        </div>
        <div class="task-actions">
          <button class="button button-primary button-small" data-task="${escapeAttr(task.name)}" data-terminal="0">${escapeHtml(t("Run"))}</button>
          <button class="button button-small" data-args="${escapeAttr(task.name)}">${escapeHtml(t("Run with Arguments"))}</button>
          <button class="button button-small" data-task="${escapeAttr(task.name)}" data-terminal="1">${escapeHtml(t("Run in Terminal"))}</button>
        </div>
      </div>`).join("");
    root.querySelectorAll("[data-task]").forEach((button) => {
      button.onclick = () => runTask(button.dataset.task, button.dataset.terminal === "1");
    });
    root.querySelectorAll("[data-args]").forEach((button) => {
      button.onclick = () => openTaskArgs(button.dataset.args);
    });
  }

  function openTaskArgs(name) {
    const modal = openModal(`
      <h2>${escapeHtml(t("Run with Arguments"))}: ${escapeHtml(name)}</h2>
      <div class="form-grid">
        <label>${escapeHtml(t("Arguments"))}</label>
        <input id="task-args-input" type="text">
      </div>
      <div class="modal-actions">
        <button class="button" data-close>${escapeHtml(t("Cancel"))}</button>
        <button class="button button-primary" id="task-args-run">${escapeHtml(t("Run"))}</button>
      </div>`);
    $("#task-args-run", modal).onclick = async () => {
      try {
        addJob(await api("/api/jobs", {
          method: "POST",
          body: { kind: "task", name, args: $("#task-args-input", modal).value, terminal: false },
        }));
        closeModal(modal);
      } catch (error) {
        toast(error.message, "error");
      }
    };
  }

  function commandSpec(key) {
    return (state.commandSpecs || []).find((spec) => spec.key === key);
  }

  function commandBaseTarget(spec) {
    return Boolean(
      state.commandContext?.base_mode &&
      ["add", "remove"].includes(spec?.key)
    );
  }

  function commandDefaultValues(spec) {
    const context = state.commandContext || {};
    const values = {};
    for (const field of spec.fields || []) {
      if (field.kind === "check") {
        values[field.key] = false;
      } else if (field.kind === "env") {
        values[field.key] = commandBaseTarget(spec)
          ? ""
          : (context.environment || "");
      } else if (field.kind === "combo") {
        values[field.key] = field.default || "";
      } else if (field.kind === "platform") {
        values[field.key] = "";
      } else if (field.default === "current") {
        values[field.key] = context.environment || "";
      } else {
        values[field.key] = field.default || "";
      }
    }
    return values;
  }

  async function loadCommandCenter() {
    try {
      const payload = await api("/api/commands");
      state.commandSpecs = payload.specs || [];
      state.commandContext = payload.context || {};
      populateManualHistory();
      if (!commandSpec(state.activeCommandKey)) {
        state.activeCommandKey =
          commandSpec("add")?.key || state.commandSpecs[0]?.key || "";
      }
      renderCommandTree();
      if (state.activeCommandKey) {
        renderCommandForm(state.activeCommandKey);
      }
    } catch (error) {
      toast(error.message, "error");
    }
  }

  function renderCommandTree() {
    const root = $("#command-tree");
    if (!root) return;
    const groups = new Map();
    for (const spec of state.commandSpecs) {
      if (!groups.has(spec.group)) groups.set(spec.group, []);
      groups.get(spec.group).push(spec);
    }
    const parts = [];
    for (const [group, specs] of groups) {
      parts.push(`<div class="command-group-title">${escapeHtml(t(group))}</div>`);
      for (const spec of specs) {
        parts.push(
          `<button type="button" class="command-item ${spec.key === state.activeCommandKey ? "active" : ""}" data-command-key="${escapeAttr(spec.key)}">${escapeHtml(t(spec.title))}</button>`
        );
      }
    }
    root.innerHTML = parts.join("");
    root.querySelectorAll("[data-command-key]").forEach((button) => {
      button.onclick = () => selectCommand(button.dataset.commandKey);
    });
  }

  function selectCommand(key) {
    state.activeCommandKey = key;
    renderCommandTree();
    renderCommandForm(key);
  }

  function commandFieldControl(spec, field, values) {
    const id = `command-field-${field.key}`;
    const value = values[field.key] ?? "";
    if (field.kind === "check") {
      return `<label class="check-row"><input id="${id}" data-command-field="${escapeAttr(field.key)}" type="checkbox" ${value ? "checked" : ""}><span>${escapeHtml(t("Enabled"))}</span></label>`;
    }
    if (field.kind === "env") {
      const options = [`<option value="">${escapeHtml(t("(not specified)"))}</option>`]
        .concat(
          (state.commandContext?.environments || []).map(
            (name) =>
              `<option value="${escapeAttr(name)}" ${name === value ? "selected" : ""}>${escapeHtml(name)}</option>`
          )
        );
      return `<select id="${id}" data-command-field="${escapeAttr(field.key)}" ${commandBaseTarget(spec) ? "disabled" : ""}>${options.join("")}</select>`;
    }
    if (field.kind === "platform") {
      const options = [`<option value="">${escapeHtml(t("(not specified)"))}</option>`]
        .concat(
          (state.commandContext?.platforms || []).map(
            (name) =>
              `<option value="${escapeAttr(name)}" ${name === value ? "selected" : ""}>${escapeHtml(name)}</option>`
          )
        );
      return `<select id="${id}" data-command-field="${escapeAttr(field.key)}">${options.join("")}</select>`;
    }
    if (field.kind === "combo") {
      return `<select id="${id}" data-command-field="${escapeAttr(field.key)}">${(field.values || []).map((item) => `<option value="${escapeAttr(item)}" ${item === value ? "selected" : ""}>${escapeHtml(item)}</option>`).join("")}</select>`;
    }
    if (field.kind === "task") {
      return `<input id="${id}" data-command-field="${escapeAttr(field.key)}" type="text" list="command-task-options" value="${escapeAttr(value)}">`;
    }
    return `<input id="${id}" data-command-field="${escapeAttr(field.key)}" type="text" value="${escapeAttr(value)}" ${commandBaseTarget(spec) && field.key === "feature" ? "disabled" : ""}>`;
  }

  function renderCommandForm(key) {
    const spec = commandSpec(key);
    if (!spec) return;
    const values = commandDefaultValues(spec);
    $("#command-title").textContent = t(spec.title);
    $("#command-summary").textContent = t(spec.summary);
    const baseNotice = $("#command-base-notice");
    baseNotice.hidden = !commandBaseTarget(spec);
    baseNotice.textContent = commandBaseTarget(spec)
      ? t("Base-dependency mode: this command affects all environments.")
      : "";
    const taskOptions = (state.commandContext?.tasks || [])
      .map((name) => `<option value="${escapeAttr(name)}"></option>`)
      .join("");
    const rows = [];
    for (const field of spec.fields || []) {
      rows.push(
        `<div class="command-field-label ${field.required ? "required" : ""}">${escapeHtml(t(field.label))}</div>`
      );
      rows.push(
        `<div class="command-field">${commandFieldControl(spec, field, values)}${field.help ? `<span class="field-help">${escapeHtml(t(field.help))}</span>` : ""}</div>`
      );
    }
    $("#command-form").innerHTML = `${rows.join("")}<datalist id="command-task-options">${taskOptions}</datalist>`;
    $("#command-form")
      .querySelectorAll("[data-command-field]")
      .forEach((node) => {
        const eventName = node.type === "checkbox" ? "change" : "input";
        node.addEventListener(eventName, () => scheduleCommandPreview());
        if (node.tagName === "SELECT") {
          node.addEventListener("change", () => scheduleCommandPreview());
        }
      });
    const runButton = $("#command-run");
    runButton.textContent = t(spec.terminal ? "Open Terminal" : "Run");
    updateCommandPreview();
    loadCommandHelp(spec);
  }

  function commandFormValues(spec) {
    const values = {};
    for (const field of spec.fields || []) {
      const node = document.getElementById(`command-field-${field.key}`);
      if (!node) {
        values[field.key] = field.kind === "check" ? false : "";
      } else if (field.kind === "check") {
        values[field.key] = Boolean(node.checked);
      } else {
        values[field.key] = String(node.value || "").trim();
      }
    }
    return values;
  }

  function scheduleCommandPreview() {
    clearTimeout(state.commandPreviewTimer);
    state.commandPreviewTimer = setTimeout(updateCommandPreview, 220);
  }

  async function updateCommandPreview() {
    const spec = commandSpec(state.activeCommandKey);
    if (!spec) return;
    const key = spec.key;
    try {
      const payload = await api("/api/commands/preview", {
        method: "POST",
        body: { key, values: commandFormValues(spec) },
      });
      if (state.activeCommandKey !== key) return;
      $("#command-preview").textContent = payload.error
        ? `（${t(payload.error)}）`
        : (payload.preview || "");
    } catch (error) {
      if (state.activeCommandKey === key) {
        $("#command-preview").textContent = `（${error.message}）`;
      }
    }
  }

  async function loadCommandHelp(spec) {
    const key = spec.key;
    $("#command-help").textContent = t("Loading help…");
    try {
      const payload = await api(
        `/api/commands/help?key=${encodeURIComponent(key)}`
      );
      if (state.activeCommandKey !== key) return;
      $("#command-help").textContent = payload.text || "";
    } catch (error) {
      if (state.activeCommandKey === key) {
        $("#command-help").textContent = error.message;
      }
    }
  }

  async function runCurrentCommand() {
    const spec = commandSpec(state.activeCommandKey);
    if (!spec) return;
    if (spec.dangerous && !confirm(t("Run this command?"))) return;
    const payload = {
      key: spec.key,
      values: commandFormValues(spec),
      terminal: false,
      confirm_base: false,
    };
    try {
      let result = await api("/api/commands/run", {
        method: "POST",
        body: payload,
      });
      if (result.needs_confirmation) {
        if (!confirm(result.message)) return;
        result = await api("/api/commands/run", {
          method: "POST",
          body: { ...payload, confirm_base: true },
        });
      }
      if (result.id) addJob(result);
      else if (result.opened) toast(t("Terminal opened."));
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function copyCommandPreview() {
    const text = $("#command-preview").textContent || "";
    if (!text) return;
    await copyText(text);
    toast(t("Copied."));
  }

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const node = document.createElement("textarea");
      node.value = text;
      document.body.appendChild(node);
      node.select();
      document.execCommand("copy");
      node.remove();
    }
  }

  function populateManualHistory() {
    const list = $("#manual-command-history");
    if (!list) return;
    const history = state.commandContext?.manual_history || [];
    list.innerHTML = history
      .map((item) => `<option value="${escapeAttr(item)}"></option>`)
      .join("");
  }

  async function copyManualCommand() {
    const text = $("#manual-command").value.trim();
    if (text) {
      await copyText(text);
      toast(t("Copied."));
    }
  }

  function renderEditorPath() {
    $("#editor-path").textContent = state.data?.manifest || "pixi.toml";
  }

  async function loadEditor() {
    try {
      const result = await api("/api/editor");
      $("#editor-text").value = result.content || "";
      $("#editor-path").textContent = result.path || "pixi.toml";
      state.editorManifest = result.path || "";
      $("#editor-status").textContent = "";
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function saveEditor() {
    try {
      await api("/api/editor", {
        method: "PUT",
        body: { content: $("#editor-text").value },
      });
      $("#editor-status").textContent = t("Saved");
      toast(t("Saved"));
      await refreshWorkspace();
      state.editorManifest = state.data?.manifest || "";
    } catch (error) {
      toast(error.message, "error");
    }
  }

  function openNewWorkspace() {
    const initial = $("#workspace-path").value.trim();
    const modal = openModal(`
      <h2>${escapeHtml(t("New Workspace"))}</h2>
      <div class="form-grid">
        <label>${escapeHtml(t("Directory"))}</label>
        <input id="new-path" type="text" value="${escapeAttr(initial)}" placeholder="C:\\path\\to\\workspace">
        <label>${escapeHtml(t("Channels"))}</label>
        <input id="new-channels" type="text" value="conda-forge">
        <label>${escapeHtml(t("Platforms"))}</label>
        <input id="new-platforms" type="text" value="win-64">
      </div>
      <label class="check-row"><input id="new-no-links" type="checkbox"><span>${escapeHtml(t("Do not use file links for any environment"))}</span></label>
      <p class="muted">${escapeHtml(t("Stores .pixi-env-manager.json next to pixi.toml and applies to all environments."))}</p>
      <p class="muted">${escapeHtml(t("Creates only pixi.toml. The workspace opens in Base dependencies view."))}</p>
      <div class="modal-actions">
        <button class="button" data-close>${escapeHtml(t("Cancel"))}</button>
        <button class="button button-primary" id="new-create">${escapeHtml(t("Create"))}</button>
      </div>`);
    $("#new-create", modal).onclick = async () => {
      const path = $("#new-path", modal).value.trim();
      if (!path) return;
      try {
        const job = await api("/api/jobs", {
          method: "POST",
          body: {
            kind: "create_workspace",
            path,
            channels: $("#new-channels", modal).value.split(/[,;\s]+/).filter(Boolean),
            platforms: $("#new-platforms", modal).value.split(/[,;\s]+/).filter(Boolean),
            no_links: $("#new-no-links", modal).checked,
          },
        });
        addJob(job);
        closeModal(modal);
      } catch (error) {
        toast(error.message, "error");
      }
    };
  }

  function addJob(job) {
    if (!job || !job.id) return;
    state.jobs.set(job.id, {
      id: job.id,
      title: job.title || `Job ${job.id}`,
      lines: [],
      offset: 0,
      done: false,
      returncode: null,
      createManifest: job.manifest || "",
      createNoLinks: Boolean(job.no_links),
    });
    state.activeJob = job.id;
    renderOutputTabs();
    selectOutput(job.id);
    if (!state.pollTimer) {
      state.pollTimer = setInterval(pollJobs, 500);
    }
  }

  async function pollJobs() {
    let active = false;
    for (const job of state.jobs.values()) {
      if (job.done) continue;
      active = true;
      try {
        const result = await api(`/api/jobs/${job.id}?offset=${job.offset}`);
        if (result.lines?.length) {
          job.lines.push(...result.lines);
          job.offset = result.next;
          if (state.activeJob === job.id) renderOutputLog();
        }
        if (result.done) {
          job.done = true;
          job.returncode = result.returncode;
          if (result.title) job.title = result.title;
          renderOutputTabs();
          if (result.returncode === 0 && job.createManifest) {
            await api("/api/workspace/config", {
              method: "POST",
              body: {
                manifest: job.createManifest,
                no_links: Boolean(job.createNoLinks),
              },
            });
            await openWorkspace(job.createManifest);
          } else {
            await refreshWorkspace();
          }
        }
      } catch {
        job.done = true;
      }
    }
    if (!active) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function renderOutputTabs() {
    const root = $("#output-tabs");
    root.innerHTML = Array.from(state.jobs.values()).map((job) => `
      <button class="output-tab ${job.id === state.activeJob ? "active" : ""}" data-job="${job.id}">
        ${job.done ? (job.returncode === 0 ? "✓ " : "✗ ") : "● "}${escapeHtml(job.title)}
      </button>`).join("");
    root.querySelectorAll("[data-job]").forEach((button) => {
      button.onclick = () => selectOutput(Number(button.dataset.job));
    });
    $("#output-idle").textContent = Array.from(state.jobs.values()).some((job) => !job.done)
      ? t("Running")
      : t("Idle");
  }

  function selectOutput(jobId) {
    state.activeJob = jobId;
    renderOutputTabs();
    renderOutputLog();
  }

  function renderOutputLog() {
    const job = state.jobs.get(state.activeJob);
    const log = $("#output-log");
    log.textContent = job ? job.lines.join("\n") : "";
    log.scrollTop = log.scrollHeight;
  }

  async function stopActiveJob() {
    if (!state.activeJob) return;
    try {
      await api(`/api/jobs/${state.activeJob}/stop`, { method: "POST", body: {} });
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function stopAllJobs() {
    try {
      await api("/api/jobs/stop_all", { method: "POST", body: {} });
    } catch (error) {
      toast(error.message, "error");
    }
  }

  function closeFinished() {
    for (const [id, job] of state.jobs) {
      if (job.done) state.jobs.delete(id);
    }
    if (!state.jobs.has(state.activeJob)) state.activeJob = state.jobs.keys().next().value || null;
    renderOutputTabs();
    renderOutputLog();
  }

  function setTab(name) {
    state.activeTab = name;
    $$(".tab").forEach((tab) => tab.classList.toggle("active", tab.dataset.tab === name));
    $$(".tab-panel").forEach((panel) => panel.classList.toggle("active", panel.id === `tab-${name}`));
    if (
      name === "editor" &&
      state.data?.opened &&
      state.editorManifest !== state.data.manifest
    ) {
      loadEditor();
    }
    if (name === "command" && !state.commandSpecs.length) {
      loadCommandCenter();
    }
  }

  function openModal(content) {
    const root = $("#modal-root");
    root.innerHTML = `<div class="modal">${content}</div>`;
    root.classList.add("open");
    $$("[data-close]", root).forEach((button) => {
      button.onclick = () => closeModal(root);
    });
    root.onclick = (event) => {
      if (event.target === root) closeModal(root);
    };
    return root;
  }

  function closeModal(root = $("#modal-root")) {
    root.classList.remove("open");
    root.innerHTML = "";
  }

  async function logout(event) {
    event.preventDefault();
    try {
      await fetch("/logout", {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded", "X-CSRF-Token": csrf },
        body: "csrf=" + encodeURIComponent(csrf),
      });
    } finally {
      window.location.href = "/login";
    }
  }

  function applyTheme(theme, persist = true) {
    state.theme = theme === "dark" ? "dark" : "light";
    document.documentElement.dataset.theme = state.theme;
    $("#theme-label").textContent = t(state.theme === "dark" ? "Dark" : "Light");
    if (persist) {
      api("/api/settings", {
        method: "POST",
        body: { theme: state.theme },
      }).catch((error) => toast(error.message, "error"));
    }
  }

  function toggleTheme() {
    applyTheme(state.theme === "dark" ? "light" : "dark");
  }

  function toggleSidebar() {
    $("#app-shell").classList.toggle("sidebar-collapsed");
  }

  function toggleOutput() {
    $("#output-panel").classList.toggle("collapsed");
  }

  function escapeHtml(value) {
    return String(value ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function escapeAttr(value) {
    return escapeHtml(value).replaceAll("'", "&#39;");
  }

  async function init() {
    try {
      const session = await api("/api/session");
      state.language = session.language || state.language;
      state.theme = session.theme === "dark" ? "dark" : "light";
      applyTheme(state.theme, false);
      await loadLanguage(state.language, false);
      state.data = await api("/api/workspace");
      if (!state.data?.opened) {
        try {
          state.data = await api("/api/workspace/auto-open", {
            method: "POST",
            body: {},
          });
        } catch (error) {
          toast(error.message, "error");
        }
      }
      renderAll();
      if (state.data?.opened) loadEditor();
      await loadCommandCenter();
    } catch (error) {
      toast(error.message, "error");
    }

    $("#workspace-no-links").onchange = (event) =>
      setWorkspaceNoLinks(event.target.checked);
    $("#open-workspace").onclick = () => openWorkspace($("#workspace-path").value.trim());
    $("#new-workspace").onclick = openNewWorkspace;
    $("#workspace-path").addEventListener("keydown", (event) => {
      if (event.key === "Enter") openWorkspace($("#workspace-path").value.trim());
    });
    $("#refresh-workspace").onclick = refreshWorkspace;
    $("#manage-environments").onclick = openEnvironmentManager;
    $("#open-settings").onclick = openSettings;
    $("#theme-toggle").onclick = toggleTheme;
    $("#sidebar-collapse").onclick = toggleSidebar;
    $("#sidebar-handle").onclick = toggleSidebar;
    $("#toggle-output").onclick = toggleOutput;
    $("#language-select").onchange = (event) => loadLanguage(event.target.value);
    $("#logout-form").addEventListener("submit", logout);
    $("#install-env").onclick = installEnvironment;
    $("#query-latest").onclick = queryLatest;
    $("#check-compatible").onclick = checkCompatible;
    $("#add-package").onclick = openAddPackage;
    $("#install-local-package").onclick = () => openInstallLocalPackage();
    $("#remove-package").onclick = removeSelected;
    $("#update-package").onclick = () => updateSelected(false);
    $("#upgrade-package").onclick = () => updateSelected(true);
    $("#run-python").onclick = () => runPython(false);
    $("#run-python-terminal").onclick = () => runPython(true);
    $("#run-command").onclick = () => runCommand(false);
    $("#run-command-terminal").onclick = () => runCommand(true);
    $("#command-run").onclick = runCurrentCommand;
    $("#command-copy").onclick = copyCommandPreview;
    $("#copy-command").onclick = copyManualCommand;
    $("#reload-editor").onclick = loadEditor;
    $("#save-editor").onclick = saveEditor;
    $("#stop-job").onclick = stopActiveJob;
    $("#stop-all").onclick = stopAllJobs;
    $("#close-finished").onclick = closeFinished;
    $$(".tab").forEach((tab) => {
      tab.onclick = () => setTab(tab.dataset.tab);
    });
    $$('input[name="package-filter"]').forEach((node) => {
      node.onchange = renderPackages;
    });
    $("#package-search").addEventListener("input", renderPackages);
    $("#package-kind").onchange = renderPackages;
    document.addEventListener("keydown", (event) => {
      if (!(event.ctrlKey || event.metaKey)) return;
      if (event.key.toLowerCase() === "b") {
        event.preventDefault();
        toggleSidebar();
      } else if (event.key.toLowerCase() === "j") {
        event.preventDefault();
        toggleOutput();
      }
    });
  }

  init();
})();
