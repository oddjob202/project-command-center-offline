"use strict";

const bannerAppearance = (() => {
  const scenes = [
    ["woodland", "Moonlit Woodland"], ["redrock", "Redrock Dusk"], ["none", "Color only"],
  ];
  let selected;
  let themes = [];
  let queued = Promise.resolve();
  let pending = 0;
  let colorTimer;

  function atom() {
    return element("span", { class: "atom-model", "aria-hidden": "true" },
      Array.from({ length: 3 }, () => element("span", { class: "atom-orbit" })),
      element("span", { class: "atom-nucleus" }));
  }

  function luminance(hex) {
    const rgb = hex.slice(1).match(/../g).map(part => {
      const channel = Number.parseInt(part, 16) / 255;
      return channel <= .04045 ? channel / 12.92 : ((channel + .055) / 1.055) ** 2.4;
    });
    return .2126 * rgb[0] + .7152 * rgb[1] + .0722 * rgb[2];
  }

  function apply() {
    const root = document.documentElement;
    root.dataset.theme = selected.palette;
    root.dataset.scene = selected.artwork;
    if (selected.accent) {
      root.style.setProperty("--accent", selected.accent);
      root.style.setProperty("--focus", selected.accent);
      root.style.setProperty("--on-accent", luminance(selected.accent) > .18 ? "#151b25" : "#fff");
    } else {
      for (const property of ["--accent", "--focus", "--on-accent"]) root.style.removeProperty(property);
    }
  }

  function receive(settings) {
    themes = settings.themes;
    if (pending || colorTimer) return;
    selected = settings.selection;
    apply();
  }

  function save() {
    window.clearTimeout(colorTimer);
    colorTimer = undefined;
    const snapshot = { ...selected };
    pending++;
    queued = queued.then(() => api("appearance", snapshot)).catch(error => announce(error.message, true))
      .finally(() => { pending--; });
  }

  function change(update, delay = false) {
    selected = { ...selected, ...update };
    apply();
    if (delay) {
      window.clearTimeout(colorTimer);
      colorTimer = window.setTimeout(save, 140);
    } else {
      save();
    }
  }

  function picker(trigger) {
    const dialog = document.querySelector("#appearance");
    const palette = () => themes.find(theme => theme.id === selected.palette);
    const accent = element("input", {
      type: "color", value: selected.accent || palette().accent,
      disabled: !selected.accent, "aria-label": "Accent color",
    });
    const custom = element("input", { type: "checkbox", checked: !!selected.accent, onchange: event => {
      const enabled = event.currentTarget.checked;
      accent.disabled = !enabled;
      if (!enabled) accent.value = palette().accent;
      change({ accent: enabled ? accent.value : null });
    } });
    accent.addEventListener("input", () => change({ accent: accent.value }, true));

    const artworks = scenes.map(([artwork, name]) => button(name, event => {
      change({ artwork });
      for (const option of artworks) option.setAttribute("aria-pressed", String(option === event.currentTarget));
    }, `palette-option background-option${artwork === "none" ? "" : " illustrated"}`,
    { "data-artwork": artwork, "aria-pressed": String(artwork === selected.artwork) }));
    for (const option of artworks) {
      const title = option.textContent;
      option.replaceChildren(element("span", { class: "palette-swatch", "aria-hidden": "true" },
        option.dataset.artwork === "none" && atom()), element("strong", {}, title));
    }
    const palettes = themes.map(theme => element("label", { class: "palette-option", "data-palette": theme.id },
      element("input", { type: "radio", name: "banner-palette", value: theme.id, checked: theme.id === selected.palette,
        onchange: () => {
          change({ palette: theme.id });
          if (!selected.accent) accent.value = theme.accent;
        } }), element("strong", {}, theme.name), element("span", { class: "palette-swatch", "aria-hidden": "true" })));

    dialog.replaceChildren(element("h2", { id: "appearance-title" }, "Appearance"),
      element("div", { class: "appearance-preview", "aria-hidden": "true" }, atom()),
      element("div", { class: "form" },
        element("fieldset", { class: "artwork-options" }, element("legend", {}, "Banner artwork"), artworks),
        element("fieldset", { class: "theme-options" }, element("legend", {}, "Color palette"), palettes),
        element("div", { class: "theme-accent-row" }, element("label", {}, custom, "Use a custom accent"),
          element("label", {}, accent, "Accent color")),
        element("div", { class: "row-actions appearance-actions" },
          button("Done", () => dialog.close(), "button primary"))));
    dialog.addEventListener("close", () => {
      if (colorTimer) save();
      if (trigger.isConnected) trigger.focus();
    }, { once: true });
    dialog.showModal();
    dialog.querySelector('[aria-pressed="true"]').focus();
  }

  function controls() {
    return [
      element("span", { class: "hero-atom-slot", "aria-hidden": "true" }, atom()),
      button("", event => picker(event.currentTarget), "hero-appearance-button",
        { "aria-label": "Change appearance", "aria-haspopup": "dialog" }),
    ];
  }

  return { receive, controls };
})();
