"use strict";
// Loading indicator: two pixel-art players tossing a football back and forth, shown in the middle of the window
// whenever the page is waiting on the local server. It wraps fetch(), so every request counts
// (except quiet background ones), and appears only when something takes longer than a moment.
(() => {
  const SHOW_AFTER = 250;   // ms: quicker requests never show it
  const MIN_SHOWN = 600;    // ms: once shown, stay long enough to see a throw
  // Background traffic that shouldn't trigger it: the scores ribbon, sync polling, autosaves.
  const QUIET = [/^\/api\/scores/, /^\/api\/sync\/progress/, /^\/api\/mockdraft$/, /^\/api\/podcast\/plan$/];

  // One player facing right, on a 10 x 18 grid. The team color comes from the group's "fill".
  const player = (cls) => `
    <g class="ld-player ${cls}">
      <rect x="2" y="0" width="5" height="1"/><rect x="1" y="1" width="7" height="3"/>
      <rect class="ld-skin" x="5" y="2" width="2" height="2"/><rect class="ld-mask" x="7" y="3" width="2" height="1"/>
      <rect x="1" y="4" width="7" height="6"/><rect class="ld-num" x="3" y="6" width="2" height="2"/>
      <g class="ld-arm-down"><rect class="ld-skin" x="6" y="5" width="2" height="4"/></g>
      <g class="ld-arm-up"><rect class="ld-skin" x="7" y="4" width="2" height="1"/><rect class="ld-skin" x="8" y="2" width="2" height="2"/></g>
      <rect class="ld-pants" x="1" y="10" width="7" height="3"/>
      <rect x="2" y="13" width="2" height="4"/><rect x="5" y="13" width="2" height="4"/>
      <rect class="ld-shoe" x="1" y="17" width="3" height="1"/><rect class="ld-shoe" x="5" y="17" width="3" height="1"/>
    </g>`;
  const svg = `
    <svg class="ld-art" viewBox="0 0 80 28" width="360" height="126" shape-rendering="crispEdges" aria-hidden="true">
      <rect class="ld-grass" x="0" y="26" width="80" height="2"/>
      <rect class="ld-yard" x="39" y="26" width="2" height="2"/>
      <g transform="translate(3 8)">${player("home")}</g>
      <g transform="translate(77 8) scale(-1 1)">${player("away")}</g>
      <g class="ld-ball"><rect x="1" y="0" width="3" height="3"/><rect x="0" y="1" width="5" height="1"/><rect class="ld-lace" x="2" y="1" width="1" height="1"/></g>
    </svg>`;

  let el = null, pending = 0, holds = new Set(), showTimer = null, shownAt = 0, hideTimer = null;
  function mount() {
    if (el || !document.body) return;
    el = document.createElement("div");
    el.className = "ld-toast";
    el.setAttribute("role", "status");
    el.setAttribute("aria-live", "polite");
    el.innerHTML = `${svg}<span class="ld-text">Loading…</span>`;
    document.body.appendChild(el);
  }
  const busy = () => pending > 0 || holds.size > 0;
  function update() {
    mount();
    if (!el) return;
    if (busy()) {
      clearTimeout(hideTimer); hideTimer = null;
      if (!el.classList.contains("on") && !showTimer) {
        showTimer = setTimeout(() => { showTimer = null; if (busy()) { el.classList.add("on"); shownAt = Date.now(); } }, SHOW_AFTER);
      }
    } else {
      clearTimeout(showTimer); showTimer = null;
      if (el.classList.contains("on") && !hideTimer) {
        hideTimer = setTimeout(() => { hideTimer = null; if (!busy()) el.classList.remove("on"); },
          Math.max(0, MIN_SHOWN - (Date.now() - shownAt)));
      }
    }
  }

  const realFetch = window.fetch.bind(window);
  window.fetch = (input, init) => {
    let path = "";
    try { path = new URL(typeof input === "string" ? input : input.url, location.href).pathname; } catch { /* leave blank */ }
    if (QUIET.some((re) => re.test(path))) return realFetch(input, init);
    pending++; update();
    return realFetch(input, init).finally(() => { pending--; update(); });
  };
  // For long jobs made of many quick requests (a sync): FFLoader.hold("sync", true/false).
  window.FFLoader = { hold(key, on) { if (on) holds.add(key); else holds.delete(key); update(); } };
  document.addEventListener("DOMContentLoaded", mount);
})();
