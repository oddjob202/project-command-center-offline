"use strict";

const storageTools = (() => {
  const count = (n, what) => n.toLocaleString() + " " + what + (n === 1 ? "" : "s");
  const valid = n => Number.isFinite(n) && n >= 0;
  const bytes = (n, places = 1) => {
    if (!valid(n)) return "Unavailable";
    const [scale, unit] = n >= 1e9 ? [1e9,"GB"] : n >= 1e6 ? [1e6,"MB"] : n >= 1e3 ? [1e3,"KB"] : [1,"B"];
    return (n / scale).toLocaleString(undefined, {maximumFractionDigits:places,
      minimumFractionDigits:places === 2 && scale === 1e9 ? 2 : 0}) + " " + unit;
  };
  const errorText = e => e instanceof TypeError ? "Connection interrupted. Check your drive and refresh." : e.message;
  const progress = (label, n, total) => element("progress", {
    "aria-label":label, max:Math.max(1, total), value:valid(n) ? Math.min(n, total) : undefined,
  });


  function tabs(active, ...actions) {
    const tab = (view, name) => element("a", {href:"#"+view, "aria-current":active === view ? "page" : null}, name);
    return element("div", {class:"sm-toolbar"},
      element("nav", {class:"sm-tabs", "aria-label":"Storage Manager sections"},
        tab("storage", "Storage"), tab("recovery", "Recovery")), actions);
  }

  function reportJob(job) {
    const running = job.state === "running";
    const finished = job.state === "finished";
    const labels = {
      backup: ["Backing up files", "Backup complete", "Backup stopped", "backed up"],
      restore: ["Restoring files", "Restore complete", "Restore stopped", "restored"],
      move: ["Moving work folders", "Move complete", "Move stopped", "moved"],
    };
    const [active, success, stopped, verb] = labels[job.kind] || labels.move;
    return element("section", {class:"panel sm-job", tabindex:"-1"},
      element("div", {class:"sm-heading"}, element("h3", {}, running ? active : finished ? success : stopped),
        element("strong", {}, job.completed, " of ", job.count, " ", verb, " · ", bytes(job.bytes))),
      running ? [
        progress("Folders " + verb, job.completed, job.count),
        element("p", {}, [job.phase, job.current].filter(Boolean).join(" · ")),
        element("p", {}, "Keep Command Center open and the drive connected until this finishes."),
      ] : [
        (job.errors || []).map(message => element("p", {class:"sm-warning"}, message)),
        job.completed > 0 && job.kind !== "backup" && element("p", {},
          "Open a " + (job.kind === "restore" ? "restored" : "moved") + " folder in Finder and check a related chat in Codex."),
        job.state === "failed" && element("p", {}, "Refresh and check each folder’s location before trying again."),
      ]);
  }
  return {count, valid, bytes, errorText, progress, tabs, reportJob};
})();

// A selection and its single-use review exist only while this panel is open.
window.storageManagerPanel = function storageManagerPanel(current, api) {
  const {count, valid, bytes, errorText, progress, tabs, reportJob} = storageTools;
  const workspace = current.workspace;
  const panel = element("section", {class:"storage-manager", "aria-label":"Drive usage and transfers"});
  const content = element("div");
  const notice = element("div", {class:"sm-notice", role:"alert"});
  const activity = element("div", {class:"sm-activity", role:"status"});
  const updated = element("small", {});
  const refresh = button("Refresh", () => load(true), "sm-link sm-refresh", {"aria-label":"Refresh"});
  const settings = button("Library settings", () => {
    const grid = document.querySelector(".storage-grid");
    if (grid) {
      grid.tabIndex = -1;
      grid.focus({preventScroll:true});
      grid.scrollIntoView({block:"start"});
    }
  }, "sm-link");
  const toolbar = tabs("storage", updated, settings, refresh);
  panel.append(toolbar, notice, activity, content);
  const post = (action, fields) => api("storage/" + action, {workspace, ...fields});
  function drive(title, label, data, internal) {
    const available = valid(data?.total) && data.total > 0 && valid(data.free) && data.free <= data.total;
    return element("section", {class:"panel sm-drive" + (internal ? " sm-home" : "")},
      element("div", {class:"sm-heading"}, element("h3", {}, title), element("span", {}, label)),
      available ? [
        element("p", {}, element("strong", {}, bytes(data.free)), " free of ", bytes(data.total)),
        progress(title + " used", data.total - data.free, data.total),
      ] : element("p", {}, "Drive unavailable"));
  }

  function sizes(data) {
    const {home, library} = data.volumes || {};
    const areas = data.areas || {};
    const used = volume => valid(volume?.free) && valid(volume.total) ? volume.total - volume.free : null;
    const metric = (label, value) => element("div", {}, label, " ", element("strong", {}, bytes(value)));
    return [
      element("div", {class:"sm-drives"},
        drive("Mac storage", "Internal", home, true),
        drive(library?.name || "Library drive", library?.same_as_home ? "Same drive" : "Destination", library)),
      element("div", {class:"sm-sizes"}, metric("Work folders", areas.working),
        metric("Codex data", areas.codex), metric("App caches", areas.caches)),
      element("details", {class:"sm-details"},
        element("summary", {}, "Storage breakdown"),
        element("div", {class:"sm-breakdown"}, metric("Mac used", used(home)),
          !library?.same_as_home && metric("Destination used", used(library))),
        element("div", {class:"sm-breakdown"}, metric("App support", areas.support), metric("Library", areas.library),
          metric("Other work files", data.other)),
        areas.retained > 0 && element("p", {}, element("strong", {}, bytes(areas.retained) + " of retained originals. "),
          "These files stayed on this Mac because macOS changed copy tags. They are included in other work files."),
        element("p", {}, "The work folder total includes other work files. Only dated work folders can move. " +
          "Linked projects, folders in use and folders with shared files stay in place.")),
    ];
  }

  function movedSummary(rows) {
    const moved = rows.filter(row => row.state === "moved" && valid(row.bytes));
    const split = rows.filter(row => row.state === "local" && row.partial && valid(row.moved_bytes));
    if (!moved.length && !split.length) return [];
    const external = moved.reduce((n,row) => n + row.bytes, 0)
      + split.reduce((n,row) => n + row.moved_bytes, 0);
    return [element("div", {class:"sm-moved"},
      element("strong", {}, bytes(external), " on the external drive · ", count(moved.length, "folder"),
        " moved", split.length ? " · " + split.length.toLocaleString() + " split" : ""),
      element("p", {}, "Keep the drive connected and back up these files separately."))];
  }

  // Recheck sizes and references on the server before showing the review.
  // The move request carries the reviewed token only, never arbitrary paths.
  function confirmMove(plan, names, unlock) {
    const dialog = element("dialog", {class:"dialog sm-review", "aria-labelledby":"sm-title"});
    const cancel = button("Cancel", () => dialog.close(), "button", {autofocus:true});
    let submitted = false;
    const confirm = button("Move " + count(plan.count, "folder"), async () => {
      if (submitted) return;
      submitted = true;
      confirm.disabled = true;
      dialog.close();
      if (!panel.isConnected) return;
      content.inert = true;
      activity.textContent = "Confirm the move in the macOS dialog to continue.";
      activity.scrollIntoView({block:"nearest"});
      try {
        const job = await post("move", {token:plan.token});
        if (!panel.isConnected) return;
        activity.replaceChildren(reportJob(job));
        activity.scrollIntoView({block:"nearest"});
        content.replaceChildren();
        await load();
      } catch (error) {
        // A lost response is ambiguous. Never repeat the request automatically.
        notice.textContent = errorText(error) + " Refresh to check the current move before continuing.";
        activity.replaceChildren();
        content.replaceChildren();
        refresh.disabled = false;
        notice.scrollIntoView({block:"nearest"});
      }
    }, "button primary");
    dialog.append(element("h2", {id:"sm-title"}, "Review move"),
      element("p", {class:"sm-plan"}, element("strong", {}, bytes(plan.bytes, 2)), " · ",
        count(plan.count,"folder"), " · ", count(plan.chats,"chat reference")),
      element("div", {class:"sm-target"},
        element("strong", {}, "Mac storage → ", element("bdi", {}, plan.drive)),
        element("p", {}, "Command Center Storage → Codex Workspaces"),
        element("p", {}, bytes(plan.required_bytes,2), " free space required for the move, two backups and a safety margin.")),
      element("details", {}, element("summary", {}, "Selected folders"),
        element("ul", {}, names.map(name => element("li", {}, name)))),
      element("p", {}, "Save your work and close tools using these folders before continuing."),
      element("p", {}, "Command Center copies and verifies each folder before replacing it with a link on this Mac. Chat history stays in place."),
      element("p", {}, "Command Center backs up files before and after each move. Open Recovery to review your copies."),
      element("p", {}, "Keep the external drive connected. Your work and backups share that drive, so keep a separate copy elsewhere."),
      element("p", {}, "A final confirmation will open on your Mac. This review expires in five minutes."),
      element("div", {class:"sm-actions"}, cancel, confirm));
    dialog.addEventListener("close", () => {
      dialog.remove();
      if (!submitted) unlock();
    }, {once:true});
    panel.append(dialog);
    dialog.showModal();
  }

  function folderPicker(data) {
    const rows = [...(data.folders || [])].sort((a,b) => b.bytes - a.bytes || a.name.localeCompare(b.name));
    const eligible = row => row.state === "local" && valid(row.bytes) && row.bytes > 0 && valid(row.chats)
      && row.linked === 0 && row.busy === false && row.shared === false && !row.partial && !row.moved_bytes;
    const available = rows.filter(eligible);
    const enabled = data.can_move && available.length > 0;
    const selected = new Set();
    const checks = new Map();
    const error = element("p", {class:"sm-warning", role:"alert"});
    const estimate = element("strong", {"aria-live":"polite"});
    const helper = element("p", {});
    const clear = button("Clear", () => {
      selected.clear();
      update();
      quick.focus();
    }, "sm-link");
    const target = 40e9;
    const canReachTarget = available.reduce((total,row) => total + row.bytes, 0) >= target;
    const quick = button(enabled && !canReachTarget ? "Select all eligible" : "Select 40 GB", () => {
      selected.clear();
      let total = 0;
      for (const row of available) {
        selected.add(row.name);
        total += row.bytes;
        if (total >= target) break;
      }
      update();
      field.querySelector(".sm-selection").scrollIntoView({block:"nearest"});
    }, "sm-link", {disabled:!enabled});
    const review = button("Review move", planMove, "button primary", {disabled:true, "aria-label":"Review move"});
    const list = element("div", {class:"sm-list", role:"group", "aria-label":"Work folders"});
    const field = element("fieldset", {class:"sm-choices"});
    function unlock() {
      field.disabled = refresh.disabled = false;
      review.textContent = "Review move";
      review.focus({preventScroll:true});
    }
    async function planMove() {
      if (!selected.size || field.disabled || review.disabled) return;
      field.disabled = refresh.disabled = true;
      review.textContent = "Checking…";
      error.textContent = "";
      const names = available.filter(row => selected.has(row.name)).map(row => row.name);
      try {
        const plan = await post("plan", {names});
        if (!panel.isConnected) return;
        if (!plan.token || plan.count !== names.length || !valid(plan.bytes) || !valid(plan.chats) || !plan.drive
            || !valid(plan.required_bytes)) {
          throw new Error("The review is incomplete. Refresh and check the folder list.");
        }
        confirmMove(plan, names, unlock);
      } catch (e) {
        unlock();
        error.textContent = errorText(e);
        error.scrollIntoView({block:"nearest"});
      }
    }
    function update() {
      let total = 0, chats = 0;
      for (const row of rows) {
        const checked = selected.has(row.name);
        checks.get(row.name).checked = checked;
        if (checked) { total += row.bytes; chats += row.chats; }
      }
      const free = data.volumes?.library?.free;
      const required = total * 3 + 1e9;
      const low = selected.size && valid(free) && required >= free;
      review.disabled = !enabled || !selected.size || low;
      clear.hidden = !selected.size;
      error.textContent = "";
      estimate.textContent = selected.size ? bytes(total) + " selected · " + count(selected.size, "folder") +
        " · " + count(chats,"chat") : "No folders selected";
      helper.textContent = low ? "Choose fewer folders. The move and backups need " + bytes(required) +
        " to leave at least 1 GB free on the destination." : selected.size ?
        "Allow " + bytes(required) + " on the destination for the move, both backups and a safety margin." :
        "Each move includes a local backup before and after.";
    }
    for (const row of rows) {
      const allowed = enabled && eligible(row);
      const check = element("input", {type:"checkbox", disabled:!allowed, "aria-label":"Select " + row.name,
        "aria-describedby":"sm-state-" + row.name + " sm-size-" + row.name,
        onchange:() => {
          if (allowed && check.checked) selected.add(row.name);
          else selected.delete(row.name);
          update();
        }});
      checks.set(row.name, check);
      let status = "Internal";
      if (row.state === "moved") status = "External";
      else if (row.state === "offline") status = "Offline";
      else if (row.state !== "local") status = "Unavailable";
      else if (row.partial || row.moved_bytes) status = "Partly moved";
      else if (row.busy) status = "In use";
      else if (row.shared) status = "Shared files";
      else if (row.linked > 0) status = "Linked project";
      else if (row.bytes === 0) status = "Empty";
      else if (!eligible(row)) status = "Unchecked";
      const reveal = button("Show ↗", async () => {
        reveal.disabled = true;
        error.textContent = "";
        try { await post("reveal", {name:row.name}); }
        catch (e) { error.textContent = errorText(e); }
        finally { reveal.disabled = false; }
      }, "sm-link", {"aria-label":"Show " + row.name + " in Finder", title:"Show in Finder",
        disabled:!["local","moved"].includes(row.state)});
      list.append(element("div", {class:"sm-row"},
        element("label", {}, check, element("span", {}, row.name),
          element("span", {class:"sm-location", id:"sm-state-" + row.name}, status, row.moved_bytes > 0 && element("small", {},
            " · ", bytes(row.moved_bytes), " external")),
          element("span", {class:"sm-chats"}, valid(row.chats) ? count(row.chats, "chat") : "Unknown chats"),
          element("strong", {id:"sm-size-" + row.name}, valid(row.bytes) && !["offline","unavailable"].includes(row.state) ? bytes(row.bytes,2) : "—")),
        reveal));
    }
    field.append(element("div", {class:"sm-heading"}, element("div", {},
      element("h2", {}, "Codex work folders"),
      element("p", {}, count(rows.length,"dated folder"), " · Largest first")),
      element("div", {class:"sm-actions"}, clear, quick)),
      data.reason && element("p", {class:"sm-warning"}, data.reason) || "",
      rows.length ? list : element("p", {}, "No dated Codex work folders found."),
      error,
      element("div", {class:"sm-selection"}, element("div", {}, estimate, helper), review));
    update();
    return element("section", {class:"panel sm-picker"}, field);
  }

  let timer;
  async function load(force = false) {
    clearTimeout(timer);
    timer = undefined;
    if (!panel.isConnected) return;
    refresh.disabled = true;
    notice.replaceChildren();
    content.inert = true;
    if (force) activity.textContent = "Checking drive usage…";
    try {
      const data = await (force ? post("inventory", {refresh:true}) : api("storage/inventory"));
      if (!panel.isConnected) return;
      if (data.state === "error") throw new Error(data.error || "Storage unavailable. Check the drives and refresh.");
      const moving = data.job?.state === "running";
      const scanning = data.state === "working";
      if (moving || scanning) {
        activity.replaceChildren();
        if (data.job) activity.append(reportJob(data.job));
        if (!moving) activity.append(element("p", {}, data.reason || "Checking drive usage…"),
          progress("Checking drive usage", data.progress, 100));
        timer = setTimeout(() => load(), 1000);
        return;
      }
      activity.replaceChildren(...(data.job ? [reportJob(data.job)] : []));
      updated.textContent = data.updated ? "Updated " + new Date(data.updated).toLocaleTimeString(undefined,
        {hour:"numeric", minute:"2-digit"}) : "";
      content.replaceChildren(...sizes(data), ...movedSummary(data.folders || []), ...(data.warnings || []).map(message =>
        element("p", {class:"sm-warning"}, message)), folderPicker(data));
      content.inert = false;
    } catch (e) {
      notice.textContent = errorText(e);
      activity.replaceChildren();
      content.replaceChildren();
      updated.textContent = "";
    } finally {
      if (!timer) refresh.disabled = false;
    }
  }
  activity.textContent = "Checking drive usage…";
  requestAnimationFrame(() => load());
  return panel;
};
