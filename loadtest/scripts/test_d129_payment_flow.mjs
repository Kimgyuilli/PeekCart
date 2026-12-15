// Local checks only: k6·클러스터 없이 node 로 d129-payment-flow.js 를 그대로 불러 반복 흐름, 키 배정, run 판정을 본다.
// 계획서 docs/plans/D-129.md §검증 방법 P4. 모듈 대역 방식은 test_d002bc_contention.mjs 와 같다.
//
// 실행:  node --test loadtest/scripts/test_d129_payment_flow.mjs
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { register } from 'node:module';
import { readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const SCRIPT_URL = pathToFileURL(resolve(join(HERE, 'd129-payment-flow.js'))).href;

const STUBS = {
  'k6': 'export function check() { return true; } export function sleep() {}',
  'k6/http': `export default { post(url, body, params) {
    globalThis.__posts.push({ url, body: body === null ? null : JSON.parse(body) });
    const [status, payload] = globalThis.__route(url);
    return { status, timings: { duration: 1 }, body: JSON.stringify(payload),
      json(path) { return path.split('.').reduce((v, k) => (v == null ? v : v[k]), payload); } };
  } };`,
  'k6/execution': 'export default globalThis.__exec;',
  'k6/metrics': `export class Counter { constructor(name) { this.name = name; }
    add(v, tags) { (globalThis.__counts[this.name] ||= []).push(tags || {}); } }
    export class Trend { add() {} }`,
  'k6/data': 'export class SharedArray { constructor(name, make) { return make(); } }',
  'https://jslib.k6.io/papaparse/5.1.1/index.js': `export default { parse(text) {
    const [head, ...rows] = text.split(/\\r?\\n/).filter((line) => line.trim());
    const keys = head.split(',');
    return { data: rows.map((row) => Object.fromEntries(row.split(',').map((v, i) => [keys[i], v]))) };
  } };`,
};

const HOOKS = `
const STUBS = ${JSON.stringify(STUBS)};
const TARGET = ${JSON.stringify(SCRIPT_URL)};
export async function resolve(specifier, context, next) {
  if (Object.hasOwn(STUBS, specifier)) {
    return { url: 'data:text/javascript,' + encodeURIComponent(STUBS[specifier]), shortCircuit: true };
  }
  return next(specifier, context);
}
export async function load(url, context, next) {
  if (url.split('?')[0] === TARGET) {
    const loaded = await next(url, { ...context, format: 'module' });
    return { ...loaded, format: 'module', shortCircuit: true };
  }
  return next(url, context);
}`;
register('data:text/javascript,' + encodeURIComponent(HOOKS));

let loads = 0;

async function loadScript(env = {}) {
  globalThis.__ENV = { GW: 'http://gw.test', RPS: '20', DUR: '60s', USERS: '300', PRODUCT_IDS: '1,2', ...env };
  globalThis.__VU = 1;
  globalThis.__exec = { scenario: { iterationInTest: 0 } };
  globalThis.open = (path) => readFileSync(join(HERE, path), 'utf8');
  globalThis.__posts = [];
  globalThis.__counts = {};
  return import(`${SCRIPT_URL}?load=${loads++}`);
}

// prepare 응답을 차례로 돌려주는 경로표. 나머지 단계는 성공한다.
function routes(prepareReplies, confirmReply = [202, { data: {} }]) {
  const replies = [...prepareReplies];
  return (url) => {
    if (url.endsWith('/api/v1/cart/items')) return [201, { data: {} }];
    if (url.endsWith('/api/v1/orders')) return [201, { data: { id: 42 } }];
    if (url.endsWith('/prepare')) return replies.length > 1 ? replies.shift() : replies[0];
    if (url.endsWith('/api/v1/payments/confirm')) return confirmReply;
    throw new Error('예상하지 않은 호출 ' + url);
  };
}

const READY = [200, { data: { orderId: 42, pgOrderId: 'pc_fixture42', amount: 12000 } }];
const NO_PAYMENT = [404, { code: 'PAY-003' }];
const NOT_RESERVED = [409, { code: 'PAY-008' }];

test('키 배정: 1000회 한 바퀴에 혼합 비율이 정확히 나오고, 장애 주입이 앞뒤로 몰리지 않는다', async () => {
  const m = await loadScript();
  for (const mix of Object.keys(m.MIXES)) {
    const seen = {};
    for (let i = 0; i < 1000; i++) seen[m.scriptFor(i, mix)] = (seen[m.scriptFor(i, mix)] || 0) + 1;
    assert.deepEqual(seen, Object.fromEntries(m.MIXES[mix]), mix);
  }
  const first100 = Array.from({ length: 100 }, (_, i) => m.scriptFor(i, 'delay'));
  assert.ok(first100.some((s) => s !== 'ok'), '앞 100회가 전부 ok 면 장애 주입이 run 끝에 몰린다');
  assert.equal(m.scriptFor(7, 'delay'), m.scriptFor(7, 'delay'), '같은 순번은 같은 script');
});

test('정상 흐름: 예약 확정까지 prepare 를 다시 부르고, 확정 뒤 script 키로 승인을 접수한다', async () => {
  const m = await loadScript({ MIX: 'all_ok' });
  globalThis.__route = routes([NO_PAYMENT, NOT_RESERVED, READY]);
  m.default({ tokens: ['t1'] });
  const prepares = globalThis.__posts.filter((p) => p.url.endsWith('/prepare'));
  assert.equal(prepares.length, 3);
  const confirm = globalThis.__posts.find((p) => p.url.endsWith('/confirm'));
  assert.deepEqual(confirm.body, { paymentKey: 'e2e-ok-42', orderId: 42, amount: 12000, pgOrderId: 'pc_fixture42' });
  assert.equal(globalThis.__counts.peekcart_confirm_accepted.length, 1);
});

test('예약 대기 시간 초과는 따로 세고 승인을 부르지 않는다', async () => {
  const m = await loadScript({ WAIT_S: '0' });
  globalThis.__route = routes([NOT_RESERVED]);
  m.default({ tokens: ['t1'] });
  assert.equal(globalThis.__counts.peekcart_reservation_timeout.length, 1);
  assert.ok(!globalThis.__posts.some((p) => p.url.endsWith('/confirm')));
});

test('기다릴 이유가 아닌 prepare 거절(PAY-010 등)은 코드와 함께 따로 센다', async () => {
  const m = await loadScript();
  globalThis.__route = routes([[409, { code: 'PAY-010' }]]);
  m.default({ tokens: ['t1'] });
  assert.deepEqual(globalThis.__counts.peekcart_prepare_rejected, [{ code: 'PAY-010' }]);
  assert.ok(!globalThis.__posts.some((p) => p.url.endsWith('/confirm')));
});

test('승인 접수 거절은 코드와 script 를 함께 센다', async () => {
  const m = await loadScript({ MIX: 'all_ok' });
  globalThis.__route = routes([READY], [409, { code: 'PAY-013' }]);
  m.default({ tokens: ['t1'] });
  assert.deepEqual(globalThis.__counts.peekcart_confirm_rejected, [{ code: 'PAY-013', script: 'ok' }]);
});

test('init 검사: 한도를 넘길 수 있는 설정과 모르는 혼합, 모자란 계정을 거부한다', async () => {
  await assert.rejects(loadScript({ POLL_MS: '50' }), /POLL_MS=50/);
  await assert.rejects(loadScript({ MIX: 'nope' }), /MIX 는/);
  await assert.rejects(loadScript({ USERS: '100000' }), /users\.csv 에/);
});

test('run 판정: 접수까지 못 간 반복이 목표의 1% 를 넘거나 429 가 하나라도 있으면 무효', async () => {
  const m = await loadScript();   // RPS 20 × 60s = 1200회, 한도 12
  const v = (counts) => m.loadVerdict(Object.fromEntries(Object.entries(counts).map(([k, n]) => [k, { values: { count: n } }])));
  assert.match(v({ peekcart_reservation_timeout: 12 }), /^부하 판정: 유효/);
  assert.match(v({ peekcart_reservation_timeout: 13 }), /^부하 판정: 무효.*reservation_timeout/);
  assert.match(v({ dropped_iterations: 13 }), /^부하 판정: 무효.*dropped_iterations/);
  assert.match(v({ peekcart_429: 1 }), /^부하 판정: 무효.*rate_limited/);
});
