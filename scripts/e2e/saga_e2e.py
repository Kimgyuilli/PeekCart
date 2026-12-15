#!/usr/bin/env python3
"""cross-service saga E2E (계획 P5~P11 · P16).

internal:true 네트워크 **안에서** 돈다 — 호스트에서 실행하려면 앱에 호스트 포트를 열어야
하고 그러면 격리 계약이 깨진다.

주문 시나리오 A/B/E의 구동은 **실제 HTTP 진입점**이다. C/F는 보상 요청과
환불 원장을 주입해 환불 경계를 검증하며, F의 UNRESOLVED 소비 probe는 합성 회신이다. Kafka 에 직접 발행하거나 outbox 에 SQL 로 INSERT 하면
컨트롤러·도메인 전이·publisher 직렬화가 통째로 우회된다 — outbox 행은 이미 직렬화된
문자열이고 poller 는 그걸 그대로 싣기 때문이다(계획 V16).

usage:
  saga_e2e.py readiness
  saga_e2e.py order
  saga_e2e.py validate-order a,b,c,d
  saga_e2e.py scenario <a|b|c|d|e|f>
  saga_e2e.py dlq-prepare|dlq-rewind (host coordinates Order stop/start)
  saga_e2e.py negative-control <name>   (이름은 CONTROLS 참조)
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import zlib

# pymysql 은 **지연 임포트**한다. 순서 계약 검사(`validate-order`)는 스택을 띄우기 전에
# 호스트에서 돌아야 하는데, 거기엔 runner 컨테이너의 의존성이 없다(`kafka` 도 같은 이유로
# 함수 안에서 임포트한다).

RUN_ID = os.environ.get("E2E_RUN_ID", "local")
COMMIT_SHA = os.environ.get("E2E_COMMIT_SHA", "unknown")
OUT_DIR = os.environ.get("E2E_OUT_DIR", "/work/out")

# 계획 P19 절대 상한. 무한 대기는 CI 를 매달고, 너무 짧으면 도착 전인 것을 실패로 만든다.
# 실측: 부하가 걸린 로컬에서 예약 실패 체인(order.created → 예약 실패 → result → 취소)이
# 90s 를 넘긴 적이 있다 — 홉마다 붙는 consumer 지연이 누적된다.
DEADLINE = float(os.environ.get("E2E_SCENARIO_TIMEOUT", "180"))
POLL = 1.0

SERVICES = {
    "order": ("order-service", "peekcart_order"),
    "product": ("product-service", "peekcart_product"),
    "payment": ("payment-service", "peekcart_payment"),
    "notification": ("notification-service", "peekcart_notification"),
}

BUSINESS_TOPICS = [
    "order.created", "order.cancelled", "order.compensation.requested",
    "payment.requested", "payment.completed", "payment.failed", "payment.refunded",
    "product.updated", "stock.reservation.result", "stock.compensation.requested", "stock.approval.result",
    "payment.approval-recovery.requested", "payment.approval-recovery.execute",
    "stock.approval-recovery.snapshot", "stock.approval-recovery.result",
]

# DLQ listener readiness (계획 P5 ②). DlqTopology 의 group 은 '실패한 업무 consumer' 의
# group 이라 여기 쓸 수 없다 — 이건 DLQ listener 자신의 group 이다.
DLQ_INTAKE_GROUPS = [
    "order-svc-dlq-group", "product-svc-dlq-group",
    "payment-svc-dlq-group", "notification-svc-dlq-group",
]
# 서비스별 기대 migration **버전 집합**. runner 는 소스 트리를 마운트하지 않으므로 상수로 둔다 —
# 값이 바뀌면 readiness 가 먼저 실패해서 갱신 지점을 알려준다.
# 개수만 비교하면 **같은 개수로 구성이 바뀐 경우**(V6 이 다른 V6 으로 교체 등)를 못 잡는다
# — 최신 적용 계약을 증명하는 건 버전 집합이다(#92 후속 리뷰 #4).
EXPECTED_MIGRATIONS = {
    # V8/V6/V6/V4  = DLQ 원장 replay 축 (구현 ④-c-2b-1 P1)
    # V9/V7/V7     = outbox_events replay 컬럼 (구현 ④-c-2b-2 P8)
    # notification V5 = outbox_events 신설 (구현 ④-c-2b-2 P9, ADR-0020 D2)
    # V10/V8/V8/V6 = last_replay_payload_digest (구현 ④-c-2b-3a P14, ADR-0021 D1)
    # V11/V9/V9/V7 = drain 앵커 + replay 축 backfill (구현 ④-c-2b-4a P23)
    # V12/V10/V10/V8 = 발행 축 override 감사 2컬럼 (구현 ④-c-2b-4b P24, ADR-0022 D4)
    # V13 = D-071 cart product metadata (ADR-0036).
    # V15/V14/V16/V10 = replay 판별자 NOT NULL contract (D-065, ADR-0020 D3·D6-3)
    "order": ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12", "13", "14", "15"],
    "product": ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12", "13", "14"],  # V12 = 복구 예약 version (D-084)
    # payment V11 = 승인 원장 (D-020, ADR-0023 D2)
    # payment V17 = 예약 결과 선도착 marker (D-112)
    # payment V18 = 승인 dispatch 기한 지난 대기 인덱스 (D-129, ADR-0050)
    "payment": ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12", "13", "14", "15", "16", "17", "18"],  # V14 = PG 주문 식별자 (ADR-0042)
    "notification": ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10"],
}

DLQ_QUARANTINE_GROUPS = [
    "order-svc-dlq-quarantine-group", "product-svc-dlq-quarantine-group",
    "payment-svc-dlq-quarantine-group",
]


# ----------------------------------------------------------------- 인프라 접근

def db(service):
    _, schema = SERVICES[service]
    import pymysql
    return pymysql.connect(host="mysql", user="peekcart_%s" % service,
                           password="peekcart_%s" % service, database=schema,
                           autocommit=True, cursorclass=pymysql.cursors.DictCursor)


def query(service, sql, args=()):
    with db(service) as conn, conn.cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchall()


def root_query(sql, args=()):
    import pymysql
    conn = pymysql.connect(host="mysql", user="root", password="root",
                           autocommit=True, cursorclass=pymysql.cursors.DictCursor)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchall()
    finally:
        conn.close()


def http(service, method, path, body=None, user_id=1, role="USER", expect=None, response_headers=None):
    host, _ = SERVICES[service]
    url = "http://%s:8080%s" % (host, path)
    headers = {
        "Content-Type": "application/json",
        # DUAL_ACCEPT 전환기 헤더 — gateway 없이 실제 컨트롤러를 지나기 위해서다(계획 §2.1).
        "X-User-Id": str(user_id),
        "X-User-Role": role,
        "X-User-Family-Id": "e2e-family",
    }
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            payload = json.loads(r.read().decode("utf-8") or "{}")
            status = r.status
            if response_headers is not None:
                response_headers.update(dict(r.headers))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        payload = json.loads(raw) if raw.strip().startswith("{") else {"raw": raw}
        status = e.code
    if expect is not None and status != expect:
        raise AssertionError("%s %s → %d (기대 %d): %s" % (method, path, status, expect, payload))
    return status, payload


def stub_ledger():
    with urllib.request.urlopen("http://pg-stub:8080/__ledger", timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))["calls"]


# ----------------------------------------------------------------- 대기 유틸

class Timeout(AssertionError):
    """`stage` 는 어느 대기에서 났는지다. 음성 대조군이 실패 지점을 특정할 때 대조한다
    (ADR-0031 D1) — 사람이 읽는 메시지 문구를 대조하면 문구를 다듬는 순간 대조군이 깨진다."""

    def __init__(self, message, stage=None):
        super().__init__(message)
        self.stage = stage


def wait_for(desc, fn, deadline=None, stage=None):
    """조건이 참이 될 때까지 기다린다. **상한을 반드시 둔다** — 무한 대기는 CI 를 매달고,
    대기 없는 즉시 단언은 아직 도착하지 않은 것을 실패로 만든다."""
    limit = time.time() + (deadline or DEADLINE)
    last = None
    while time.time() < limit:
        last = fn()
        if last:
            return last
        time.sleep(POLL)
    raise Timeout("타임아웃(%ds): %s — 마지막 관측 %r" % (deadline or DEADLINE, desc, last), stage)


# ----------------------------------------------------------------- readiness

def assert_migration_versions(service, applied):
    expected = sorted(EXPECTED_MIGRATIONS[service])
    if sorted(applied) != expected:
        raise AssertionError("%s: migration 버전 집합 불일치 — 적용 %s / 기대 %s"
                             % (service, sorted(applied), expected))


def check_readiness(skip_health=False, group_deadline=180):
    from kafka import KafkaAdminClient
    from kafka.errors import KafkaError

    result = {}
    admin = KafkaAdminClient(bootstrap_servers="kafka:29092", request_timeout_ms=10000)

    # (1) cold start — flyway 성공만으로는 warm reuse 를 구별하지 못한다(계획 P4).
    rows = root_query("SELECT run_id FROM peekcart_e2e_meta.run_marker WHERE id = 1")
    if not rows:
        raise AssertionError("run marker 부재 — init 이 돌지 않았다(재사용 volume 의심)")
    stored = rows[0]["run_id"]
    if stored != RUN_ID:
        raise AssertionError("warm volume — marker run_id=%s, 현재 run_id=%s" % (stored, RUN_ID))
    result["run_marker"] = stored

    # (2) migration 완전성 — (1) 과 독립 조건이다
    flyway = {}
    for svc, (_, schema) in SERVICES.items():
        rows = root_query(
            "SELECT version, success FROM `%s`.flyway_schema_history" % schema)
        failed = [r["version"] for r in rows if not int(r["success"])]
        if failed:
            raise AssertionError("%s: 실패한 migration %s" % (svc, failed))
        # "성공 행이 하나라도 있다" 로는 **최신 migration 누락**을 못 잡는다 —
        # 시나리오가 그 스키마를 우연히 안 건드리면 끝까지 드러나지 않는다.
        # 개수 비교도 부족하다 — 버전 집합을 정확히 대조한다.
        applied = sorted(str(r["version"]) for r in rows if r["version"] is not None)
        assert_migration_versions(svc, applied)
        flyway[svc] = applied
    result["flyway_applied"] = flyway

    # (3) 앱 health.
    #     연결/이름해석 실패는 **재시도 대상**이다 — 폴링 시작 시점에 컨테이너 DNS 가 아직
    #     안 잡혀 있을 수 있다. http() 는 HTTPError 만 잡으므로 여기서 URLError 를 흡수하지
    #     않으면 일시적 실패 하나가 readiness 전체를 죽인다(실측).
    def health_ok(svc):
        try:
            return http(svc, "GET", "/actuator/health")[1].get("status") == "UP"
        except (urllib.error.URLError, OSError):
            return False

    # skip_health: 음성 대조군이 **group 불변식만** 겨눌 때 쓴다. health 가 먼저 실패하면
    # group 검사는 실행조차 되지 않아 "listener 부재를 감지했다" 는 주장이 성립하지 않는다.
    if skip_health:
        result["health"] = "skipped"
    else:
        for svc in SERVICES:
            wait_for("%s health" % svc, lambda s=svc: health_ok(s), 180)
        result["health"] = sorted(SERVICES)

    # (4) 토픽 — 업무 10 + 각 .dlq
    expected_topics = set(BUSINESS_TOPICS) | {t + ".dlq" for t in BUSINESS_TOPICS}

    def topics_ready():
        actual = set(admin.list_topics())
        return expected_topics.issubset(actual)

    wait_for("업무 토픽 15 + .dlq", topics_ready, 120)
    result["topics"] = len(expected_topics)

    # (5) consumer group — 존재가 아니라 **active member ≥ 1 이고 할당 partition ≥ 1**.
    #     존재만 보면 죽은 group 이 남아 있어도 준비 완료로 판정된다.
    required_groups = set(DLQ_INTAKE_GROUPS) | set(DLQ_QUARANTINE_GROUPS)
    with open(os.path.join(os.path.dirname(__file__), "business-groups.txt")) as f:
        required_groups |= {l.strip() for l in f if l.strip() and not l.startswith("#")}

    def groups_ready():
        try:
            described = admin.describe_consumer_groups(sorted(required_groups))
        except KafkaError:
            return False
        bad = []
        for g in described:
            members = getattr(g, "members", []) or []
            if not members:
                bad.append("%s: member 0" % g.group)
                continue
            assigned = 0
            for m in members:
                assignment = getattr(m, "member_assignment", None)
                parts = getattr(assignment, "assignment", []) if assignment else []
                assigned += sum(len(p[1]) for p in parts)
            if assigned < 1:
                bad.append("%s: 할당 partition 0" % g.group)
        groups_ready.bad = bad
        return not bad

    wait_for("consumer group active member/partition", groups_ready, group_deadline,
             stage="consumer-group")
    result["consumer_groups"] = len(required_groups)

    admin.close()
    return result


# ----------------------------------------------------------------- 시나리오 공통

def seed_category(name="e2e"):
    with db("product") as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM categories WHERE name = %s", (name,))
        row = cur.fetchone()
        if row:
            return row["id"]
        # categories 는 (id, name, parent_id) 뿐이다 — 타임스탬프 컬럼이 없다.
        cur.execute("INSERT INTO categories (name) VALUES (%s)", (name,))
        cur.execute("SELECT LAST_INSERT_ID() AS id")
        return cur.fetchone()["id"]


def create_product(scenario_id, price, stock):
    """실제 admin API — publishProductUpdated 까지 지난다(order-service 단가 캐시의 입력)."""
    category_id = seed_category()
    _, payload = http("product", "POST", "/api/v1/admin/products", {
        "categoryId": category_id,
        "name": "e2e-%s-%s" % (scenario_id, RUN_ID),
        "description": "saga e2e",
        "price": price,
        "imageUrl": "http://example.invalid/x.png",
        "stock": stock,
    }, role="ADMIN", expect=201)
    return payload["data"]["id"]


def place_order(scenario_id, user_id, product_id, quantity):
    http("order", "POST", "/api/v1/cart/items",
         {"productId": product_id, "quantity": quantity}, user_id=user_id, expect=201)
    status, payload = http("order", "POST", "/api/v1/orders", {
        "receiverName": "e2e-%s" % scenario_id,
        "phone": "010-0000-0000",
        "zipcode": "00000",
        "address": "e2e",
    }, user_id=user_id)
    if status != 201:
        raise AssertionError("주문 생성 실패 %d: %s" % (status, payload))
    return payload["data"]["orderId"] if "orderId" in payload["data"] else payload["data"]["id"]


def wait_price_cached(product_id):
    """order-service 가 **이 상품의** product.updated 를 소비해 단가를 캐싱할 때까지 기다린다.

    안 기다리면 장바구니/주문이 ORD-009/ORD-007 로 죽고 그게 'saga 실패' 로 오인된다.
    조건은 반드시 **product_id 로 키잉**한다 — 초안은 group 이름만 보고 아무 행이나 있으면
    통과했는데, 앞 시나리오가 남긴 행이 그 조건을 만족시켜 **기다리지 않고 즉시 통과**했다
    (계획 P10 이 말한 시나리오 간 오염이 실제로 터진 지점이다)."""
    wait_for("order-service 단가 캐시 적재 product=%s" % product_id,
             lambda: query("order",
                           "SELECT product_id FROM product_price_cache WHERE product_id = %s",
                           (product_id,)),
             120)


def wait_reserved(order_id, deadline=None):
    """예약 RESERVED/CONFIRMED 대기. 시나리오 A 와 음성 대조군 ①② 가 **같은 함수**를 쓴다 —
    대조군이 다른 단언을 검사하면 시나리오의 검출력을 말해주지 못한다(ADR-0031 D1)."""
    return wait_for("예약 RESERVED/CONFIRMED order=%s" % order_id,
                    lambda: query("product",
                                  "SELECT status FROM stock_reservations WHERE order_id = %s "
                                  "AND status IN ('RESERVED','CONFIRMED')", (order_id,)),
                    deadline, stage="reservation")


def envelope_payload(raw):
    """`KafkaEventEnvelope` 의 payload 를 꺼낸다.

    필드 이름은 `data` 가 아니라 **`payload`** 다. 초안은 `.get("data", payload)` 로 조용히
    fallback 했는데, 그러면 키가 틀렸을 때 `reason=None` 이 나와 **계약 위반처럼 보인다** —
    실제로는 파서가 틀린 것이다. 없으면 그 자리에서 실패시킨다."""
    doc = json.loads(raw)
    if "payload" not in doc:
        raise AssertionError("envelope 에 payload 키가 없다 — 키 %r" % sorted(doc))
    return doc["payload"]


def envelope_event_id(raw):
    """envelope 의 `eventId` 를 꺼낸다 — 시나리오 단언을 **이 실행이 만든 이벤트**에 묶는 키다.

    `processed_events` 는 `(event_id, consumer_group)` UNIQUE 다. consumer_group 만 보면
    **앞 시나리오가 남긴 행**이 조건을 만족시켜, 이번 이벤트의 소비가 아예 일어나지 않아도
    통과한다(계획 P10 이 지목한 오염). group 은 소비자를 고르는 값이지 사건을 고르는 값이
    아니다."""
    doc = json.loads(raw)
    if "eventId" not in doc:
        raise AssertionError("envelope 에 eventId 키가 없다 — 키 %r" % sorted(doc))
    return doc["eventId"]


def scenario_marker(sid):
    """시나리오별 고유 marker (계획 P10).

    `RUN_ID` 까지 넣는 이유는 같은 스택에서 시나리오를 **재실행**할 때다 — sid 만으로는
    직전 실행이 남긴 행과 구별되지 않는다."""
    return "e2e-%s-%s" % (sid, RUN_ID)


def synthetic_order_id(sid):
    """DB seed 로 만드는 합성 주문 번호. 실제 주문(auto-increment 소번호)과 겹치지 않는
    대역을 쓰고, sid+RUN_ID 로 결정한다 — 시각 기반이면 재실행이 같은 값을 낼 수 있다."""
    h = zlib.crc32(("%s|%s" % (sid, RUN_ID)).encode("utf-8"))
    return 900000 + (h % 90000)


def nonzero(rows):
    """COUNT(*) 결과를 wait_for 조건으로 쓰기 위한 어댑터.

    COUNT 는 0 이어도 행 1개를 돌려주므로 truthy 다 — 그대로 wait_for 에 넘기면
    **기다리지 않고 즉시 통과**한다. 그 실수가 곧 vacuous-pass 다."""
    return rows if rows and rows[0]["c"] > 0 else None


def outbox_payload(service, event_type, aggregate_id):
    rows = query(service,
                 "SELECT payload, status FROM outbox_events "
                 "WHERE event_type = %s AND aggregate_id = %s ORDER BY id DESC LIMIT 1",
                 (event_type, str(aggregate_id)))
    return rows[0] if rows else None


def prepare_confirmation(user_id, order_id, payment_key, expected_amount):
    """인증 전에 받은 PG ID를 그대로 confirm에 전달한다 (ADR-0042)."""
    _, response = http("payment", "POST", "/api/v1/payments/%s/prepare" % order_id,
                       user_id=user_id, expect=200)
    checkout = response.get("data", {})
    if not isinstance(checkout, dict):
        raise AssertionError("checkout response is not an object")
    pg_order_id = checkout.get("pgOrderId")
    if (checkout.get("orderId") != order_id or type(checkout.get("amount")) is not int
            or checkout["amount"] != expected_amount or not isinstance(pg_order_id, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{6,64}", pg_order_id)):
        raise AssertionError("checkout identity/amount mismatch: %r" % checkout)
    return {"paymentKey": payment_key, "orderId": order_id,
            "pgOrderId": pg_order_id, "amount": checkout["amount"]}


def assert_confirm_identity(calls, expected):
    """PG가 받은 값도 prepare와 일치해야 한다. 내부 숫자를 보내는 회귀를 잡는다."""
    posts = [c for c in calls if c["method"] == "POST"]
    if len(posts) != 1 or any(posts[0].get(field) != value for field, value in {
            "paymentKey": expected["paymentKey"], "orderId": expected["pgOrderId"],
            "amount": expected["amount"]}.items()):
        raise AssertionError("PG confirm identity mismatch: %r" % posts)


# ----------------------------------------------------------------- 시나리오

def scenario_a():
    """A — 결제 실패 체인. 실패는 주입이 아니라 **실제 승인 거절**이다:
    stub 의 confirm script 가 4xx(카드사 거절)를 돌려주면 T2 가 payment.fail() 과
    payment.failed 발행을 같은 트랜잭션에서 수행한다(ADR-0023 D1).

    **5xx 가 아니라 4xx 인 것이 핵심이다.** 5xx 는 과금이 성립했는지 알 수 없어 실패로
    확정하지 않는다(ADR-0023 D5). 그 분기는 여기서 돌리지 않는다 — 미종결 원장을 남기므로
    SCENARIO_ORDER 의 꼬리 시나리오여야 한다. 현재는 payment-service 통합테스트가 덮는다
    (`PaymentApprovalServiceTest.unresolved_publishesNothing`, 계획 V-3)."""
    sid = "a"
    user_id = 100
    initial_stock = 5
    product_id = create_product(sid, price=10000, stock=initial_stock)
    wait_price_cached(product_id)
    order_id = place_order(sid, user_id, product_id, 2)

    # 예약 성공까지 기다린다 — ensureConfirmable 이 예약 확정을 요구한다
    wait_reserved(order_id)
    # ready_for_payment 는 payment-service 가 stock.reservation.result 를 소비해야 선다.
    # 그 전에 승인을 부르면 ensureConfirmable 이 PAY-008 로 **가드 거부**하는데, 그건
    # 결제 실패가 아니다 — Toss 를 부르지도 않았으므로 payment.failed 도 발행되지 않는다.
    wait_for("payments 승인 준비 order=%s" % order_id,
             lambda: query("payment",
                 "SELECT id FROM payments WHERE order_id = %s AND ready_for_payment = 1 "
                 "AND status = 'PENDING'", (order_id,)))

    payment_key = "e2e-cfail-%s-%s" % (sid, order_id)
    confirmation = prepare_confirmation(user_id, order_id, payment_key, 20000)
    status, body = http("payment", "POST", "/api/v1/payments/confirm",
                        confirmation,
                        user_id=user_id)
    if status != 202:
        raise AssertionError("비동기 승인 접수가 거절됐다 — status=%r body=%r" % (status, body))

    evidence = {}
    evidence["payment_status"] = wait_for(
        "payments FAILED", lambda: query("payment",
            "SELECT status FROM payments WHERE order_id = %s AND status = 'FAILED'", (order_id,))
    )[0]["status"]

    assert_confirm_identity([c for c in stub_ledger() if c["paymentKey"] == payment_key], confirmation)

    evidence["order_status"] = wait_for(
        "orders CANCELLED", lambda: query("order",
            "SELECT status FROM orders WHERE id = %s AND status = 'CANCELLED'", (order_id,))
    )[0]["status"]

    # 취소 사유는 orders 행이 아니라 order.cancelled payload 에 있다 (계획 V22)
    row = wait_for("order.cancelled outbox PUBLISHED",
                   lambda: (lambda r: r if r and r["status"] == "PUBLISHED" else None)(
                       outbox_payload("order", "order.cancelled", order_id)))
    reason = envelope_payload(row["payload"]).get("reason")
    if reason != "PAYMENT_FAILED":
        raise AssertionError("order.cancelled reason=%r (기대 PAYMENT_FAILED)" % reason)
    evidence["cancel_reason"] = reason
    evidence["order_cancelled_outbox"] = row["status"]

    evidence["reservation_status"] = wait_for(
        "예약 RELEASED", lambda: query("product",
            "SELECT status FROM stock_reservations WHERE order_id = %s AND status = 'RELEASED'",
            (order_id,))
    )[0]["status"]

    # 기준은 **초기 재고**다. 주문 직후에 읽으면 비동기 예약 차감의 전/후 어느 쪽인지
    # 불확정이라 기대값이 흔들린다. 불변식은 "복구 후 원래대로" 다.
    evidence["stock_restored"] = wait_for(
        "재고 원복 → %d" % initial_stock, lambda: query("product",
            "SELECT stock FROM inventories WHERE product_id = %s AND stock = %s",
            (product_id, initial_stock))
    )[0]["stock"]

    # payment.failed 소비자는 order/product/notification **3곳**이다.
    # Payment 는 자기 이벤트를 소비하지 않으므로 processed_events 행이 생기지 않는다 —
    # 그쪽 증적은 발행 outbox 가 PUBLISHED 인 것이다(계획 R3 #2).
    #
    # **이 이벤트의 eventId 로 키잉한다**(계획 P10). consumer_group 만 보면 앞 시나리오가
    # 남긴 행이 조건을 만족시켜, 세 소비자가 전부 no-op 이어도 통과한다.
    pay_outbox = outbox_payload("payment", "payment.failed", order_id)
    if not pay_outbox or pay_outbox["status"] != "PUBLISHED":
        raise AssertionError("payment.failed outbox 가 PUBLISHED 가 아니다: %r" % pay_outbox)
    evidence["payment_failed_outbox"] = pay_outbox["status"]
    failed_event_id = envelope_event_id(pay_outbox["payload"])
    evidence["payment_failed_event_id"] = failed_event_id

    consumed = {}
    for svc, group in (("order", "order-svc-payment-failed-group"),
                       ("product", "product-svc-payment-failed-group"),
                       ("notification", "notification-svc-payment-failed-group")):
        consumed[svc] = wait_for(
            "%s processed_events(event=%s, group=%s)" % (svc, failed_event_id, group),
            lambda s=svc, g=group: nonzero(query(
                s, "SELECT COUNT(*) AS c FROM processed_events "
                   "WHERE event_id = %s AND consumer_group = %s", (failed_event_id, g)))
        )[0]["c"]
    evidence["processed_events"] = consumed

    # **type 으로 키잉한다.** user_id 만 보면 같은 시나리오의 order.created 소비가 남긴
    # ORDER_CREATED 행으로 즉시 만족돼, payment.failed 소비가 no-op 이어도 통과한다.
    evidence["notification_payment_failed"] = wait_for(
        "PAYMENT_FAILED 알림 user=%s" % user_id,
        lambda: nonzero(query("notification",
                              "SELECT COUNT(*) AS c FROM notifications "
                              "WHERE user_id = %s AND type = 'PAYMENT_FAILED'", (user_id,)))
    )[0]["c"]

    # 매트릭스가 대조하는 것과 진단용을 가른다 (계획 P14 — exact equality 라 한 키라도
    # 더 있으면 실패한다. 값이 늘면 매트릭스도 함께 고쳐야 한다는 뜻이고, 그게 의도다).
    return (
        {"payment_failed_converge": {"actual": {
            "cancel_reason": evidence["cancel_reason"],
            "order_status": evidence["order_status"],
            "payment_status": evidence["payment_status"],
            "processed_events": evidence["processed_events"],
            "reservation_status": evidence["reservation_status"],
        }}},
        {
            "order_id": order_id,
            "product_id": product_id,
            "payment_key": payment_key,
            "payment_failed_event_id": evidence["payment_failed_event_id"],
            "payment_failed_outbox": evidence["payment_failed_outbox"],
            "order_cancelled_outbox": evidence["order_cancelled_outbox"],
            "stock_restored": evidence["stock_restored"],
            "notification_payment_failed": evidence["notification_payment_failed"],
        },
    )


def scenario_b():
    """B — 예약 실패 체인 (부모 P12 명시 요구). 재고 부족을 주입해
    stock.reservation.result(success=false) → 주문 취소까지 본다."""
    sid = "b"
    user_id = 200
    initial_stock = 1
    product_id = create_product(sid, price=10000, stock=initial_stock)
    wait_price_cached(product_id)

    # 장바구니에 재고보다 많이 담는다 — 예약이 실패해야 하는 조건
    order_id = place_order(sid, user_id, product_id, 5)

    evidence = {"order_id": order_id}
    evidence["order_status"] = wait_for(
        "orders CANCELLED", lambda: query("order",
            "SELECT status FROM orders WHERE id = %s AND status = 'CANCELLED'", (order_id,))
    )[0]["status"]

    row = wait_for("order.cancelled outbox PUBLISHED",
                   lambda: (lambda r: r if r and r["status"] == "PUBLISHED" else None)(
                       outbox_payload("order", "order.cancelled", order_id)))
    reason = envelope_payload(row["payload"]).get("reason")
    if reason != "RESERVATION_FAILED":
        raise AssertionError("order.cancelled reason=%r (기대 RESERVATION_FAILED)" % reason)
    evidence["cancel_reason"] = reason
    evidence["order_cancelled_outbox"] = row["status"]

    # 예약 실패도 사용자에게 알려야 한다. type 으로 키잉하지 않으면 같은 시나리오의
    # ORDER_CREATED 행이 조건을 만족시켜 order.cancelled 소비가 no-op 이어도 통과한다.
    evidence["notification_order_cancelled"] = wait_for(
        "ORDER_CANCELLED 알림 user=%s" % user_id,
        lambda: nonzero(query("notification",
                              "SELECT COUNT(*) AS c FROM notifications "
                              "WHERE user_id = %s AND type = 'ORDER_CANCELLED'", (user_id,)))
    )[0]["c"]

    held = query("product",
                 "SELECT COUNT(*) AS c FROM stock_reservations "
                 "WHERE order_id = %s AND status = 'RESERVED'", (order_id,))[0]["c"]
    if held != 0:
        raise AssertionError("예약 원장에 RESERVED 가 %d건 남았다" % held)
    evidence["reserved_remaining"] = held

    # 조회값을 evidence 에 담기만 하면 재고 불변식이 깨져도 통과한다 — 기대값과 비교한다.
    stock = query("product", "SELECT stock FROM inventories WHERE product_id = %s",
                  (product_id,))[0]["stock"]
    if stock != initial_stock:
        raise AssertionError("예약 실패인데 재고가 변했다 — %d (기대 %d)" % (stock, initial_stock))
    evidence["stock_intact"] = stock
    return (
        {"reservation_failed": {"actual": {
            "cancel_reason": evidence["cancel_reason"],
            "order_status": evidence["order_status"],
            "reserved_remaining": evidence["reserved_remaining"],
        }}},
        {
            "order_id": order_id,
            "product_id": product_id,
            "order_cancelled_outbox": evidence["order_cancelled_outbox"],
            "stock_intact": evidence["stock_intact"],
            "notification_order_cancelled": evidence["notification_order_cancelled"],
        },
    )


def publish(topic, key, payload):
    """요청 토픽에 직접 발행한다.

    시나리오 C 의 **트리거 감지**(Product marker · Order 보상 원장)는 "결제완료가 이미 취소된
    주문에 도착" 하는 경합 상태라 HTTP 로 결정적으로 만들 수 없다 — `ensureConfirmable` 이
    PENDING 이 아닌 결제의 승인을 거부한다(`Payment.java:181-192`). 그래서 C 는 **요청 토픽부터**
    시작한다. 그 앞 절반(감지 → 요청 발행이 같은 트랜잭션)은 ④-c-1b 통합테스트가 덮는다.
    이 축소는 계획 §9 에 미충족으로 적었다.
    """
    publish_together([(topic, key, payload)])


def publish_together(messages):
    """여러 메시지를 **한 producer 에서 flush 한 번으로** 내보낸다.

    `send().get()` 을 메시지마다 부르면 앞 메시지가 브로커에 확정된 **뒤에** 다음이 나가서,
    fence 경합을 요구하는 시나리오가 직렬 실행만 검증하게 된다(#92 후속 리뷰 #3).
    한 배치로 내보내도 **소비 시점의 동시성까지 보장되지는 않는다** — 소비자가 서로 다른
    토픽·스레드라 순서는 여전히 무보장이다. 여기서 얻는 건 "발행 측이 순서를 강제하지
    않는다" 까지이고, 진짜 경합의 결정적 증명은 JVM 통합테스트 몫이다(④-c-1b).
    """
    from kafka import KafkaProducer
    producer = KafkaProducer(bootstrap_servers="kafka:29092",
                             key_serializer=lambda k: k.encode("utf-8"),
                             value_serializer=lambda v: json.dumps(v).encode("utf-8"))
    try:
        futures = [producer.send(t, key=k, value=v) for t, k, v in messages]
        producer.flush(timeout=15)
        for f in futures:
            f.get(timeout=15)
    finally:
        producer.close()


def compensation_payload(order_id, reason, event_id):
    """KafkaEventEnvelope(eventId, eventType, timestamp, payload, schemaVersion) +
    CompensationRequestedPayload(orderId, reason, detectedAt).

    **금액을 싣지 않는다** — 환불 금액의 결정 주체는 Payment 다(ADR-0018 D1)."""
    return {
        "eventId": event_id,
        "eventType": "compensation.requested",
        "timestamp": "2026-08-27T12:00:00",
        "schemaVersion": 1,
        "payload": {
            "orderId": order_id,
            "reason": reason,
            "detectedAt": "2026-08-27T12:00:00",
        },
    }


def scenario_c():
    """C — 환불 체인 전구간. 요청 2경로를 같은 주문에 **순서 강제 없이** 투입해 fence 가
    1행으로 수렴하는지 보고, dispatcher → stub → payment.refunded 까지 확인한다.
    소비 시점의 진짜 경합은 여기서 결정적으로 만들 수 없다(publish_together 참고)."""
    sid = "c"
    order_id = synthetic_order_id(sid)
    payment_key = "e2e-ok-%s-%s" % (sid, order_id)

    with db("payment") as conn, conn.cursor() as cur:
        # payments 컬럼: order_id/user_id/payment_key/amount/status/ready_for_payment/
        # method/approved_at/created_at/version. updated_at 은 없다.
        cur.execute(
            "INSERT INTO payments (order_id, user_id, payment_key, amount, status,"
            " ready_for_payment, method, approved_at, created_at, version)"
            " VALUES (%s, 300, %s, 10000, 'APPROVED', 1, '간편결제', NOW(6), NOW(6), 0)",
            (order_id, payment_key))

    # 두 경로를 **한 배치로** 투입 — fence(order_id UNIQUE)가 1행으로 흡수해야 한다.
    # 발행 순서를 강제하지 않을 뿐 소비 동시성까지 보장하지는 않는다(publish_together 참고).
    publish_together([
        ("stock.compensation.requested", str(order_id),
         compensation_payload(order_id, "PAID_BUT_UNRESERVED", "e2e-c-stock-%s" % order_id)),
        ("order.compensation.requested", str(order_id),
         compensation_payload(order_id, "PAID_BUT_CANCELLED", "e2e-c-order-%s" % order_id)),
    ])

    evidence = {"order_id": order_id, "payment_key": payment_key}

    rows = wait_for("payment_refunds fence 1행",
                    lambda: query("payment",
                        "SELECT status, generation FROM payment_refunds WHERE order_id = %s",
                        (order_id,)))
    if len(rows) != 1:
        raise AssertionError("fence 위반 — payment_refunds %d행" % len(rows))
    evidence["refund_rows"] = len(rows)

    evidence["refund_status"] = wait_for(
        "환불 SUCCEEDED", lambda: query("payment",
            "SELECT status FROM payment_refunds WHERE order_id = %s AND status = 'SUCCEEDED'",
            (order_id,))
    )[0]["status"]

    evidence["payment_status"] = wait_for(
        "payments REFUNDED", lambda: query("payment",
            "SELECT status FROM payments WHERE order_id = %s AND status = 'REFUNDED'", (order_id,))
    )[0]["status"]

    row = wait_for("payment.refunded outbox PUBLISHED",
                   lambda: (lambda r: r if r and r["status"] == "PUBLISHED" else None)(
                       outbox_payload("payment", "payment.refunded", order_id)))
    evidence["payment_refunded_outbox"] = row["status"]

    # stub 호출 원장 — 성공 script 는 POST×1 이어야 한다(계획 P2 ledger 계약)
    calls = [c for c in stub_ledger() if c["paymentKey"] == payment_key]
    posts = [c for c in calls if c["method"] == "POST"]
    if len(posts) != 1:
        raise AssertionError("성공 script 인데 취소 POST 가 %d회 (기대 1)" % len(posts))
    if not posts[0]["idempotencyKey"]:
        raise AssertionError("Idempotency-Key 가 전송되지 않았다")
    evidence["stub_cancel_calls"] = len(posts)
    evidence["idempotency_key_sent"] = True
    return (
        {"refund_chain": {"actual": {
            "payment_refunded_outbox": evidence["payment_refunded_outbox"],
            "payment_status": evidence["payment_status"],
            "refund_rows": evidence["refund_rows"],
            "refund_status": evidence["refund_status"],
        }}},
        {
            "order_id": order_id,
            "payment_key": payment_key,
            "stub_cancel_calls": evidence["stub_cancel_calls"],
            "idempotency_key_sent": evidence["idempotency_key_sent"],
        },
    )


def assert_call_sequence(calls, expected):
    methods = [call["method"] for call in sorted(calls, key=lambda call: call["seq"])]
    if methods != expected:
        raise AssertionError("stub call order %r != %r" % (methods, expected))
    keys = [call["idempotencyKey"] for call in calls if call["method"] == "POST"]
    if keys and (not all(keys) or len(set(keys)) != 1):
        raise AssertionError("refund POST idempotency keys must be present and identical")


def seed_refund_observers(sid, script, user_id):
    order_id = synthetic_order_id(sid)
    key = "e2e-%s-%s" % (script, order_id)
    query("payment", "INSERT INTO payments (order_id,user_id,payment_key,amount,status,ready_for_payment,"
          "method,approved_at,created_at,version) VALUES (%s,%s,%s,10000,'APPROVED',1,'E2E',NOW(6),NOW(6),0)",
          (order_id, user_id, key))
    query("order", "INSERT INTO order_compensations (order_id,reason,status,detected_at) "
          "VALUES (%s,'PAID_BUT_CANCELLED','OPEN',NOW(6))", (order_id,))
    query("product", "INSERT INTO stock_reservations (order_id,status,compensated_at,created_at) "
          "VALUES (%s,'FAILED',NOW(6),NOW(6))", (order_id,))
    return order_id, key


def observe_refund_consumers(order_id, user_id, event_id, result):
    consumed = {}
    for service in ("order", "product", "notification"):
        group = service + "-svc-payment-refunded-group"
        consumed[service] = wait_for(service + " refund consumed", lambda s=service, g=group: nonzero(query(s,
            "SELECT COUNT(*) c FROM processed_events WHERE event_id=%s AND consumer_group=%s", (event_id, g))))[0]["c"]
    order = query("order", "SELECT status,failure_code FROM order_compensations WHERE order_id=%s", (order_id,))[0]
    product = query("product", "SELECT refund_result,refund_failure_code FROM stock_reservations WHERE order_id=%s", (order_id,))[0]
    notifications = query("notification", "SELECT COUNT(*) c FROM notifications WHERE user_id=%s AND type='PAYMENT_REFUNDED'", (user_id,))[0]["c"]
    expected_order = {"SUCCEEDED": "RESOLVED", "FAILED": "REFUND_FAILED", "UNRESOLVED": "OPEN"}[result]
    expected_product = result if result != "UNRESOLVED" else None
    expected_notifications = 1 if result == "SUCCEEDED" else 0
    actual = {"order": order["status"], "product": product["refund_result"], "notifications": notifications,
              "processed": consumed}
    expected = {"order": expected_order, "product": expected_product, "notifications": expected_notifications,
                "processed": {"order": 1, "product": 1, "notification": 1}}
    if actual != expected:
        raise AssertionError("refund consumer outcome %r != %r" % (actual, expected))
    if result == "FAILED" and (order["failure_code"] != "NOT_CANCELABLE_AMOUNT"
                               or product["refund_failure_code"] != "NOT_CANCELABLE_AMOUNT"):
        raise AssertionError("failed refund cause was not preserved")
    return actual


def scenario_f():
    """Refund result matrix. UNRESOLVED producer absence and synthetic consumer probe are distinct."""
    outcomes, diagnostics = {}, {}
    for index, (label, script, result, methods) in enumerate([
            ("success", "ok", "SUCCEEDED", ["POST"]),
            ("failed", "4xx", "FAILED", ["POST"]),
            ("already", "already-full", "SUCCEEDED", ["POST", "GET"]),
            ("reconcile", "ok", "SUCCEEDED", ["GET"])]):
        user_id = 600 + index
        order_id, key = seed_refund_observers("f-" + label, script, user_id)
        if label == "reconcile":
            query("payment", "INSERT INTO payment_refunds (order_id,payment_key,user_id,amount,status,"
                  "claimed_at,requested_at) VALUES (%s,%s,%s,10000,'CLAIMED',NOW()-INTERVAL 10 MINUTE,NOW(6))",
                  (order_id, key, user_id))
        else:
            publish("order.compensation.requested", str(order_id),
                    compensation_payload(order_id, "PAID_BUT_CANCELLED", "f-%s-%s" % (label, order_id)))
        wait_for(label + " refund terminal", lambda oid=order_id, r=result: query("payment",
                 "SELECT id FROM payment_refunds WHERE order_id=%s AND status=%s", (oid, r)), 360)
        row = wait_for(label + " refund published", lambda oid=order_id:
            (lambda r: r if r and r["status"] == "PUBLISHED" else None)(outbox_payload("payment", "payment.refunded", oid)))
        outcomes[label] = observe_refund_consumers(order_id, user_id, envelope_event_id(row["payload"]), result)
        calls = [c for c in stub_ledger() if c["paymentKey"] == key]
        assert_call_sequence(calls, methods)
        diagnostics[label] = {"order_id": order_id, "payment_key": key, "calls": calls}

    # This is intentionally last: the real producer leaves an unresolved refund for reconciliation.
    order_id, key = seed_refund_observers("f-unresolved", "transient", 604)
    publish("order.compensation.requested", str(order_id),
            compensation_payload(order_id, "PAID_BUT_CANCELLED", "f-unresolved-%s" % order_id))
    wait_for("transient exhausted", lambda: query("payment",
             "SELECT id FROM payment_refunds WHERE order_id=%s AND status='UNRESOLVED'", (order_id,)))
    if outbox_payload("payment", "payment.refunded", order_id):
        raise AssertionError("UNRESOLVED producer must not publish payment.refunded")
    calls = [c for c in stub_ledger() if c["paymentKey"] == key]
    assert_call_sequence(calls, ["POST", "POST", "POST"])
    event_id = "f-probe-unresolved-%s" % order_id
    publish("payment.refunded", str(order_id), {"eventId": event_id, "eventType": "payment.refunded",
            "timestamp": "2026-10-17T00:00:00", "schemaVersion": 1,
            "payload": {"orderId": order_id, "userId": 604, "result": "UNRESOLVED",
                        "refundedAmount": None, "failureCode": None, "resolvedAt": None}})
    outcomes["synthetic_unresolved"] = observe_refund_consumers(order_id, 604, event_id, "UNRESOLVED")
    outcomes["unresolved_producer_outbox"] = 0
    diagnostics["unresolved"] = {"order_id": order_id, "payment_key": key, "calls": calls,
                                  "consumer_probe_event_id": event_id}
    return {"refund_results": {"actual": outcomes}}, diagnostics


DLQ_IDENTITY = ("id", "cluster_id", "topic_generation", "origin_topic", "origin_partition",
                "origin_offset", "failed_consumer_group")
DLQ_GROUP = "order-svc-dlq-group"


def dlq_rows(marker):
    return query("order", "SELECT id,cluster_id,topic_generation,origin_topic,origin_partition,"
                 "origin_offset,failed_consumer_group,status,attempt_count FROM dead_letter_records "
                 "WHERE origin_topic='payment.failed' AND payload LIKE %s", ("%" + marker + "%",))


def assert_dlq_redelivery(before, rows):
    if len(rows) != 1 or any(rows[0][k] != before[k] for k in DLQ_IDENTITY):
        raise AssertionError("DLQ redelivery changed ledger row or six-part origin identity")
    if rows[0]["attempt_count"] != 2:
        raise AssertionError("same DLT record must increment attempt_count exactly once")


def dlq_prepare():
    """Inject once, locate the actual DLT record; never republish to emulate duplication."""
    sid = "d"
    from kafka import KafkaProducer
    producer = KafkaProducer(bootstrap_servers="kafka:29092",
                             key_serializer=lambda k: k.encode("utf-8"),
                             value_serializer=lambda v: v)
    marker = "poison-%s" % scenario_marker(sid)
    # marker 를 **본문에** 심는다. `DLT_ORIGINAL_KEY` 가 없어(#92 실측) 메시지 키로는
    # 되짚을 수 없고, `origin_topic` 만으로 키잉하면 시나리오 A 가 같은 토픽에 실제
    # `payment.failed` 를 흘리므로 남의 행이 이 단언을 만족시킨다(계획 P10).
    poison = ('{ this is not valid json — %s' % marker).encode("utf-8")
    try:
        producer.send("payment.failed", key=marker, value=poison).get(timeout=15)
    finally:
        producer.close()

    # origin_topic 은 DLT_ORIGINAL_TOPIC — **원본** 토픽이지 .dlq 가 아니다(DlqHeaders:42,56).
    rows = wait_for("dead_letter_records 적재 marker=%s" % marker,
                    lambda: query("order",
                        "SELECT id, cluster_id, topic_generation, origin_topic, origin_partition,"
                        " origin_offset, failed_consumer_group, status, attempt_count"
                        " FROM dead_letter_records"
                        " WHERE origin_topic = 'payment.failed' AND payload LIKE %s",
                        ("%" + marker + "%",)),
                    120)
    if len(rows) != 1:
        raise AssertionError("dead_letter_records 가 %d행 — 좌표 1건은 1행이어야 한다" % len(rows))
    row = rows[0]
    if row["attempt_count"] != 1:
        raise AssertionError("최초 적재의 attempt_count=%r (기대 1)" % row["attempt_count"])
    for col in ("cluster_id", "topic_generation", "origin_topic", "origin_partition",
                "origin_offset", "failed_consumer_group"):
        if row[col] is None:
            raise AssertionError("식별자 %s 가 null — UNIQUE 가 poison record 를 여러 행으로 만든다" % col)

    from kafka import KafkaConsumer, TopicPartition
    consumer = KafkaConsumer(bootstrap_servers="kafka:29092", enable_auto_commit=False)
    try:
        partitions = consumer.partitions_for_topic("payment.failed.dlq")
        if not partitions:
            raise AssertionError("payment.failed.dlq has no partitions")
        consumer.assign([TopicPartition("payment.failed.dlq", p) for p in partitions])
        consumer.seek_to_beginning()
        def find_record():
            for records in consumer.poll(timeout_ms=1000).values():
                for record in records:
                    headers = dict(record.headers)
                    if (marker.encode() in record.value and
                            headers.get("kafka_dlt-original-consumer-group", b"").decode() == row["failed_consumer_group"]):
                        return {"topic": record.topic, "partition": record.partition, "offset": record.offset}
            return None
        coordinate = wait_for("actual DLT record", find_record, 30)
    finally:
        consumer.close()
    save_control_state("dlq", {"marker": marker, "before": row, "coordinate": coordinate})


def dlq_rewind():
    """The host has stopped Order; require Empty group before committing one offset."""
    from kafka import KafkaConsumer, TopicPartition
    from kafka.admin import KafkaAdminClient
    from kafka.structs import OffsetAndMetadata
    state = load_control_state("dlq")
    admin = KafkaAdminClient(bootstrap_servers="kafka:29092")
    try:
        def empty():
            groups = admin.describe_consumer_groups([DLQ_GROUP])
            return groups and not groups[0].members and groups[0].state == "Empty"
        wait_for("DLQ consumer group Empty", empty, 60)
        offsets = admin.list_consumer_group_offsets(DLQ_GROUP)
        coordinate = state["coordinate"]
        tp = TopicPartition(coordinate["topic"], coordinate["partition"])
        if tp not in offsets or offsets[tp].offset <= coordinate["offset"]:
            raise AssertionError("initial DLT record has not been committed")
        state["committed_before"] = [{"topic": k.topic, "partition": k.partition, "offset": v.offset}
                                     for k, v in offsets.items()]
        consumer = KafkaConsumer(bootstrap_servers="kafka:29092", group_id=DLQ_GROUP,
                                 enable_auto_commit=False)
        try:
            consumer.assign([tp])
            consumer.commit({tp: OffsetAndMetadata(coordinate["offset"], "D-062 same-record replay")})
        finally:
            consumer.close()
        after = admin.list_consumer_group_offsets(DLQ_GROUP)
        for key, previous in offsets.items():
            expected = coordinate["offset"] if key == tp else previous.offset
            if key not in after or after[key].offset != expected:
                raise AssertionError("rewind altered another partition or did not commit target")
        state["group_empty_verified"] = True
        state["rewound_offset"] = after[tp].offset
        save_control_state("dlq", state)
    finally:
        admin.close()


def scenario_d():
    """Verify the restarted consumer ingested the same DLT coordinate twice, in one row."""
    from kafka.admin import KafkaAdminClient
    from kafka import TopicPartition
    state = load_control_state("dlq")
    if not state.get("group_empty_verified"):
        raise AssertionError("missing stopped-group rewind evidence")
    rows = wait_for("same DLT record reingested", lambda: (lambda r: r if r and
                    r[0]["attempt_count"] >= 2 else None)(dlq_rows(state["marker"])), 90)
    assert_dlq_redelivery(state["before"], rows)
    check_readiness()  # real health and group assignments restored before following scenarios
    admin = KafkaAdminClient(bootstrap_servers="kafka:29092")
    try:
        def resumed():
            current = admin.list_consumer_group_offsets(DLQ_GROUP)
            return all(TopicPartition(v["topic"], v["partition"]) in current and
                       current[TopicPartition(v["topic"], v["partition"])].offset >= v["offset"]
                       for v in state["committed_before"])
        wait_for("DLQ offsets resumed", resumed, 30)
    finally:
        admin.close()
    # Re-read after readiness/commit to catch extra delivery, not just an instantaneous count=2.
    assert_dlq_redelivery(state["before"], dlq_rows(state["marker"]))
    return {"dlq_intake": {"actual": {"attempt_count": 2, "rows": 1}}}, state


def scenario_e():
    """재고 보호 이후 PG 결과 불명 + lease 만료/주문 취소의 실제 서비스 경합 (ADR-0034)."""
    user_id = 105
    product_id = create_product("e", price=10000, stock=5)
    wait_price_cached(product_id)
    order_id = place_order("e", user_id, product_id, 2)
    wait_reserved(order_id)
    wait_for("payment ready", lambda: query("payment",
             "SELECT id FROM payments WHERE order_id=%s AND ready_for_payment=1", (order_id,)))
    key = "e2e-fence-%s" % order_id
    confirmation = prepare_confirmation(user_id, order_id, key, 20000)
    http("payment", "POST", "/api/v1/payments/confirm",
         confirmation, user_id=user_id, expect=202)
    wait_for("approval unresolved", lambda: query("payment",
             "SELECT id FROM payment_approvals WHERE order_id=%s AND status='UNRESOLVED'", (order_id,)))
    protected = query("product", "SELECT status, approval_fenced FROM stock_reservations WHERE order_id=%s", (order_id,))[0]
    if protected["status"] != "APPROVAL_HELD" or not protected["approval_fenced"]:
        raise AssertionError("PG 호출 이전 재고 보호가 없다: %r" % protected)
    # 애플리케이션의 만료 우회 플래그 없이, 실제 DB의 시간 조건만 이동시킨다 (ADR-0031).
    query("product", "UPDATE stock_reservations SET expires_at=NOW()-INTERVAL 1 DAY WHERE order_id=%s", (order_id,))
    http("order", "POST", "/api/v1/orders/%s/cancel" % order_id, user_id=user_id, expect=204)
    cancel = wait_for("cancel outbox", lambda: outbox_payload("order", "order.cancelled", order_id))
    event_id = envelope_event_id(cancel["payload"])
    for svc, group in (("product", "product-svc-order-cancelled-group"), ("payment", "payment-svc-order-cancelled-group")):
        wait_for("cancel consumed " + svc, lambda s=svc, g=group: query(s,
                 "SELECT event_id FROM processed_events WHERE event_id=%s AND consumer_group=%s", (event_id, g)))
    held = query("product", "SELECT status FROM stock_reservations WHERE order_id=%s", (order_id,))[0]["status"]
    stock = query("product", "SELECT stock FROM inventories WHERE product_id=%s", (product_id,))[0]["stock"]
    if held != "APPROVAL_HELD" or stock != 3:
        raise AssertionError("결과 불명 중 재고 회수: status=%s stock=%s" % (held, stock))
    # 단순 sleep은 sweeper 실행 증거가 아니다. 별도 RESERVED 대조군이 실제로
    # 회수되는 동안, 이미 취소를 소비한 HELD는 보존되는지 확인한다.
    witness_product = create_product("e-sweep", price=10000, stock=5)
    wait_price_cached(witness_product)
    witness_order = place_order("e-sweep", user_id, witness_product, 1)
    wait_reserved(witness_order)
    query("product", "UPDATE stock_reservations SET expires_at=NOW()-INTERVAL 1 DAY WHERE order_id=%s", (witness_order,))
    wait_for("actual sweeper reclaimed RESERVED witness", lambda: query("product",
             "SELECT id FROM stock_reservations WHERE order_id=%s AND status='RELEASED'", (witness_order,)))
    if outbox_payload("order", "order.cancelled", witness_order):
        raise AssertionError("sweeper 대조군이 주문 취소로 회수돼 실행 증거가 아니다")
    if query("product", "SELECT stock FROM inventories WHERE product_id=%s", (witness_product,))[0]["stock"] != 5:
        raise AssertionError("sweeper 대조군 재고가 복구되지 않았다")
    assert_held = lambda: query("product", "SELECT id FROM stock_reservations WHERE order_id=%s AND status='APPROVAL_HELD'", (order_id,))
    if not assert_held() or query("product", "SELECT stock FROM inventories WHERE product_id=%s", (product_id,))[0]["stock"] != 3:
        raise AssertionError("실제 sweeper 실행 후 HELD/재고 보호가 깨졌다")
    # runner에 Docker socket을 노출하지 않는다. host가 파일 요청을 읽고 실제 JVM을
    # 재시작한 뒤 StartedAt 전후 값을 반환한다. stub은 재시작하지 않아 호출 원장이 유지된다.
    os.makedirs(OUT_DIR, exist_ok=True)
    request_path = os.path.join(OUT_DIR, "e-payment-restart.request")
    ack_path = os.path.join(OUT_DIR, "e-payment-restart.json")
    with open(request_path, "w") as f:
        f.write(str(order_id))
    wait_for("host Payment restart", lambda: os.path.isfile(ack_path), deadline=180)
    with open(ack_path) as f:
        restart = json.load(f)
    if not restart.get("before") or restart["before"] == restart.get("after"):
        raise AssertionError("Payment 프로세스 재시작 증거 없음: %r" % restart)
    # ack 이후 발생한 조회를 요구한다. 재시작 전 GET을 재사용하면 false-green이다.
    restart_seq = max((c["seq"] for c in stub_ledger()), default=0)
    wait_for("PG lookup after Payment restart", lambda: [c for c in stub_ledger()
             if c["paymentKey"] == key and c["method"] == "GET" and c["seq"] > restart_seq], deadline=180)
    if not assert_held() or query("product", "SELECT stock FROM inventories WHERE product_id=%s", (product_id,))[0]["stock"] != 3:
        raise AssertionError("재시작 후 결과 불명 예약/재고 보호가 깨졌다")
    def unknown_payment_visible():
        data = http("payment", "GET", "/api/v1/payments/%s" % order_id,
                    user_id=user_id, expect=200)[1].get("data", {})
        return data if data.get("status") == "CANCELLED" and data.get("approvalStatus") == "UNRESOLVED" else None
    unknown_payment = wait_for("HTTP cancelled payment still approval UNRESOLVED", unknown_payment_visible)
    posts_before_resolution = [c for c in stub_ledger() if c["paymentKey"] == key and c["method"] == "POST"]
    if len(posts_before_resolution) != 1:
        raise AssertionError("재시작이 PG 승인을 반복했다: %r" % posts_before_resolution)
    # PG가 실패를 확정한 뒤 기존 조회 전용 reconciliation을 실제로 통과시킨다.
    req = urllib.request.Request("http://pg-stub:8080/__resolve-approval/" + key, data=b"", method="POST")
    with urllib.request.urlopen(req, timeout=10) as response:
        if response.status != 200:
            raise AssertionError("stub resolve failed")
    wait_for("approval failed after lookup", lambda: query("payment",
             "SELECT id FROM payment_approvals WHERE order_id=%s AND status='FAILED'", (order_id,)), deadline=240)
    wait_for("held stock released", lambda: query("product",
             "SELECT id FROM stock_reservations WHERE order_id=%s AND status='RELEASED'", (order_id,)))
    restored = query("product", "SELECT stock FROM inventories WHERE product_id=%s", (product_id,))[0]["stock"]
    calls = [c for c in stub_ledger() if c["paymentKey"] == key]
    posts = [c for c in calls if c["method"] == "POST"]
    gets = [c for c in calls if c["method"] == "GET"]
    assert_confirm_identity(calls, confirmation)
    if restored != 5 or len(posts) != 1 or not gets or posts[0]["idempotencyKey"] != "approve-%s" % order_id:
        raise AssertionError("fence 종결/호출 계약 위반: stock=%s calls=%r" % (restored, calls))
    # 별도 정상 주문은 HTTP 상태조회로 승인 완료를 확인하고 실제 예약 확정까지 본다.
    success_product = create_product("e-success", price=10000, stock=5)
    wait_price_cached(success_product)
    success_order = place_order("e-success", user_id, success_product, 2)
    wait_reserved(success_order)
    wait_for("success payment ready", lambda: query("payment",
             "SELECT id FROM payments WHERE order_id=%s AND ready_for_payment=1", (success_order,)))
    success_key = "e2e-ok-%s" % success_order
    headers = {}
    success_confirmation = prepare_confirmation(user_id, success_order, success_key, 20000)
    http("payment", "POST", "/api/v1/payments/confirm",
         success_confirmation,
         user_id=user_id, expect=202, response_headers=headers)
    location = next((v for k, v in headers.items() if k.lower() == "location"), None)
    if location != "/api/v1/payments/%s" % success_order:
        raise AssertionError("승인 접수 Location 불일치: %r" % headers)
    def success_payment_visible():
        data = http("payment", "GET", location, user_id=user_id, expect=200)[1].get("data", {})
        return data if data.get("status") == "APPROVED" and data.get("approvalStatus") == "SUCCEEDED" else None
    wait_for("HTTP payment APPROVED / approval SUCCEEDED", success_payment_visible)
    wait_for("successful reservation CONFIRMED", lambda: query("product",
             "SELECT id FROM stock_reservations WHERE order_id=%s AND status='CONFIRMED' AND approval_fenced=1", (success_order,)))
    success_stock = query("product", "SELECT stock FROM inventories WHERE product_id=%s", (success_product,))[0]["stock"]
    success_posts = [c for c in stub_ledger() if c["paymentKey"] == success_key and c["method"] == "POST"]
    assert_confirm_identity(success_posts, success_confirmation)
    if success_stock != 3 or len(success_posts) != 1:
        raise AssertionError("승인 성공 재고/PG 호출 불일치")
    return ({"approval_reservation_fence": {"actual": {
        "held_during_unknown": True, "stock_while_cancelled": stock,
        "stock_restored": restored, "confirm_calls": len(posts), "lookup_observed": bool(gets)
    }}}, {"order_id": order_id, "stub_calls": calls, "payment_restart": restart,
           "sweeper_witness_order": witness_order, "held_after_sweep_and_restart": True,
           "unknown_payment_status": unknown_payment["status"],
           "unknown_approval_status": unknown_payment["approvalStatus"],
           "successful_order": success_order, "successful_reservation": "CONFIRMED",
           "successful_stock": success_stock, "successful_confirm_calls": len(success_posts)})


SCENARIOS = {"a": scenario_a, "b": scenario_b, "c": scenario_c, "d": scenario_d, "e": scenario_e, "f": scenario_f}


# ------------------------------------------------------- 음성 대조군 (계획 P16)
#
# **통과하는 검사는 그것이 무엇을 잡을 수 있는지 말해주지 않는다.** 시나리오 6종이 전부 초록인
# 상태는 "saga 가 돈다" 와 "단언이 vacuous 하다" 를 구별하지 못한다. 그래서 결함을 일부러
# 주입하고 **해당 검사가 실패하는지**를 CI 에서 매번 확인한다.
#
# 주입(컨테이너 정지·ShedLock 행·네트워크)은 saga-e2e-smoke.sh 가 하고, **판정은 전부 여기서**
# 한다. 판정은 실패 지점을 `Timeout.stage` 로 특정한다 — 아무 실패나 통과로 받으면 결함이
# 의도한 검사에 닿았는지 알 수 없다(ADR-0031 D1).
#
# "일어나지 않음" 은 세 가지를 한 묶음으로 증명한다(ADR-0031 D2).
#   원인 관측 — 주입이 실제로 성립했음을 양성으로 본다
#   유도한 창 — 결함이 없었다면 결과가 도착했을 시간만 기다린다
#   복원 확인 — 주입을 거두면 같은 흐름이 되살아난다. 창이 짧아서 못 본 것이 아님을 보장한다

# 예약 부재 창. 정상 경로의 지연은 outbox poller 주기(`app.outbox.polling.delay`, e2e 가 덮지
# 않는다)와 한 홉의 소비로 정해진다. 30초는 주기 5s 일 때 6주기로 유도한 값이다. ADR-0045 로
# order·product 주기가 500ms 가 되어 60주기가 됐지만 줄이지 않는다. 창이 길면 검출 범위만
# 넓어진다(ADR-0031 D2). poller 주기를 다시 바꾸면 이 값이 6주기 이상인지 확인한다.
RESERVATION_ABSENCE_WINDOW = 30

# listener 부재 창. 멈춘 consumer 의 group 이탈은 세션 타임아웃(Kafka 기본 45s, 이 레포는
# 덮지 않는다) 안에 반영된다. 정상 종료는 LeaveGroup 으로 즉시 빠지므로 여유가 크다.
LISTENER_ABSENCE_WINDOW = 60


def expect_timeout_at(stage, fn):
    """`fn` 이 **정확히 `stage` 의 Timeout** 으로 실패해야 한다. 다른 지점의 실패는 대조군 실패다."""
    try:
        fn()
    except Timeout as e:
        if e.stage != stage:
            raise AssertionError("기대한 지점(%s)이 아니라 %s 에서 실패했다 — %s" % (stage, e.stage, e))
        return
    raise AssertionError("결함을 주입했는데 %s 대기가 성립했다 — 그 단언은 이 결함을 잡지 못한다" % stage)


def control_state_path(name):
    return os.path.join(OUT_DIR, "control-%s.json" % name)


def save_control_state(name, state):
    """대조군이 스택 조작을 사이에 두고 여러 단계로 나뉠 때 단계 간 상태를 넘긴다."""
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(control_state_path(name), "w", encoding="utf-8") as f:
        json.dump(state, f)


def load_control_state(name):
    with open(control_state_path(name), encoding="utf-8") as f:
        return json.load(f)


def outbox_status(service, event_type, aggregate_id):
    row = outbox_payload(service, event_type, aggregate_id)
    return row["status"] if row else None


def control_poller_stopped_breaks_a():
    """① outbox poller 가 멈추면 시나리오 A 의 예약 대기가 **그 지점에서** 실패해야 한다.

    호출자가 ShedLock 행을 미래로 잡아 order-service poller 만 멈춘 뒤 부른다. HTTP 진입점은
    살아 있으므로 '주문은 되는데 이벤트가 안 나가는' 상태다. 시작 이벤트가 실제 poller 를
    지나는지 검출하는 유일한 대조군이다 — 우회 발행 경로가 있으면 예약이 창 안에 도착한다.
    """
    sid = "nc-poller"
    product_id = create_product(sid, price=10000, stock=5)
    wait_price_cached(product_id)
    order_id = place_order(sid, 260, product_id, 1)

    # 원인 관측: 이벤트가 outbox 에 쌓였고 나가지 않았다
    wait_for("order.created outbox PENDING order=%s" % order_id,
             lambda: outbox_status("order", "order.created", order_id) == "PENDING", 30)
    expect_timeout_at("reservation",
                      lambda: wait_reserved(order_id, RESERVATION_ABSENCE_WINDOW))
    status = outbox_status("order", "order.created", order_id)
    if status != "PENDING":
        raise AssertionError("창이 끝났을 때 outbox 가 %s 다 — 부재의 원인이 poller 정지가 아니다" % status)
    save_control_state("poller", {"order_id": order_id})


def control_poller_resumed_reserves():
    """① 복원 확인. ShedLock의 lock_until을 UPDATE한 뒤 같은 주문의 예약이 도착해야 한다."""
    wait_reserved(load_control_state("poller")["order_id"])


def control_product_down_prepare():
    """② 준비. product-service 가 살아 있을 때 상품과 order-service 단가 캐시를 만든다.

    종전 ② 는 product-service 를 먼저 멈추고 시나리오 A 를 돌려, A 첫 줄의 상품 생성 API 에서
    죽었다. 예약 단계에 닿지 않아 주장한 불변식을 검증하지 않았다(ADR-0031 Context).
    """
    sid = "nc-product-down"
    product_id = create_product(sid, price=10000, stock=5)
    wait_price_cached(product_id)
    save_control_state("product-down", {"product_id": product_id})


def product_service_up():
    try:
        return http("product", "GET", "/actuator/health")[1].get("status") == "UP"
    except (urllib.error.URLError, OSError):
        return False


def control_product_down_breaks_reservation():
    """② product-service 가 멈추면 예약이 **그 지점에서** 실패해야 한다.

    호출자가 product-service 를 멈춘 뒤 부른다. 원인 관측은 둘이다 — 이벤트는 나갔고
    (`PUBLISHED`), 소비자는 응답하지 않는다.
    """
    state = load_control_state("product-down")
    if product_service_up():
        raise AssertionError("product-service 가 살아 있다 — 주입이 성립하지 않았다")
    order_id = place_order("nc-product-down", 270, state["product_id"], 1)
    wait_for("order.created outbox PUBLISHED order=%s" % order_id,
             lambda: outbox_status("order", "order.created", order_id) == "PUBLISHED", 60)
    expect_timeout_at("reservation",
                      lambda: wait_reserved(order_id, RESERVATION_ABSENCE_WINDOW))
    state["order_id"] = order_id
    save_control_state("product-down", state)


def control_product_down_reservation_resumes():
    """② 복원 확인. product-service 재기동 뒤 밀린 이벤트가 소비돼 예약이 도착해야 한다."""
    wait_reserved(load_control_state("product-down")["order_id"])

def control_sufficient_stock_breaks_b():
    """③ 재고가 충분하면 시나리오 B 는 **실패해야 한다**.

    B 는 "재고 부족 → 예약 실패 → 주문 취소" 를 본다. 재고를 넉넉히 준 채로 같은 단언을 돌렸을
    때도 통과한다면, 그 단언은 예약 실패가 아니라 **아무 취소나** 잡고 있는 것이다.
    """
    sid = "nc-stock"
    user_id = 250
    product_id = create_product(sid, price=10000, stock=100)
    wait_price_cached(product_id)
    order_id = place_order(sid, user_id, product_id, 5)

    # 원인 관측(ADR-0031 D2): 재고가 충분해 예약이 **실제로 성공했음**을 먼저 본다. 이것 없이
    # 취소 부재만 보면 saga 가 아예 안 돌 때(poller 정지 등)도 통과한다 — 예약도 취소도 없으니까.
    wait_reserved(order_id)

    # 예약이 성공했으므로 주문은 취소되지 않는다. 취소를 기다리면 timeout 이 나야 정상이다.
    try:
        wait_for("orders CANCELLED (재고 충분인데 취소되면 안 된다)",
                 lambda: query("order",
                     "SELECT status FROM orders WHERE id = %s AND status = 'CANCELLED'",
                     (order_id,)),
                 45)
    except Timeout:
        return  # 기대한 실패 — 대조군 통과
    raise AssertionError(
        "재고가 충분한데 주문이 취소됐다 — 시나리오 B 의 단언이 '예약 실패' 가 아니라 "
        "아무 취소나 잡고 있거나, 예약 경로가 실제로 고장났다")


def control_readiness_detects_missing_listener():
    """④ 업무 listener 가 하나라도 없으면 readiness 의 **group 검사**가 실패해야 한다.

    호출자(smoke 스크립트)가 앱 하나를 정지시킨 뒤 부른다.

    **health 검사를 건너뛴다.** readiness 는 health(3) → group(5) 순서라, 앱을 내리면
    health 에서 먼저 죽어 group 검사는 실행조차 되지 않는다. 그 상태로 "실패했으니
    listener 부재를 감지했다" 고 말하면 실제로 검증한 것은 health 뿐이다.

    **실패 사유도 특정한다.** 아무 예외나 성공으로 받으면 Kafka 관리 도구 오류나 DB 조회
    실패까지 '감지 성공' 이 된다.
    """
    if product_service_up():
        raise AssertionError("product-service 가 살아 있다 — 주입이 성립하지 않았다")
    expect_timeout_at("consumer-group",
                      lambda: check_readiness(skip_health=True,
                                              group_deadline=LISTENER_ABSENCE_WINDOW))


CONTROLS = {
    "poller-stopped-breaks-a": control_poller_stopped_breaks_a,
    "poller-resumed-reserves": control_poller_resumed_reserves,
    "product-down-prepare": control_product_down_prepare,
    "product-down-breaks-reservation": control_product_down_breaks_reservation,
    "product-down-reservation-resumes": control_product_down_reservation_resumes,
    "sufficient-stock-breaks-b": control_sufficient_stock_breaks_b,
    "readiness-detects-missing-listener": control_readiness_detects_missing_listener,
}

# ------------------------------------------------------- 실행 순서 계약 (계획 P10)
#
# **"배경 스케줄러 간섭 0" 은 단언하지 않는다.** `UNRESOLVED` 환불은 reconciliation 의
# 명시적 후보라(`PaymentRefundService:196-199`) 그 뒤에 도는 시나리오 동안
# generation·last_error·stub ledger 가 바뀌는 게 **정상 동작**이다. 그걸 위반으로 세면
# 운영 코드가 옳게 도는데 E2E 가 실패한다.
#
# 대신 두 가지로 격리한다:
#   ① 모든 DB 단언을 **이 시나리오의 키**(eventId·order_id·marker)에 결부 — 남의 행이
#      내 단언을 만족시키지 못하게 한다. 이게 주된 방어다.
#   ② **종결되지 않는 잔여를 남기는 시나리오를 맨 뒤**로 고정하고 즉시 teardown — 그
#      잔여가 뒤 시나리오의 관측 시간창에 겹치지 않게 한다.
SCENARIO_ORDER = ["a", "b", "c", "d", "e", "f"]

# 종결되지 않는 잔여(`UNRESOLVED` 환불 등)를 남기는 시나리오. 이들은 SCENARIO_ORDER 의
# **꼬리**에 모여 있어야 한다. F의 실제 UNRESOLVED 원장이 이후 대사 후보로 남는다.
LINGERING_SCENARIOS = ["f"]


def validate_order(requested):
    """요청된 시나리오 목록이 실행 순서 계약을 지키는지 검사한다(계획 P10).

    반환: 위반 사유 목록(비어 있으면 통과)."""
    problems = []
    unknown = [s for s in requested if s not in SCENARIOS]
    if unknown:
        problems.append("알 수 없는 시나리오: %s" % unknown)
    dupes = sorted({s for s in requested if requested.count(s) > 1})
    if dupes:
        problems.append("중복 지정: %s — 같은 스택에서 두 번 돌면 앞 실행의 행이 남는다" % dupes)
    if unknown:
        return problems

    rank = {s: i for i, s in enumerate(SCENARIO_ORDER)}
    ranks = [rank[s] for s in requested]
    if ranks != sorted(ranks):
        problems.append("SCENARIO_ORDER(%s) 를 어긴 순서: %s" % (SCENARIO_ORDER, requested))

    lingering_at = [i for i, s in enumerate(requested) if s in LINGERING_SCENARIOS]
    if lingering_at:
        tail_start = len(requested) - len(lingering_at)
        if lingering_at != list(range(tail_start, len(requested))):
            problems.append(
                "잔여를 남기는 시나리오 %s 가 꼬리에 있지 않다 — 뒤 시나리오의 관측 창과 겹친다"
                % [requested[i] for i in lingering_at])
    return problems


# ----------------------------------------------------------------- manifest

def write_manifest(scenario_id, result, evidence=None, diagnostics=None, error=None):
    """증적 manifest 를 쓴다.

    구조 계약 (계획 P14):
      evidence[<key>] = {"actual": <값>}   ← 매트릭스가 **exact equality** 로 대조하는 유일한 곳
      그 밖의 모든 것(run_id·시각·진단값)은 evidence **밖**이다.

    한 시나리오가 evidence_key 를 여럿 가질 수 있으므로 시나리오 단위 top-level 비교는
    성립하지 않고, `run_id`/`started_at` 같은 메타 때문에 전체 객체 동등 비교도 항상
    실패한다. 그래서 대조 단위를 `evidence_key` 하나로 좁힌다."""
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, "manifest-%s.json" % scenario_id)
    doc = {
        "run_id": RUN_ID,
        "commit_sha": COMMIT_SHA,
        "scenario_id": scenario_id,
        "started_at": STARTED_AT,
        "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "duration_seconds": round(time.time() - STARTED_MONO, 1),
        "result": result,
        "evidence": evidence or {},
        # 진단값 — 실패 조사에 필요하지만 계약이 아니다. 여기 있는 값이 바뀌어도
        # 매트릭스 게이트는 흔들리지 않는다.
        "diagnostics": diagnostics or {},
    }
    if error:
        doc["error"] = error
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2, sort_keys=True)
    return path


STARTED_AT = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
STARTED_MONO = time.time()


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    cmd = argv[1]

    if cmd in ("dlq-prepare", "dlq-rewind"):
        {"dlq-prepare": dlq_prepare, "dlq-rewind": dlq_rewind}[cmd]()
        return 0

    if cmd == "readiness":
        info = check_readiness()
        print(json.dumps(info, ensure_ascii=False, indent=2, sort_keys=True))
        return 0

    if cmd == "order":
        # smoke 스크립트가 실행 순서를 검사할 때 쓴다. 정본은 여기 하나다.
        print(json.dumps({"order": SCENARIO_ORDER, "lingering": LINGERING_SCENARIOS},
                         ensure_ascii=False, sort_keys=True))
        return 0

    if cmd == "validate-order":
        problems = validate_order(argv[2].split(",") if len(argv) > 2 else [])
        for pb in problems:
            print(pb, file=sys.stderr)
        return 1 if problems else 0

    if cmd == "negative-control":
        name = argv[2]
        fn = CONTROLS.get(name)
        if fn is None:
            print("알 수 없는 대조군: %s (있는 것: %s)" % (name, sorted(CONTROLS)), file=sys.stderr)
            return 2
        try:
            fn()
        except Exception as e:                      # noqa: BLE001
            print("대조군 %s 실패 — %s" % (name, e), file=sys.stderr)
            return 1
        print("대조군 %s 통과 (주입한 결함을 검사가 잡았다)" % name)
        return 0

    if cmd == "scenario":
        sid = argv[2]
        fn = SCENARIOS[sid]
        try:
            evidence, diagnostics = fn()
        except Exception as e:                      # noqa: BLE001 — 실패도 증적이다
            write_manifest(sid, "failure", error="%s: %s" % (type(e).__name__, e))
            print("시나리오 %s 실패 — %s" % (sid, e), file=sys.stderr)
            return 1
        path = write_manifest(sid, "success", evidence=evidence, diagnostics=diagnostics)
        print("시나리오 %s 통과 → %s" % (sid, path))
        print(json.dumps(evidence, ensure_ascii=False, indent=2, sort_keys=True))
        return 0

    print("알 수 없는 명령: %s" % cmd, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
