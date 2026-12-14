"use strict";

// Keep the position with its private library. A browser and the Mac window
// can resume one another, even after the server has restarted on another port.
window.readingPosition = (() => {
  let ready = -1;
  let timer;
  let previous;
  let pending = Promise.resolve(true);

  function initial() {
    const saved = workspace.resume;
    if (!saved || (location.hash && location.hash !== saved.hash)) return null;
    // The server validates this on both write and read. Only restore passive
    // in-app links here, never a prompt, directory preview or external URL.
    if (!/^#[a-z-]+(?:\/[A-Za-z0-9_-]+)?(?:\?[A-Za-z0-9._~*%+&=-]*)?$/.test(saved.hash)
        || /^#(?:discover|scan\?)/.test(saved.hash)) return null;
    if (!location.hash) history.replaceState(null, "", saved.hash);
    if (saved.back) lastConversationHref = saved.back;
    return saved;
  }

  function snapshot() {
    const hash = location.hash || "#overview";
    // Return to the parent for transient forms. Discovery starts a new
    // directory preview on entry, so never reopen it automatically.
    if (hash === "#discover" || hash === "#projects/new") return {hash: "#projects"};
    if (hash === "#images/add") return {hash: "#images"};
    if (hash === "#codex-folder/new") return {hash: "#codex-folders"};
    const pixels = value => Math.max(0, Math.round(value));
    const view = {
      hash, y: pixels(window.scrollY),
      folders: pixels(document.querySelector(".folder-nav-items")?.scrollTop || 0),
      navigation: pixels(document.querySelector("#navigation").scrollLeft),
    };
    if (hash.startsWith("#thread/")) view.back = lastConversationHref;
    if (view.y) {
      const list = main.querySelector("[data-pages]");
      if (list) view.pages = Math.min(100, Number(list.dataset.pages));
      // Preserve the visible item as well as the pixel offset. New arrivals
      // can shift the same conversation or image down several rows.
      for (const item of main.querySelectorAll("[data-resume-id]")) {
        const rect = item.getBoundingClientRect();
        if (rect.bottom <= 0) continue;
        if (rect.top < innerHeight) {
          view.anchor = item.dataset.resumeId;
          view.offset = Math.round(rect.top);
        }
        break;
      }
    }
    return view;
  }

  function save() {
    clearTimeout(timer);
    if (ready < 0 || ready !== currentView || !workspace || !("resume" in workspace)) return pending;
    const body = JSON.stringify({workspace: workspace.sync_workspace, view: snapshot()});
    if (body === previous) return pending;
    previous = body;
    // Serialize rapid navigations so an older response cannot win a race.
    // keepalive lets the final scroll settle even as the tab closes.
    pending = pending.then(async () => {
      try {
        const response = await fetch(apiURL("resume"), {
          method: "POST", keepalive: true, body,
          headers: {"Content-Type": "application/json", "X-Command-Center": "local"},
        });
        if (response.ok) return true;
      } catch { /* The library may have disconnected. Retry on the next change. */ }
      if (previous === body) previous = undefined;
      return false;
    });
    return pending;
  }

  async function mounted(saved, number) {
    if (saved) {
      const list = main.querySelector("[data-pages]");
      if (saved.pages > 1 && list) await list.restorePages(saved.pages);
      if (number !== currentView) return;
      document.querySelector("#navigation").scrollLeft = saved.navigation || 0;
      document.querySelector(".folder-nav-items").scrollTop = saved.folders || 0;
      const item = saved.anchor && main.querySelector('[data-resume-id="' + CSS.escape(saved.anchor) + '"]');
      const y = item ? window.scrollY + item.getBoundingClientRect().top - (saved.offset || 0) : saved.y;
      window.scrollTo(0, y || 0);
    }
    ready = number;
    save();
  }

  document.addEventListener("scroll", event => {
    if (ready < 0 || ready !== currentView) return;
    if (event.target !== document && !event.target.matches?.("#navigation, .folder-nav-items")) return;
    clearTimeout(timer);
    timer = setTimeout(save, 200);
  }, {capture: true, passive: true});
  document.addEventListener("visibilitychange", () => {
    // A different window could have been used while this one was hidden.
    // Only the newly visible tab should reclaim the current position.
    if (!document.hidden) previous = undefined;
    save();
  });
  window.addEventListener("pagehide", save);
  window.saveCommandCenterView = save;
  return {initial, mounted};
})();
