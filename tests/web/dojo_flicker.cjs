// Мерцание интерфейса /dojo.
//
// Браузера в CI нет, поэтому проверяем то, что реально мигало и что можно
// доказать по исходникам: полная пересборка DOM на каждом обновлении
// состояния, перезапуск CSS-анимаций сменой класса фазы и «прыжок» сплэша
// в середине затухания.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const js = fs.readFileSync('src/web/dojo/miner.js', 'utf8');
const css = fs.readFileSync('src/web/dojo/style.css', 'utf8');
const html = fs.readFileSync('src/web/dojo/index.html', 'utf8');

// 1. Фаза меняется только по факту: снять и навесить тот же класс — это
//    рестарт анимаций .phase-mining (пульс, кольцо, искры).
assert.match(js, /if \(!app\.classList\.contains\(current\)\)/,
  'render() обязан сверять фазу и не перезапускать анимации');

// 2. Иконка орба не пересобирается на каждый рендер.
assert.match(js, /iconNode\.dataset\.icon !== icon/,
  'иконка должна собираться только при смене');

// 3. Списки не перестраиваются, если данные не изменились.
assert.match(js, /key === tasksRenderKey\) return;/, 'задачи перерисовываются зря');
assert.match(js, /key === upgradesRenderKey\) return;/, 'улучшения перерисовываются зря');

// 4. Дорогое Intl-форматирование не считается на каждом кадре.
assert.match(js, /function collectTimeLabel\(\)/, 'нет кэша времени сбора');
assert.match(js, /function profileBalanceLabel\(\)/, 'нет кэша дробного баланса');
const renderBody = js.slice(js.indexOf('  function render()'), js.indexOf('  function tick()'));
assert.doesNotMatch(renderBody, /toLocaleTimeString/,
  'toLocaleTimeString в render() — дорого на слабых устройствах');
assert.doesNotMatch(renderBody, /coinExact\(/,
  'coinExact в render() — дорого на слабых устройствах');

// 5. Сплэш не снимается посреди fade-out: сначала transitionend.
assert.match(js, /bootEl\.addEventListener\("transitionend", done\)/,
  'слой загрузки должен сниматься после затухания');
assert.doesNotMatch(js, /bootEl\.hidden = true;\s*\}, 650\)/,
  'нельзя убирать сплэш посреди анимации');
assert.match(css, /\.boot\.is-done\s*\{[^}]*visibility: hidden/,
  'fade-out без visibility даёт вспышку');
assert.match(css, /transition:\s*\n?\s*opacity 0\.55s ease,\s*\n?\s*visibility 0s linear 0\.55s/,
  'visibility должна переключаться после opacity');

// 6. Первый экран грузится с приоритетом, фон — нет: иначе на медленной
//    сети сплэш появляется позже, чем успевает мелькнуть пустой интерфейс.
assert.match(html, /class="boot-hero"[\s\S]{0,200}fetchpriority="high"/,
  'картинке загрузки нужен приоритет');
assert.match(html, /class="backdrop"[\s\S]{0,300}fetchpriority="low"/,
  'фон не должен конкурировать со сплэшем');

// 7. paintBoost не ищет узел в DOM и не пишет одно и то же значение.
const start = js.indexOf('  let boostCardTimerNode');
const end = js.indexOf('  function paintMiningHint', start);
assert.ok(start > 0 && end > start);
const segment = js.slice(start, end);
// Узел ищется один раз и кэшируется: важно, что поиск не выполняется
// на каждом вызове, а не то, что его нет в исходнике вообще.
assert.equal((segment.match(/document\.querySelector/g) || []).length, 1,
  'querySelector должен вызываться один раз, а не на каждом тике');
assert.match(segment, /if \(boostCardTimerNode === null\)/,
  'ссылку на узел таймера нужно кэшировать');
assert.match(segment, /text !== boostCardTimerText/, 'нет сверки значения перед записью');

// Поведение: при повторном вызове с тем же состоянием DOM не трогаем.
const writes = [];
function node(extra = {}) {
  return {
    textContent: '',
    hidden: true,
    attrs: {},
    setAttribute(k, v) { this.attrs[k] = v; },
    ...extra,
  };
}
const nodes = {
  'boost-pill': node({ hidden: true }),
  'boost-timer': node(),
};
const cardTimer = node();
const model = {boo: 1, boost_until: Date.now() / 1000 + 3600};
const ctx = {
  model,
  $: id => nodes[id],
  initData: () => 'signed',
  t: (x, v) => x.replace('{time}', v.time),
  clock: ms => `${Math.ceil(ms / 1000)}s`,
  serverNow: () => Date.now(),
  Date, Math, Number, String, Boolean,
  document: {querySelector: () => cardTimer},
};
vm.createContext(ctx);
vm.runInContext(segment + '\nthis.paintBoost = paintBoost;', ctx);
ctx.paintBoost();
const firstLabel = nodes['boost-timer'].textContent;

// Смотрим, сколько записей в DOM сделает повторный вызов.
let mutations = 0;
for (const target of [nodes['boost-timer'], cardTimer]) {
  let value = target.textContent;
  Object.defineProperty(target, 'textContent', {
    get: () => value,
    set: next => { mutations += 1; value = next; },
  });
}
ctx.paintBoost();
assert.equal(nodes['boost-timer'].textContent, firstLabel);
assert.equal(mutations, 0, 'повторный тик без изменений не должен писать в DOM');


// 8. Поведение renderTasks: повторный вызов с теми же данными не
//    пересобирает список (иначе карточки мигают при каждом loadTasks).
const tStart = js.indexOf('  let tasksRenderKey');
const tEnd = js.indexOf('  async function loadTasks', tStart);
assert.ok(tStart > 0 && tEnd > tStart);
let rebuilt = 0;
const list = {
  replaceChildren() { rebuilt += 1; this.children = []; },
  appendChild() {},
  append() {},
  get children() { return this._c || (this._c = []); },
  set children(v) { this._c = v; },
};
const tasks = [{ slug: 'a', title: 'A', kind: 'channel', username: 'ch' }];
const tctx = {
  tasks,
  $: id => (id === 'tasks-list' ? list : null),
  t: x => x,
  lang: 'ru',
  ICONS: { telegram: '', launch: '' },
  document: {
    createElement: () => ({ className: '', append() {}, set textContent(v) {},
      classList: { toggle() {}, add() {}, remove() {} }, appendChild() {},
      addEventListener() {} }),
    createTextNode: () => ({}),
  },
  initData: () => 'signed', taskBusy: null, coin: n => String(n),
  showToast() {}, Math, Number, String, JSON, Boolean, Set, Array, Object,
};
vm.createContext(tctx);
vm.runInContext(js.slice(tStart, tEnd) + '\nthis.renderTasks = renderTasks;', tctx);
tctx.renderTasks();
const afterFirst = rebuilt;
tctx.renderTasks();
assert.equal(rebuilt, afterFirst, 'renderTasks пересобрал список без изменений');
assert.ok(afterFirst >= 1, 'первый вызов обязан отрисовать список');
tasks.push({ slug: 'b', title: 'B', kind: 'channel', username: 'ch2' });
tctx.renderTasks();
assert.ok(rebuilt > afterFirst, 'изменение данных обязано перерисовать список');

console.log('dojo_flicker: ok');
