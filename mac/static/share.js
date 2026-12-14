"use strict";

// Used in both the local site and the standalone, offline visual guide.
(() => {
  function node(tag, attrs = {}, ...children) {
    const el = document.createElement(tag);
    for (const [name, value] of Object.entries(attrs)) el.setAttribute(name, value);
    el.append(...children);
    return el;
  }
  const action = (text, primary = false) =>
    node("button", {type: "button", class: "cc-share-action" + (primary ? " strong" : "")}, text);

  function addPrompt(parent, prompt, status, withMessage = false) {
    const migration = parent.hasAttribute("data-migration");
    const labelText = migration ? "Migration planning prompt" : "Setup prompt";
    const text = node("textarea", {class:"cc-share-text", "aria-label":labelText, readonly:"", rows:"6"});
    text.value = prompt;
    const controls = node("div", {class:"cc-share-actions"});
    const copy = action(migration ? "Copy planning prompt" : "Copy prompt", true);
    const intro = "I’m sending you a blank copy of Command Center for Mac. Unzip it and open Visual Setup Guide.html first. " +
      "Open the extracted folder in Codex on your Mac, start a new chat and paste this prompt.";
    const message = intro + "\n\n" + prompt;
    async function write(value, label) {
      text.value = prompt;
      text.setAttribute("aria-label", labelText);
      try {
        await navigator.clipboard.writeText(value);
        status.textContent = label + " copied.";
      } catch {
        text.value = value;
        text.setAttribute("aria-label", label === "Prompt" ? labelText : "Message for your friend");
        if (text.parentElement.tagName === "DETAILS") text.parentElement.open = true;
        text.focus();
        text.select();
        text.setSelectionRange(0, value.length);
        status.textContent = "Press ⌘C to copy the selection, or touch and hold to copy.";
      }
    }
    copy.onclick = () => write(prompt, "Prompt");
    controls.append(copy);
    if (withMessage) {
      const send = action("Copy message");
      send.title = "Copy the instructions for your friend and the Codex prompt together";
      send.onclick = () => write(message, "Message");
      controls.append(send);
    }
    if (withMessage) parent.append(text, controls);
    else parent.append(controls, node("details", {}, node("summary", {}, "View prompt"), text));
  }

  customElements.define("setup-prompt", class extends HTMLElement {
    connectedCallback() {
      if (this.querySelector("textarea")) return;
      const prompt = this.textContent.trim();
      if (!prompt) return;
      const status = node("p", {role:"status", class:"cc-share-status"});
      this.replaceChildren();
      addPrompt(this, prompt, status);
      this.append(status);
    }
  });

  // Store just guide preferences and step numbers in this browser. The
  // standalone file also works when the browser disables local storage.
  function guidePreference(key, value) {
    try {
      const name = "cc-setup-v1." + key;
      if (value === undefined) return localStorage.getItem(name);
      if (value === null) localStorage.removeItem(name);
      else localStorage.setItem(name, value);
    } catch { /* File access or private browsing may be session-only. */ }
  }

  function outlinePicker(header) {
    const shades = [
      ["Electric blue", "#269dff"], ["Mint", "#91e4cf"], ["Violet", "#b49aff"],
      ["Coral", "#ff826f"], ["Gold", "#ffcd7c"], ["White", "#ffffff"],
    ];
    const toggle = node("button", {type:"button", class:"outline-toggle", "aria-label":"Outline color",
      "aria-controls":"outline-tools", "aria-expanded":"false", title:"Outline color"},
      node("span", {}, "Outline color"), "⌄");
    const custom = node("input", {type:"color", "aria-label":"Custom outline color"});
    const swatches = shades.map(([name, shade]) => {
      const button = node("button", {type:"button", "aria-label":name, title:name});
      button.style.setProperty("--swatch", shade);
      button.onclick = () => choose(shade);
      return button;
    });
    const panel = node("div", {id:"outline-tools", hidden:"", role:"group", "aria-label":"Choose an outline"},
      node("strong", {}, "Outline color"), node("div", {class:"outline-swatches"}, ...swatches),
      node("label", {}, "Custom color", custom));
    function choose(color, save = true) {
      const value = /^#[0-9a-f]{6}$/i.test(color) ? color.toLowerCase() : shades[0][1];
      document.documentElement.style.setProperty("--outline", value);
      custom.value = value;
      swatches.forEach((b, i) => b.setAttribute("aria-pressed", String(shades[i][1] === value)));
      if (save) guidePreference("outline", value);
    }
    function show(open) {
      panel.hidden = !open;
      toggle.setAttribute("aria-expanded", String(open));
    }
    toggle.onclick = () => show(panel.hidden);
    custom.oninput = () => choose(custom.value);
    header.querySelector("a").before(toggle, panel);
    document.addEventListener("click", event => {
      if (!panel.contains(event.target) && !toggle.contains(event.target)) show(false);
    });
    document.addEventListener("keydown", event => {
      if (event.key === "Escape" && !panel.hidden) {
        show(false);
        toggle.focus();
      }
    });
    choose(guidePreference("outline"), false);
  }

  function setupChecklist(article, figure, zoom, link) {
    const rows = [...article.querySelectorAll(".instructions li")];
    const progress = node("span", {class:"step-progress", role:"status"});
    const boxes = rows.map((row, index) => {
      const number = index + 1;
      const key = article.id + "-" + number;
      const check = node("input", {type:"checkbox", "aria-label":"Mark step " + number + " done"});
      check.checked = guidePreference(key) === "1";
      check.onchange = () => {
        guidePreference(key, check.checked ? "1" : null);
        update();
      };
      row.append(node("label", {class:"step-check", title:"Mark step " + number + " done"}, check));
      return check;
    });
    function update() {
      const count = boxes.filter(box => box.checked).length;
      progress.textContent = count + " of " + boxes.length + " done";
      link.classList.toggle("finished", count === boxes.length);
    }
    update();

    const pins = [...figure.querySelectorAll(".pin")].map((marker, i) => {
      const pin = node("button", {type:"button", "aria-label":"Show instruction " + (i + 1), "aria-pressed":"false"});
      for (const attr of marker.attributes) pin.setAttribute(attr.name, attr.value);
      marker.replaceWith(pin);
      return pin;
    });
    function select(index) {
      const active = !pins[index].classList.contains("is-active");
      figure.classList.toggle("has-selection", active);
      pins.forEach((pin, i) => {
        const selected = active && index === i;
        pin.setAttribute("aria-pressed", String(selected));
        pin.classList.toggle("is-active", selected);
        rows[i].classList.toggle("is-active", selected);
      });
      if (active) rows[index].scrollIntoView({block:"nearest"});
    }
    pins.forEach((pin, i) => { pin.onclick = () => select(i); });
    const enlarge = node("button", {class:"zoom", type:"button", "aria-haspopup":"dialog"}, "⤢  Enlarge example");
    enlarge.onclick = () => {
      zoom.querySelector("strong").textContent = article.querySelector("h2").textContent;
      const enlarged = figure.cloneNode(true);
      enlarged.querySelectorAll(".pin").forEach((pin, i) => {
        pin.onclick = () => {
          zoom.close();
          if (pins[i].classList.contains("is-active")) rows[i].scrollIntoView({block:"nearest"});
          else select(i);
        };
      });
      zoom.append(enlarged);
      zoom.showModal();
      zoom.scrollTo(0, 0);
    };
    const wrapper = node("div");
    figure.replaceWith(wrapper);
    wrapper.append(figure, node("div", {class:"example-tools"}, enlarge, progress));
  }

  function setupGuide(guide) {
    const manual = document.getElementById("manual");
    const pages = [...guide.querySelectorAll(".setup-step")];
    const nav = guide.querySelectorAll(".setup-nav a");

    // Use ordinary fragment links so the same guide works in the ZIP, in
    // the running app and on reload. With no JS all topics remain readable.
    function showSection(event) {
      const target = document.getElementById(location.hash.slice(1));
      const reference = target && manual.contains(target);
      guide.hidden = !!reference;
      manual.hidden = !reference;
      if (reference) {
        target.scrollIntoView();
        return;
      }
      const active = pages.includes(target) ? target : pages[0];
      for (const page of pages) page.hidden = page !== active;
      for (const link of nav) {
        if (link.hash === "#" + active.id) link.setAttribute("aria-current", "step");
        else link.removeAttribute("aria-current");
      }
      if (event) {
        const title = active.querySelector("h2");
        title.tabIndex = -1;
        title.focus({preventScroll:true});
      }
      window.scrollTo(0, 0);
    }
    window.addEventListener("hashchange", showSection);
    showSection();

    const path = guide.querySelector(".folder-path");
    const code = path.querySelector("code");
    const status = guide.querySelector(".path-status");
    const copy = node("button", {type:"button", "aria-label":"Copy folder path", title:"Copy folder path"});
    copy.innerHTML = '<svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><rect x="8" y="8" width="13" height="13" rx="2"/><path d="M5 16a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2"/></svg>';
    copy.onclick = async () => {
      try {
        await navigator.clipboard.writeText(code.textContent);
        status.textContent = "Path copied.";
      } catch {
        window.getSelection().selectAllChildren(code);
        status.textContent = "Press ⌘C or touch and hold to copy.";
      }
    };
    path.append(copy);

    const close = node("button", {class:"cc-share-action"}, "Done");
    const caption = node("strong");
    const zoom = node("dialog", {id:"zoom-view", "aria-label":"Enlarged setup example"},
      node("form", {method:"dialog"}, caption, close));
    document.body.append(zoom);
    zoom.addEventListener("close", () => zoom.querySelector("figure")?.remove());
    outlinePicker(guide.querySelector(".setup-brand"));
    pages.forEach((article, index) => setupChecklist(article, article.querySelector("figure"), zoom, nav[index]));
  }

  const guide = document.getElementById("setup");
  if (guide) setupGuide(guide);

  async function request(suffix, fields) {
    const response = await fetch("/api/share" + suffix, {
      method:"POST", headers:{"X-Command-Center":"local", "Content-Type":"application/json"},
      body:JSON.stringify(fields),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Couldn’t make the blank ZIP.");
    return result;
  }

  function failure(error) {
    return error instanceof TypeError || error instanceof SyntaxError ?
      "Couldn’t reach Command Center. Reopen the app and try again." : error.message;
  }

  function share() {
    const badge = node("p", {class:"cc-share-badge"});
    const heading = node("h2", {id:"cc-share-heading"}, "Share Command Center");
    const content = node("div");
    const status = node("p", {role:"status", class:"cc-share-status"});
    const done = action("Done");
    const close = node("button", {class:"cc-share-close", type:"button", "aria-label":"Close"}, "×");
    const guide = node("a", {class:"cc-share-guide", href:"/guide.html#setup", target:"_blank",
      rel:"noopener", "aria-label":"Visual setup guide"}, "Visual setup guide ↗");
    const dialog = node("dialog", {class:"cc-share-dialog", "aria-labelledby":"cc-share-heading"},
      close, badge, heading, content, status, node("div", {class:"cc-share-footer"}, guide, done));
    document.body.append(dialog);
    close.onclick = done.onclick = () => dialog.close();
    dialog.addEventListener("close", () => dialog.remove(), {once:true});
    dialog.showModal();
    dialog.scrollTop = 0;

    async function build() {
      content.replaceChildren();
      badge.textContent = "Mac edition";
      status.textContent = "Building and verifying a blank copy…";
      try {
        const result = await request("", {});
        if (!dialog.open) return;
        const {name, digest, prompt, bytes} = result;
        if (!/^[a-f0-9]{64}$/.test(digest) || !Number.isSafeInteger(bytes) || bytes <= 0 ||
            name !== "Command-Center-Blank-Mac-" + digest.slice(0,16) + ".zip" ||
            typeof prompt !== "string" || !prompt.trim()) {
          throw new Error("The ZIP details are incomplete. Create a new copy.");
        }
        status.textContent = "";
        badge.textContent = "✓  Blank copy ready";
        const finder = action("Show in Finder", true);
        finder.onclick = async () => {
          finder.disabled = true;
          status.textContent = "Checking the saved ZIP…";
          try {
            await request("/reveal", {digest});
            status.textContent = "ZIP selected in Finder.";
          } catch (error) {
            status.textContent = failure(error);
          } finally { finder.disabled = false; }
        };
        const download = node("a", {class:"cc-share-action", href:"/api/share/" + digest, download:name}, "Download ZIP");
        content.append(
          node("p", {}, "Send the ZIP and the setup prompt. Your chats, projects, images and backups stay private."),
          node("div", {class:"cc-share-file"},
            node("strong", {}, name),
            node("p", {}, (bytes / 1e6).toLocaleString(undefined, {maximumFractionDigits:1}) +
              " MB · Saved in Share · Visual guide included"),
            node("div", {class:"cc-share-actions"}, finder, download)),
          node("h3", {}, "Setup prompt"),
          node("p", {}, "Choose “Copy message” to include instructions for opening the ZIP and pasting this prompt into Codex."));
        addPrompt(content, prompt, status, true);
      } catch (error) {
        badge.textContent = "ZIP unavailable";
        status.textContent = failure(error);
        const retry = action("Try again", true);
        retry.onclick = build;
        content.append(retry);
      }
    }
    build();
  }

  customElements.define("blank-download", class extends HTMLElement {
    connectedCallback() {
      if (this.childElementCount) return;
      if (location.protocol === "file:") {
        this.append(node("p", {}, "Open Command Center and click Share to create a fresh blank ZIP."));
        return;
      }
      const button = action("Share");
      button.classList.add("cc-share-open");
      button.title = "Create a blank Mac ZIP and copy the setup prompt";
      button.setAttribute("aria-haspopup", "dialog");
      button.onclick = share;
      this.append(button);
    }
  });
})();
