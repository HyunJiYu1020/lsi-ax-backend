// 추가 행은 연구소를 가로질러 **같은 줄**로 보인다 — A 연구소에 있는 행이 B 연구소 표에도
// 빈칸으로 선다. test_shared_custom_row.py가 부른다.
// PUT /extra-rows로 원본에 한 줄 넣고 화면을 띄워 본다. 넣은 행은 마지막에 반드시 지운다.
import http from 'node:http'; import fs from 'node:fs'; import path from 'node:path';
const HERE = path.dirname(new URL(import.meta.url).pathname);
const FE = path.resolve(HERE, '../../../frontend-html');
const API = (process.argv.find((a) => a.startsWith('--api=')) || '').slice(6);
const OV = API + '/api/v1/overseas';
const MIME = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8' };
let chromium;
try { ({ chromium } = await import('playwright')); }
catch (e) { console.log(JSON.stringify({ skip: 'playwright가 없다: ' + e.message })); process.exit(0); }

const NAME = '공통행테스트';
const RK = 'zz_shared_row_test';      // 실제 행과 안 겹치는 테스트 전용 키
const LAB_A = 'SARC:CPU';
const out = { errs: [] };

let ym = null, ver = null, sc = null;   // 편성 기준월 · 그 달 버전 — 화면이 쓰는 값을 읽는다(아래)

const dropScenario = async () => !sc ? 'none' : (await fetch(OV + '/cost-scenarios?' + new URLSearchParams({
  yyyymm: String(ym), scenario_code: sc, version_type: ver }), { method: 'DELETE' })).status;
const cleanup = async () => !ym ? 'no-row' : (await fetch(OV + '/extra-rows?' + new URLSearchParams({
  lab_pk: LAB_A, version_type: ver, row_key: RK, yyyymm: String(ym), confirmed: 'true' }), { method: 'DELETE' })).status;

const srv = await new Promise((r) => { const s = http.createServer((q, res) => {
  const u = q.url.split('?')[0].split('#')[0];
  fs.readFile(path.join(FE, u === '/' ? 'index.html' : u), (e, b) => {
    if (e) { res.writeHead(404); res.end('nf'); return; }
    res.writeHead(200, { 'Content-Type': MIME[path.extname(u)] || 'application/octet-stream' }); res.end(b); });
}); s.listen(0, '127.0.0.1', () => r(s)); });
let browser;
try { browser = await chromium.launch(); }
catch (e) { srv.close(); console.log(JSON.stringify({ skip: '브라우저를 띄울 수 없다: ' + e.message })); process.exit(0); }

try {
  const page = await browser.newPage({ viewport: { width: 1800, height: 1000 } });
  page.on('pageerror', (e) => out.errs.push(String(e.message)));
  await page.addInitScript((a) => { window.OV_API_BASE = a; }, API);
  await page.goto('http://127.0.0.1:' + srv.address().port + '/overseas.html#/', { waitUntil: 'networkidle', timeout: 30000 });
  const ready = async () => { for (let i = 0; i < 24; i++) {
    const ok = await page.evaluate(() => typeof OV_EL !== 'undefined' && OV_EL.length > 5 && OV_EL.every((e) => OV_ELK[e.k]) && OV_EL.every((e) => !e.calc || e.calc.every((k) => OV_ELK[k])));
    if (ok) break; await page.waitForTimeout(500); } };
  await ready();
  // 26.11 속보를 고른다 — 연구소 값이 올라와 있는 버전이라 시나리오 표가 연구소마다 선다. 화면은 가장 늦게 연 버전으로
  // 뜨는데, 막 연 버전은 값이 비어 있어 시나리오 표가 그려지지 않는다(그건 이 테스트가 보려는 게 아니다).
  const pick = async () => {
    const id = await page.evaluate(() => {
      const v = verPickTo(2026, 'forecast', 11);
      if (!v || v.m !== 11) return null;
      if (S.vers.sel !== v.id) { verSelect(v.id); save(); }
      return v.id;
    });
    if (!id) throw new Error('26.11 속보 버전이 버전 목록에 없다');
    await page.waitForLoadState('networkidle');
    await ready();
  };
  await pick();
  ({ ym, ver } = await page.evaluate(() => ({ ym: ovYyyymmApi('cur'), ver: ovVerApi('cur') })));
  // 1) 업로드처럼 A 연구소(SARC CPU) 원본에 행을 넣는다 — 1월 7 K$(저장은 $라 7000), 나머지 달은 빈칸.
  //    화면을 다시 띄워 서버에서 새로 읽게 한다(업로드한 뒤 화면을 다시 여는 것과 같다).
  const put = await fetch(OV + '/extra-rows', { method: 'PUT', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ lab_pk: LAB_A, version_type: ver, row_key: RK, label: NAME, yyyymm: ym,
                           v: [7000, null, null, null, null, null, null, null, null, null, null, null], source: 'upload' }) });
  out.put = put.status;
  await page.reload({ waitUntil: 'networkidle', timeout: 30000 });
  await ready();
  await pick();   // 다시 띄우면 가장 늦게 연 버전으로 돌아갈 수 있다
  // 원본 표(시나리오 칩 '원본')를 본다 — 추가 행은 원본에 있다.
  const go = async (lab, part) => { await page.evaluate(([l, p]) => { S.ov.step = 0; S.ov.lab = l; if (p) S.ov.part = p; OV_SC.sel = ''; render(); }, [lab, part]); await page.waitForTimeout(2500); };
  const rowsOf = () => page.evaluate((nm) => [...document.querySelectorAll('table.ovt tbody tr')]
    .filter((tr) => (tr.querySelector('td.lb') || {}).textContent.trim().endsWith(nm)).map((tr) => ({
      name: nm,
      // 원본 칸만(조정 · 최종 · 추가 열 칸 제외)
      vals: [...tr.querySelectorAll('td.n')].filter((td) => !td.matches('.aj, .fz, .extra')).slice(0, 3)
        .map((td) => { const t = td.textContent.trim(); return t === '–' ? '' : t; }),
      anchor: (tr.querySelector('.anchorbtn') || {}).textContent || null,
      hasX: !!tr.querySelector('[data-ovcact="delRow"]'),
    })), NAME);

  await go('SARC', 'CPU');
  out.A = await rowsOf();
  // 2) B 연구소(DSRA) — 같은 줄이 빈칸으로 서 있어야 한다
  await go('DSRA', null);
  out.B = await rowsOf();

  // 3) 시나리오에서도 같다 — 테스트용 시나리오를 만들어 두 연구소 표를 본다(끝나면 지운다).
  const made = await fetch(OV + '/cost-scenarios', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ yyyymm: ym, version_type: ver, scenario_name: '테스트용-공통행' }) });
  sc = made.ok ? (await made.json()).scenario_code : null;
  out.scenario = made.status;
  if (sc) {
    await page.evaluate((c) => ovScLoad(c), sc); await page.waitForTimeout(1500);
    const goSc = async (lab, part) => { await page.evaluate(([l, p, c]) => { S.ov.lab = l; if (p) S.ov.part = p; OV_SC.sel = c; render(); }, [lab, part, sc]); await page.waitForTimeout(2500); };
    await goSc('SARC', 'CPU');
    out.scA = await rowsOf();
    await goSc('DSRA', null);
    out.scB = await rowsOf();
  }
} finally {
  // 3) 넣은 행은 반드시 지운다 — 개발 DB에 남으면 다음 사람 화면에 보인다
  out.scCleanup = await dropScenario().catch((e) => 'error: ' + e.message);
  out.cleanup = await cleanup().catch((e) => 'error: ' + e.message);
  await browser.close(); srv.close();
}
console.log(JSON.stringify(out));   // 한 줄로 — 테스트는 마지막 줄만 읽는다
