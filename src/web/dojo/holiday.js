// Festive winter mood for the /dojo interface: Christmas fir trees and gifts in
// the background, gentle snowflakes, a subtle garland of glowing lights at the
// top edge, and a compact single-line countdown above "ТВОИ ОЧКИ". Everything
// is date-gated and auto-clears once the winter-holiday season ends.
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

  function buildBackdrop(host) {
    if (!host || host.querySelector(".holiday-backdrop")) return;
    const img = document.createElement("img");
    img.className = "holiday-backdrop";
    img.src = "/miniapp/dojo/assets/holiday-bg.webp";
    img.alt = "";
    img.decoding = "async";
    img.setAttribute("aria-hidden", "true");
    const base = host.querySelector(".backdrop");
    if (base && base.parentNode === host) {
      base.insertAdjacentElement("afterend", img);
    } else {
      host.prepend(img);
    }
  }

  function buildGarland(container, width) {
    const top = 2;
    const dip = Math.min(12, Math.round(width * 0.024));
    const height = top + dip + 12;
    const n = Math.max(4, Math.min(10, Math.round(width / 96)));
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
      for (const t of [0.22, 0.52, 0.82]) {
        const pt = q(p0, c, p1, t);
        const bulb = document.createElementNS(SVG_NS, "circle");
        bulb.setAttribute("class", "bulb");
        bulb.setAttribute("cx", pt.x.toFixed(1));
        bulb.setAttribute("cy", pt.y.toFixed(1));
        bulb.setAttribute("r", rnd(2.8, 4.2).toFixed(1));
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

  function buildSnow(container, count) {
    const snow = document.createElement("div");
    snow.className = "snow";
    for (let i = 0; i < count; i++) {
      const flake = document.createElement("i");
      flake.className = "flake";
      const depth = Math.random();
      const size = 3.5 + depth * 5.5;
      flake.style.setProperty("--x", rnd(0, 100).toFixed(2) + "%");
      flake.style.setProperty("--size", size.toFixed(1) + "px");
      flake.style.setProperty("--duration", rnd(9, 18).toFixed(2) + "s");
      flake.style.setProperty("--delay", (-rnd(0, 18)).toFixed(2) + "s");
      flake.style.setProperty(
        "--sway",
        (depth < 0.5 ? -1 : 1) * rnd(16, 64).toFixed(0) + "px",
      );
      flake.style.setProperty("--opacity", (0.45 + depth * 0.38).toFixed(2));
      snow.appendChild(flake);
    }
    container.appendChild(snow);
  }

  function isEnglish() {
    return document.documentElement.lang === "en";
  }

  function formatCountdown(diff, en) {
    const s = Math.floor(diff / 1000);
    const d = Math.floor(s / 86400);
    const h = Math.floor((s % 86400) / 3600);
    const m = Math.floor((s % 3600) / 60);
    const sec = s % 60;
    const pad = (n) => String(n).padStart(2, "0");
    const unit = en ? "d" : " дн";
    return `${d}${unit} ${pad(h)}:${pad(m)}:${pad(sec)}`;
  }

  let countdownTimer = 0;

  function buildCountdown() {
    if (document.getElementById("ny-countdown")) return;
    const anchor = document.querySelector(".balance");
    if (!anchor) return;
    const el = document.createElement("div");
    el.className = "ny-countdown";
    el.id = "ny-countdown";
    el.setAttribute("aria-live", "off");
    el.innerHTML =
      '<span class="ny-flake" aria-hidden="true">❄</span>' +
      '<span class="ny-label">До Нового года осталось</span>' +
      '<span class="ny-time" id="ny-time">—</span>';
    anchor.parentNode.insertBefore(el, anchor);

    const label = el.querySelector(".ny-label");
    const time = el.querySelector("#ny-time");
    const tick = () => {
      const now = new Date();
      const en = isEnglish();
      if (now.getMonth() === 0 && now.getDate() <= 14) {
        el.classList.add("is-newyear");
        label.textContent = en
          ? `Happy New Year ${now.getFullYear()}!`
          : `С Новым ${now.getFullYear()} годом!`;
        time.textContent = "";
        return;
      }
      const target = new Date(now.getFullYear() + 1, 0, 1, 0, 0, 0, 0);
      const diff = target - now;
      if (diff <= 0) {
        el.classList.add("is-newyear");
        const year = now.getFullYear() + 1;
        label.textContent = en
          ? `Happy New Year ${year}!`
          : `С Новым ${year} годом!`;
        time.textContent = "";
        return;
      }
      el.classList.remove("is-newyear");
      label.textContent = en ? "Until New Year" : "До Нового года осталось";
      time.textContent = formatCountdown(diff, en);
    };
    tick();
    if (countdownTimer) clearInterval(countdownTimer);
    countdownTimer = setInterval(tick, 1000);
    if (typeof MutationObserver === "function") {
      new MutationObserver(tick).observe(document.documentElement, {
        attributes: true,
        attributeFilter: ["lang"],
      });
    }
  }

  function buildHoliday() {
    if (document.querySelector(".holiday")) return;
    const app = document.getElementById("app");
    const host = app || document.body;
    document.documentElement.classList.add("is-holiday");
    if (app) buildBackdrop(app);

    const root = document.createElement("div");
    root.className = "holiday";
    root.setAttribute("aria-hidden", "true");

    const width = Math.max(
      320,
      Math.round((app && app.clientWidth) || window.innerWidth || 390),
    );
    if (!motionReduced()) {
      buildSnow(root, width < 480 ? 30 : 52);
    }
    buildGarland(root, width);
    host.appendChild(root);
    buildCountdown();
  }

  function rebuildOverlay() {
    const old = document.querySelector(".holiday");
    if (old) old.remove();
    buildHoliday();
  }

  function init() {
    const override = readOverride();
    const active = override === null ? isHolidaySeason(new Date()) : override;
    if (!active) return;
    buildHoliday();

    let t;
    window.addEventListener("resize", () => {
      clearTimeout(t);
      t = setTimeout(rebuildOverlay, 200);
    });
    window.addEventListener("sensei-motion-change", rebuildOverlay);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
