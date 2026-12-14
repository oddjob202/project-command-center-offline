"use strict";

// The draft lives only on this page. A preview never creates projects or links folders.
async function discoveryView() {
  const view = element("section", { class: "discover", "aria-label": "Project discovery" });
  let picks = [], draft, groups, all, active, initial;
  let query = "";
  const count = (n, word) => n.toLocaleString() + " " + word + (n === 1 ? "" : "s");
  const add = button("Add folder…", folderDialog, "button", { "aria-haspopup": "dialog" });
  const refresh = button("Refresh suggestions", () => refreshPreview());
  const top = element("div", { class: "discover-bar" }, link("← Projects", "#projects"),
    element("div", { class: "discover-actions" }, refresh, add));
  const intro = pageHeading("Discover projects", "Review matches from your Inbox and project folders. Only approved changes are saved.");
  const summary = element("div", { class: "discover-stats" });
  const feedback = element("p", { class: "discover-alert", role: "status", hidden: true });
  const body = element("div", { class: "discover-body" });
  const list = element("div", { class: "discover-list" });
  const chooser = element("select", { "aria-label": "Suggested project", onchange: e => choose(e.target.value) });
  const finder = element("input", { type: "search", placeholder: "Find a project", "aria-label": "Find a project",
    oninput: () => { query = finder.value.trim().toLowerCase(); renderList(); } });
  const side = element("aside", { class: "panel discover-side" },
    element("h2", {}, "Suggested projects"), element("div", { class: "field" }, finder), list,
    element("label", { class: "field discover-mobile" }, "Suggested project", chooser));
  const detail = element("section", { class: "panel discover-detail", "aria-label": "Review project" });
  const countLabel = element("strong", { role: "status" });
  const clear = button(["Clear", element("span", {}, " selection")], () => {
    for (const g of groups.values()) { g.chats.forEach(c => c.checked = false); g.folders.forEach(f => f.checked = false); }
    renderDetail(); selectionChanged();
  }, "discover-action", { "aria-label": "Clear selection" });
  const review = button("Review selection →", confirmSelection, "button primary", { "aria-haspopup": "dialog" });
  const footer = element("div", { class: "discover-footer" }, countLabel, clear, review);
  const explanation = element("details", { class: "discover-help" },
    element("summary", {}, "How matches work"),
    element("p", {}, "This Mac compares repeated title phrases, the first 8,000 characters of saved chat text, existing projects and folder names. It checks working directories for imported Codex chats and direct subfolders of the app’s projects folder. It skips dated Codex scratch folders."),
    element("p", {}, "Title only means there’s no saved message text. Each chat appears at most once. Unmatched chats stay in Inbox. Refreshing or leaving this page clears the draft. Open a chat title in a new tab to check it without leaving the review."));
  view.append(top, intro, summary, explanation, feedback, body, footer);

  function report(message = "") {
    feedback.hidden = !message;
    feedback.textContent = message;
  }
  function rows(g) { return [...g.chats, ...g.folders]; }
  function hasSelection() { return draft?.groups.some(g => rows(g).some(r => r.checked)); }
  function hasChanges() {
    return hasSelection() || draft?.groups.some(g => g.name !== initial.get(g.key).name || g.parent !== initial.get(g.key).parent);
  }
  function label(g) { return g.name.trim() || "Unnamed project"; }
  function lineage(g) {
    const result = [];
    const seen = new Set();
    while (g && !seen.has(g.key)) {
      result.unshift(g);
      seen.add(g.key);
      g = all.get(g.parent);
    }
    return result;
  }
  function fullName(g) { return lineage(g).map(label).join(" › "); }
  function choose(key) {
    if (!groups.has(key)) return;
    active = groups.get(key);
    renderDetail();
    markRows();
    const y = body.getBoundingClientRect().top;
    if (y < 0) window.scrollBy(0, y - 12);
  }

  function markRows() {
    chooser.value = active?.key || "";
    for (const node of list.querySelectorAll("button")) {
      const current = groups.get(node.dataset.key);
      node.setAttribute("aria-pressed", String(current === active));
      const n = rows(current).filter(r => r.checked).length;
      node.querySelector("small").textContent = n ? "✓ " + n : current.chats.length.toLocaleString();
      node.classList.toggle("picked", n > 0);
    }
  }

  function renderList() {
    const parentMap = new Map();
    for (const g of groups.values()) {
      const parent = groups.has(g.parent) ? g.parent : null;
      if (!parentMap.has(parent)) parentMap.set(parent, []);
      parentMap.get(parent).push(g);
    }
    const sorted = [];
    function descend(key) {
      for (const g of parentMap.get(key) || []) {
        if (!query || fullName(g).toLowerCase().includes(query)) sorted.push(g);
        descend(g.key);
      }
    }
    descend(null);
    const scroll = list.scrollTop;
    list.replaceChildren(...sorted.map(g => {
      const name = fullName(g);
      const b = button([element("span", { "aria-hidden": "true" }, g.parent ? "↳" : "▰"),
        element("span", {}, label(g)), element("small")], () => choose(g.key), "discover-project", {
          title: name, "data-key": g.key, "aria-label": name + ", " + count(g.chats.length, "chat"),
        });
      if (g.parent) b.classList.add("nested");
      return b;
    }));
    if (!sorted.length) list.append(element("p", { class: "muted" }, "No matching projects."));
    list.scrollTop = scroll;
    chooser.replaceChildren(...sorted.map(g => element("option", { value: g.key }, fullName(g) + " · " + count(g.chats.length, "chat"))));
    chooser.disabled = !sorted.length;
    if (sorted.length && !sorted.includes(active)) { active = sorted[0]; renderDetail(); }
    detail.hidden = !sorted.length;
    if (!sorted.length) chooser.append(element("option", { value: "" }, "No matching projects"));
    markRows();
  }

  function checkRow(entry, title, meta) {
    const control = element("input", { type: "checkbox", checked: entry.checked,
      "aria-label": typeof title === "string" ? title : title.textContent, onchange: () => {
        entry.checked = control.checked;
        selectionChanged();
      } });
    return element("label", { class: "discover-match" }, control,
      element("span", {}, title, element("small", {}, meta)));
  }

  function matchChat(c) {
    const title = link(c.title || "Untitled conversation", "#thread/" + c.id);
    title.target = "_blank";
    title.rel = "noopener";
    title.title = "Open chat in a new tab";
    const reason = c.reason === "folder" ? "Worked in this folder" :
      "“" + c.phrase + "” in " + (c.reason === "title" ? "title" : "messages");
    const meta = [sourceNames[c.source], reason];
    if (c.title_only) meta.push("Title only");
    return checkRow(c, title, meta.join(" · "));
  }

  function renderDetail() {
    if (!active) return;
    const g = active;
    const titleInput = element("input", { value: g.name, maxlength: 100, required: true,
      oninput: () => { g.name = titleInput.value; query = finder.value = ""; renderList(); } });
    const options = Array.from(all.values()).filter(p => !lineage(p).includes(g))
      .map(p => ({ key: p.key, label: fullName(p) + (p.key.startsWith("p:") ? " (existing)" : "") }))
      .sort((a,b) => a.label.localeCompare(b.label));
    const parentInput = element("select", { onchange: () => {
      g.parent = parentInput.value || null;
      query = finder.value = "";
      renderList();
      renderDetail();
    } }, element("option", { value: "" }, "Top-level project"),
    options.map(o => element("option", { value: o.key, selected: o.key === g.parent }, o.label)));
    const head = g.existing
      ? element("div", {}, element("h2", {}, fullName(g)), element("p", { class: "muted" }, "Existing project"))
      : element("div", { class: "discover-fields" }, field("Project name", titleInput), field("Parent project", parentInput));
    const batch = button("", () => {
      const next = !g.chats.every(c => c.checked);
      g.chats.forEach(c => c.checked = next);
      renderDetail(); selectionChanged();
    }, "discover-action", { "data-all": true });
    const children = draft.groups.filter(other => other.parent === g.key);
    detail.replaceChildren(head,
      ...g.folders.map(f => checkRow(f, "Link folder · " + f.name, f.path)),
      element("div", { class: "discover-bar" }, element("h2", {}, "Matched chats"), ...(g.chats.length ? [batch] : [])),
      ...g.chats.map(matchChat));
    if (!g.chats.length) detail.append(element("p", { class: "muted" }, children.length
      ? "This project groups related suggestions. Selecting a child includes the parent in your review."
      : "No chats matched this folder. Select the folder to include it in your review."));
    if (children.length) detail.append(element("div", { class: "discover-children" },
      element("h3", {}, "Subprojects"), children.map(child =>
        button("↳ " + label(child), () => { query = finder.value = ""; renderList(); choose(child.key); }, "discover-action"))));
    updateBatch();
  }
  function updateBatch() {
    const toggle = detail.querySelector("[data-all]");
    if (toggle) toggle.textContent = active.chats.every(c => c.checked) ? "Deselect all" : "Select all " + active.chats.length;
  }
  function selectionChanged() {
    const selected = draft.groups.reduce((n, g) => n + rows(g).filter(c => c.checked).length, 0);
    review.disabled = clear.disabled = !selected;
    countLabel.textContent = selected.toLocaleString() + " selected";
    updateBatch();
    markRows();
  }

  function install(data) {
    draft = data;
    groups = new Map(data.groups.map(g => [g.key, g]));
    initial = new Map(data.groups.map(g => [g.key, {name:g.name, parent:g.parent}]));
    all = new Map([...data.projects, ...data.groups].map(g => [g.key, g]));
    active = groups.get(data.focus) || data.groups[0];
    query = finder.value = "";
    summary.replaceChildren(...[count(data.groups.length, "suggestion"), count(data.matched, "matched chat"),
      (data.total - data.matched).toLocaleString() + " unmatched", data.title_only.toLocaleString() + " title only"]
      .map(s => element("span", {}, s)));
    report(data.warnings.join(" "));
    footer.hidden = !active;
    if (!active) {
      body.replaceChildren(element("section", { class: "panel stack" },
        element("h2", {}, "No project matches yet"),
        element("p", { class: "muted" }, "Try adding a project folder, syncing more chats, or creating a project yourself."),
        element("div", { class: "row-actions" }, link("View scan results", "#scan", "button"),
          link("New project", "#projects/new", "button"))));
      return;
    }
    body.replaceChildren(side, detail);
    renderList(); renderDetail(); selectionChanged();
    if (data.focus) {
      const current = list.querySelector('[aria-pressed="true"]');
      if (current) list.scrollTop = current.offsetTop - list.offsetTop;
    } else {
      list.scrollTop = 0;
    }
  }

  async function refreshPreview(ticket = "") {
    if (hasChanges() && !window.confirm("Rebuild suggestions? This clears unsaved selections and edits.")) return;
    const next = ticket ? [...picks, ticket] : picks;
    add.disabled = refresh.disabled = true;
    body.inert = footer.inert = true;
    report("Finding matches on this Mac…");
    try {
      const data = await api("discovery/preview", { picks: next });
      picks = next;
      install(data);
    } catch (e) {
      report(e.message);
    } finally {
      add.disabled = refresh.disabled = false;
      body.inert = footer.inert = false;
    }
  }

  function modal(title) {
    const dialog = element("dialog", { class: "dialog discover-dialog", "aria-labelledby": "discovery-title" },
      element("h2", { id: "discovery-title" }, title));
    dialog.addEventListener("close", () => dialog.remove(), { once: true });
    document.body.append(dialog);
    return dialog;
  }

  function folderDialog() {
    const dialog = modal("Include a project folder");
    const children = element("input", { type: "checkbox" });
    const error = element("p", { role: "alert" });
    const chooseFolder = button("Choose folder…", async () => {
      chooseFolder.disabled = true;
      try {
        const result = await api("discovery/choose", { children: children.checked });
        if (!dialog.open) return;
        dialog.close();
        if (result.ticket && view.isConnected) await refreshPreview(result.ticket);
      } catch (e) {
        error.textContent = e.message;
        chooseFolder.disabled = false;
      }
    }, "button primary");
    dialog.append(element("p", { class: "muted" }, "Preview folder names on this Mac. Files stay in place. You’ll choose which links to save."),
      element("label", { class: "discover-match" }, children, "Also suggest immediate subfolders as projects"),
      error, element("div", { class: "row-actions" }, button("Cancel", () => dialog.close()), chooseFolder));
    dialog.showModal();
  }

  function confirmSelection() {
    const selected = new Set();
    for (const g of draft.groups) {
      if (rows(g).some(r => r.checked)) {
        selected.add(g);
        for (const p of lineage(g)) if (!p.key.startsWith("p:")) selected.add(p);
      }
    }
    const plan = Array.from(selected).sort((a,b) => fullName(a).localeCompare(fullName(b)));
    const bad = plan.find(g => !g.name.trim());
    if (bad) {
      query = finder.value = "";
      renderList(); choose(bad.key);
      detail.querySelector("input").focus();
      report("Enter a name for each selected project.");
      return;
    }
    const payload = plan.map(g => ({ key: g.key, name: g.name.trim(), parent: g.parent,
      chats: g.chats.filter(c => c.checked).map(c => c.id), folders: g.folders.filter(f => f.checked).map(f => f.key) }));
    const totals = [count(plan.filter(g => !g.existing).length, "new project"),
      count(payload.reduce((n,p) => n + p.chats.length, 0), "chat"),
      count(payload.reduce((n,p) => n + p.folders.length, 0), "folder link")];
    const dialog = modal("Review selection");
    const error = element("p", { role: "alert" });
    const cancel = button("Back to review", () => dialog.close());
    const save = button("Approve and save", async () => {
      cancel.disabled = save.disabled = true;
      try {
        const result = await api("discovery/apply", { picks, revision: draft.revision, groups: payload });
        dialog.close();
        announce("Saved " + count(result.created, "new project") + ", " + count(result.filed, "chat") + " and " + count(result.attached, "folder link") + ".");
        if (view.isConnected) location.hash = "#projects";
      } catch (e) {
        error.textContent = e.message;
        cancel.disabled = save.disabled = false;
      }
    }, "button primary");
    dialog.addEventListener("cancel", e => { if (save.disabled) e.preventDefault(); });
    dialog.append(element("p", { class: "muted" }, totals.join(" · ")),
      element("div", { class: "discover-plan" }, plan.map(g => {
        const selectedRows = rows(g).filter(r => r.checked);
        return element("section", {}, element("h3", {}, fullName(g)),
          element("small", {}, g.existing ? "Existing project" : "Create project"),
          selectedRows.length ? element("ul", {}, selectedRows.map(row =>
            element("li", {}, row.path ? "Link folder · " + row.path : sourceNames[row.source] + " · " + row.title)))
            : element("p", { class: "muted" }, "Included as a parent project."));
      })), error, element("div", { class: "row-actions" }, cancel, save));
    dialog.showModal();
  }

  await refreshPreview();
  return [view];
}
