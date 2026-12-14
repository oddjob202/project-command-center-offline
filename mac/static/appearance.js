"use strict";

const bannerAppearance = (() => {
  const scenes = [
    ["woodland", "Moonlit Woodland"], ["redrock", "Redrock Dusk"],
    ["aurora-fjord", "Aurora Fjord"], ["cloud-harbor", "Cloud Harbor"], ["ember-coast", "Ember Coast"],
    ["jade-falls", "Jade Falls"], ["starfall", "Starfall"], ["lantern-bend", "Lantern Bend"],
    ["none", "Color only"],
  ];
  let selected;
  let themes = [];
  let queued = Promise.resolve();
  let pending = 0;
  let colorTimer;

  function atom() {
    return element("span", { class: "atom-model", "aria-hidden": "true" },
      Array.from({ length: 3 }, () => element("span", { class: "atom-orbit" },
        element("span", { class: "atom-electron" }))),
      element("span", { class: "atom-nucleus" }));
  }

  function luminance(hex) {
    const rgb = hex.slice(1).match(/../g).map(part => {
      const channel = Number.parseInt(part, 16) / 255;
      return channel <= .04045 ? channel / 12.92 : ((channel + .055) / 1.055) ** 2.4;
    });
    return .2126 * rgb[0] + .7152 * rgb[1] + .0722 * rgb[2];
  }

  // Keep the requested swatch in settings. Constrain only its rendered tone
  // so pale text and links still contrast with the dark library surfaces.
  function readable(hex, background) {
    const parts = hex.slice(1).match(/../g).map(value => parseInt(value, 16));
    const limit = background ? .029 : .40;
    if (background ? luminance(hex) <= limit : luminance(hex) >= limit) return hex;
    const mix = weight => "#" + parts.map(part =>
      Math.round(part + ((background ? 0 : 255) - part) * weight).toString(16).padStart(2, "0")).join("");
    let low = 0, high = 1;
    for (let round = 0; round < 9; round++) {
      const mid = (low + high) / 2;
      const light = luminance(mix(mid));
      if (background ? light > limit : light < limit) low = mid;
      else high = mid;
    }
    return mix(high);
  }

  function apply() {
    const root = document.documentElement;
    root.dataset.theme = selected.palette;
    root.dataset.scene = selected.artwork;
    const bg = selected.backdrop && readable(selected.backdrop, true);
    const accent = selected.accent && readable(selected.accent, false);
    root.toggleAttribute("data-backdrop", !!bg);
    root.style.setProperty("--bg", bg || "");
    root.style.setProperty("--accent", accent || "");
    root.style.setProperty("--focus", accent || "");
    root.style.setProperty("--on-accent", accent ? "#151b25" : "");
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

  const swatches = [
    ["Carbon", "#101215"], ["Slate", "#212330"], ["Midnight", "#15243b"], ["Lagoon", "#122832"],
    ["Jade", "#10352e"], ["Pine", "#13291a"], ["Olive", "#252217"], ["Copper", "#341e13"],
    ["Plum", "#34182a"], ["Iris", "#261b38"],
  ];

  function picker(trigger) {
    const dialog = document.querySelector("#appearance");
    const palette = () => themes.find(theme => theme.id === selected.palette);
    const sceneName = element("strong");
    const paletteName = element("span");
    const hint = element("p", {class:"tone-hint", role:"status"});
    const editors = {};

    function colorField(key, title) {
      const chip = element("input", {type:"color", "aria-label":title + " color"});
      const field = element("input", {type:"text", maxlength:7, spellcheck:"false",
        autocomplete:"off", autocapitalize:"characters", "aria-label":title + " hex"});
      editors[key] = {chip, field};
      chip.addEventListener("input", () => {
        change({[key]:chip.value}, true);
        refresh();
      });
      field.addEventListener("input", () => {
        const value = field.value.trim();
        if (!/^#?[0-9a-f]{6}$/i.test(value)) {
          field.setAttribute("aria-invalid", "true");
          hint.textContent = "Enter six hex digits, like #142334.";
          return;
        }
        change({[key]:"#" + value.slice(-6).toLowerCase()}, true);
        refresh(field);
      });
      field.addEventListener("blur", () => refresh());
      field.addEventListener("keydown", event => {
        if (event.key === "Enter") field.blur();
      });
      return element("div", {class:"tone-field"}, title,
        element("div", {class:"tone-entry"}, chip, field));
    }

    function refresh(typing) {
      const active = palette();
      const background = selected.backdrop || active.background;
      sceneName.textContent = scenes.find(([key]) => key === selected.artwork)[1];
      paletteName.textContent = active.name + (selected.backdrop || selected.accent ? " · Custom" : "");
      for (const option of artworks)
        option.setAttribute("aria-pressed", String(option.dataset.artwork === selected.artwork));
      for (const option of shades)
        option.setAttribute("aria-pressed", String(option.dataset.shade === background.toLowerCase()));
      for (const [key, {field, chip}] of Object.entries(editors)) {
        const value = key === "backdrop" ? background : selected.accent || active.accent;
        chip.value = value;
        field.removeAttribute("aria-invalid");
        if (field !== typing) field.value = value.toUpperCase();
      }
      hint.textContent = (selected.backdrop && readable(selected.backdrop, true) !== selected.backdrop) ||
        (selected.accent && readable(selected.accent, false) !== selected.accent)
        ? "Preview adjusted for text contrast." : "";
    }

    function choose(update) {
      change(update);
      refresh();
    }

    const artworks = scenes.map(([artwork, name]) => element("button", {type:"button",
      class:"palette-option background-option", "data-artwork":artwork, onclick:() => choose({artwork})},
      element("span", {class:"palette-swatch", "aria-hidden":"true"}, artwork === "none" && atom()),
      element("strong", {}, name)));
    const palettes = themes.map(theme => element("label", {class:"palette-option", "data-palette":theme.id},
      element("input", {type:"radio", name:"banner-palette", value:theme.id, checked:theme.id === selected.palette,
        onchange:() => choose({palette:theme.id, backdrop:null})}),
      element("span", {class:"palette-swatch", "aria-hidden":"true"}), theme.name));
    const shades = swatches.map(([name, color]) => {
      const swatch = button("", () => choose({backdrop:color}), "tone-chip",
        {"aria-label":name + " backdrop", "data-shade":color, title:name + " " + color.toUpperCase()});
      swatch.style.setProperty("--shade", color);
      return swatch;
    });
    const advanced = element("details", {class:"tone-options"},
      element("summary", {}, "Advanced colors"),
      element("div", {class:"tone-swatches", role:"group", "aria-label":"Backdrop swatches"}, shades),
      element("div", {class:"tone-fields"}, colorField("backdrop", "Backdrop"), colorField("accent", "Accent")),
      hint);
    const reset = button("Reset colors", () => choose({accent:null, backdrop:null}), "tone-reset");
    dialog.replaceChildren(
      element("div", {class:"appearance-head"},
        element("div", {class:"appearance-title"}, element("h2", {id:"appearance-title"}, "Appearance"),
          button("Done", () => dialog.close(), "button primary")),
        element("div", {class:"appearance-preview", "aria-hidden":"true"}, sceneName, paletteName, atom())),
      element("div", {class:"appearance-settings"},
        element("fieldset", {class:"artwork-options"}, element("legend", {}, "Banner artwork"), artworks),
        element("div", {class:"palette-settings"},
          element("fieldset", {class:"theme-options"}, element("legend", {}, "Color palette"), palettes),
          element("div", {class:"tone-controls"}, advanced, reset))));
    refresh();
    dialog.addEventListener("close", () => {
      if (colorTimer) save();
      if (trigger.isConnected) trigger.focus({preventScroll:true});
    }, {once:true});
    dialog.showModal();
    dialog.querySelector('[aria-pressed="true"]').focus({preventScroll:true});
    dialog.scrollTop = 0;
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
