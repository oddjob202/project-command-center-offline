"use strict";

const main = document.querySelector("#main");
const notice = document.querySelector("#notice");
const search = document.querySelector("#query");
const importer = document.querySelector("#import-files");
const importButton = document.querySelector("#import-button");
const brandTitle = document.querySelector("#brand-title");
const dragType = "application/x-command-center-conversation";
const sourceNames = { codex: "Codex", chatgpt: "ChatGPT" };
const defaultWorkspaceName = "Project Command Center";
const conversationSorts = new Map([
  ["newest", "Date updated · newest first"],
  ["oldest", "Date updated · oldest first"],
  ["created-newest", "Date created · newest first"],
  ["created-oldest", "Date created · oldest first"],
  ["name-az", "Name A–Z"],
  ["name-za", "Name Z–A"],
  ["source", "Source"],
]);

let workspace;
let projects;
let currentView = 0;
let workspaceNameRevision = 0;
let stopListScroll;
let lastConversationHref = "#conversations";
let importingImageZip = false;

function element(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) {
      node.addEventListener(key.slice(2), value);
    } else {
      node.setAttribute(key, value === true ? "" : value);
    }
  }
  for (const child of children.flat(Infinity)) {
    if (child !== null && child !== undefined && child !== false) node.append(child);
  }
  return node;
}

function link(text, href, className) {
  return element("a", { href, class: className }, text);
}

function button(text, action, className = "button", extra = {}) {
  return element("button", { class: className, type: "button", onclick: action, ...extra }, text);
}

function icon(text, style = "word") {
  return element("span", { class: `project-icon ${style}`, "aria-hidden": "true" }, text);
}

async function api(path, data, contentType = "application/json") {
  const options = data === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": contentType, "X-Command-Center": "local" },
    body: data instanceof Blob ? data : JSON.stringify(data),
  };
  const response = await fetch(`/api/${path}`, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "The workspace request failed.");
  return result;
}

function announce(value, error = false) {
  notice.hidden = !value;
  notice.textContent = value;
  notice.classList.toggle("error", error);
}

function route() {
  const [pathname, query = ""] = location.hash.slice(1).split("?");
  const [view = "overview", id] = (pathname || "overview").split("/");
  const params = new URLSearchParams(query);
  return {
    view, id,
    page: Math.max(1, Number(params.get("page")) || 1),
    query: (params.get("q") || "").slice(0, 150),
    sort: conversationSorts.has(params.get("sort")) ? params.get("sort") : "newest",
    layout: params.get("layout") === "icons" ? "icons" : "list",
    createdFrom: calendarDate(params.get("from")),
    createdThrough: calendarDate(params.get("through")),
    album: params.get("album") || "",
    project: params.get("project") || "",
  };
}

function navItem(label, href, symbol = "", active = false, count) {
  return element("a", {
    href, class: `navlink${active ? " current" : ""}`, "aria-current": active ? "page" : null,
  },
  symbol && element("span", { class: "nav-icon", "aria-hidden": "true" }, symbol),
  label,
  count !== undefined && element("span", { class: "nav-count" }, count));
}

function navigation(view) {
  document.querySelector("#navigation").replaceChildren(
    navItem("Overview", "#overview", "◫", view.view === "overview"),
    navItem("Projects", "#projects", "▰", ["project", "projects"].includes(view.view)),
    navItem("Conversations", "#conversations", "▤", ["thread", "conversations", "scan"].includes(view.view)),
    navItem("Images", "#images", "▧", view.view === "images"),
    navItem("Inbox", "#inbox", "▣", view.view === "inbox", workspace.counts.inbox),
  );
  document.querySelector("#codex-folders").replaceChildren(
    element("div", { class: "folder-nav-heading" },
      element("a", { href: "#codex-folders", class: "overline",
        "aria-current": view.view === "codex-folders" ? "page" : null }, "Codex folders"),
      newFolderLink()),
    element("div", { class: "folder-nav-items" },
      workspace.codex_folders.map(folder => {
        const current = view.view === "codex-folder" && view.id === folder.id;
        return element("div", { class: "folder-nav-row" },
          element("a", {
            href: folderHref(folder), class: `navlink${current ? " current" : ""}`,
            "aria-current": current ? "page" : null,
          },
          element("span", { class: folder.state === "unavailable" ? "folder-dot unavailable" : "folder-dot",
            "aria-hidden": "true" }),
          element("span", { class: "folder-nav-name" }, folder.name)),
          removeFolderButton(folder));
      })),
  );
}

function sectionHead(title, subtitle, action) {
  return element("div", { class: "section-head" },
    element("div", {}, element("h2", {}, title), subtitle && element("p", {}, subtitle)), action);
}

function pageHeading(title, subtitle, crumb) {
  return element("header", { class: "page-heading" },
    crumb, element("h1", {}, title), subtitle && element("p", {}, subtitle));
}

function empty(text) {
  return element("p", { class: "panel empty" }, text);
}

function projectCard(project) {
  return element("a", { class: "project-card", href: `#project/${project.id}` },
    element("div", { class: "row" },
      icon(project.title[0], project.icon),
      element("span", { class: "pill" },
        project.status === "In progress" && element("span", { class: "status-dot" }), project.status)),
    element("h3", {}, project.title),
    element("p", { class: "line" }, project.objective || "Add a project objective."),
    element("footer", {},
      element("span", {}, project.parent ? projects[project.parent].title : workspace.collections[project.collection]),
      element("span", { "aria-hidden": "true" }, "→")),
  );
}

function metric(value, label, glyph, href) {
  return element("a", { class: "metric", href },
    element("span", { class: "metric-icon", "aria-hidden": "true" }, glyph),
    element("span", {}, element("strong", {}, value), element("small", {}, label)));
}

const threadDate = new Intl.DateTimeFormat("en", { dateStyle: "medium" });

function threadMeta(item, includeProject = true) {
  const parts = [sourceNames[item.source]];
  if (item.archived) parts.push("Archived");
  if (includeProject && item.project_id) parts.push(projects[item.project_id]?.title || "Assigned");
  if (item.created) parts.push(`Created ${threadDate.format(new Date(item.created * 1000))}`);
  if (item.updated && item.updated !== item.created) {
    parts.push(`Updated ${threadDate.format(new Date(item.updated * 1000))}`);
  }
  return parts.join(" · ");
}

function activity(item) {
  return element("a", { class: "activity", href: `#thread/${item.id}` },
    icon(sourceNames[item.source][0], item.source === "codex" ? "tool" : "word"),
    element("span", {}, element("strong", {}, item.title), element("small", {}, threadMeta(item))));
}

function displayWorkspaceName(name) {
  document.title = name;
  brandTitle.textContent = name === defaultWorkspaceName ? "Command Center" : name;
}

function workspaceHeading() {
  const heading = element("h1", { class: "workspace-title" });
  function readMode(name, focus = false) {
    const title = button(name, () => editMode(name), "workspace-title-button", { title: "Rename workspace" });
    heading.replaceChildren(title);
    if (focus) title.focus({ preventScroll: true });
  }

  function editMode(original) {
    const input = element("input", {
      class: "workspace-title-input", type: "text", maxlength: 80, autocomplete: "off",
      value: original, placeholder: defaultWorkspaceName, "aria-label": "Workspace name",
    });
    let finished = false;
    async function save(focus) {
      if (finished) return;
      finished = true;
      const name = input.value.trim();
      if ((name || defaultWorkspaceName) === original) {
        readMode(original, focus);
        return;
      }
      input.readOnly = true;
      try {
        const saved = await api("workspace/name", { name });
        workspaceNameRevision++;
        workspace.workspace_name = saved.name;
        displayWorkspaceName(saved.name);
        if (heading.isConnected) readMode(saved.name, focus);
        else if (route().view === "overview") await show({ reload: true });
      } catch (error) {
        displayWorkspaceName(workspace.workspace_name);
        if (heading.isConnected) readMode(workspace.workspace_name, focus);
        announce(error.message, true);
      }
    }
    input.addEventListener("input", () => displayWorkspaceName(input.value.trim() || defaultWorkspaceName));
    input.addEventListener("blur", () => save(false));
    input.addEventListener("keydown", event => {
      if (event.isComposing || finished) return;
      if (event.key === "Enter") {
        event.preventDefault();
        save(true);
      } else if (event.key === "Escape") {
        event.preventDefault();
        finished = true;
        displayWorkspaceName(original);
        readMode(original, true);
      }
    });
    heading.replaceChildren(input);
    input.focus({ preventScroll: true });
    input.select();
  }

  readMode(workspace.workspace_name);
  return heading;
}

function overview() {
  const firstRun = !workspace.projects.length && !workspace.recent.length;
  return [
    element("header", { class: "hero" },
      element("div", { class: "hero-copy" },
        element("p", { class: "overline" }, "Workspace overview"),
        workspaceHeading(),
        element("p", {}, "Bring in your conversations and organize them into projects.")),
      bannerAppearance.controls()),
    element("div", { class: "metrics" },
      metric(workspace.counts.projects, "Projects", "▰", "#projects"),
      metric(workspace.counts.codex + workspace.counts.chatgpt, "Conversations", "▤", "#conversations"),
      metric(workspace.counts.inbox, "Unfiled", "▣", "#inbox")),
    firstRun && element("div", { class: "project-grid wide" },
      element("section", { class: "panel setup-card" },
        element("h2", {}, "Bring in conversations"),
        element("p", { class: "muted" }, "Use your signed-in Codex app, or choose Import JSON for an extracted ChatGPT export."),
        element("div", { class: "row-actions" }, link("Scan with Codex", "#scan", "button primary"))),
      element("section", { class: "panel setup-card" },
        element("h2", {}, "Start a project"),
        element("p", { class: "muted" }, "Create a project to group chats and records. Link existing folders with + beside Codex folders."),
        element("div", { class: "row-actions" }, link("New project", "#projects/new", "button")))),
    !firstRun && element("div", { class: "dashboard" },
      element("section", {},
        sectionHead("Projects", "", link("View all projects →", "#projects")),
        workspace.featured.length
          ? element("div", { class: "project-grid" }, workspace.featured.map(id => projectCard(projects[id])))
          : link("New project", "#projects/new", "button")),
      element("aside", {},
        element("section", { class: "side-panel" },
          sectionHead("Recent threads", "", link("View all →", "#conversations")),
          element("div", { class: "panel activity-list" }, workspace.recent.map(activity))),
        element("section", { class: "side-panel" },
          sectionHead("Inbox"),
          element("div", { class: "panel inbox-summary" },
            element("p", {}, "Review suggested project matches and assign unfiled conversations."),
            link("Review inbox →", "#inbox", "button"))))),
  ];
}

function projectTree(project) {
  const children = workspace.projects.filter(candidate => candidate.parent === project.id);
  return element("div", { class: "tree-branch" },
    projectCard(project),
    children.length > 0 && element("div", { class: "child-projects stack" }, children.map(projectTree)));
}

function projectIndex(collection) {
  const selected = workspace.collections[collection] ? collection : null;
  const displayed = selected ? [[selected, workspace.collections[selected]]] : Object.entries(workspace.collections);
  const chip = (label, id) => link(
    label, id ? `#projects/${id}` : "#projects", `button${selected === id ? " current" : ""}`,
  );
  return [
    pageHeading("Projects", "Browse collections and open related projects."),
    element("div", { class: "row-actions" }, link("New project", "#projects/new", "button primary")),
    Object.keys(workspace.collections).length > 1 && element("nav", { class: "group-navigation", "aria-label": "Filter projects by collection" },
      chip("All collections", null), Object.entries(workspace.collections).map(([id, name]) => chip(name, id))),
    workspace.projects.length ? displayed.map(([id, name]) => element("section", { class: "listing-group" },
      sectionHead(name),
      element("div", { class: "project-grid wide" },
        workspace.projects.filter(project => project.collection === id && !project.parent).map(projectTree))))
      : element("p", { class: "muted" }, "Create your first project to start filing conversations."),
  ];
}

function createProjectView() {
  return [
    pageHeading("New project", "", element("div", { class: "crumb" }, link("← Projects", "#projects"))),
    element("div", { class: "detail-layout" }, element("section", { class: "panel" },
      element("form", { class: "form", onsubmit: async event => {
        const control = event.currentTarget.querySelector("button");
        const { title, objective, parent } = submitted(event);
        control.disabled = true;
        try {
          const project = await api("projects", { title, objective, parent: parent || null });
          announce("Project created.");
          location.hash = `#project/${project.id}`;
        } catch (error) {
          announce(error.message, true);
        } finally {
          control.disabled = false;
        }
      } }, field("Project name", textInput("title", "", 100)),
      field("Objective", textInput("objective", "", 2000, true)),
      workspace.projects.length > 0 && field("Parent project", element("select", { name: "parent" },
        element("option", { value: "" }, "Top-level project"),
        workspace.projects.map(project => element("option", { value: project.id }, project.title)))),
      element("button", { type: "submit", class: "button primary" }, "Create project")))),
  ];
}

function suggestionLine(item) {
  if (!item.suggestion) return null;
  const suggested = projects[item.suggestion.project].title;
  const field = item.suggestion.field === "title" ? "title" : "message text";
  return element("p", { class: "suggestion" }, `Suggested ${suggested} · “${item.suggestion.phrase}” in ${field}`);
}

async function change(path, data, message) {
  try {
    await api(path, data);
    announce(message);
    await show({ reload: true });
  } catch (error) {
    announce(error.message, true);
  }
}

function folderHref(folder) {
  return `#codex-folder/${folder.id}`;
}

function newFolderLink() {
  return element("a", { href: "#codex-folder/new", class: "square-button",
    "aria-label": "Add Codex folder", title: "Add Codex folder" }, "+");
}

function folderState(folder) {
  return { empty: "Empty folder", populated: "Contains files or subfolders", unavailable: "Folder unavailable" }[folder.state];
}

function removeFolderButton(folder) {
  return button("−", () => removeCodexFolder(folder), "square-button", {
    "aria-label": `Remove ${folder.name}`,
    disabled: !folder.removable,
    title: folder.removable ? "Remove empty folder" : folderState(folder),
  });
}

async function removeCodexFolder(folder) {
  if (!folder.removable) return;
  const question = folder.managed
    ? `Delete the empty folder “${folder.name}” from this Mac?`
    : `Remove the listing for empty folder “${folder.name}” from Command Center?`;
  if (!window.confirm(question)) return;
  try {
    await api("codex-folders/remove", { id: folder.id });
    announce(folder.managed ? "Empty folder removed." : "Folder listing removed.");
    if (location.hash === folderHref(folder)) location.hash = "#codex-folders";
    else await show({ reload: true });
  } catch (error) {
    announce(error.message, true);
    await show({ reload: true });
  }
}

function codexFolderIndex() {
  return [
    pageHeading("Codex folders", "Open a local workspace in Codex or Finder."),
    element("div", { class: "row-actions folder-index-actions" },
      link("Add Codex folder", "#codex-folder/new", "button primary")),
    workspace.codex_folders.length
      ? element("div", { class: "thread-list" }, workspace.codex_folders.map(folder =>
        element("article", { class: "thread-row" },
          icon("▰", "tool"),
          element("div", { class: "thread-content" },
            link(folder.name, folderHref(folder), "thread-title"),
            element("p", { class: "thread-meta" }, folderState(folder)),
            element("p", { class: "thread-meta" }, folder.path)),
          removeFolderButton(folder))))
      : empty("There are no Codex folders in this workspace."),
  ];
}

async function saveCodexFolder(endpoint, data, submit, message) {
  submit.disabled = true;
  try {
    const folder = await api(endpoint, data);
    if (folder.cancelled) {
      announce("");
      return;
    }
    announce(folder.already_listed ? "This folder is already in Command Center." : message);
    location.hash = folderHref(folder);
  } catch (error) {
    announce(error.message, true);
  } finally {
    submit.disabled = false;
  }
}

function addCodexFolderView() {
  return [
    pageHeading("Add Codex folder", "", element("div", { class: "crumb" },
      link("Codex folders", "#codex-folders"))),
    element("div", { class: "detail-layout" },
      element("section", { class: "panel folder-card" },
        element("h2", {}, "Use an existing folder"),
        element("p", { class: "folder-state" }, "Add a project at its current location."),
        element("div", { class: "row-actions" },
          button("Choose folder…", event => {
            announce("Choose a folder in the macOS dialog.");
            saveCodexFolder("codex-folders/choose", {}, event.currentTarget, "Existing folder added.");
          }, "button primary")),
        element("details", {},
          element("summary", {}, "Enter a folder path"),
          element("form", { class: "form", onsubmit: event => {
            const submit = event.currentTarget.querySelector('button[type="submit"]');
            const { path } = submitted(event);
            saveCodexFolder("codex-folders/attach", { path: path.trim() }, submit, "Existing folder added.");
          } },
          field("Folder path", element("input", {
            name: "path", maxlength: 4096, required: true, autocomplete: "off", placeholder: "~/Documents/My Project",
          })),
          element("button", { type: "submit", class: "button" }, "Add existing folder")))),
      element("section", { class: "panel folder-card" },
        element("h2", {}, "Create a new folder"),
        element("p", { class: "folder-detail-path" }, "Create in ", workspace.codex_folder_root),
        element("form", { class: "form", onsubmit: event => {
          const submit = event.currentTarget.querySelector('button[type="submit"]');
          const { name } = submitted(event);
          saveCodexFolder("codex-folders", { name }, submit, "Folder created. Open it in Codex to start working.");
        } },
        field("Folder name", textInput("name", "", 80)),
        element("button", { type: "submit", class: "button" }, "Create folder")))),
  ];
}

async function codexFolderView(id) {
  const folder = await api(`codex-folder?id=${encodeURIComponent(id || "")}`);
  const unavailable = folder.state === "unavailable";
  const githubLink = (label, suffix) => element("a", {
    class: "button", href: folder.github + suffix, target: "_blank", rel: "noopener noreferrer",
  }, label + " ↗");
  return [
    pageHeading(folder.name, folder.path,
      element("div", { class: "crumb" }, link("Codex folders", "#codex-folders"))),
    element("div", { class: "detail-layout" },
      element("section", { class: "panel folder-card" },
        element("div", { class: "section-head" }, element("h2", {}, "Workspace folder"), removeFolderButton(folder)),
        element("p", { class: "folder-state" }, folderState(folder)),
        element("div", { class: "row-actions" },
          button("Open in Codex", () => change("codex-folders/open",
            { id, application: "codex" }, "Folder opened in Codex."), "button primary", { disabled: unavailable }),
          button("Open in Finder", () => change("codex-folders/open",
            { id, application: "finder" }, "Folder opened in Finder."), "button", { disabled: unavailable }))),
      element("section", { class: "panel folder-card" },
        element("h2", {}, "GitHub collaboration"),
        element("p", { class: "muted" }, "Link a repository to work on the code together."),
        element("form", { class: "form", onsubmit: event => {
          const { url } = submitted(event);
          change("codex-folders/github", { id, url }, url.trim() ? "GitHub repository linked." : "GitHub link cleared.");
        } },
        field("Repository URL", element("input", { type: "url", name: "url", maxlength: 200,
          value: folder.github || "", placeholder: "https://github.com/owner/repository" })),
        element("button", { type: "submit", class: "button" }, "Save link")),
        folder.github && element("div", { class: "row-actions" },
          githubLink("Repository", ""), githubLink("Pull requests", "/pulls"), githubLink("Manage access", "/settings/access")))),
  ];
}

function assign(id, project) {
  change("assign", { id, project }, project ? `Assigned to ${projects[project].title}.` : "Moved to the inbox.");
}

function threadRow(item, inbox = false) {
  const dragstart = inbox ? event => {
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData(dragType, String(item.id));
    event.dataTransfer.setData("text/plain", item.title);
  } : undefined;
  return element("article", { class: "thread-row", draggable: inbox ? "true" : undefined, ondragstart: dragstart },
    icon(sourceNames[item.source][0], item.source === "codex" ? "tool" : "word"),
    element("div", { class: "thread-content" },
      link(item.title, `#thread/${item.id}`, "thread-title"),
      element("p", { class: "thread-meta" }, threadMeta(item)),
      inbox && suggestionLine(item)),
    inbox && item.suggestion && element("div", { class: "row-actions" },
      button("Approve", () => assign(item.id, item.suggestion.project), "button small-button", {
        "aria-label": `Approve ${projects[item.suggestion.project].title} for ${item.title}`,
      })),
  );
}

function threadList(items, text, inbox = false) {
  return items.length
    ? element("div", { class: "thread-list" }, items.map(item => threadRow(item, inbox)))
    : empty(text);
}

function pagination(path, page, more, query) {
  if (!more && page === 1) return null;
  const href = number => {
    const params = new URLSearchParams({ page: String(number) });
    if (query) params.set("q", query);
    return `${path}?${params}`;
  };
  return element("nav", { class: "pagination", "aria-label": "Result pages" },
    page > 1 ? link("← Previous", href(page - 1), "button") : element("span"),
    element("span", {}, `Page ${page}`),
    more ? link("Next →", href(page + 1), "button") : element("span"));
}

function dropCard(project) {
  const toggle = event => {
    if (!Array.from(event.dataTransfer.types).includes(dragType)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "move";
    event.currentTarget.classList.add("drop-target");
  };
  return element("a", {
    class: "drop-card", href: `#project/${project.id}`,
    ondragover: toggle,
    ondragleave: event => event.currentTarget.classList.remove("drop-target"),
    ondrop: event => {
      event.preventDefault();
      event.currentTarget.classList.remove("drop-target");
      const id = Number(event.dataTransfer.getData(dragType));
      if (Number.isSafeInteger(id) && id > 0) assign(id, project.id);
    },
  },
  element("span", { class: `collection-dot dot-${project.collection}`, "aria-hidden": "true" }),
  element("span", {}, project.title));
}

async function inboxView(page) {
  const result = await api(`conversations?inbox=1&page=${page}`);
  return [
    pageHeading("Inbox", `${workspace.counts.inbox} unfiled conversations. Review a suggestion or open a thread to choose a project.`),
    element("div", { class: "inbox-layout" },
      element("section", {}, threadList(result.items, "All conversations have been assigned.", true),
        pagination("#inbox", page, result.has_more)),
      element("aside", { class: "panel drop-targets" },
        sectionHead("Assign to project"),
        workspace.projects.length
          ? element("p", { class: "aside-copy" }, "Drop a conversation on a project below.")
          : link("New project", "#projects/new", "button"),
        element("div", { class: "drop-list" }, workspace.projects.map(dropCard)))),
  ];
}

function calendarDate(value) {
  return value && /^\d{4}-\d{2}-\d{2}$/.test(value) && Number.isFinite(Date.parse(`${value}T00:00:00`)) ? value : "";
}

function dateBoundary(value, includeDay = false) {
  const date = new Date(`${value}T00:00:00`);
  if (includeDay) date.setDate(date.getDate() + 1);
  return String(Math.floor(date.getTime() / 1000));
}

function conversationHref(source, { sort, query, layout, createdFrom, createdThrough }) {
  const params = new URLSearchParams();
  if (sort !== "newest") params.set("sort", sort);
  if (query) params.set("q", query);
  if (layout === "icons") params.set("layout", "icons");
  if (createdFrom) params.set("from", createdFrom);
  if (createdThrough) params.set("through", createdThrough);
  const path = source ? `#conversations/${source}` : "#conversations";
  const suffix = params.toString();
  return suffix ? `${path}?${suffix}` : path;
}

function sourceTabs(selected, filters) {
  return element("nav", { class: "tabs", "aria-label": "Conversation sources" },
    [["", "All sources"], ["chatgpt", "ChatGPT"], ["codex", "Codex"]].map(([source, label]) =>
      element("a", {
        class: `button${source === selected ? " current" : ""}`,
        "aria-current": source === selected ? "page" : null,
        href: conversationHref(source, filters),
      }, label, source && ` · ${workspace.counts[source]}`)));
}

function appendOnScroll(section, first, noun, fetchPage, appendItems) {
  if (!first.has_more) return section;

  const viewNumber = currentView;
  const shown = new Set(first.items.map(item => item.id));
  let nextPage = 2;
  const status = element("p", { class: "muted", role: "status" });
  const more = button(`Load more ${noun}`, loadMore);
  const footer = element("div", { class: "batch-more" }, more, status);
  const observer = typeof IntersectionObserver === "function"
    ? new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) loadMore();
    }, { rootMargin: "0px 0px 280px 0px" })
    : null;

  async function loadMore() {
    if (viewNumber !== currentView || !section.isConnected || more.disabled) return;
    observer?.unobserve(footer);
    more.disabled = true;
    status.textContent = `Loading more ${noun}…`;
    try {
      const result = await fetchPage(nextPage);
      if (viewNumber !== currentView) return;
      nextPage++;
      const rows = [];
      for (const item of result.items) {
        if (shown.has(item.id)) continue;
        shown.add(item.id);
        rows.push(item);
      }
      appendItems(rows);
      if (result.has_more) {
        status.textContent = "";
        observer?.observe(footer);
      } else {
        observer?.disconnect();
        more.remove();
        status.textContent = `Showing all ${shown.size} ${noun}.`;
      }
    } catch {
      status.textContent = `Couldn’t load more ${noun}. Try again.`;
    } finally {
      more.disabled = false;
    }
  }

  requestAnimationFrame(() => {
    if (viewNumber !== currentView || !section.isConnected || !observer) return;
    stopListScroll = () => observer.disconnect();
    observer.observe(footer);
  });
  section.append(footer);
  return section;
}

function threadTile(item) {
  const heading = item.source === "codex" ? "⌘" : "✦";
  return element("a", { class: "project-card thread-tile", href: `#thread/${item.id}` },
    icon(heading, item.source === "codex" ? "tool" : "word"),
    element("h3", {}, item.title), element("p", { class: "thread-meta" }, threadMeta(item)));
}

function scrollingConversationList(first, params, emptyMessage, layout) {
  const isGrid = layout === "icons";
  const renderItem = isGrid ? threadTile : item => threadRow(item);
  const list = first.items.length
    ? element("div", { class: isGrid ? "thread-tiles" : "thread-list" }, first.items.map(renderItem))
    : empty(emptyMessage);
  const section = element("section", { "aria-label": "Conversations" }, list);
  return appendOnScroll(section, first, "conversations", page => {
    params.set("page", String(page));
    return api(`conversations?${params}`);
  }, items => list.append(...items.map(renderItem)));
}

function creationFilter(source, filters) {
  const from = element("input", { type: "date", value: filters.createdFrom, min: "1970-01-01", max: "9999-12-31" });
  const through = element("input", { type: "date", value: filters.createdThrough, min: "1970-01-01", max: "9999-12-31" });
  const active = filters.createdFrom || filters.createdThrough;
  return element("details", { class: "creation-filter", open: !!active },
    element("summary", {}, "Date created"),
    element("form", { class: "creation-range", onsubmit: event => {
      event.preventDefault();
      if (from.value && through.value && from.value > through.value) {
        announce("Choose an end date on or after the start date.", true);
        return;
      }
      announce("");
      location.hash = conversationHref(source, { ...filters, createdFrom: from.value, createdThrough: through.value });
    } }, field("Created from", from), field("Created through", through),
    element("button", { class: "button", type: "submit" }, "Apply dates"),
    active && link("Clear dates", conversationHref(source, { ...filters, createdFrom: "", createdThrough: "" }), "button")));
}

async function conversationsView(filters) {
  const { id, query, sort, layout, createdFrom, createdThrough } = filters;
  const source = Object.hasOwn(sourceNames, id) ? id : "";
  const params = new URLSearchParams({ source, sort });
  if (query) params.set("q", query);
  if (createdFrom) params.set("created_after", dateBoundary(createdFrom));
  if (createdThrough) params.set("created_before", dateBoundary(createdThrough, true));
  lastConversationHref = conversationHref(source, filters);
  const result = await api(`conversations?${params}`);
  const sortControl = element("select", { onchange: event => {
    location.hash = conversationHref(source, { ...filters, sort: event.currentTarget.value });
  } }, [...conversationSorts].map(([value, label]) =>
    element("option", { value, selected: value === sort }, label)));
  const subtitle = source === "codex" ? "Browse your Codex conversations and open the original thread when you need it."
    : "Browse ChatGPT and Codex conversations in your local catalog.";
  return [
    pageHeading("Conversations", subtitle),
    element("div", { class: "conversation-toolbar" },
      sourceTabs(source, filters),
      element("nav", { class: "conversation-layout", "aria-label": "Conversation view" },
        [["list", "List"], ["icons", "Icons"]].map(([value, label]) => element("a", {
          href: conversationHref(source, { ...filters, layout: value }),
          class: `button${layout === value ? " primary" : ""}`, "aria-current": layout === value ? "true" : null,
        }, label))),
      field("Sort by", sortControl)),
    creationFilter(source, filters),
    scrollingConversationList(result, params,
      source === "chatgpt" && !createdFrom && !createdThrough
        ? "Use Scan with Codex or Import JSON to add your ChatGPT conversations." : "No conversations found.", layout),
  ];
}

async function searchView({ page, query }) {
  if (!query) return [pageHeading("Search"), empty("Enter a project, conversation or record name in the search box.")];
  const result = await api(`conversations?${new URLSearchParams({ page: String(page), q: query })}`);
  return [
    pageHeading("Search results", `Matches for “${query}”`),
    result.projects?.length > 0 && element("section", { class: "listing-group" },
      sectionHead("Projects"), element("div", { class: "project-grid wide" }, result.projects.map(projectCard))),
    result.notes?.length > 0 && element("section", { class: "listing-group" },
      sectionHead("Project records"),
      element("div", { class: "thread-list" }, result.notes.map(note =>
        element("article", { class: "panel" }, link(note.title, `#project/${note.project_id}`, "thread-title"),
          element("p", { class: "thread-meta" }, `${projects[note.project_id].title} · ${note.kind}`),
          element("p", { class: "muted" }, note.body))))),
    element("section", { class: "listing-group" }, sectionHead("Conversations"),
      threadList(result.items, "No matching conversation titles or imported messages."),
      pagination("#search", page, result.has_more, query)),
  ];
}

function projectSelect(selected) {
  return element("select", { name: "project", "aria-label": "Project assignment" },
    element("option", { value: "", selected: !selected }, "Inbox · unassigned"),
    Object.entries(workspace.collections).map(([collection, label]) =>
      element("optgroup", { label }, workspace.projects.filter(project => project.collection === collection)
        .map(project => element("option", { value: project.id, selected: selected === project.id }, project.title)))));
}

function imageParams({ query, album, project, page }) {
  const params = new URLSearchParams();
  if (query) params.set("q", query);
  if (album) params.set("album", album);
  if (project) params.set("project", project);
  if (page > 1) params.set("page", String(page));
  return params;
}

function imageHref(filters) {
  const suffix = imageParams(filters).toString();
  return suffix ? `#images?${suffix}` : "#images";
}

function addImageFolderView() {
  async function addFolder(endpoint, data, control) {
    const viewNumber = currentView;
    control.disabled = true;
    try {
      const result = await api(endpoint, data);
      if (viewNumber !== currentView) return;
      if (result.cancelled) return announce("");
      announce(`Folder added. ${result.total} images in the library.`);
      location.hash = "#images";
    } catch (error) {
      announce(error.message, true);
    } finally {
      control.disabled = false;
    }
  }

  return [
    pageHeading("Add image folder", "Choose a folder or enter ~/.codex/generated_images if Codex saved images there.",
      element("div", { class: "crumb" }, link("Images", "#images"))),
    element("section", { class: "panel folder-card" },
      button("Choose folder…", event => {
        announce("Choose an image folder in the macOS dialog.");
        addFolder("images/choose", {}, event.currentTarget);
      }, "button primary"),
      element("details", {},
        element("summary", {}, "Enter a folder path"),
        element("form", { class: "form", onsubmit: event => {
          const control = event.currentTarget.querySelector('button[type="submit"]');
          const { path } = submitted(event);
          addFolder("images/attach", { path: path.trim() }, control);
        } },
        field("Image folder path", element("input", {
          name: "path", maxlength: 4096, required: true, autocomplete: "off", placeholder: "~/Pictures/ChatGPT",
        })),
        element("button", { type: "submit", class: "button" }, "Add folder")))),
  ];
}

function imagePicker(name, choices, selected = "") {
  return element("select", { name },
    choices.map(([value, label]) => element("option", { value, selected: selected === value }, label)));
}

function imageFilters(view, albums) {
  const projectChoices = workspace.projects.map(project => [project.id, project.title]);
  const album = imagePicker("album", [
    ["", "All albums"], ["unassigned", "No album"], ...albums.map(name => [`album:${name}`, name]),
  ], view.album);
  const project = imagePicker("project", [
    ["", "All projects"], ["unassigned", "Unassigned"], ...projectChoices,
  ], view.project);
  const query = element("input", {
    name: "query", type: "search", value: view.query, maxlength: 150, placeholder: "Name, album, or source",
  });
  const apply = () => {
    location.hash = imageHref({ query: query.value.trim(), album: album.value, project: project.value });
  };
  album.addEventListener("change", apply);
  project.addEventListener("change", apply);
  return element("form", { class: "image-toolbar", onsubmit: event => {
    event.preventDefault();
    apply();
  } }, field("Search images", query), field("Album filter", album), field("Project filter", project),
  element("button", { type: "submit", class: "button" }, "Search"));
}

function imageGallery(items) {
  const selected = new Set();
  const count = element("span", { class: "image-bulk-count", "aria-live": "polite" }, "0 selected");
  const albumMode = imagePicker("albumMode", [["keep", "Keep album"], ["set", "Set album"], ["clear", "Remove album"]]);
  const album = element("input", {
    name: "album", maxlength: 80, placeholder: "New or existing album", disabled: true,
    list: "existing-albums",
  });
  const project = imagePicker("project", [
    ["keep", "Keep project"], ["unassigned", "Unassign project"],
    ...workspace.projects.map(item => [item.id, item.title]),
  ], "keep");
  const apply = element("button", { type: "submit", class: "button primary", disabled: true }, "Apply");
  const selectAll = button("Select loaded", () => {
    const all = selected.size !== checks.size;
    for (const [id, checkbox] of checks) {
      checkbox.checked = all;
      if (all) selected.add(id);
      else selected.delete(id);
    }
    updateSelection();
  }, "button small-button");

  function updateSelection() {
    form.classList.toggle("has-selection", selected.size > 0);
    count.textContent = `${selected.size} selected`;
    selectAll.textContent = selected.size === checks.size ? "Clear selection" : "Select loaded";
    album.disabled = albumMode.value !== "set";
    apply.disabled = !selected.size || (albumMode.value === "set" && !album.value.trim())
      || (albumMode.value === "keep" && project.value === "keep");
  }
  albumMode.addEventListener("change", updateSelection);
  album.addEventListener("input", updateSelection);
  project.addEventListener("change", updateSelection);
  const checks = new Map();
  function card(item) {
    const checkbox = element("input", {
      type: "checkbox", "aria-label": `Select image ${item.name}`, onchange: event => {
        if (event.currentTarget.checked) selected.add(item.id);
        else selected.delete(item.id);
        updateSelection();
      },
    });
    checks.set(item.id, checkbox);
    const file = `/api/images/file?id=${item.id}`;
    const labels = [item.source, item.album, projects[item.project_id]?.title].filter(Boolean);
    const picture = element("img", { src: `${file}&thumbnail=1`, alt: item.name, loading: "lazy", decoding: "async" });
    picture.addEventListener("error", () => {
      if (picture.dataset.original) return;
      picture.dataset.original = "true";
      picture.src = file;
    });
    return element("article", { class: "image-card" },
      element("a", { href: file, target: "_blank", rel: "noopener",
        "aria-label": `Open original image ${item.name}` }, picture),
      element("div", { class: "image-card-details" },
        element("label", { class: "image-checkbox" }, checkbox),
        element("div", {},
          element("h3", { title: item.name }, item.name),
          element("p", {}, labels.join(" · ")))));
  }

  const form = element("form", { class: "image-bulk panel", onsubmit: async event => {
    event.preventDefault();
    if (apply.disabled) return;
    const viewNumber = currentView;
    const data = { ids: [...selected] };
    if (albumMode.value !== "keep") data.album = albumMode.value === "set" ? album.value.trim() : null;
    if (project.value !== "keep") data.project = project.value === "unassigned" ? null : project.value;
    apply.disabled = true;
    try {
      const result = await api("images/assign", data);
      if (viewNumber === currentView) {
        announce(`Updated ${result.updated} ${result.updated === 1 ? "image" : "images"}.`);
        await show();
      }
    } catch (error) {
      announce(error.message, true);
    } finally {
      updateSelection();
    }
  } },
  element("div", { class: "image-selection" }, selectAll, count),
  field("Album action", albumMode), field("Album name", album), field("Assign project", project), apply);
  const grid = element("div", { class: "image-gallery" });
  function append(items) {
    grid.append(...items.map(card));
    updateSelection();
  }
  append(items);
  return { form, grid, append };
}

function imageZipControls() {
  const input = element("input", { type: "file", accept: ".zip,application/zip", hidden: true });
  const choose = button("Import ChatGPT ZIP", () => input.click(), "button primary", { disabled: importingImageZip });
  input.addEventListener("change", async () => {
    const [file] = input.files;
    input.value = "";
    if (!file || importingImageZip) return;
    importingImageZip = true;
    choose.disabled = true;
    const viewNumber = currentView;
    announce("Importing images from the ZIP on this Mac…");
    try {
      const result = await api("images/import-zip", file, "application/zip");
      if (!result.imported && !result.duplicates) {
        const skipped = result.skipped ? ` ${result.skipped} entries skipped.` : "";
        announce(`No supported image files found in this ZIP.${skipped}`);
        return;
      }
      const messages = [`Imported ${result.imported} ${result.imported === 1 ? "image" : "images"}.`];
      if (result.duplicates) messages.push(`Skipped ${result.duplicates} ${result.duplicates === 1 ? "duplicate" : "duplicates"}.`);
      if (result.skipped) messages.push(`Skipped ${result.skipped} other ${result.skipped === 1 ? "entry" : "entries"}.`);
      announce(messages.join(" "));
      if (viewNumber === currentView) {
        const target = imageHref({ query: "ChatGPT export" });
        if (location.hash === target) await show();
        else location.hash = target;
      }
    } catch (error) {
      announce(error.message, true);
    } finally {
      importingImageZip = false;
      choose.disabled = false;
      const currentButton = document.querySelector(".image-zip-button");
      if (currentButton) currentButton.disabled = false;
    }
  });
  choose.classList.add("image-zip-button");
  return [choose, input];
}

async function imagesView(view) {
  const fetchPage = page => api(`images?${imageParams({ ...view, page })}`);
  const result = await fetchPage(1);
  const refresh = button("Refresh images", async event => {
    const control = event.currentTarget;
    const viewNumber = currentView;
    control.disabled = true;
    try {
      const refreshed = await api("images/refresh", {});
      if (viewNumber === currentView) {
        announce(`Library refreshed. ${refreshed.total} images.`);
        await show();
      }
    } catch (error) {
      announce(error.message, true);
    } finally {
      control.disabled = false;
    }
  });
  let gallery = empty("No images match these filters.");
  if (result.items.length) {
    const { form, grid, append } = imageGallery(result.items);
    const section = element("section", { "aria-label": "Image library" }, form, grid);
    gallery = appendOnScroll(section, result, "images", fetchPage, append);
  }
  return [
    pageHeading("Images", `${result.total} ${result.total === 1 ? "image" : "images"}`),
    element("div", { class: "row-actions image-actions" },
      imageZipControls(), link("Add image folder", "#images/add", "button"), refresh),
    imageFilters(view, result.albums),
    element("datalist", { id: "existing-albums" }, result.albums.map(name => element("option", { value: name }))),
    gallery,
  ];
}

async function conversationView(id) {
  const item = await api(`conversation?id=${encodeURIComponent(id || "")}`);
  const select = projectSelect(item.project_id);
  const assignForm = element("form", { class: "assignment", onsubmit: event => {
    event.preventDefault();
    assign(item.id, select.value || null);
  } },
  element("label", { class: "field" }, "Project assignment", select),
  element("button", { type: "submit", class: "button primary" }, "Save assignment"));
  const isCodex = item.source === "codex";
  return [
    pageHeading(item.title, threadMeta(item),
      element("div", { class: "crumb" },
        link("Conversations", lastConversationHref), element("span", { class: "breadcrumb-arrow" }, "›"),
        link(sourceNames[item.source], `#conversations/${item.source}`))),
    element("div", { class: "detail-layout" },
      element("section", { class: "stack" },
        isCodex && element("div", { class: "panel stack" },
            sectionHead("Codex thread"),
            item.thread_id && element("div", {},
              link("Open in Codex ↗", `codex://threads/${item.thread_id}`, "button primary"),
              element("code", { class: "command" }, `codex resume ${item.thread_id}`))),
        item.messages.length
          ? element("div", { class: "messages" }, item.messages.map(message =>
              element("article", { class: `message ${message.role}` },
                element("header", {}, message.role === "user" ? "You" : sourceNames[item.source]),
                element("p", {}, message.text))))
          : empty("No message text is available in this local record.")),
      element("aside", { class: "panel" }, sectionHead("File conversation"), suggestionLine(item), assignForm,
        item.suggestion && button("Approve suggestion", () => assign(item.id, item.suggestion.project), "button small-button inline-links"))),
  ];
}

async function libraryScanView() {
  const { prompt, report, custom_database } = await api("library-scan");
  const copyField = element("textarea", { readonly: true, rows: 5, "aria-label": "Scan prompt" }, prompt);
  const manual = element("details", {}, element("summary", {}, "View scan prompt"), copyField);
  const copy = button("Copy scan prompt", async () => {
    try {
      await navigator.clipboard.writeText(prompt);
      announce("Prompt copied. Use Open Codex to start a chat in this app’s folder.");
    } catch {
      manual.open = true;
      copyField.focus();
      copyField.select();
      announce("Press Command-C to copy the selected scan prompt.");
    }
  }, "button primary");
  const open = button("Open Codex", async event => {
    const control = event.currentTarget;
    control.disabled = true;
    try {
      await api("library-scan/open", {});
      announce("Start a local chat in the folder that opened and send the scan prompt.");
    } catch (error) {
      announce(error.message, true);
    } finally {
      control.disabled = false;
    }
  });
  return [
    pageHeading("Scan with Codex", "Scan conversations here. Add projects, folders and images separately.",
      element("div", { class: "crumb" }, link("← Conversations", "#conversations"))),
    element("div", { class: "scan-layout" },
      element("section", { class: "panel" },
        sectionHead("Start a scan"),
        element("ol", { class: "scan-steps" },
          element("li", {}, "Copy the prompt. It contains no personal file paths."),
          element("li", {}, "Click Open Codex. Start a local chat in this app’s folder and send the prompt."),
          element("li", {}, "Return here when Codex finishes and refresh the results.")),
        custom_database && element("p", { class: "aside-copy" },
          "Custom database in use. Confirm the local scanner’s database setting before scanning. The prompt does not specify a destination."),
        element("div", { class: "row-actions" }, copy, open), manual,
        element("p", { class: "aside-copy" }, "If Codex cannot access ChatGPT history, use Import JSON with the conversation files from your export.")),
      element("section", { class: "panel" },
        sectionHead("Scan results", "Stored on this Mac", button("Refresh results", () => show({ reload: true }))),
        report.length ? element("div", { class: "scan-report" }, report.map(record =>
          element("article", { class: "panel" },
            element("h3", {}, sourceNames[record.source]),
            element("p", {}, `${record.threads.toLocaleString()} ${record.threads === 1 ? "conversation" : "conversations"} · ${record.with_text.toLocaleString()} with text`),
            element("p", { class: "muted" }, `Scanned ${new Date(record.finished).toLocaleDateString()}`),
            record.pending > 0 && element("p", { class: "muted" },
              `${record.pending.toLocaleString()} awaiting message text`),
            (record.failed > 0 || record.partial > 0 || record.clipped > 0) &&
              element("p", { class: "muted" },
                `${record.failed} unreadable · ${record.partial} partial · ${record.clipped} clipped messages`),
            link(`Browse ${sourceNames[record.source]}`, `#conversations/${record.source}`, "button small-button inline-links"))))
          : element("p", { class: "muted" }, "No library scans have finished yet."))),
    element("section", { class: "panel setup-card" },
      sectionHead("Set up the rest of your workspace", "Create project cards for filing. Link folders in place and import images from a ChatGPT ZIP or a local folder."),
      element("div", { class: "row-actions" }, link("New project", "#projects/new", "button"),
        link("Add Codex folder", "#codex-folder/new", "button"), link("Images", "#images", "button"),
        link("Review inbox", "#inbox", "button"))),
  ];
}

function textInput(name, value, max, multiline = false) {
  if (multiline) return element("textarea", { name, maxlength: max, rows: 3 }, value);
  return element("input", { name, value, maxlength: max, required: true });
}

function field(label, input) {
  return element("label", { class: "field" }, label, input);
}

function submitted(event) {
  event.preventDefault();
  return Object.fromEntries(new FormData(event.currentTarget));
}

function detailsEditor(project) {
  const options = workspace.statuses.map(status =>
    element("option", { value: status, selected: project.status === status }, status));
  return element("details", {},
    element("summary", { class: "button small-button" }, "Edit project details"),
    element("form", { class: "form", onsubmit: event =>
      change("project", { ...submitted(event), project: project.id }, "Project details saved.") },
    field("Objective", textInput("objective", project.objective, 2000, true)),
    field("Status", element("select", { name: "status" }, options)),
    field("Next action", textInput("next", project.next, 2000, true)),
    element("button", { type: "submit", class: "button primary" }, "Save project")));
}

function projectLinks(project) {
  return element("section", { class: "panel" }, sectionHead("Project links"),
    project.links.length
      ? element("ul", { class: "link-list" }, project.links.map(item =>
        element("li", {},
          item.kind === "web"
            ? element("a", { href: item.value, target: "_blank", rel: "noopener noreferrer" }, `${item.label} ↗`)
            : button(item.label, () => change("open", { project: project.id, link: item.id }, "Folder opened in Finder."),
              "button small-button", { disabled: !item.available }),
          element("small", {}, item.available ? item.value : `Unavailable · ${item.value || "Check the catalog path."}`))))
      : element("p", { class: "muted" }, "No verified links in this catalog entry."));
}

function projectRecords(project) {
  const notes = project.notes.map(note => element("article", { class: "record" },
    element("p", { class: "overline" }, note.kind),
    element("h3", {}, note.title),
    note.body && element("p", {}, note.body),
    note.kind === "Backlog" && element("div", { class: "row-actions" },
      button(note.done ? "Reopen" : "Mark complete",
        () => change("note/status", { project: project.id, id: note.id, done: !note.done }, "Backlog updated."),
        "button small-button"), note.done ? element("small", {}, "Complete") : null)));
  return element("section", { class: "panel" }, sectionHead("Project records"),
    notes.length ? element("div", { class: "records" }, notes) : element("p", { class: "muted" }, "No project records yet."),
    element("details", { class: "inline-links" },
      element("summary", { class: "button small-button" }, "Add record"),
      element("form", { class: "form", onsubmit: event =>
        change("note", { ...submitted(event), project: project.id }, "Record added.") },
      field("Record type", element("select", { name: "kind" }, workspace.note_kinds.map(kind => element("option", {}, kind)))),
      field("Title", textInput("title", "", 200)),
      field("Notes", textInput("body", "", 20000, true)),
      element("button", { type: "submit", class: "button primary" }, "Save record"))));
}

async function projectView(id) {
  const project = await api(`project?id=${encodeURIComponent(id || "")}`);
  const children = workspace.projects.filter(item => item.parent === id);
  return [
    pageHeading(project.title, "", element("div", { class: "crumb" },
      link("Projects", "#projects"), element("span", { class: "breadcrumb-arrow" }, "›"),
      link(workspace.collections[project.collection], `#projects/${project.collection}`),
      project.parent && element("span", { class: "breadcrumb-arrow" }, "›"),
      project.parent && link(projects[project.parent].title, `#project/${project.parent}`))),
    element("div", { class: "detail-layout" },
      element("div", { class: "stack" },
        element("section", { class: "panel" }, sectionHead("Project brief"),
          element("dl", { class: "profile-fields" },
            [["Objective", project.objective], ["Status", project.status], ["Next action", project.next]]
              .map(([label, value]) => element("div", {}, element("dt", {}, label), element("dd", {}, value || "—")))),
          detailsEditor(project)),
        children.length > 0 && element("section", {},
          sectionHead("Child projects"), element("div", { class: "project-grid" }, children.map(projectCard))),
        projectRecords(project)),
      element("div", { class: "stack" },
        projectLinks(project),
        element("section", { class: "panel" }, sectionHead("Project images"),
          link("Browse project images →", imageHref({ project: id }), "button inline-links")),
        element("section", { class: "panel" }, sectionHead("Assigned conversations"),
          project.conversations.items.length
            ? element("div", { class: "activity-list" }, project.conversations.items.map(activity))
            : element("p", { class: "muted" }, "Assign conversations from the inbox."),
          project.conversations.has_more && link("Show all assigned conversations →", `#assigned/${id}`, "button inline-links")))),
  ];
}

async function assignedView(id, page) {
  if (!projects[id]) throw new Error("Project unavailable.");
  const result = await api(`conversations?project=${encodeURIComponent(id)}&page=${page}`);
  return [
    pageHeading("Assigned conversations", "", element("div", { class: "crumb" }, link(projects[id].title, `#project/${id}`))),
    threadList(result.items, "No assigned conversations."), pagination(`#assigned/${id}`, page, result.has_more),
  ];
}

async function build(view) {
  switch (view.view) {
    case "overview": return overview();
    case "projects": return view.id === "new" ? createProjectView() : projectIndex(view.id);
    case "codex-folders": return codexFolderIndex();
    case "codex-folder": return view.id === "new" ? addCodexFolderView() : codexFolderView(view.id);
    case "inbox": return inboxView(view.page);
    case "conversations": return conversationsView(view);
    case "scan": return libraryScanView();
    case "images": return view.id === "add" ? addImageFolderView() : imagesView(view);
    case "search": return searchView(view);
    case "thread": return conversationView(view.id);
    case "project": return projectView(view.id);
    case "assigned": return assignedView(view.id, view.page);
    default: return [pageHeading("Page unavailable"), link("Return to overview", "#overview", "button")];
  }
}

async function show({ reload = false, focus = false } = {}) {
  const viewNumber = ++currentView;
  stopListScroll?.();
  stopListScroll = undefined;
  try {
    if (!workspace || reload) {
      const nameRevision = workspaceNameRevision;
      const fresh = await api("overview");
      if (viewNumber !== currentView) return;
      if (workspace && nameRevision !== workspaceNameRevision) fresh.workspace_name = workspace.workspace_name;
      workspace = fresh;
      bannerAppearance.receive(fresh.appearance);
      displayWorkspaceName(fresh.workspace_name);
      projects = Object.fromEntries(fresh.projects.map(project => [project.id, project]));
    }
    const view = route();
    navigation(view);
    if (view.view === "search") search.value = view.query;
    const content = await build(view);
    if (viewNumber !== currentView) return;
    main.replaceChildren(...content.flat(Infinity).filter(Boolean));
    if (focus) {
      window.scrollTo(0, 0);
      main.focus({ preventScroll: true });
    }
  } catch (error) {
    if (viewNumber === currentView) main.replaceChildren(pageHeading("Workspace unavailable"), empty(error.message));
  }
}

document.querySelector(".skip").addEventListener("click", event => {
  event.preventDefault();
  main.focus();
});

document.querySelector("#search").addEventListener("submit", event => {
  event.preventDefault();
  const query = search.value.trim();
  if (!query) return search.focus();
  const target = `#search?${new URLSearchParams({ q: query })}`;
  if (location.hash === target) show({ focus: true });
  else location.hash = target;
});

window.addEventListener("keydown", event => {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
    event.preventDefault();
    search.focus();
    search.select();
  }
});

importButton.addEventListener("click", () => importer.click());
importer.addEventListener("change", async () => {
  const selected = Array.from(importer.files);
  importer.value = "";
  if (!selected.length) return;
  importButton.disabled = true;
  let imported = 0;
  let skipped = 0;
  const failed = [];
  announce("Importing selected files…");
  for (const file of selected) {
    try {
      if (file.size > 64 * 1024 * 1024) throw new Error("Choose a file no larger than 64 MiB.");
      const result = await api("import", file);
      imported += result.imported;
      skipped += result.skipped + result.duplicates + result.unchanged;
    } catch (error) {
      failed.push(`${file.name} · ${error.message}`);
    }
  }
  importButton.disabled = false;
  announce(`Imported or updated ${imported} conversations. ${skipped} entries skipped or unchanged.${failed.length ? " " + failed.join(" ") : ""}`,
    failed.length > 0);
  if (imported || skipped) {
    if (location.hash === "#conversations/chatgpt") await show({ reload: true, focus: true });
    else location.hash = "#conversations/chatgpt";
  }
});

window.addEventListener("hashchange", () => show({ reload: true, focus: true }));
show();
