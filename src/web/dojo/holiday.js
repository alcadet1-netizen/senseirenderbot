// New Year mood for the /dojo interface: fine snowflakes, a draped garland of
// RGB lights, snowdrifts that slowly accumulate from nothing, and a stylish
// countdown to the New Year above the "ТВОИ ОЧКИ" caption. Everything is
// date-gated and auto-clears once the winter-holiday season ends, so there is
// nothing to switch off by hand. Reduced-motion users keep the static scene
// (drifts + lights + countdown) without the falling animation.
(() => {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";

  // Active from late November through the Orthodox Christmas / Old New Year
  // window. After January 14 the layer is never built, so it disappears on its
  // own. Override for previewing with ?holiday=on (or force off with ?holiday=off).
  function isHolidaySeason(date) {
    const m = date.getMonth(); // 0 = Jan
    const d = date.getDate();
    if (m === 10 && d >= 25) return true; // Nov 25 onward
    if (m === 11) return true; // all of December
    if (m === 0 && d <= 14) return true; // through Jan 14
    return false;
  }

  function readOverride() {
    try {
      const v = new URLSearchParams(location.search).get("holiday");
      if (v === "on") return true;
      if (v === "off") return false;
    } catch {}
    return null;
  }

  function motionReduced() {
    return (
      document.documentElement.classList.contains("motion-reduced") ||
      (window.matchMedia &&
        window.matchMedia("(prefers-reduced-motion: reduce)").matches)
    );
  }

  const rnd = (min, max) => min + Math.random() * (max - min);
  const rndi = (min, max) => Math.floor(rnd(min, max + 1));

  function buildGarland(container, width) {
    const top = 4;
    const dip = Math.min(56, Math.round(width * 0.045));
    const height = top + dip + 18;
    const n = Math.max(4, Math.min(12, Math.round(width / 120)));
    const seg = width / n;

    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("class", "garland");
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.setAttribute("width", String(width));
    svg.setAttribute("height", String(height));
    svg.setAttribute("preserveAspectRatio", "none");

    const wire = document.createElementNS(SVG_NS, "path");
    let d = `M0 ${top}`;
    for (let i = 0; i < n; i++) {
      const x0 = i * seg;
      d += ` Q ${x0 + seg / 2} ${top + dip} ${x0 + seg} ${top}`;
    }
    wire.setAttribute("class", "wire");
    wire.setAttribute("d", d);
    svg.appendChild(wire);

    const q = (p0, c, p1, t) => {
      const mt = 1 - t;
      return {
        x: mt * mt * p0.x + 2 * mt * t * c.x + t * t * p1.x,
        y: mt * mt * p0.y + 2 * mt * t * c.y + t * t * p1.y,
      };
    };
    let ci = 0;
    for (let i = 0; i < n; i++) {
      const x0 = i * seg;
      const p0 = { x: x0, y: top };
      const c = { x: x0 + seg / 2, y: top + dip };
      const p1 = { x: x0 + seg, y: top };
      for (const t of [0.2, 0.5, 0.8]) {
        const pt = q(p0, c, p1, t);
        const bulb = document.createElementNS(SVG_NS, "circle");
        bulb.setAttribute("class", "bulb");
        bulb.setAttribute("cx", pt.x.toFixed(1));
        bulb.setAttribute("cy", pt.y.toFixed(1));
        bulb.setAttribute("r", rnd(4, 6).toFixed(1));
        // Each bulb starts at its own vivid RGB hue, then the bulb-rgb keyframe
        // cycles it through the whole spectrum so it blinks in any colour.
        bulb.style.setProperty("color", `hsl(${(ci * 53) % 360} 90% 62%)`);
        bulb.setAttribute("fill", "currentColor");
        bulb.style.setProperty("--tw", rnd(1.8, 3.4).toFixed(2) + "s");
        bulb.style.setProperty("--delay", (-rnd(0, 3)).toFixed(2) + "s");
        bulb.style.setProperty("--rgb", rnd(4, 9).toFixed(1) + "s");
        bulb.style.setProperty("--rdelay", (-rnd(0, 6)).toFixed(1) + "s");
        svg.appendChild(bulb);
        ci++;
      }
    }
    container.appendChild(svg);
  }

  function buildDrifts(container) {
    const drifts = document.createElement("div");
    drifts.className = "drifts";
    for (const cls of ["drift base", "drift a", "drift b", "drift c", "drift d"]) {
      const el = document.createElement("i");
      el.className = cls;
      drifts.appendChild(el);
    }
    container.appendChild(drifts);
  }

  // A small Christmas tree with gifts, drawn as inline SVG (no inline styles,
  // so it passes the strict CSP). Lights twinkle via the .xmas-light class.
  function buildTree(container) {
    const wrap = document.createElement("div");
    wrap.className = "holiday-tree";
    wrap.setAttribute("aria-hidden", "true");
    wrap.innerHTML =
      '<svg viewBox="0 0 220 260" xmlns="http://www.w3.org/2000/svg">' +
      '<defs><linearGradient id="nyTree" x1="0" y1="0" x2="0" y2="1">' +
      '<stop offset="0" stop-color="#39c07a"/><stop offset="1" stop-color="#0e6b3e"/>' +
      "</linearGradient></defs>" +
      '<g><rect x="22" y="214" width="46" height="42" rx="5" fill="#e23b54"/>' +
      '<rect x="22" y="214" width="46" height="42" rx="5" fill="none" stroke="#ffd166" stroke-width="4"/>' +
      '<rect x="41" y="214" width="9" height="42" fill="#ffd166"/>' +
      '<rect x="22" y="231" width="46" height="9" fill="#ffd166"/></g>' +
      '<g><rect x="150" y="220" width="42" height="36" rx="5" fill="#4cc9f0"/>' +
      '<rect x="150" y="220" width="42" height="36" rx="5" fill="none" stroke="#ffd166" stroke-width="4"/>' +
      '<rect x="167" y="220" width="9" height="36" fill="#ffd166"/>' +
      '<rect x="150" y="235" width="42" height="9" fill="#ffd166"/></g>' +
      '<rect x="100" y="196" width="20" height="42" rx="3" fill="#7a4a25"/>' +
      '<polygon points="110,24 66,120 154,120" fill="url(#nyTree)"/>' +
      '<polygon points="110,70 52,168 168,168" fill="url(#nyTree)"/>' +
      '<polygon points="110,116 38,214 182,214" fill="url(#nyTree)"/>' +
      '<polygon points="110,5 113.5,15.1 124.3,15.4 115.7,21.9 118.8,32.1 110,26 101.2,32.1 104.3,21.9 95.7,15.4 106.5,15.1" fill="#ffd166"/>' +
      '<circle class="xmas-light" cx="110" cy="42" r="3.2" fill="#fff3b0"/>' +
      '<circle class="xmas-light" cx="86" cy="80" r="3" fill="#ff5d6c"/>' +
      '<circle class="xmas-light" cx="134" cy="88" r="3" fill="#7ef0a8"/>' +
      '<circle class="xmas-light" cx="72" cy="142" r="3.2" fill="#8ecbff"/>' +
      '<circle class="xmas-light" cx="148" cy="152" r="3.2" fill="#ffd166"/>' +
      '<circle class="xmas-light" cx="110" cy="172" r="3.4" fill="#ff5d6c"/>' +
      '<circle class="xmas-light" cx="64" cy="198" r="3.2" fill="#fff3b0"/>' +
      '<circle class="xmas-light" cx="156" cy="202" r="3.2" fill="#7ef0a8"/>' +
      "</svg>";
    container.appendChild(wrap);
  }

  function buildSnow(container, count) {
    const snow = document.createElement("div");
    snow.className = "snow";
    for (let i = 0; i < count; i++) {
      const flake = document.createElement("i");
      flake.className = "flake";
      const depth = Math.random();
      const size = 4 + depth * 7; // fine, small snowflakes
      flake.style.setProperty("--x", rnd(0, 100).toFixed(2) + "%");
      flake.style.setProperty("--size", size.toFixed(1) + "px");
      flake.style.setProperty("--duration", rnd(8, 17).toFixed(2) + "s");
      flake.style.setProperty("--delay", (-rnd(0, 17)).toFixed(2) + "s");
      flake.style.setProperty("--sway", (depth < 0.5 ? -1 : 1) * rnd(18, 80).toFixed(0) + "px");
      flake.style.setProperty("--opacity", (0.55 + depth * 0.4).toFixed(2));
      snow.appendChild(flake);
    }
    container.appendChild(snow);
  }

  function formatCountdown(diff) {
    const s = Math.floor(diff / 1000);
    const d = Math.floor(s / 86400);
    const h = Math.floor((s % 86400) / 3600);
    const m = Math.floor((s % 3600) / 60);
    const sec = s % 60;
    const pad = (n) => String(n).padStart(2, "0");
    return `${d} дн ${pad(h)}:${pad(m)}:${pad(sec)}`;
  }

  function buildCountdown() {
    if (document.getElementById("ny-countdown")) return;
    const anchor = document.querySelector(".balance");
    if (!anchor) return;
    const el = document.createElement("div");
    el.className = "ny-countdown";
    el.id = "ny-countdown";
    el.setAttribute("aria-live", "polite");
    el.innerHTML =
      '<span class="ny-flake">❄</span>' +
      '<span class="ny-label">До Нового года осталось</span>' +
      '<span class="ny-time" id="ny-time">—</span>';
    anchor.parentNode.insertBefore(el, anchor);

    const label = el.querySelector(".ny-label");
    const time = el.querySelector("#ny-time");
    const tick = () => {
      const now = new Date();
      // Already in the New Year holiday window (Jan 1–14): celebrate.
      if (now.getMonth() === 0 && now.getDate() <= 14) {
        el.classList.add("is-newyear");
        label.textContent = `С Новым ${now.getFullYear()} годом!`;
        time.textContent = "";
        return;
      }
      const target = new Date(now.getFullYear() + 1, 0, 1, 0, 0, 0, 0);
      const diff = target - now;
      if (diff <= 0) {
        el.classList.add("is-newyear");
        label.textContent = `С Новым ${now.getFullYear() + 1} годом!`;
        time.textContent = "";
        return;
      }
      time.textContent = formatCountdown(diff);
    };
    tick();
    setInterval(tick, 1000);
  }

  function buildHoliday() {
    if (document.querySelector(".holiday")) return;
    const root = document.createElement("div");
    root.className = "holiday";
    root.setAttribute("aria-hidden", "true");

    buildDrifts(root);
    buildTree(root);
    const reduced = motionReduced();
    if (!reduced) {
      const narrow = window.innerWidth < 480;
      buildSnow(root, narrow ? 38 : 78);
    }
    buildGarland(root, Math.max(320, window.innerWidth));
    document.body.appendChild(root);
    buildCountdown();
  }

  function init() {
    const override = readOverride();
    const active = override === null ? isHolidaySeason(new Date()) : override;
    if (!active) return;
    buildHoliday();

    let t;
    window.addEventListener("resize", () => {
      clearTimeout(t);
      t = setTimeout(() => {
        const old = document.querySelector(".holiday");
        if (old) old.remove();
        buildHoliday();
      }, 200);
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
