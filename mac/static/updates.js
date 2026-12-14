"use strict";

// The app checks its own release feed. This page only contacts the local
// installation, even when a different library is open in this tab.
(() => {
  const byId = name => document.getElementById("updates-" + name);
  const dialog = byId("dialog");
  const automatic = byId("auto");
  const check = byId("check");
  const done = byId("done");
  const install = byId("install");
  const now = byId("now");
  const edited = new WeakSet();
  let status, originalVersion, timer;
  let pending = "", message = "", disconnected = 0;
  let sequence = 0, reading = false, reloading = false;

  // The app replaces saved forms on render. Remember which controls changed
  // without copying any private field values into browser storage.
  const recordEdit = event => {
    const target = event.target;
    if (target.matches("#main input, #main textarea, #main select, #query")) edited.add(target);
    // Discovery rebuilds its editor when switching between suggestions.
    const editor = target.closest(".discover-fields")?.closest(".discover");
    if (editor) edited.add(editor);
  };
  document.addEventListener("input", recordEdit, true);
  document.addEventListener("change", recordEdit, true);
  const query = document.getElementById("query");
  query.form.addEventListener("submit", () => edited.delete(query));

  function activeWork() {
    if (document.querySelector('dialog[open]:not(#updates-dialog), #sync-now[aria-busy="true"], ' +
        '#import-button:disabled, .workspace-title-input, .sm-job progress, .image-bulk.has-selection, ' +
        '.sm-row input:checked, .bridge-item input:checked, ol.bridge-items, .discover-footer .button:enabled') ||
        edited.has(document.querySelector(".discover")) ||
        (typeof importingImageZip !== "undefined" && importingImageZip)) return true;
    if (edited.has(query) && query.value.trim()) return true;
    return Array.from(document.querySelectorAll("#main input, #main textarea, #main select")).some(field => {
      if (!edited.has(field)) return false;
      if (field.type === "checkbox" || field.type === "radio") return field.checked !== field.defaultChecked;
      if (field.tagName === "SELECT") {
        const original = Array.from(field.options).findIndex(option => option.defaultSelected);
        return field.selectedIndex !== Math.max(original, 0);
      }
      return field.value !== field.defaultValue;
    });
  }

  const changing = () => pending === "install" || ["installing", "restarting"].includes(status?.state);
  const changed = () => status && status.version !== originalVersion;
  const offline = () => disconnected && Date.now() - disconnected > 60000;
  const guarded = () => changing() && !offline();

  function paint() {
    const checking = pending === "check" || status?.state === "checking";
    const offered = status?.state === "available" && status.latest && !changing() && !changed();
    const canAct = offered || changed();
    let title = "", detail = "", short = "";
    if (changed()) {
      title = "Command Center " + status.version + " is installed";
      detail = "Finish any edits and other work, then reload this page.";
    } else if (changing()) {
      title = status?.state === "restarting" || disconnected ? "Restarting Command Center…" : "Installing the update…";
      detail = offline() ? "Reconnect your library drive and reopen the app if it doesn’t return." :
        "Keep the app open and your library drive connected.";
    } else if (checking) {
      title = "Checking GitHub for updates…";
    } else if (offered) {
      title = "Version " + status.latest + " is available";
      detail = "We’ll verify the download, back up the app and library, then restart here.";
      short = "Backs up the app and library, then restarts.";
    } else if (status?.state === "idle" && status.checked) {
      title = "You’re up to date";
      detail = "Last checked " + new Date(status.checked * 1000).toLocaleString();
    }
    byId("banner").hidden = !canAct && !changing();
    byId("headline").textContent = offered ? "Command Center " + status.latest + " is available" : title;
    byId("summary").textContent = short || detail;
    byId("state").textContent = title;
    byId("detail").textContent = detail;
    byId("error").textContent = message || status?.error || "";
    if (status) byId("version").textContent = "Installed " + status.version;
    if (pending !== "settings") automatic.checked = !!status?.automatic;
    automatic.disabled = !status || !!pending || changing() || !!changed();
    check.disabled = checking || !!pending || changing() || !!changed();
    done.disabled = guarded();
    for (const control of [now, install]) {
      control.hidden = !canAct;
      control.disabled = !!pending || checking;
      control.textContent = changed() ? "Reload app" : "Update to " + (status?.latest || "");
    }
  }

  function show() {
    if (!dialog.open) dialog.showModal();
  }

  function reloadIfReady() {
    if (activeWork()) return;
    reloading = true;
    location.reload(); // Preserve the exact URL, including the library and fragment.
  }

  async function refresh(action = "", payload = {}) {
    if (pending || reloading || (!action && reading)) return;
    clearTimeout(timer);
    const id = ++sequence;
    reading = true;
    pending = action;
    if (action) {
      message = "";
      paint();
    }
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 12000);
    try {
      if (action === "install") await window.saveCommandCenterView?.();
      const options = {cache:"no-store", redirect:"error", signal:controller.signal};
      if (action) {
        options.method = "POST";
        options.headers = {"X-Command-Center":"local", "Content-Type":"application/json"};
        options.body = JSON.stringify(payload);
      }
      const response = await fetch("/api/updates" + (action ? "/" + action : ""), options);
      const result = await response.json();
      // A selection or manual action supersedes a slower status read.
      if (id !== sequence) return;
      if (!response.ok) {
        message = result.error || "Couldn’t complete the update request.";
        return;
      }
      if (typeof result.version !== "string" || typeof result.automatic !== "boolean") throw Error();
      const newlyChanged = !changed();
      status = result;
      originalVersion ??= status.version;
      disconnected = 0;
      message = "";
      if (newlyChanged && changed()) reloadIfReady();
      else if (changing() && !activeWork()) show();
    } catch {
      if (id !== sequence) return;
      disconnected ||= Date.now();
      if (action === "install") status = {...status, state:"restarting"};
      if (!changing()) message = "Couldn’t reach Command Center. Reopen the app and try again.";
    } finally {
      clearTimeout(timeout);
      if (id === sequence && !reloading) {
        reading = false;
        pending = "";
        paint();
        const busy = changing() || status?.state === "checking";
        timer = setTimeout(refresh, busy ? (offline() ? 5000 : 800) : 60000);
      }
    }
  }

  function apply() {
    if (pending) return;
    if (activeWork()) {
      message = "Finish any edits, selections or active tasks first. Then try again.";
      paint();
      show();
      return;
    }
    if (changed()) return reloadIfReady();
    if (status?.state !== "available" || !status.latest) return;
    show();
    refresh("install", {version:status.latest});
  }

  byId("open").onclick = () => { show(); refresh(); };
  dialog.addEventListener("cancel", event => { if (guarded()) event.preventDefault(); });
  done.onclick = () => dialog.close();
  automatic.onchange = () => refresh("settings", {automatic:automatic.checked});
  check.onclick = () => refresh("check");
  install.onclick = now.onclick = apply;
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
  window.addEventListener("pageshow", event => { if (event.persisted) refresh(); });
  refresh();
})();
