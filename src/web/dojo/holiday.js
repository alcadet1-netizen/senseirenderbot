// New Year mood for the /dojo interface: falling snow, a draped garland of
// lights, and snowdrifts that slowly accumulate at the bottom. Everything is
// date-gated and auto-clears once the winter-holiday season ends, so there is
// nothing to switch off by hand. Reduced-motion users keep the static scene
// (drifts + lights) without the falling animation.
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

    const colors = ["#ff5d6c", "#ffd9a0", "#7ef0a8", "#8ecbff", "#fff4e6"];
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
        const col = colors[ci++ % colors.length];
        bulb.style.setProperty("color", col);
        bulb.setAttribute("fill", "currentColor");
        bulb.style.setProperty("--tw", rnd(1.8, 3.4).toFixed(2) + "s");
        bulb.style.setProperty("--delay", (-rnd(0, 3)).toFixed(2) + "s");
        svg.appendChild(bulb);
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

  function buildSnow(container, count) {
    const snow = document.createElement("div");
    snow.className = "snow";
    for (let i = 0; i < count; i++) {
      const flake = document.createElement("i");
      flake.className = "flake";
      const depth = Math.random();
      const size = 2 + depth * 7; // closer flakes are bigger
      flake.style.setProperty("--x", rnd(0, 100).toFixed(2) + "%");
      flake.style.setProperty("--size", size.toFixed(1) + "px");
      flake.style.setProperty("--duration", rnd(7, 16).toFixed(2) + "s");
      flake.style.setProperty("--delay", (-rnd(0, 16)).toFixed(2) + "s");
      flake.style.setProperty("--sway", (depth < 0.5 ? -1 : 1) * rnd(20, 90).toFixed(0) + "px");
      flake.style.setProperty("--opacity", (0.5 + depth * 0.45).toFixed(2));
      snow.appendChild(flake);
    }
    container.appendChild(snow);
  }

  function buildHoliday() {
    if (document.querySelector(".holiday")) return;
    const root = document.createElement("div");
    root.className = "holiday";
    root.setAttribute("aria-hidden", "true");

    buildDrifts(root);
    const reduced = motionReduced();
    if (!reduced) {
      const narrow = window.innerWidth < 480;
      buildSnow(root, narrow ? 34 : 72);
    }
    buildGarland(root, Math.max(320, window.innerWidth));
    document.body.appendChild(root);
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
