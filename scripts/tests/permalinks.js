#!/usr/bin/env node
/* Browser checks for the map's permalinks — #f=<lab id>, #dc=<data-center id> and #layer=dc — when the page boots
   with one, and when the hash changes in an open tab: a pasted URL, an in-page link, Back/Forward.

     node scripts/tests/permalinks.js [--baseline <git ref>] [--leaflet <folder with leaflet.js and leaflet.css>]

   --baseline <ref>  also boots that ref's index.html with each hash, and checks that the working tree's page ends
                     in the same state. Use origin/gh-pages after a git fetch: a local gh-pages may be stale.
   --leaflet <dir>   serves Leaflet from this folder instead of fetching it.

   Needs Node 18+ and Playwright with Chromium. Claude Code cloud sessions have both. Elsewhere:
     npm install -g playwright && npx playwright install chromium
   then run with NODE_PATH="$(npm root -g)".

   The working tree is served through Playwright routes, so no web server is needed. Map tiles are a blank image,
   and Leaflet is the version index.html names, fetched once with `npm pack` into the OS temp folder, so the run
   needs neither unpkg.com nor the tile host. Any other request fails the run, so a console error is the page's
   own. Exit code: 0 when every check passes with no console or page errors, 1 otherwise, 2 when the run could
   not start. */
'use strict';
const fs = require('fs'), os = require('os'), path = require('path');
const { execFileSync } = require('child_process');

const REPO = path.resolve(__dirname, '..', '..');
const ORIGIN = 'http://ff.test';
const BAD_PCT = '%E0%A4%A'; // a cut-off UTF-8 escape: decodeURIComponent throws on it
const DCID = 'rpt-tx-granbury-mara', DCID2 = 'rpt-ar-bono-newrays';
const BLANK_PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==', 'base64');

function die(msg) { console.error(msg); process.exit(2); }

const ARGS = {};
for (let i = 2; i < process.argv.length; i++) {
  const a = process.argv[i];
  if ((a === '--baseline' || a === '--leaflet') && process.argv[i + 1]) ARGS[a.slice(2)] = process.argv[++i];
  else die(`bad argument: ${a}\nusage: node scripts/tests/permalinks.js [--baseline <git ref>] [--leaflet <dir>]`);
}

let chromium;
try { ({ chromium } = require('playwright')); }
catch (e) { die('Playwright not found. Install it: npm install -g playwright && npx playwright install chromium\nthen run with NODE_PATH="$(npm root -g)".'); }

const HTML = fs.readFileSync(path.join(REPO, 'index.html'));
let BASE_HTML = null;
if (ARGS.baseline) {
  try { BASE_HTML = execFileSync('git', ['show', `${ARGS.baseline}:index.html`], { cwd: REPO, maxBuffer: 64 << 20 }); }
  catch (e) { die(`--baseline: could not read index.html at ${ARGS.baseline}`); }
}
const lv = String(HTML).match(/unpkg\.com\/leaflet@([\w.-]+)\/dist\/leaflet\.js/);
if (!lv) die('index.html no longer loads Leaflet from unpkg.com; update this script.');
const LEAFLET_VERSION = lv[1];
const LEAFLET = (() => {
  if (ARGS.leaflet) return path.resolve(ARGS.leaflet);
  const dir = path.join(os.tmpdir(), `ff-permalinks-leaflet-${LEAFLET_VERSION}`), dist = path.join(dir, 'package', 'dist');
  if (!fs.existsSync(path.join(dist, 'leaflet.js'))) {
    console.log(`Fetching Leaflet ${LEAFLET_VERSION} from the npm registry into ${dir}`);
    fs.mkdirSync(dir, { recursive: true });
    try {
      execFileSync('npm', ['pack', `leaflet@${LEAFLET_VERSION}`, '--pack-destination', dir, '--silent'],
        { stdio: ['ignore', 'ignore', 'inherit'], shell: process.platform === 'win32' });
      execFileSync('tar', ['xzf', path.join(dir, `leaflet-${LEAFLET_VERSION}.tgz`), '-C', dir]);
    } catch (e) { die(`Could not fetch Leaflet ${LEAFLET_VERSION} (${e.message}). Pass --leaflet <dir> instead.`); }
  }
  return dist;
})();

const TYPES = { '.js': 'application/javascript', '.css': 'text/css', '.html': 'text/html; charset=utf-8', '.png': 'image/png' };
const typeOf = f => TYPES[path.extname(f)] || 'application/octet-stream';
const fileCache = new Map();
const readCached = f => { if (!fileCache.has(f)) fileCache.set(f, fs.readFileSync(f)); return fileCache.get(f); };

/* ---------------- harness ---------------- */
const results = [], runErrors = [];
function check(name, ok, detail) {
  results.push(!!ok);
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}`);
  if (!ok && detail !== undefined) console.log('      ' + JSON.stringify(detail));
}
let openPages = [];
// Runs one group of checks. If it throws (say, the page broke so a button never appeared), that is one more
// failure: the run goes on to the next group.
async function runSection(title, fn) {
  console.log(`\n== ${title} ==`);
  try { await fn(); }
  catch (e) { check(`stopped early: ${String(e && e.message || e).split('\n')[0]}`, false); }
  finally { for (const P of [...openPages]) await finish(P); }
}

async function newPage(browser, { html = HTML, dcNull = false, viewport = { width: 1280, height: 800 }, mobile = false, label }) {
  const ctx = await browser.newContext({ viewport, deviceScaleFactor: 1, isMobile: mobile, hasTouch: mobile });
  const page = await ctx.newPage();
  const P = { ctx, page, label, errors: [] };
  openPages.push(P);
  page.on('console', m => { if (m.type() === 'error') P.errors.push(`console.error: ${m.text()}`); });
  page.on('pageerror', e => P.errors.push(`page error: ${e.message}`));
  await ctx.route('**/*', route => {
    const u = new URL(route.request().url());
    if (u.origin === ORIGIN) {
      const rel = decodeURIComponent(u.pathname).replace(/^\/+/, '') || 'index.html';
      if (rel === 'index.html') return route.fulfill({ contentType: typeOf(rel), body: html });
      if (rel === 'datacenters_data.js' && dcNull) return route.fulfill({ contentType: typeOf(rel), body: 'window.FFDC=null;' });
      const f = path.resolve(REPO, rel);
      if (f.startsWith(REPO + path.sep) && fs.existsSync(f)) return route.fulfill({ contentType: typeOf(f), body: readCached(f) });
      P.errors.push(`missing file: ${rel}`);
      return route.fulfill({ status: 404, body: '' });
    }
    const lp = `/leaflet@${LEAFLET_VERSION}/dist/`;
    if (u.host === 'unpkg.com' && u.pathname.startsWith(lp)) {
      const f = path.join(LEAFLET, u.pathname.slice(lp.length));
      if (fs.existsSync(f)) return route.fulfill({ contentType: typeOf(f), body: readCached(f) });
    }
    if (/^[a-d]\.basemaps\.cartocdn\.com$/.test(u.host)) return route.fulfill({ contentType: 'image/png', body: BLANK_PNG });
    P.errors.push(`unexpected request: ${u.href}`);
    return route.abort();
  });
  // counts every hashchange the page sees: the page's own hash writes must not add any
  await page.addInitScript(() => { window.__hashchanges = 0; addEventListener('hashchange', () => { window.__hashchanges++; }); });
  return P;
}
async function finish(P) {
  openPages = openPages.filter(x => x !== P);
  runErrors.push(...P.errors.map(e => `${P.label}: ${e}`));
  await P.ctx.close();
}
async function boot(browser, hash, opts = {}) {
  const P = await newPage(browser, { label: `boot '${hash}'`, ...opts });
  await P.page.goto(ORIGIN + '/' + hash, { waitUntil: 'load' });
  await P.page.waitForTimeout(1300); // a report opened at boot flies to its site in .6 s
  return P;
}

const state = page => page.evaluate(() => {
  const $ = id => document.getElementById(id), c = map.getCenter();
  return {
    mode, tab: document.querySelector('.modetab.on')?.dataset.mode ?? null,
    open: $('detail').classList.contains('open'), dname: $('dname').textContent,
    selId, dcSel, hash: location.hash,
    selOnMap: selId ? map.hasLayer(markers[selId]) : null,
    dcSelOnMap: dcSel ? map.hasLayer(dcMarkers[dcSel]) : null,
    labsOnMap: ROWS.filter(r => map.hasLayer(markers[r.id])).length,
    dcOnMap: DC.filter(r => dcMarkers[r.id] && map.hasLayer(dcMarkers[r.id])).length,
    rings: dcRings.length,
    listSel: [...document.querySelectorAll('.item.sel')].map(e => e.dataset.id),
    brandsub: $('brandsub').textContent, dview: DF.view, count: $('count').textContent,
    dcTabDisabled: !!document.querySelector('.modetab[data-mode="dc"]')?.disabled,
    zoom: map.getZoom(), center: [+c.lat.toFixed(3), +c.lng.toFixed(3)],
  };
});
const strip = (s, ...keys) => { const o = { ...s }; for (const k of keys) delete o[k]; return o; };
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

// Sets location.hash inside the page and returns once the page's own hashchange listener has run.
async function setHash(page, h) {
  const before = await page.evaluate(() => window.__hashchanges);
  const fired = await page.evaluate(h => new Promise(res => {
    const t = setTimeout(() => res(false), 2000);
    addEventListener('hashchange', () => { clearTimeout(t); setTimeout(() => res(true), 0); }, { once: true });
    location.hash = h;
  }), h);
  await page.waitForTimeout(900); // a report flies to its site in .6 s; this also lets a late error surface
  return { fired, events: (await page.evaluate(() => window.__hashchanges)) - before };
}
async function settle(page) { await page.waitForTimeout(900); }
const click = (page, sel) => page.click(sel, { timeout: 5000 }); // a missing button fails in 5 s, not 30

// marker drawn with the style for this selection state
const labStyled = (page, id, sel) => page.evaluate(([id, sel]) => {
  const m = markers[id], want = markerStyle(ROWS.find(x => x.id === id), sel);
  return Object.keys(want).every(k => m.options[k] === want[k]);
}, [id, sel]);
const dcStyled = (page, id, sel) => page.evaluate(([id, sel]) => {
  const m = dcMarkers[id], want = dcStyle(DC.find(x => x.id === id), sel);
  return Object.keys(want).every(k => m.options[k] === want[k]);
}, [id, sel]);
// the list highlights this lab's row, if the list shows one (it shows the first 500)
const listSelOk = (page, id) => page.evaluate(id => {
  const sel = [...document.querySelectorAll('.item.sel')].map(e => e.dataset.id);
  const row = [...document.querySelectorAll('.item')].some(e => e.dataset.id === id);
  return JSON.stringify(sel) === JSON.stringify(row ? [id] : []);
}, id);
const labOnMap = (page, id) => page.evaluate(id => map.hasLayer(markers[id]), id);

/* ---------------- checks ---------------- */
(async () => {
  const browser = await chromium.launch();

  // test data, read from the page so the checks follow the data files
  let D = null;
  const P0 = await boot(browser, '');
  try {
    D = await P0.page.evaluate(([DCID, DCID2]) => {
      const byName = ROWS.slice().sort((a, b) => a.name.localeCompare(b.name));
      return {
        nLabs: ROWS.length,
        lab: ROWS[0].id, labName: ROWS[0].name, labSt: ROWS[0].st, lab2: ROWS[1].id,
        listLab: byName[0].id, // first by name, so the list (sorted by name, capped at 500) has its row
        dcName: (DC.find(r => r.id === DCID) || {}).name, dc2Name: (DC.find(r => r.id === DCID2) || {}).name,
        none: (DC.find(r => r.tier === 'none') || {}).id, // a site the default "beside farmland" view hides
      };
    }, [DCID, DCID2]);
  } catch (e) { check(`the page boots (${String(e.message).split('\n')[0]})`, false); }
  await finish(P0);
  if (!D) return summary(browser);
  if (!D.dcName || !D.dc2Name || !D.none) die(`test data missing: ${JSON.stringify(D)}`);
  const { lab: LAB, labName: LAB_NAME, lab2: LAB2, listLab: LIST_LAB, none: NONE } = D;

  // the data-center layer showing with no report open / the labs layer, all labs drawn, no report open
  const dcClosed = s => s.mode === 'dc' && s.tab === 'dc' && !s.open && s.dcSel === null && s.hash === '#layer=dc' && s.labsOnMap === 0 && s.dcOnMap > 0;
  const labsClosed = s => s.mode === 'labs' && !s.open && s.selId === null && s.labsOnMap === D.nLabs && s.dcOnMap === 0;

  await runSection('Boot with each hash', async () => {
    const BOOT = [
      ['', s => labsClosed(s) && s.hash === ''],
      ['#dc=' + DCID, s => s.mode === 'dc' && s.open && s.dcSel === DCID && s.dname === D.dcName && s.hash === '#dc=' + DCID
        && s.dcSelOnMap && s.rings > 0 && s.labsOnMap === 0],
      ['#f=' + LAB, s => s.mode === 'labs' && s.open && s.selId === LAB && s.dname === LAB_NAME && s.hash === '#f=' + LAB
        && s.selOnMap && s.labsOnMap === D.nLabs],
      ['#layer=dc', dcClosed],
      ['#dc=' + BAD_PCT, dcClosed], // a #dc= link lands on the data-center layer even when its id is bad
      ['#dc=nope', dcClosed],
      ['#f=nope', s => labsClosed(s) && s.hash === '#f=nope'],
      ['#f=' + BAD_PCT, s => labsClosed(s) && s.hash === '#f=' + BAD_PCT],
      ['#dc=' + NONE, s => s.mode === 'dc' && s.open && s.dcSel === NONE && s.dview === 'all' && s.dcSelOnMap],
      ['#dc=' + DCID + '&x=1', s => s.mode === 'dc' && s.open && s.dcSel === DCID && s.hash === '#dc=' + DCID],
    ];
    for (const [h, ok] of BOOT) {
      const P = await boot(browser, h); const s = await state(P.page); await finish(P);
      check(`boot '${h || '(no hash)'}'`, ok(s), s);
      if (BASE_HTML) {
        const B = await boot(browser, h, { html: BASE_HTML, label: `boot '${h}' at ${ARGS.baseline}` }); const b = await state(B.page); await finish(B);
        check(`  … same end state as ${ARGS.baseline}`, same(s, b), { [ARGS.baseline]: b, worktree: s });
      }
    }
  });

  await runSection('Hash changes in an open page', async () => {
    const P = await newPage(browser, { label: 'open page' }), page = P.page;
    await page.goto(ORIGIN + '/', { waitUntil: 'load' });
    await page.evaluate(() => { window.__bootMarker = 1; });
    let r = await setHash(page, '#dc=' + DCID), s = await state(page);
    check(`#dc=${DCID} opens that report`, r.fired && r.events === 1 && s.mode === 'dc' && s.tab === 'dc' && s.open && s.dcSel === DCID
      && s.dname === D.dcName && s.hash === '#dc=' + DCID && s.dcSelOnMap && s.rings > 0 && s.labsOnMap === 0
      && (await dcStyled(page, DCID, true)), { r, s });

    r = await setHash(page, '#f=' + LAB); s = await state(page);
    check(`#f=${LAB} opens that lab and leaves the data-center layer`, r.events === 1 && s.mode === 'labs' && s.tab === 'labs' && s.open
      && s.selId === LAB && s.dcSel === null && s.dname === LAB_NAME && s.hash === '#f=' + LAB && s.dcOnMap === 0 && s.rings === 0
      && s.labsOnMap === D.nLabs && (await labStyled(page, LAB, true)) && (await listSelOk(page, LAB)), { r, s });

    r = await setHash(page, '#layer=dc'); s = await state(page);
    check('#layer=dc switches to the data-center layer', r.events === 1 && dcClosed(s) && s.selId === null, { r, s });

    const base = s;
    for (const h of ['#dc=' + BAD_PCT, '#dc=nope']) {
      const n = P.errors.length;
      r = await setHash(page, h); s = await state(page);
      check(`${h} does nothing and raises no error`, r.fired && r.events === 1 && s.hash === h
        && same(strip(s, 'hash'), strip(base, 'hash')) && P.errors.length === n, { r, s, base, errors: P.errors.slice(n) });
    }
    check('the page never reloaded', await page.evaluate(() => window.__bootMarker === 1));
  });

  await runSection('Other starting points', async () => {
    const P = await newPage(browser, { label: 'starting points' }), page = P.page;
    await page.goto(ORIGIN + '/', { waitUntil: 'load' });
    let r, s, base;

    await setHash(page, '#dc=' + DCID); base = await state(page);
    for (const h of ['#dc=nope', '#dc=' + BAD_PCT, '#f=nope', '#f=' + BAD_PCT]) {
      r = await setHash(page, h); s = await state(page);
      check(`with a data-center report open, ${h} changes nothing`, r.events === 1 && same(strip(s, 'hash'), strip(base, 'hash')), { r, s, base });
    }
    r = await setHash(page, '#f=' + LIST_LAB); s = await state(page);
    check(`from a data-center report, #f=${LIST_LAB} opens that lab and highlights its list row`,
      r.events === 1 && s.mode === 'labs' && s.open && s.selId === LIST_LAB && same(s.listSel, [LIST_LAB]), { r, s });

    await setHash(page, '#dc=' + DCID);
    r = await setHash(page, '#dc=' + DCID2); s = await state(page);
    check(`from one report to another (#dc=${DCID2}); the first marker is deselected`, r.events === 1 && s.open && s.dcSel === DCID2
      && s.dname === D.dc2Name && s.hash === '#dc=' + DCID2 && (await dcStyled(page, DCID, false)) && (await dcStyled(page, DCID2, true)), { r, s });

    r = await setHash(page, '#dc=' + NONE); s = await state(page);
    check(`#dc=${NONE}, a site the default view hides, opens; view → all; marker drawn`, s.open && s.dcSel === NONE && s.dview === 'all' && s.dcSelOnMap, s);

    await setHash(page, '#f=' + LAB); base = await state(page);
    for (const h of ['#f=nope', '#f=' + BAD_PCT]) {
      r = await setHash(page, h); s = await state(page);
      check(`with a lab report open, ${h} changes nothing`, r.events === 1 && same(strip(s, 'hash'), strip(base, 'hash')), { r, s, base });
    }
    r = await setHash(page, '#f=' + LAB2); s = await state(page);
    check(`from one lab to another (#f=${LAB2})`, s.open && s.selId === LAB2 && s.mode === 'labs' && (await labStyled(page, LAB, false))
      && (await labStyled(page, LAB2, true)) && (await listSelOk(page, LAB2)), s);

    // From the labs layer, a #dc= link with a bad id lands on the data-center layer with no report: the same as booting with it.
    for (const h of ['#dc=nope', '#dc=' + BAD_PCT]) {
      await setHash(page, '#f=' + LAB);
      r = await setHash(page, h); s = await state(page);
      check(`from a lab report, ${h} → data-center layer, no report`, r.events === 1 && dcClosed(s) && s.selId === null, { r, s });
    }
  });

  await runSection('A lab the filters hide', async () => {
    const P = await newPage(browser, { label: 'hidden lab' }), page = P.page;
    await page.goto(ORIGIN + '/', { waitUntil: 'load' });
    const st = await page.evaluate(labSt => [...document.querySelectorAll('#fstate option')].map(o => o.value).find(v => v && v !== labSt), D.labSt);
    await page.selectOption('#fstate', st); await settle(page);
    const shown = await page.evaluate(() => ROWS.filter(rowMatches).length);
    const other = await page.evaluate(() => document.querySelector('#list .item').dataset.id); // a lab the filter shows
    check(`precondition: with the state filter on ${st}, ${LAB} (${D.labSt}) has no marker`, !(await labOnMap(page, LAB)) && (await labOnMap(page, other)));

    let s;
    await setHash(page, '#f=' + LAB); s = await state(page);
    check(`#f=${LAB} opens its report and draws its marker, selected`, s.open && s.selId === LAB && s.selOnMap && (await labStyled(page, LAB, true)), s);

    await page.evaluate(() => render()); // e.g. a slow address lookup finishing while the report is open
    check('  … a re-render while the report is open keeps the marker', await labOnMap(page, LAB));

    await setHash(page, '#f=' + other); s = await state(page);
    check(`opening ${other} (shown by the filter) removes ${LAB}'s marker`, s.selId === other && s.selOnMap && !(await labOnMap(page, LAB))
      && (await labStyled(page, other, true)), s);

    await setHash(page, '#f=' + LAB);
    await click(page, '#dback'); await settle(page); s = await state(page);
    check(`closing ${LAB}'s report removes its marker; the map shows the ${shown} filtered labs`,
      !s.open && s.selId === null && !(await labOnMap(page, LAB)) && s.labsOnMap === shown, s);

    await setHash(page, '#f=' + other);
    await click(page, '#dback'); await settle(page); s = await state(page);
    check(`closing ${other}'s report keeps its marker (the filter shows it)`, !s.open && (await labOnMap(page, other))
      && (await labStyled(page, other, false)) && s.labsOnMap === shown, s);
  });

  await runSection('Pasted URL, in-page link, Back/Forward', async () => {
    const P = await newPage(browser, { label: 'navigation' }), page = P.page;
    await page.goto(ORIGIN + '/', { waitUntil: 'load' });
    await page.evaluate(() => { window.__bootMarker = 1; });
    // page.goto to the same document with another fragment is a fragment navigation, like pasting the URL
    await page.goto(ORIGIN + '/#dc=' + DCID); await settle(page);
    let s = await state(page);
    check('pasted URL with #dc=… opens the report', s.dcSel === DCID && s.open, s);
    await page.goto(ORIGIN + '/#f=' + LAB); await settle(page);
    s = await state(page);
    check('pasted URL with #f=… opens the lab', s.selId === LAB && s.open && s.mode === 'labs', s);

    await page.evaluate(h => {
      const a = document.createElement('a'); a.id = 'testlink'; a.href = h; a.textContent = 'permalink';
      a.style.cssText = 'position:fixed;top:4px;left:50%;z-index:99999;background:#fff;color:#000;padding:4px';
      document.body.appendChild(a);
    }, '#dc=' + DCID2);
    await click(page, '#testlink'); await settle(page);
    s = await state(page);
    check('clicking an in-page link to #dc=… opens that report', s.dcSel === DCID2 && s.open && s.mode === 'dc', s);

    await page.goBack(); await settle(page); s = await state(page);
    check(`Back restores #f=${LAB}`, s.hash === '#f=' + LAB && s.selId === LAB && s.mode === 'labs' && s.open, s);
    await page.goBack(); await settle(page); s = await state(page);
    check(`Back restores #dc=${DCID}`, s.hash === '#dc=' + DCID && s.dcSel === DCID && s.open, s);
    const before = s;
    await page.goBack(); await settle(page); s = await state(page);
    check('Back to the first entry (no permalink in its hash) leaves the page as it is',
      s.hash === '' && same(strip(s, 'hash', 'zoom', 'center'), strip(before, 'hash', 'zoom', 'center')), { s, before });
    await page.goForward(); await page.goForward(); await settle(page); s = await state(page);
    check(`Forward twice restores #f=${LAB}`, s.hash === '#f=' + LAB && s.selId === LAB && s.mode === 'labs' && s.open, s);
    check('the page never reloaded', await page.evaluate(() => window.__bootMarker === 1));
  });

  await runSection('Data-center layer not loaded', async () => {
    const P = await boot(browser, '#dc=' + DCID, { dcNull: true, label: 'no data-center layer' }), page = P.page;
    let s = await state(page);
    check('boot with #dc=…: labs layer, nothing open, data-center tab disabled', s.mode === 'labs' && !s.open && s.dcTabDisabled, s);
    const base = s;
    for (const h of ['#layer=dc', '#dc=' + DCID2, '#dc=nope']) {
      const r = await setHash(page, h); s = await state(page);
      check(`${h} does nothing`, r.events === 1 && same(strip(s, 'hash'), strip(base, 'hash')), { r, s, base });
    }
    await setHash(page, '#f=' + LAB); s = await state(page);
    check('#f=… still opens the lab', s.selId === LAB && s.open && s.mode === 'labs', s);
  });

  await runSection('Phone-size screen', async () => {
    const P = await newPage(browser, { viewport: { width: 390, height: 844 }, mobile: true, label: 'phone' }), page = P.page;
    await page.goto(ORIGIN + '/', { waitUntil: 'load' });
    await setHash(page, '#dc=' + DCID); let s = await state(page);
    check('#dc=… opens the report', s.dcSel === DCID && s.open, s);
    await setHash(page, '#f=' + LAB); s = await state(page);
    check('#f=… opens the lab', s.selId === LAB && s.open && s.mode === 'labs', s);
    await setHash(page, '#layer=dc'); s = await state(page);
    check('#layer=dc switches layers', dcClosed(s), s);
  });

  await summary(browser);
})().catch(e => { console.error(e); process.exit(2); });

async function summary(browser) {
  await browser.close();
  const failed = results.filter(ok => !ok).length;
  console.log(`\n${results.length - failed}/${results.length} checks passed`);
  if (runErrors.length) console.log('Console errors, page errors or unexpected requests:\n  ' + runErrors.join('\n  '));
  else console.log('No console errors, page errors or unexpected requests.');
  process.exit(failed || runErrors.length ? 1 : 0);
}
