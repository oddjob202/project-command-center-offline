"use strict";

// Recovery reads the selected library only. A receipt, selection or page reload
// cannot start a backup or restore. Only a freshly reviewed token can do that.
window.recoveryPanel = function recoveryPanel(current, api) {
  const {count, valid, bytes, errorText, tabs, reportJob} = storageTools;
  const panel = element("section", {class:"storage-manager sm-recovery", "aria-label":"Recovery"});
  const refresh = button("Refresh", load, "sm-link sm-refresh", {"aria-label":"Refresh"});
  const notice = element("div", {class:"sm-notice", role:"alert"});
  const activity = element("div", {class:"sm-activity", role:"status"}, "Checking local backups…");
  const content = element("div");
  const history = element("div", {class:"sm-history"});
  const post = (action, fields) => api("storage/" + action, {workspace:current.workspace, ...fields});
  const labels = {before:"Before move", after:"After move", current:"Current backup"};
  const canRestore = copy => copy.available && copy.can_restore && Object.hasOwn(labels, copy.phase);
  const verified = entry => entry.checkpoints.filter(copy => copy.available);
  const filters = [
    ["All moves", () => true],
    ["Ready to restore", entry => entry.checkpoints.some(canRestore)],
    ["History only", entry => entry.legacy && !verified(entry).length],
    ["Restored", entry => entry.status === "restored"],
    ["Needs attention", entry => entry.status === "incomplete" || entry.checkpoints.some(copy => !copy.available)],
  ];
  let entries = [];
  let timer;
  const filter = element("select", {"aria-label":"Filter recovery points", onchange:render},
    filters.map(([name]) => element("option", {}, name)));
  content.append(element("section", {class:"sm-protection"},
    element("h2", {}, "Automatic backups on"),
    element("p", {}, "Command Center saves verified local copies before and after each move. " +
      "Your work and backups share the same drive. Keep another copy elsewhere in case the drive fails.")),
    element("div", {class:"sm-heading sm-history-head"}, element("h2", {}, "Recovery points"), filter), history);
  content.hidden = true;
  panel.append(tabs("recovery", refresh), notice, activity, content);

  function timestamp(value) {
    const time = new Date(value);
    if (!value || !Number.isFinite(time.getTime())) return "Date unavailable";
    return element("time", {datetime:time.toISOString()}, time.toLocaleString(undefined,
      {month:"short", day:"numeric", year:"numeric", hour:"numeric", minute:"2-digit"}));
  }

  function stats(size, files, repos) {
    const parts = [bytes(size, 2)];
    if (valid(files)) parts.push(count(files, "file"));
    if (valid(repos)) parts.push(repos.toLocaleString() + (repos === 1 ? " Git repository" : " Git repositories"));
    return parts.join(" · ");
  }

  function message(text) {
    notice.textContent = text;
    if (text) notice.scrollIntoView({block:"nearest"});
  }

  function busy(value) {
    content.inert = refresh.disabled = value;
  }

  async function reveal(entry, control) {
    control.disabled = true;
    message("");
    try { await post("recovery-reveal", {id:entry.id}); }
    catch (error) { message(errorText(error)); }
    finally { control.disabled = false; }
  }

  async function preview(entry, phase, control) {
    if (content.inert) return;
    busy(true);
    message("");
    const previous = control.textContent;
    control.textContent = "Checking…";
    const unlock = () => {
      busy(false);
      control.focus({preventScroll:true});
    };
    try {
      const plan = await post("recovery-plan", {id:entry.id, phase});
      if (!panel.isConnected) return;
      if (!plan.token || plan.name !== entry.name || plan.phase !== phase || !plan.drive ||
          !valid(plan.bytes) || !valid(plan.files)) {
        throw new Error("The review is incomplete. Refresh and check this recovery point.");
      }
      review(plan, unlock);
    } catch (error) {
      unlock();
      message(errorText(error));
    } finally { control.textContent = previous; }
  }

  function review(plan, unlock) {
    const backup = plan.phase === "backup";
    const dialog = element("dialog", {class:"dialog sm-review", "aria-labelledby":"sm-recovery-title"});
    let submitted = false;
    const cancel = button("Cancel", () => dialog.close(), "button", {autofocus:true});
    const confirm = button(backup ? "Create backup" : "Restore to Mac", async () => {
      if (submitted || !panel.isConnected) return;
      submitted = true;
      confirm.disabled = true;
      dialog.close();
      activity.textContent = "Check the final confirmation on your Mac.";
      activity.scrollIntoView({block:"nearest"});
      try {
        const job = await post("recover", {token:plan.token});
        if (!panel.isConnected) return;
        activity.replaceChildren(reportJob(job));
        filter.selectedIndex = 0;
        await load();
      } catch (error) {
        // Never replay a state-changing request after a lost response.
        content.hidden = true;
        activity.replaceChildren();
        refresh.disabled = false;
        message(errorText(error) + " Refresh to check the latest status.");
      }
    }, "button primary");
    dialog.append(element("h2", {id:"sm-recovery-title"}, backup ? "Review backup" : "Review restore"),
      element("p", {class:"sm-plan"}, element("strong", {}, element("bdi", {}, plan.name))),
      element("div", {class:"sm-target"},
        element("strong", {}, backup ? "Current files on " : labels[plan.phase] + " · ",
          element("bdi", {}, plan.drive), !backup && " → Mac storage"),
        element("p", {}, stats(plan.bytes, plan.files, plan.repos))),
      element("p", {}, backup ?
        "Create a verified backup of the files as they are now. This cannot recreate the original move’s before and after copies." :
        "Command Center verifies this backup again before restoring it to the original folder on your Mac. It keeps the external working files separately, including newer edits."),
      element("p", {}, "Save your work, close tools using this folder and keep the drive connected."),
      element("p", {}, "A final confirmation will open on your Mac. This review expires in five minutes."),
      element("div", {class:"sm-actions"}, cancel, confirm));
    dialog.addEventListener("close", () => {
      dialog.remove();
      if (!submitted) unlock();
    }, {once:true});
    panel.append(dialog);
    dialog.showModal();
  }

  function point(entry, copy, summary) {
    const available = copy.available;
    const description = stats(copy.bytes, copy.files, copy.repos);
    return element("div", {class:"sm-checkpoint" + (available ? "" : " sm-missing")},
      element("span", {class:"sm-checkmark", role:"img", "aria-label":available ? "Verified when saved" : "Unavailable"},
        available ? "✓" : "!"),
      element("div", {},
        element("strong", {}, labels[copy.phase] || "Backup"),
        element("p", {}, timestamp(copy.created)),
        description !== summary && element("p", {}, description),
        !available && element("p", {class:"sm-warning"}, "Copy unavailable")),
      canRestore(copy) && button("Restore…", e => preview(entry, copy.phase, e.currentTarget), "button",
        {"aria-label":"Restore " + labels[copy.phase].toLowerCase() + " for " + entry.name}));
  }

  function record(entry) {
    const copies = verified(entry);
    const historical = entry.legacy && !copies.length;
    const badge = historical ? "History only" :
      ({moved:"Moved",restored:"Restored",incomplete:"Incomplete",cancelled:"Cancelled"})[entry.status] || "Recorded";
    const summary = stats(entry.bytes, entry.files, copies[0]?.repos);
    const legacyOnly = historical && !entry.checkpoints.length;
    return element("article", {class:"panel sm-record" + (legacyOnly ? " sm-legacy" : "")},
      element("div", {class:"sm-heading"}, element("h3", {}, element("bdi", {}, entry.name)),
        element("span", {class:"sm-badge"}, badge)),
      element("p", {class:"sm-record-info"}, summary,
        !entry.checkpoints.length && [" · ", timestamp(entry.updated)]),
      historical && !entry.can_backup && element("p", {}, "This move predates automatic backups."),
      entry.checkpoints.map(copy => point(entry,copy,summary)),
      entry.reason && element("p", {class:"sm-warning"}, entry.reason),
      entry.can_backup && element("div", {class:"sm-history-action"},
        element("p", {}, "Moved before backups were enabled. Save a copy of the current files."),
        button("Back up now", e => preview(entry, "backup", e.currentTarget))),
      entry.retained && element("div", {class:"sm-history-action"},
        element("p", {}, "The external working files were kept separately."),
        button("Show saved files", e => reveal(entry, e.currentTarget))));
  }

  function render() {
    const selected = entries.filter(filters[filter.selectedIndex][1]);
    history.replaceChildren(...selected.map(record));
    if (!selected.length) history.append(element("section", {class:"panel sm-record"},
      element("h3", {}, entries.length ? "No matching recovery points" : "No moves yet"),
      element("p", {}, entries.length ? "Choose another filter to see more moves." :
        "Your first move in Storage will create recovery points here.")));
  }

  async function load() {
    clearTimeout(timer);
    if (!panel.isConnected) return;
    busy(true);
    message("");
    try {
      const data = await api("storage/recovery");
      if (!panel.isConnected) return;
      activity.replaceChildren(...(data.job ? [reportJob(data.job)] : []));
      if (data.busy || data.job?.state === "running") {
        if (!data.job) activity.textContent = "Waiting for the current operation to finish…";
        timer = setTimeout(load, 1200);
        return;
      }
      entries = data.entries;
      content.hidden = false;
      render();
    } catch (error) {
      activity.replaceChildren();
      content.hidden = true;
      message(errorText(error));
    }
    busy(false);
  }
  requestAnimationFrame(() => load());
  return panel;
};
