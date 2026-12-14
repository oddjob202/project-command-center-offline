"use strict";

async function chatGPTProjects(id) {
  const list = workspace.projects;
  const local = id || (list.length === 1 && list[0].id);
  const project = projects[local];
  const crumb = element("div", { class: "crumb" }, link("Projects", "#projects"),
    project && ["›", link(project.title, `#project/${local}`)]);
  const head = subtitle => pageHeading("Connect to ChatGPT", subtitle, crumb);
  const actions = (...items) => element("div", { class: "row-actions" }, ...items);
  const note = (...items) => element("p", { class: "muted" }, ...items);
  const strong = text => element("strong", {}, text);
  const reload = () => show({ reload: true });
  const picker = list.length > 1 && field("Local project", element("select", {
    onchange: e => { location.hash = `#chatgpt/${e.target.value}`; },
  }, !project && element("option", { value: "", disabled: true, selected: true }, "Choose a project"),
  list.map(p => element("option", { value: p.id, selected: local === p.id },
    p.parent ? projects[p.parent].title + " / " + p.title : p.title))));
  if (!project) return [head("Choose a local project to link to ChatGPT."),
    picker || link("New project", "#projects/new", "button primary")];

  const state = await api("project-sync?id=" + encodeURIComponent(local));
  if (!state.standard) return [head("Project linking requires the standard database in the library folder.")];
  const { workspace: code, version, linked, choices, updated, limit } = state;
  const post = (action, data = {}) => api("project-sync", {workspace: code, local, version, action, ...data});
  const summary = element("div", { class: "bridge-heading" },
    element("div", {}, element("h2", {}, project.title),
      note(state.count.toLocaleString(), state.count === 1 ? " ChatGPT chat filed here" : " ChatGPT chats filed here")),
    element("span", { class: "pill" }, linked ? (state.available ? "Linked" : "Check link") : "Local only"));
  const card = element("section", { class: "panel bridge-card" }, summary);
  const handoff = element("div", { hidden: true, class: "panel bridge-draft" });
  const reloadButton = () => button("Reload list", reload);
  const footerReload = reloadButton();
  const openChat = () => element("a", {
    href: "https://chatgpt.com/", target: "_blank", rel: "noopener noreferrer", class: "button",
  }, "Open ChatGPT ↗");
  const busy = (label, task, primary = false) => button(label, async e => {
    const control = e.currentTarget;
    control.disabled = true;
    try { await task(); }
    catch (error) { announce(error.message, true); }
    finally { control.disabled = false; }
  }, primary ? "button primary" : "button");
  async function commit(action, data, message) {
    await post(action, data);
    await reload();
    announce(message);
  }
  function reveal(node) {
    node.hidden = false;
    node.setAttribute("tabindex", "-1");
    node.focus({ preventScroll: true });
    node.scrollIntoView({block: "nearest"});
  }

  // The Mac opens a draft. No ChatGPT write is performed by a browser request.
  async function draft(prompt, token) {
    const status = note("Opening Codex…");
    status.setAttribute("role", "status");
    const input = element("textarea", {readonly: true, rows: 5, "aria-label": "Codex prompt"}, prompt);
    const manual = element("details", {}, element("summary", {}, "View prompt"), field("Codex prompt", input));
    const copy = button("Copy prompt", async () => {
      try {
        await navigator.clipboard.writeText(prompt);
        status.textContent = "Copied. Paste into a local Codex chat in this library’s folder.";
      } catch {
        manual.open = true;
        input.focus();
        input.select();
        status.textContent = "Copy the selected prompt and paste it in Codex.";
      }
    });
    footerReload.hidden = true;
    handoff.replaceChildren(element("h2", {}, token ? "Send in Codex to move chats" : "Finish the refresh in Codex"),
      note(token ? "Send only if you approve these moves. The draft expires in 30 minutes." :
        "Press Send in Codex to check project names and chat membership. No chats will move."),
      note("When Codex finishes, return here and choose Reload list."), status,
      actions(reloadButton(), copy, token && busy("Cancel draft", () =>
        commit("cancel", {}, "Unsent move draft canceled."))), manual);
    reveal(handoff);
    try {
      await api("project-sync/open", {workspace: code, token});
      status.textContent = "If the draft is blank, use Copy prompt.";
    } catch (error) { status.textContent = error.message; }
  }
  const refresh = (primary = true) => busy("Refresh with Codex", () => draft(state.prompt), primary);

  function step(number, title, description, control) {
    card.append(element("div", {class: "bridge-step"},
      element("span", {class: "bridge-number"}, number),
      element("div", {}, strong(title), note(description)), control));
  }

  function choose() {
    const normalize = s => s.trim().toLowerCase();
    const matches = choices.filter(c => normalize(c.name) === normalize(project.title));
    const match = matches.length === 1 && !matches[0].used ? matches[0] : null;
    const names = choices.map(c => normalize(c.name));
    const select = element("select", {}, element("option", {value: ""}, "Choose a ChatGPT project"),
      choices.map(({id, name, used, count}) => {
        const duplicate = names.indexOf(normalize(name)) !== names.lastIndexOf(normalize(name));
        return element("option", {value: id, disabled: used, selected: id === match?.id},
          name, duplicate ? " · …" + id.slice(-8) : "", " · ", count, count === 1 ? " chat" : " chats",
          used ? " · already linked" : "");
      }));
    const save = busy("Link projects", () =>
      commit("link", {target: select.value}, "Projects linked on this Mac. No chats moved."), true);
    save.disabled = !select.value;
    select.addEventListener("change", () => { save.disabled = !select.value; });
    const chooser = element("div", {class: "form bridge-choose", hidden: !matches.length},
      field("ChatGPT project", select), note("Linking saves a connection on this Mac. No chats will move."), save);
    if (!updated || !matches.length) {
      step(1, updated ? "Create " + project.title + " in ChatGPT" : "Check ChatGPT for your project",
        (updated ? "No matching name among " + choices.length + " projects. " : "") +
        "If you need a new one, choose New project in ChatGPT.", openChat());
      step(2, "Refresh the project list", "Send the prepared draft in Codex, then come back here.", refresh());
      step(3, "Link the two projects", choices.length ?
        "You can also choose an existing ChatGPT project with a different name." :
        "After the refresh, reload this list to choose a project.",
      choices.length ? button("Choose project", () => { reveal(chooser); select.focus(); }) : null);
    } else {
      card.append(note(match ? "We found a matching name. Check the destination before linking." :
        "Check the matching names and choose an available project. Each can be linked once."));
    }
    if (choices.length) card.append(chooser);
    if (matches.length) card.append(actions(refresh(false), openChat()));
  }

  function review(rows, outgoing) {
    const section = element("section", {class: "panel bridge-card"});
    const selected = new Set();
    const checkboxes = [];
    const next = button(outgoing ? "Review moves" : "Review local filing", confirm, "button primary");
    const total = element("span", {"aria-live": "polite"});
    const all = button("Select all", () => {
      const clear = selected.size > 0;
      for (const [i, input] of checkboxes.entries()) {
        input.checked = !clear && i < limit;
        if (input.checked) selected.add(rows[i].id);
        else selected.delete(rows[i].id);
      }
      update();
    });
    function update() {
      next.disabled = selected.size === 0;
      total.textContent = selected.size + " selected";
      all.textContent = selected.size ? "Clear selection" : rows.length > limit ? "Select first " + limit : "Select all";
      for (const input of checkboxes) input.disabled = !input.checked && selected.size >= limit;
    }
    function title(row) {
      return element("span", {dir: "auto"}, row.title || "Untitled chat", row.archived && " · Archived");
    }
    const options = rows.map(row => {
      const input = element("input", {type: "checkbox", onchange: () => {
        if (input.checked) selected.add(row.id);
        else selected.delete(row.id);
        update();
      }});
      checkboxes.push(input);
      return element("label", {class: "bridge-item"}, input, title(row));
    });
    function edit() {
      section.replaceChildren(element("h2", {}, outgoing ? "Move to ChatGPT project" : "File locally", " · ", rows.length),
        note(outgoing ? "These chats are already in your ChatGPT account, outside a project. Choose which to move into “" +
          linked.name + "”." : "These chats belong to “" + linked.name + "” in ChatGPT. Select local Inbox copies to file here."),
        actions(all, total), element("div", {class: "bridge-items"}, options), actions(next));
      update();
    }
    function confirm() {
      const ids = [...selected];
      const label = ids.length === 1 ? " chat" : " chats";
      const apply = busy(outgoing ? "Prepare move in Codex" : "File on this Mac", async () => {
        if (!outgoing) return commit("file", {ids}, "Selected chats filed locally. ChatGPT is unchanged.");
        const plan = await post("plan", {ids});
        section.replaceChildren(element("h2", {}, "Move draft ready"),
          note(ids.length + label + " for “" + linked.name + "”. Send the draft in Codex to approve."));
        await draft(plan.prompt, plan.token);
      }, true);
      section.replaceChildren(element("h2", {}, outgoing ? "Review move to ChatGPT" : "Review local filing"),
        note(ids.length + label + " → ", strong(outgoing ? linked.name : project.title),
          outgoing ? " in ChatGPT" : " on this Mac"),
        note(outgoing ? "Sending the draft changes the original chats in ChatGPT. Check who has access to the project first. Chats already in a project will be skipped." :
          "Only local Inbox assignments change. The original chats stay where they are."),
        element("ol", {class: "bridge-items"}, rows.filter(r => selected.has(r.id)).map(r => element("li", {}, title(r)))),
        actions(apply, button("Back", edit)));
      reveal(section);
    }
    edit();
    return section;
  }

  const sections = [];
  if (!linked) choose();
  else {
    const unlink = busy("Unlink projects", () =>
      commit("unlink", {}, "Link removed. All chats stayed in place."));
    card.append(note("ChatGPT project · ", strong(linked.name)),
      state.available ? note(state.same, " in both projects · ", state.incoming.length, " to file locally · ",
        state.outgoing.length, " available to move in ChatGPT") :
        note("This project is missing or renamed. Refresh or unlink it and choose again."),
      actions(refresh(), openChat()),
      element("details", {}, element("summary", {}, "Manage link"),
        note("Unlinking cancels pending drafts and keeps all chat assignments in place."), unlink));
    if (state.pending) {
      sections.push(element("section", { class: "panel bridge-card" },
        element("h2", {}, "Move draft pending"),
        note("The draft covers ", state.pending, state.pending === 1 ? " chat. " : " chats. ",
          "Send in Codex to approve or cancel here to start over. If you already sent it, wait for Codex to finish and reload."),
        actions(busy("Cancel draft", () => commit("cancel", {}, "Unsent move draft canceled.")))));
    } else if (state.available) {
      if (state.other || state.unknown || state.elsewhere) card.append(note("Left out of review · ",
        state.other, " in another ChatGPT project · ", state.elsewhere, " filed elsewhere locally · ",
        state.unknown, " unavailable in ChatGPT"));
      if (state.missing) card.append(note(state.missing, " missing from this library. Use View scan results → Review ChatGPT sync to bring in new conversations."));
      if (state.outgoing.length) sections.push(review(state.outgoing, true));
      if (state.incoming.length) sections.push(review(state.incoming, false));
      if (!sections.length) card.append(note("No eligible chats to review."));
    }
  }
  const stamp = updated ? "Project list updated " + new Date(updated * 1000).toLocaleString() : "No project list yet";
  return [head(linked ? "Review each change before filing or moving chats." :
    "Link a project first. You’ll choose which chats to move."),
    element("div", {class: "stack bridge"}, picker, card, handoff,
      actions(note(stamp), footerReload, guideLink("#chatgpt", "Linking guide")),
      !linked && note("Linking saves a connection on this Mac. Chats stay where they are until you approve a move."),
      sections)];
}
