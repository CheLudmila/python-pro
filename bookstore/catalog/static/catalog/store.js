// The cart, the wishlist and the catalog filters without page reloads.
//
// A form with data-live="<region id>" is sent in the background. The server answers with the same page it shows
// without JavaScript, and only the regions marked with data-live-region are taken from it. So the server stays
// the only place that knows how the cart looks, and every form still works when this script is off.
"use strict";

(() => {
  const toasts = document.getElementById("live-messages");
  const cartUrl = document.getElementById("cart-link").href;
  let queue = Promise.resolve();
  let waiting = 0;

  function showMessage(text, isError) {
    const toast = document.createElement("div");
    toast.className = `alert ${isError ? "alert-danger" : "alert-success"} shadow mb-0`;
    toast.textContent = text;
    toasts.replaceChildren(toast);
    setTimeout(() => toast.remove(), isError ? 10000 : 4000);
  }

  // What the buyer has typed into the checkout form must survive an update of the cart.
  function checkoutFields(root) {
    return [...root.querySelectorAll("#checkout [name]")].filter((field) => !["hidden", "submit"].includes(field.type));
  }

  function replaceRegion(current, fresh) {
    if (current.dataset.liveRegion === "keep-focused" && current.contains(document.activeElement)) return;
    const bid = current.querySelector("#id_amount");
    const typedBid = bid && bid.value !== bid.defaultValue ? bid.value : null;
    const typed = new Map(checkoutFields(current).map((field) => [field.name, field]));
    const focused = current.contains(document.activeElement) ? document.activeElement : null;
    current.replaceWith(fresh);
    showCountdowns();
    for (const field of checkoutFields(fresh)) {
      const old = typed.get(field.name);
      if (!old) continue;
      if (field.type === "checkbox") field.checked = old.checked;
      else field.value = old.value;
    }
    const freshBid = fresh.querySelector("#id_amount");
    if (freshBid && typedBid !== null && Number(typedBid) >= Number(freshBid.min)) freshBid.value = typedBid;
    if (focused) {
      const target = (focused.id && document.getElementById(focused.id)) || fresh;
      target.focus({ preventScroll: true });
    }
  }

  async function load(url, options, region) {
    const response = await fetch(url, options);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const page = new DOMParser().parseFromString(await response.text(), "text/html");
    if (!page.getElementById(region)) {
      if (options.method === "POST") location.reload(); // e.g. the session has ended and the server asks to log in
      else location.assign(url);
      return;
    }
    if (waiting === 1) { // a newer change is already on its way: its answer will be the right one
      for (const current of document.querySelectorAll("[data-live-region]")) {
        const fresh = page.getElementById(current.id);
        if (fresh) replaceRegion(current, document.adoptNode(fresh));
      }
    }
    for (const alert of page.querySelectorAll("#messages .alert")) {
      showMessage(alert.textContent, alert.classList.contains("alert-danger"));
    }
  }

  // One request at a time, in the order of the buyer's actions.
  function enqueue(url, options, region) {
    waiting += 1;
    queue = queue
      .then(() => load(url, options, region))
      .catch(() => showMessage(toasts.dataset.error, true))
      .finally(() => { waiting -= 1; });
    return queue;
  }

  // Filters live in the address, so a filtered catalog can be bookmarked, shared and returned to.
  function show(url, region) {
    if (url !== location.href) history.pushState(null, "", url);
    return enqueue(url, {}, region);
  }

  function filtersUrl(form) {
    const url = new URL(form.action);
    for (const [name, value] of new FormData(form)) if (value.trim()) url.searchParams.set(name, value.trim());
    return url.href;
  }

  window.addEventListener("popstate", () => {
    if (document.getElementById("results")) enqueue(location.href, {}, "results");
  });

  document.addEventListener("click", (event) => {
    const link = event.target.closest("a[data-live]");
    if (!link || event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    show(link.href, link.dataset.live);
  });

  document.addEventListener("submit", (event) => {
    const form = event.target;
    // The filters may have changed the address since the page was loaded.
    if (form.classList.contains("language-switcher")) form.elements.next.value = location.pathname + location.search;
    if (!form.dataset.live) return;
    event.preventDefault();
    if (form.method === "get") {
      show(filtersUrl(form), form.dataset.live);
      return;
    }
    if (form.ariaBusy === "true") return; // a double click
    const body = new FormData(form);
    if (event.submitter?.name) body.append(event.submitter.name, event.submitter.value);
    const isQuantity = "autosubmit" in form.dataset;
    if (!isQuantity) form.ariaBusy = "true";
    enqueue(form.action, { method: "POST", body }, form.dataset.live).then(() => { form.ariaBusy = null; });
  });

  // Closed news disappear at once; the server only has to remember it.
  document.addEventListener("submit", async (event) => {
    const form = event.target;
    if (!form.classList.contains("news-close")) return;
    event.preventDefault();
    const button = form.querySelector("button");
    button.disabled = true;
    try {
      const response = await fetch(form.action, { method: "POST", body: new FormData(form), redirect: "manual" });
      if (response.type !== "opaqueredirect") throw new Error(`HTTP ${response.status}`);
      const section = form.closest("#news");
      form.closest("[data-news]").remove();
      const next = section.querySelector(".news-close button");
      if (next) next.focus();
      else section.remove();
    } catch {
      button.disabled = false;
      showMessage(toasts.dataset.error, true);
    }
  });

  document.addEventListener("change", (event) => {
    const form = event.target.form;
    if (form && ("autosubmit" in form.dataset || form.id === "filter-form")) form.requestSubmit();
  });

  // The page of an auction asks for its present state every few seconds. Nothing is replaced until something has
  // changed, and a failed request is simply repeated: the bidders should not see a warning every three seconds.
  async function poll() {
    const region = document.querySelector("[data-live-poll]");
    if (!region) return;
    if (!document.hidden && waiting === 0) {
      try {
        const response = await fetch(region.dataset.liveUrl, { headers: { "X-Live-Poll": "1" } });
        if (response.ok) {
          const page = new DOMParser().parseFromString(await response.text(), "text/html");
          const fresh = page.getElementById(region.id);
          // A bid sent meanwhile has already brought a newer state.
          if (fresh && waiting === 0 && region.isConnected && fresh.dataset.version !== region.dataset.version) {
            replaceRegion(region, document.adoptNode(fresh));
          }
        }
      } catch { /* no connection now */ }
    }
    setTimeout(poll, Number(region.dataset.livePoll));
  }

  function showCountdowns() {
    for (const element of document.querySelectorAll("[data-countdown]")) {
      const left = Math.max(0, Math.ceil((new Date(element.dataset.countdown) - Date.now()) / 1000));
      const clock = [left / 3600 % 24, left / 60 % 60, left % 60].map((part) => String(Math.floor(part)).padStart(2, "0"));
      const days = Math.floor(left / 86400);
      element.textContent = (days ? `${days} ${toasts.dataset.days} ` : "") + clock.join(":");
    }
  }

  if (document.querySelector("[data-live-poll]")) setTimeout(poll, 3000);
  if (document.querySelector("[data-countdown], [data-live-poll]")) {
    showCountdowns();
    setInterval(showCountdowns, 1000);
  }

  // The Back button shows a remembered page, where the cart may be out of date.
  window.addEventListener("pageshow", (event) => {
    const [navigation] = performance.getEntriesByType("navigation");
    if (event.persisted || navigation?.type === "back_forward") enqueue(cartUrl, {}, "cart");
  });
})();
