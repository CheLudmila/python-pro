// The planning form: ready durations and a summary of what the customers will get.
"use strict";

(() => {
  const form = document.getElementById("lot-form");
  const summary = document.getElementById("lot-summary");
  if (!form || !summary) return;
  // The shop's own clock, kept as if it were UTC: the computer of the manager may be in another time zone.
  const opened = performance.now();
  const shopTime = Date.parse(`${form.dataset.now}Z`);
  const minute = 60000;
  const language = document.documentElement.lang;
  const clock = new Intl.DateTimeFormat(language, {
    timeZone: "UTC", day: "numeric", month: "long", hour: "2-digit", minute: "2-digit",
  });
  const money = new Intl.NumberFormat(language, { maximumFractionDigits: 2 });
  const field = (name) => form.elements[name];
  const length = (name) => Number(field(`${name}_0`).value) * Number(field(`${name}_1`).value) * minute;

  function setLength(name, minutes) {
    const unit = [1440, 60, 1].find((size) => minutes % size === 0);
    field(`${name}_0`).value = minutes / unit;
    field(`${name}_1`).value = unit;
  }

  function show(name, text) {
    summary.querySelector(`[data-out="${name}"]`).textContent = text;
  }

  function update() {
    const chosen = Date.parse(`${field("entries_from").value}Z`);
    const from = Number.isNaN(chosen) ? shopTime + performance.now() - opened : chosen;
    const until = from + length("entries_length");
    const start = until + length("pause");
    const end = start + length("bidding_length");
    show("entries", until > from ? `${clock.format(from)} – ${clock.format(until)}` : "…");
    show("bidding", end > start ? `${clock.format(start)} – ${clock.format(end)}` : "…");
    const least = Number(field("min_bid").value);
    const value = Number(field("step_value").value);
    const step = field("step_kind").value === "fixed" ? value : Math.max(Math.round(least * value) / 100, 0.01);
    show("bids", least > 0 && value > 0
      ? [0, 1, 2, 3].map((count) => money.format(least + count * step)).join(" → ") : "…");
  }

  for (const button of form.querySelectorAll("[data-entries]")) {
    button.addEventListener("click", () => {
      setLength("entries_length", Number(button.dataset.entries));
      setLength("bidding_length", Number(button.dataset.bidding));
      update();
    });
  }
  form.addEventListener("input", update);
  setInterval(update, 10000);
  document.getElementById("lot-presets").hidden = false;
  summary.hidden = false;
  update();
})();
