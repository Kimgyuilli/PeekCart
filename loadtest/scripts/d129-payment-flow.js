// D-129 — 결제 승인까지 도는 실제 주문 흐름 (계획서 docs/plans/D-129.md §4.1 · §4.2 · P4)
//
// 한 반복 = 장바구니 담기 → 주문 생성 → 결제 준비(prepare)를 짧은 간격으로 다시 불러 예약 확정을 기다림 → 승인 접수(confirm).
// 예약은 사가(order.created → 재고 예약 → stock.reservation.result)가 비동기로 하므로, prepare 가 PAY-003(결제 행 아직 없음)
// 이나 PAY-008(예약 미확정)을 돌려주는 동안은 기다린다. 실제 클라이언트가 결제창에 들어가기 전에 하는 일과 같다.
//
// 승인 결과는 k6 가 아니라 서버에서 잰다(d129-run.sh → d129-verify.py). 승인은 202 접수일 뿐이고, PG 호출은 dispatcher 가
// 나중에 한다. paymentKey 는 PG stub 의 script 를 고르는 `e2e-<script>-<주문 id>` 다(scripts/e2e/pg-stub/stub.py).
//
// 실행(loadgen 의 /tmp 에서, users.csv 와 같은 디렉터리):
//   k6 run -e GW=http://<gateway-lb>:8080 -e PRODUCT_IDS=1,2,3 -e USERS=300 -e RPS=20 -e DUR=60s -e MIX=delay \
//     --summary-export=/tmp/<run>.json d129-payment-flow.js
import http from 'k6/http';
import { check, sleep } from 'k6';
import exec from 'k6/execution';
import { Counter, Trend } from 'k6/metrics';
import { SharedArray } from 'k6/data';
import papaparse from 'https://jslib.k6.io/papaparse/5.1.1/index.js';

const GW = __ENV.GW;
const USERS = parseInt(__ENV.USERS || '300');
const RPS = parseInt(__ENV.RPS || '20');
const DUR = __ENV.DUR || '60s';
const MIX = __ENV.MIX || 'basic';
const POLL_MS = parseInt(__ENV.POLL_MS || '500');
const WAIT_S = parseInt(__ENV.WAIT_S || '120');
const PRODUCT_IDS = (__ENV.PRODUCT_IDS || '1').split(',').map((s) => parseInt(s.trim()));

// 키 혼합(1000 분율). 계획서 §4.2. 합이 1000 이어야 한다.
export const MIXES = {
  basic: [['ok', 900], ['cfail', 40], ['cpend-charged', 30], ['cpend-void', 30]],
  delay: [['ok', 875], ['cfail', 40], ['cpend-charged', 30], ['cpend-void', 30], ['cslow', 20], ['chang', 5]],
  all_ok: [['ok', 1000]],
};

if (!Object.hasOwn(MIXES, MIX)) throw new Error(`MIX 는 ${Object.keys(MIXES).join('|')} — 받은 값: ${MIX}`);
if (PRODUCT_IDS.some((id) => !Number.isInteger(id) || id <= 0)) {
  throw new Error('PRODUCT_IDS 에 양의 정수가 아닌 값이 있다 — d002bc-seed-products.sh 출력을 그대로 넘겨라.');
}
// 사용자 한 명의 토큰은 VU 하나만 쓴다(maxVUs = USERS). 그러면 결제 라우트(사용자별 40 req/s)에 한 사용자가 보내는 요청은
// prepare 재시도 간격이 정한다. 100ms 아래로 내리면 한도에 닿을 수 있다.
if (!(POLL_MS >= 100)) throw new Error(`POLL_MS=${POLL_MS} — 100 이상이어야 사용자별 결제 한도(40 req/s) 아래에 머문다.`);

export function durationSeconds(text) {
  const match = /^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?$/.exec(text);
  const seconds = match ? (+(match[1] || 0)) * 3600 + (+(match[2] || 0)) * 60 + (+(match[3] || 0)) : 0;
  if (!(seconds > 0)) throw new Error(`DUR 을 해석할 수 없다: '${text}' (예: 60s, 3m, 1m30s)`);
  return seconds;
}

// 반복 순번을 1000 칸에 흩어 script 를 고른다. 7919 는 1000 과 서로소라 칸이 한 바퀴에 한 번씩 나온다 —
// 순번 그대로 쓰면 앞의 875회가 전부 ok 이고 장애 주입이 끝에 몰린다.
export function scriptFor(iteration, mix) {
  const slot = (iteration * 7919) % 1000;
  let acc = 0;
  for (const [name, share] of MIXES[mix]) {
    acc += share;
    if (slot < acc) return name;
  }
  throw new Error(`MIX ${mix} 의 합이 1000 이 아니다`);
}

export function paymentKey(script, orderId) {
  return `e2e-${script}-${orderId}`;
}

const TARGET_ITERATIONS = RPS * durationSeconds(DUR);
const MAX_LOST = Math.floor(TARGET_ITERATIONS / 100);

const users = new SharedArray('users', function () {
  return papaparse.parse(open('./users.csv'), { header: true, skipEmptyLines: true }).data;
});
if (users.length < USERS) {
  throw new Error(`users.csv 에 ${users.length}명뿐인데 USERS=${USERS} — 계정이 겹쳐 한도가 무너진다. `
    + `generate-users-csv.sh --count ${USERS} 로 재생성하라.`);
}

const reservationWait = new Trend('peekcart_reservation_wait', true);
const rateLimited = new Counter('peekcart_429');
const orderRejected = new Counter('peekcart_order_rejected');
const prepareRejected = new Counter('peekcart_prepare_rejected');
const reservationTimeout = new Counter('peekcart_reservation_timeout');
const confirmAccepted = new Counter('peekcart_confirm_accepted');
const confirmRejected = new Counter('peekcart_confirm_rejected');

export const options = {
  setupTimeout: `${Math.max(60, USERS)}s`,
  scenarios: {
    payment_flow: {
      executor: 'constant-arrival-rate',
      rate: RPS,
      timeUnit: '1s',
      duration: DUR,
      preAllocatedVUs: USERS,
      maxVUs: USERS,
    },
  },
  thresholds: {
    'peekcart_429': ['count==0'],
    'dropped_iterations': [`count<=${MAX_LOST}`],
  },
};

export function setup() {
  const tokens = [];
  for (let i = 0; i < USERS; i++) {
    const u = users[i];
    let res, tries = 0;
    do {
      res = http.post(`${GW}/api/v1/auth/login`, JSON.stringify({ email: u.email, password: u.password }),
        { headers: { 'Content-Type': 'application/json' } });
      if (res.status === 429) { tries++; sleep(1); }
    } while (res.status === 429 && tries < 5);
    if (res.status !== 200) throw new Error(`setup 로그인 실패 ${u.email} ${res.status}: ${res.body}`);
    tokens.push(res.json('data.accessToken'));
    sleep(0.15);   // 로그인 라우트는 IP 기준 10 req/s
  }
  // 러너가 이 줄을 보고 Pod 삭제 시각(POD_KILL_AT)을 센다. setup(사용자 300명 로그인)은 약 75초라 k6 시작부터 세면 부하 전에 지운다.
  console.log('LOAD_START');
  return { tokens, startedAt: new Date().toISOString() };
}

function codeOf(res) {
  try { return res.json('code') || `HTTP_${res.status}`; } catch (e) { return `HTTP_${res.status}`; }
}

export default function (data) {
  const iteration = exec.scenario.iterationInTest;
  const headers = { 'Content-Type': 'application/json', 'Authorization': `Bearer ${data.tokens[(__VU - 1) % data.tokens.length]}` };
  const script = scriptFor(iteration, MIX);
  const productId = PRODUCT_IDS[iteration % PRODUCT_IDS.length];

  const addRes = http.post(`${GW}/api/v1/cart/items`, JSON.stringify({ productId, quantity: 1 }),
    { headers, tags: { step: 'cart_add' } });
  if (addRes.status === 429) { rateLimited.add(1); return; }
  if (addRes.status >= 400) { orderRejected.add(1, { code: codeOf(addRes) }); return; }

  const orderRes = http.post(`${GW}/api/v1/orders`,
    JSON.stringify({ receiverName: 'loadtest', phone: '010-1234-5678', zipcode: '06234', address: '서울시 강남구' }),
    { headers, tags: { step: 'order_create' } });
  if (orderRes.status === 429) { rateLimited.add(1); return; }
  if (orderRes.status !== 201) { orderRejected.add(1, { code: codeOf(orderRes) }); return; }
  const orderId = orderRes.json('data.id');

  // 예약 확정까지 prepare 를 다시 부른다. 결제 행이 아직 없으면 PAY-003(404), 예약이 아직이면 PAY-008(409)이다.
  const started = Date.now();
  let checkout = null;
  while (checkout === null) {
    const res = http.post(`${GW}/api/v1/payments/${orderId}/prepare`, null, { headers, tags: { step: 'prepare' } });
    if (res.status === 200) {
      checkout = res.json('data');
    } else if (res.status === 429) {
      rateLimited.add(1); return;
    } else if (codeOf(res) === 'PAY-003' || codeOf(res) === 'PAY-008') {
      if (Date.now() - started > WAIT_S * 1000) { reservationTimeout.add(1); return; }
      sleep(POLL_MS / 1000);
    } else {
      prepareRejected.add(1, { code: codeOf(res) }); return;
    }
  }
  reservationWait.add(Date.now() - started);

  const confirmRes = http.post(`${GW}/api/v1/payments/confirm`, JSON.stringify({
    paymentKey: paymentKey(script, orderId), orderId, amount: checkout.amount, pgOrderId: checkout.pgOrderId,
  }), { headers, tags: { step: 'confirm', script } });
  if (confirmRes.status === 429) rateLimited.add(1);
  else if (confirmRes.status === 202) confirmAccepted.add(1, { script });
  else confirmRejected.add(1, { code: codeOf(confirmRes), script });
  check(confirmRes, { 'confirm 202': (r) => r.status === 202 });
}

function count(metrics, name) {
  const m = metrics[name];
  return (m && m.values && m.values.count) || 0;
}

// 무효 판정(계획서 §4.5): 반복 중 승인 접수까지 가지 못한 것이 목표의 1% 를 넘으면 그 run 은 dispatcher 가 아니라
// 사가나 하네스를 잰 것이다. dropped_iterations(부하 발생기 부족)도 같은 한도다.
export function loadVerdict(metrics) {
  const lost = {
    dropped_iterations: count(metrics, 'dropped_iterations'),
    order_rejected: count(metrics, 'peekcart_order_rejected'),
    prepare_rejected: count(metrics, 'peekcart_prepare_rejected'),
    reservation_timeout: count(metrics, 'peekcart_reservation_timeout'),
    confirm_rejected: count(metrics, 'peekcart_confirm_rejected'),
    rate_limited: count(metrics, 'peekcart_429'),
  };
  const over = Object.entries(lost).filter(([name, n]) => n > MAX_LOST || (name === 'rate_limited' && n > 0));
  const valid = over.length === 0;
  const detail = Object.entries(lost).map(([k, v]) => `${k} ${v}`).join(', ');
  return `부하 판정: ${valid ? '유효' : '무효'}. 한도 ${MAX_LOST}(목표 ${TARGET_ITERATIONS}회의 1%), 429 는 0. ${detail}.`
    + (valid ? '' : ` 넘은 항목: ${over.map(([k]) => k).join(', ')}. 이 run 은 버리고 초기화 뒤 다시 돌린다.`);
}

export function handleSummary(data) {
  const accepted = count(data.metrics, 'peekcart_confirm_accepted');
  const wait = data.metrics.peekcart_reservation_wait;
  const waitText = wait ? `p50 ${(wait.values.med / 1000).toFixed(2)}s · p95 ${(wait.values['p(95)'] / 1000).toFixed(2)}s` : '없음';
  return {
    stdout: `
${loadVerdict(data.metrics)}
=== D-129 결제 흐름 (RPS ${RPS} · DUR ${DUR} · MIX ${MIX} · 상품 ${PRODUCT_IDS.length}개) ===
승인 접수(202): ${accepted}건. 승인 결과가 아니다 — 결과는 d129-verify.py 가 서버 상태로 판정한다.
예약 확정 대기: ${waitText}
`,
  };
}
