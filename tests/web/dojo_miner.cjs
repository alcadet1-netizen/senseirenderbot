// Проверка майнера с подменой API: энергия, старт, таймер, сбор и вкладки.
const assert = require("node:assert/strict");
const { chromium } = require("playwright-core");

(async () => {
  const mod = require("@sparticuz/chromium"),
    bin = mod.default || mod;
  const browser = await chromium.launch({
    executablePath: await bin.executablePath(),
    args: bin.args,
    headless: true,
  });
  const page = await browser.newPage({
    viewport: { width: 390, height: 844 },
    bypassCSP: true,
  });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  // The real telegram-web-app.js is a network dependency the sandbox/CI may
  // not have; stub it deterministically — addInitScript below provides the
  // WebApp surface the page actually uses.
  await page.route("**/telegram.org/js/telegram-web-app.js",
    (route) => route.fulfill({body: "", contentType: "text/javascript"}));
  await page.addInitScript(() => {
    window.Telegram = {
      WebApp: {
        initData: "signed-test",
        initDataUnsafe: { user: { id: 700000123 } },
      },
    };
  });

  let phase = "ready";
  let started = 0;
  let finish = 0;
  let balance = 12840;
  let energyMax = 100;
  let taskEnergy = 0;
  let cycleEnergyStart = 100;
  let burned = 0;
  let claimed = false;
  const loseReceipt = process.env.DOJO_LOSE_RECEIPT === "1";
  let failStateOnce = false;
  let burnRequestId = "";
  const calls = [];
  const boostUntil = Date.now() / 1000 + 3600;

  await page.route("**/miniapp/dojo/api/**", async (route) => {
    const action = route.request().url().split("/").pop();
    calls.push(action);
    const now = Date.now() / 1000;
    if (action === "start") {
      phase = "mining";
      started = now;
      // 25s: long enough that the polling flip to ready_to_collect cannot
      // land inside the (slow, software-rendered) mining assertions, which
      // run ~10s after start in CI sandboxes; short enough that the
      // collect phase still arrives well inside the wait windows below.
      finish = now + 25;
    }
    if (action === "collect") {
      phase = "ready";
      balance += 20;
      if (loseReceipt) {
        failStateOnce = true;
        return route.abort("failed");
      }
    }
    if (action === "state" && failStateOnce) {
      failStateOnce = false;
      return route.abort("failed");
    }
    if (action === "task") {
      balance += 10000;
      taskEnergy = 100;
      claimed = true;
    }
    if (action === "start") {
      cycleEnergyStart = energyMax + taskEnergy;
      taskEnergy = 0;
    }
    if (action === "burn") {
      const body = route.request().postDataJSON();
      burnRequestId = body.request_id || "";
      const amount = Number(body.amount) || 0;
      balance -= amount;
      burned += amount;
    }
    if (phase === "mining" && now >= finish) phase = "ready_to_collect";
    const progress =
      phase === "mining"
        ? Math.max(0, Math.min(1, (now - started) / (finish - started)))
        : phase === "ready_to_collect"
          ? 1
          : 0;
    if (action === "profile") {
      await route.fulfill({json: {profile: {first_name: "<img src=x onerror=alert(1)>",
        level: 4, level_name: "Ученик", xp: 200, xp_next: 300, tickets: 3,
        messages: 15, streak: 2, has_katana: true, katana_caption: "Катана · 10 см",
        achievements_count: 1, wins: 2, losses: 1}}});
      return;
    }
    if (action === "upgrades") {
      await route.fulfill({
        json: {
          upgrades: {
            pickaxe_level: 0,
            pickaxe_max: 100,
            pickaxe_rate: 15,
            pickaxe_next_rate: 25,
            pickaxe_stars: 10,
            energy_purchases: 0,
            energy_max_purchases: 100,
            energy_bonus: 0,
            energy_stars: 50,
            base_energy: 100,
            auto_collect: false,
            auto_stars: 1000,
            boost_stars: 1,
            boost_percent: 50,
            boost_hours: 1,
            boost_purchased: true,
            boost_available: false,
            boost_once_per_cycle: true,
            boost_active: true,
            boost_until: boostUntil,
            boost_seconds_left: 3600,
          },
        },
      });
      return;
    }
    if (action === "bank") {
      await route.fulfill({
        json: {
          bank_balance: 900000,
          circulation: 100000,
          total_supply: 1000000,
          total_emitted: 1000000,
          lifetime_issued_estimate: 1000000,
          emission_cap: 10000000000,
          emission_remaining: 9999000000,
          emission_percent: 0.01,
          burned,
          confiscated: 5000,
          users: 42,
        },
      });
      return;
    }
    if (action === "share") {
      await route.fulfill({ json: { prepare_id: "prep-7", expires_at: 123 } });
      return;
    }
    if (action === "referrals") {
      await route.fulfill({
        json: {
          link: "https://t.me/Senseigame_bot?start=ref_7",
          level: 1,
          earned: 125.5,
          levels: [
            { level: 1, count: 3, active: 2 },
            { level: 2, count: 1, active: 1 },
            { level: 3, count: 0, active: 0 },
          ],
          rank: {
            title: "Новичок",
            emoji: "🥋",
            progress: 42,
            next: { title: "Ученик", required: 5 },
          },
          bonus: {
            eligible: true,
            paid: false,
            activity_days: 1,
            paid_upgrade: false,
          },
          members: [{ username: "student", active: true }],
        },
      });
      return;
    }
    if (action === "tasks") {
      await route.fulfill({
        json: {
          tasks: [
            {
              slug: "senseidurova",
              username: "SenseiDurova",
              title: "SenseiDurova",
              url: "https://t.me/SenseiDurova",
              reward_coins: 10000,
              energy_bonus: 100,
              claimed,
            },
            {
              slug: "link-0123456789abcdef",
              kind: "link",
              button_label: "Запустить",
              title: "Приложение Сенсея",
              host: "app.example",
              url: "https://app.example/ref_7",
              reward_coins: 5000,
              energy_bonus: 50,
              claimed: false,
            },
          ],
        },
      });
      return;
    }
    const state = {
      phase,
      server_now: now,
      balance,
      reward: 20,
      next_reward: 20,
      energy:
        phase === "ready"
          ? energyMax + taskEnergy
          : phase === "ready_to_collect"
            ? 0
            : Math.max(
                0,
                energyMax +
                  taskEnergy -
                  100 * Math.max(0, (Math.min(now, finish) - started) / 3600),
              ),
      energy_max: energyMax,
      permanent_energy_max: 200,
      energy_start: energyMax + taskEnergy,
      task_energy_pending: taskEnergy,
      energy_per_hour: 100,
      base_rate: 15,
      current_rate: 15,
      pickaxe_level: 0,
      energy_purchases: 0,
      auto_collect: false,
      boost_until: boostUntil,
      boost_active: true,
      boost_seconds_left: 3600,
      boost_percent: 50,
      cycle_seconds: 10800,
      started_at: started || null,
      finish_at: finish || null,
      remaining_ms: phase === "mining" ? Math.max(0, (finish - now) * 1000) : 0,
      progress,
      mined: 20,
    };
    if (action === "task") {
      Object.assign(state, {
        task: {
          slug: "senseidurova",
          username: "SenseiDurova",
          title: "SenseiDurova",
          url: "https://t.me/SenseiDurova",
          reward_coins: 10000,
          energy_bonus: 100,
          claimed: true,
        },
        reward_coins: 10000,
        energy_bonus: 100,
      });
    }
    await route.fulfill({ json: state });
  });

  await page.goto(process.env.DOJO_URL || "http://127.0.0.1:8080/miniapp/dojo");
  assert.equal(await page.locator("#boot").count(), 1);
  assert.equal(await page.locator(".boot-puff").count(), 9);
  assert.equal(await page.locator(".boot-spark").count(), 20);
  assert.ok(
    await page
      // Boot art became a wrapper div in the boot redesign; the image inside is what must load.
      .locator(".boot-art .boot-hero")
      .evaluate((img) => img.complete && img.naturalWidth > 0),
  );
  // The live bar starts at zero and is painted by seedBoot().
  assert.match(await page.locator("#boot-percent").textContent(), /^\d+%$/);
  const bootStarted = Number.parseInt(
    await page.locator("#boot-percent").textContent(),
    10,
  );
  if (bootStarted < 100) {
    await page.waitForFunction(
      (previous) =>
        Number.parseInt(
          document.querySelector("#boot-percent").textContent,
          10,
        ) > previous,
      bootStarted,
      // Software-rendered sandboxes starve timers during font loads.
      { timeout: 10000 },
    );
  }
  await page.waitForFunction(
    () => document.querySelector("#boot")?.hidden,
    null,
    {
      // Software-rendered CI sandboxes boot slowly; keep the semantics,
      // just wait longer.
      timeout: 15000,
    },
  );
  assert.equal(await page.locator("#boot").isVisible(), false);
  await page.evaluate(() => Promise.all([
    document.fonts.load('500 16px "Golos Text"'),
    document.fonts.load('600 14px "Unbounded"'),
    document.fonts.load('400 28px "DSEG7 Classic"'),
  ]));
  assert.ok(await page.evaluate(() => document.fonts.check('500 16px "Golos Text"')));
  assert.ok(await page.evaluate(() => document.fonts.check('600 14px "Unbounded"')));
  assert.ok(await page.evaluate(() => document.fonts.check('400 28px "DSEG7 Classic"')));
  assert.match(await page.locator('body').evaluate(el => getComputedStyle(el).fontFamily), /Golos Text/);
  assert.equal(await page.locator('.logo-wordmark').getAttribute('alt'), 'SENSEICOIN');

  for (const width of [320, 360, 390, 560]) {
    await page.setViewportSize({ width, height: 844 });
    const boxes = await Promise.all([".lang-switch", "#motion-setting", ".logo", ".info"]
      .map(selector => page.locator(selector).boundingBox()));
    for (let i = 0; i < boxes.length; i++) {
      assert.ok(boxes[i] && boxes[i].x >= 0 && boxes[i].x + boxes[i].width <= width,
        `header item ${i} must fit at ${width}px`);
      if (i) assert.ok(boxes[i - 1].x + boxes[i - 1].width <= boxes[i].x + 1,
        `header items must not overlap at ${width}px`);
    }
  }
  await page.setViewportSize({ width: 390, height: 844 });
  assert.equal(await page.locator("#motion-setting").textContent(), "ЭФФ. ВКЛ");
  await page.click("#motion-setting");
  assert.equal(await page.locator("#motion-setting").getAttribute("aria-pressed"), "false");
  assert.equal(await page.locator("#motion-setting").textContent(), "ЭФФ. ВЫКЛ");
  assert.equal(await page.locator("#magic-trail").isVisible(), true);
  await page.click("#motion-setting");
  assert.equal(await page.locator("#motion-setting").getAttribute("aria-pressed"), "true");

  await page.waitForFunction(
    () =>
      document.querySelector("#action-label").textContent === "НАЧАТЬ МАЙНИНГ",
  );
  assert.match(await page.locator("#balance").textContent(), /^12\s840$/);
  assert.ok((await page.locator(".sakura-leaf").count()) >= 9);
  assert.ok((await page.locator(".matrix-col").count()) >= 9);
  assert.equal(await page.locator("#energy").textContent(), "100 / 100");
  assert.equal(await page.locator("#status").textContent(), "СЕНСЕЙ ГОТОВ");
  assert.equal(await page.locator("#boost-pill").isVisible(), true);
  assert.match(await page.locator("#boost-pill").textContent(), /СКОРОСТЬ/);
  assert.ok(
    await page
      .locator("#app")
      .evaluate((n) => n.classList.contains("phase-ready")),
  );
  assert.equal(await page.locator("#mine-meter").isVisible(), true);
  assert.match(await page.locator("#chain-status").textContent(), /ОЖИДАНИЕ/);
  assert.equal(await page.locator("#bonus-sheet").isVisible(), false);
  assert.equal(await page.locator("#burn").isVisible(), true);
  await page.click("#bonus-open", { force: true }); // the tile pulses forever (bonus-heartbeat), so it never passes Playwright's stability check
  assert.equal(await page.locator("#bonus-sheet").isVisible(), true);
  assert.equal(await page.locator("#bonus-open").getAttribute("aria-expanded"), "true");
  for (const selector of ["#roadmap", "#daily-open", "#chest-open"]) {
    const box = await page.locator(selector).boundingBox();
    assert.ok(Math.abs(box.width - box.height) < 1, `${selector} must be square`);
  }
  const roadmap = await page.locator(".roadmap-sticker").textContent();
  assert.match(roadmap, /ROAD MAP/);
  assert.doesNotMatch(roadmap, /AIRDROP|Q4 2026|TGE|КОГДА/);
  await page.click("#roadmap");
  assert.equal(await page.locator("#roadmap-sheet").isVisible(), true);
  const roadmapModal = await page.locator("#roadmap-sheet").textContent();
  assert.match(roadmapModal, /TGE · FINISH MINE/);
  assert.match(roadmapModal, /WHEN ALL COINS ARE MINED/);
  assert.match(roadmapModal, /10,000,000,000/);
  assert.match(roadmapModal, /DEX LISTING/);
  assert.match(roadmapModal, /PLANNED · NO DATE/);
  await page.click("#roadmap-sheet .sheet-done");
  assert.equal(await page.locator("#roadmap-sheet").isVisible(), false);
  const readyBox = await page.locator("#orb").boundingBox();
  assert.ok(readyBox.width <= 182, `orb is too wide: ${readyBox.width}`);
  assert.equal(await page.locator("#timer-face").isVisible(), false);
  assert.equal(await page.locator(".ambient-aura").count(), 1);
  assert.equal(await page.locator(".ambient-ray").count(), 1);
  assert.ok((await page.locator("#ambient-mist .ambient-puff").count()) >= 3);
  assert.ok((await page.locator("#ambient-dust .ambient-mote").count()) >= 12);
  const burnFlame = await page.locator(".burn-flame").boundingBox();
  const burnTitle = await page.locator(".burn-title").boundingBox();
  assert.ok(
    burnTitle.y >= burnFlame.y + burnFlame.height - 1,
    "BURN caption must sit below the flame",
  );
  // Layout widths, not bounding boxes: the bonus tile pulses (transform
  // scale), so a boundingBox comparison would race the heartbeat animation.
  const tileWidths = await page.evaluate(() => ({
    burn: document.querySelector("#burn").offsetWidth,
    bonus: document.querySelector("#bonus-open").offsetWidth,
  }));
  assert.ok(Math.abs(tileWidths.burn - tileWidths.bonus) < 1, "action tiles should match");
  const readyFit = await page.evaluate(() => {
    const stage = document.querySelector(".stage");
    const action = document.querySelector("#action").getBoundingClientRect();
    const tabs = document.querySelector(".tabs").getBoundingClientRect();
    return {
      viewport: innerHeight,
      document: document.documentElement.scrollHeight,
      stage: stage.clientHeight,
      stageScroll: stage.scrollHeight,
      actionBottom: action.bottom,
      tabsTop: tabs.top,
    };
  });
  assert.ok(readyFit.document <= readyFit.viewport + 1, "page scrolls");
  assert.ok(readyFit.stageScroll <= readyFit.stage + 1, "stage scrolls");
  assert.ok(readyFit.actionBottom <= readyFit.tabsTop + 1, "orb overlaps tabs");
  await page.screenshot({ path: ".cache/miner2-ready.png" });

  await page.click("#action");
  await page.waitForFunction(
    () => document.querySelector("#app").classList.contains("phase-mining"),
    { timeout: 5000 },
  );
  const stageForTrail = await page.locator("#orb").boundingBox();
  const x = stageForTrail.x + stageForTrail.width / 2;
  const y = stageForTrail.y + stageForTrail.height / 2;
  await page.mouse.move(x - 35, y);
  await page.mouse.down();
  await page.mouse.move(x + 35, y + 15, { steps: 12 });
  await page.waitForTimeout(80);
  assert.ok(await page.locator("#magic-trail").evaluate(canvas => {
    const pixels = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data;
    for (let i = 3; i < pixels.length; i += 4) if (pixels[i] > 0) return true;
    return false;
  }), "moving while pressed should draw a trail");
  await page.mouse.up();
  await page.waitForTimeout(1000);
  assert.ok(await page.locator("#magic-trail").evaluate(canvas => {
    const pixels = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data;
    for (let i = 3; i < pixels.length; i += 4) if (pixels[i] > 0) return false;
    return true;
  }), "trail must fade after release");
  await page.emulateMedia({ reducedMotion: "reduce" });
  assert.equal(await page.locator("#magic-trail").isVisible(), true);
  await page.emulateMedia({ reducedMotion: "no-preference" });
  assert.match(
    await page.locator("#action-label").textContent(),
    /^\d\d:\d\d:\d\d$/,
  );
  const miningBox = await page.locator("#orb").boundingBox();
  assert.ok(
    Math.abs(miningBox.y - readyBox.y) < 1,
    `action button moved from ${readyBox.y} to ${miningBox.y}`,
  );
  assert.equal(await page.locator("#timer-face").isVisible(), true);
  assert.match(await page.locator("#timer-digits").textContent(), /^\d\d:\d\d:\d\d$/);
  assert.match(await page.locator("#timer-digits").evaluate(el => getComputedStyle(el).fontFamily), /DSEG7 Classic/);
  assert.equal(await page.locator("#timer-digits").textContent(), await page.locator("#action-label").textContent());
  const timerBox = await page.locator("#timer-digits").boundingBox();
  assert.ok(timerBox.width <= miningBox.width, "timer must fit inside the orb");
  assert.ok(
    Math.abs(
      timerBox.x + timerBox.width / 2 - (miningBox.x + miningBox.width / 2),
    ) < 1,
    "the timer must be centred in the orb",
  );
  assert.equal(await page.locator("#mine-meter").isVisible(), true);
  assert.match(
    await page.locator("#chain-status").textContent(),
    /ЦЕПОЧКА · БЛОК/,
  );
  const chainRows = page.locator("#chain-feed .chain-row");
  assert.equal(await chainRows.count(), 3);
  assert.match(await chainRows.first().textContent(), /смайнил блок/);
  assert.match(await chainRows.first().textContent(), /\d{3}….{2}/);
  assert.match(await page.locator("#chain-bpm").textContent(), /\d+ BPM/);
  assert.equal(
    await page
      .locator("#chain-feed")
      .evaluate((node) => getComputedStyle(node).overflowY),
    "hidden",
  );
  assert.equal(
    await page
      .locator("#chain-feed")
      .evaluate((node) => getComputedStyle(node).pointerEvents),
    "none",
  );
  const firstRow = await chainRows.first().textContent();
  await page.waitForTimeout(8200);
  assert.notEqual(await chainRows.first().textContent(), firstRow);
  assert.equal(await page.locator(".orb-orbit").count(), 2);
  assert.ok((await page.locator(".mining-particles i").count()) >= 14);
  await page.screenshot({ path: ".cache/miner2-mining.png" });

  await page.waitForFunction(
    () =>
      document.querySelector("#action-label").textContent.includes("ЗАБРАТЬ"),
    { timeout: 30000 },
  );
  assert.equal(
    await page.locator("#status").textContent(),
    "ЦИКЛ ЗАВЕРШЁН · 100%",
  );
  assert.equal(await page.locator("#energy").textContent(), "0 / 100");
  assert.match(await page.locator("#chain-status").textContent(), /БЛОК ГОТОВ/);
  const doneBox = await page.locator("#orb").boundingBox();
  assert.ok(Math.abs(doneBox.y - readyBox.y) < 1);
  assert.equal(await page.locator("#timer-face").isVisible(), false);
  await page.screenshot({ path: ".cache/miner2-done.png" });

  await page.click(".tab[data-tab='upgrades']");
  assert.equal(await page.locator("#view-upgrades").isVisible(), true);
  assert.equal(await page.locator("#view-mining").isVisible(), false);
  // Upgrades load lazily on first tab open; wait for the fetch to land.
  await page.waitForSelector(".upgrade-card", { timeout: 5000 });
  assert.equal(await page.locator(".upgrade-card").count(), 4);
  assert.match(
    await page.locator(".upgrade-card").nth(2).textContent(),
    /1 ⭐.*КУПЛЕНО В ЦИКЛЕ/s,
  );
  assert.equal(
    await page
      .locator(".upgrade-card")
      .nth(2)
      .locator(".upgrade-buy")
      .isDisabled(),
    true,
  );
  assert.match(
    await page.locator(".upgrade-card").nth(2).textContent(),
    /АКТИВЕН/,
  );
  assert.match(
    await page.locator(".upgrade-card").first().textContent(),
    /10 ⭐/,
  );
  await page.screenshot({ path: ".cache/miner2-upgrades.png" });
  await page.click(".tab[data-tab='bank']");
  assert.equal(await page.locator("#view-bank").isVisible(), true);
  // Bank stats load lazily on first tab open; wait for the fetch to land.
  await page.waitForFunction(
    () => document.querySelector("#bank-supply").textContent !== "—",
    null,
    { timeout: 5000 },
  );
  assert.match(await page.locator("#bank-supply").textContent(), /1\s000\s000/);
  assert.match(await page.locator("#bank-burned").textContent(), /^0 Coin$/);
  assert.match(
    await page.locator("#bank-confiscated").textContent(),
    /5\s000 Coin/,
  );
  // The bank dashboard (bcb6040) renders an exact bar: a tiny emission gets
  // a truthful subpixel width plus a "<0.1%" label instead of the old 2%
  // visual ember. Pin that contract.
  assert.equal(
    await page.evaluate(
      () => document.querySelector("#bank-progress").style.width,
    ),
    "0.01%",
  );
  assert.match(
    await page.locator("#bank-progress-percent").textContent(),
    /<0\.1%/,
  );
  await page.screenshot({ path: ".cache/miner2-bank.png" });
  await page.click(".tab[data-tab='referrals']");
  assert.equal(await page.locator("#view-referrals").isVisible(), true);
  await page.waitForFunction(() =>
    document.querySelector("#ref-link").textContent.includes("t.me"),
  );
  assert.match(await page.locator("#ref-link").textContent(), /start=ref_7/);
  assert.equal(await page.locator("#ref-share").isVisible(), true);
  assert.match(await page.locator("#ref-share").textContent(), /ПОДЕЛИТЬСЯ/);
  await page.evaluate(() => {
    window.__shareUrl = "";
    window.Telegram.WebApp.openTelegramLink = (url) => {
      window.__shareUrl = url;
    };
  });
  await page.click("#ref-share");
  assert.match(
    await page.evaluate(() => window.__shareUrl),
    /^https:\/\/t\.me\/share\/url\?url=/,
  );
  await page.evaluate(() => {
    window.__sharedMessage = "";
    window.Telegram.WebApp.shareMessage = (id, callback) => {
      window.__sharedMessage = id;
      callback && callback(true);
    };
  });
  await page.click("#ref-share");
  await page.waitForFunction(() => window.__sharedMessage === "prep-7", {
    timeout: 3000,
  });
  assert.equal(await page.evaluate(() => window.__sharedMessage), "prep-7");
  await page.screenshot({ path: ".cache/miner2-referrals.png" });
  await page.click(".tab[data-tab='profile']");
  assert.equal(await page.locator("#view-profile").isVisible(), true);
  await page.waitForFunction(() => document.querySelector("#sensei-name").textContent.includes("<img"));
  assert.equal(await page.locator("#sensei-name img").count(), 0, "profile name must be text, not HTML");
  assert.equal(await page.locator("#sensei-level").textContent(), "4");
  assert.equal(await page.locator("#profile-energy-permanent").textContent(), "200");
  for (const width of [320, 360, 390, 560]) {
    await page.setViewportSize({ width, height: 844 });
    const fits = await page.locator("#sensei-profile").evaluate(el => el.scrollWidth <= el.clientWidth + 1);
    assert.ok(fits, `profile should fit at ${width}px`);
  }
  await page.setViewportSize({ width: 390, height: 844 });
  assert.match(
    await page.locator("#profile-balance").textContent(),
    /^12\s840 Coin$/,
  );
  assert.doesNotMatch(
    await page.locator("#view-profile").textContent(),
    /как в чате/i,
  );
  await page.screenshot({ path: ".cache/miner2-profile.png" });

  await page.click(".tab[data-tab='tasks']");
  assert.equal(await page.locator("#view-tasks").isVisible(), true);
  // Tasks also load lazily on first tab open.
  await page.waitForSelector(".task-card", { timeout: 5000 });
  assert.equal(await page.locator(".task-card").count(), 2);
  assert.match(
    await page.locator(".task-card:not(.is-link)").textContent(),
    /10\s000 Coin/,
  );
  assert.match(
    await page.locator(".task-card:not(.is-link)").textContent(),
    /\+100 энергии/,
  );
  const linkCard = page.locator(".task-card.is-link");
  assert.match(await linkCard.textContent(), /Приложение Сенсея/);
  assert.match(await linkCard.textContent(), /Запустить/);
  assert.equal(
    await linkCard.locator(".task-link").getAttribute("href"),
    "https://app.example/ref_7",
  );
  await page.screenshot({ path: ".cache/miner2-tasks.png" });
  await page.click(".task-card:not(.is-link) .task-claim");
  await page.waitForFunction(() =>
    document.querySelector(".task-card").classList.contains("claimed"),
  );
  assert.match(
    await page.locator(".task-card:not(.is-link)").textContent(),
    /Награда получена/,
  );
  assert.equal(await page.locator("#energy").textContent(), "0 / 100");
  await page.waitForFunction(() =>
    /^22\s840$/.test(document.querySelector("#balance").textContent),
  );
  await page.screenshot({ path: ".cache/miner2-tasks-claimed.png" });
  await page.click(".tab[data-tab='mining']");

  await page.click("#info");
  assert.equal(await page.locator("#sheet").isVisible(), true);
  await page.waitForTimeout(450);
  await page.screenshot({ path: ".cache/miner2-rules.png" });
  await page.click(".sheet-done");
  assert.equal(await page.locator("#sheet").isVisible(), false);

  await page.click("#action");
  if (loseReceipt) {
    await page.waitForFunction(() => document.querySelector("#action-label").textContent === "ПРОВЕРИТЬ");
    await page.click("#action");
  }
  await page.waitForFunction(() =>
    /^22\s860$/.test(document.querySelector("#balance").textContent),
  );
  assert.equal(await page.locator("#energy").textContent(), "200 / 100");
  assert.equal(calls.filter(action => action === "collect").length, 1);
  if (!loseReceipt) assert.match(await page.locator("#toast").textContent(), /\+20 SenseiCoin/);
  await page.waitForFunction(
    () =>
      document.querySelector("#action-label").textContent === "НАЧАТЬ МАЙНИНГ",
  );

  await page.click("#burn");
  assert.equal(await page.locator("#burn-sheet").isVisible(), true);
  assert.match(
    await page.locator("#burn-sheet").textContent(),
    /СЖЕЧЬ ЭМИССИЮ/,
  );
  assert.match(await page.locator("#burn-sheet").textContent(), /необратимое/);
  await page.fill("#burn-amount", "1000");
  assert.equal(await page.locator("#burn-preview").textContent(), "1\u00a0000");
  await page.click("#burn-confirm");
  await page.waitForFunction(() =>
    /^21\s860$/.test(document.querySelector("#balance").textContent),
  );
  assert.equal(await page.locator("#burn-sheet").isVisible(), false);
  assert.match(await page.locator("#toast").textContent(), /Сожжено/);
  assert.match(burnRequestId, /^[A-Za-z0-9_-]{8,64}$/);
  assert.deepEqual(errors, []);
  // EN must translate the loading screen too (key parity is enforced by the
  // RU data-i18n strings, so a missing entry would leak Russian here).
  await page.evaluate(() => localStorage.setItem("sensei_dojo_language", "en"));
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForFunction(
    () => document.querySelector("#boot")?.hidden,
    null,
    {
      // Software-rendered CI sandboxes boot slowly; keep the semantics,
      // just wait longer.
      timeout: 15000,
    },
  );
  assert.equal(await page.locator("#boot-status").textContent(), "LOADING…");
  assert.equal(
    await page.locator("#boot-track").getAttribute("aria-label"),
    "Loading SenseiCoin",
  );
  assert.equal(await page.evaluate(() => document.documentElement.lang), "en");
  // The boot/ready flow races entry, state and the first start (their order
  // depends on load timing), so pin the mining flow's shape — exactly one
  // start inside a pair of state refreshes — rather than the call order.
  const miningFlow = calls
    .filter(
      (action) =>
        ![
          "tasks",
          "task",
          "upgrades",
          "bank",
          "buy",
          "referrals",
          "share",
          "burn",
          "entry",
        ].includes(action),
    )
    .slice(0, 5);
  assert.equal(
    miningFlow.filter((action) => action === "start").length,
    1,
    "the app must start the cycle exactly once",
  );
  assert.ok(
    miningFlow.filter((action) => action === "state").length >= 2,
    "state refreshes must surround the started cycle",
  );
  console.log(
    "Miner checks passed: energy, start, 3h countdown, tabs, rules, collect and balance.",
  );
  await browser.close();
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
