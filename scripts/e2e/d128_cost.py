#!/usr/bin/env python3
"""D-128 P7 주문당 DB 비용 분해의 runner 쪽 (docs/plans/D-128.md §6.2).

e2e 스택의 runner 컨테이너 안에서 돈다. 호스트 쪽 `loadtest/scripts/d128-cost-breakdown.sh` 가 순서를 잡고 컨테이너 CPU 를 잰다.

    python3 /work/e2e/d128_cost.py seed <상품 수> <재고>        상품을 만들고 order 단가 캐시 적재까지 기다린다
    python3 /work/e2e/d128_cost.py reset                      문장 요약 표를 비운다
    python3 /work/e2e/d128_cost.py load <주문 수> <동시성>      k6 와 같은 경로로 주문하고 사가가 끝날 때까지 기다린다
    python3 /work/e2e/d128_cost.py dump <출력 디렉터리>          계정별 · digest 별 문장 요약을 TSV 로 남긴다

시각과 건수는 stdout 의 `key\tvalue` 줄로 낸다. 호스트가 그 줄을 읽는다.
"""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import saga_e2e as e2e  # noqa: E402

USERS = ("peekcart_order", "peekcart_product", "peekcart_payment")
STATE = Path(e2e.OUT_DIR) / "d128-cost-products.json"
USER_BASE = 500_000          # 다른 시나리오의 사용자와 겹치지 않게 둔다
ORDER_RESULT_GROUP = "order-svc-stock-result-group"


def emit(key, value):
    print("%s\t%s" % (key, value), flush=True)


def seed(count, stock):
    ids = [e2e.create_product("d128cost", 10_000, stock) for _ in range(count)]
    for product_id in ids:
        e2e.wait_price_cached(product_id)
    STATE.write_text(json.dumps(ids))
    emit("products", len(ids))


def reset():
    # 문장 CPU 시간(SUM_CPU_TIME)은 이 consumer 가 켜져야 모인다. 기본값은 꺼짐이라 켜지 않으면 0 으로 남는다.
    e2e.root_query("UPDATE performance_schema.setup_consumers SET ENABLED = 'YES' WHERE NAME = 'events_statements_cpu'")
    for table in ("events_statements_summary_by_user_by_event_name", "events_statements_summary_by_digest"):
        e2e.root_query("TRUNCATE TABLE performance_schema.%s" % table)
    emit("reset", int(time.time()))


def order_results():
    """order 의 예약 결과 소비 흔적. 주문 표에는 남지 않아 멱등 기록을 센다."""
    return e2e.query("order", "SELECT COUNT(*) AS n FROM processed_events WHERE consumer_group = %s",
                     (ORDER_RESULT_GROUP,))[0]["n"]


def counts(first_user, n, results_before):
    users = (first_user, first_user + n - 1)
    orders = e2e.query("order", "SELECT id FROM orders WHERE user_id BETWEEN %s AND %s", users)
    ids = tuple(row["id"] for row in orders) or (0,)
    reserved = e2e.query("product", "SELECT COUNT(*) AS n FROM stock_reservations WHERE order_id IN %s", (ids,))
    payments = e2e.query("payment", "SELECT COUNT(*) AS n FROM payments WHERE order_id IN %s", (ids,))
    # 예약 결과 소비의 흔적: Payment 가 먼저 있으면 결제 준비 표시, 결과가 먼저 오면 선도착 marker 다.
    ready = e2e.query("payment", "SELECT COUNT(*) AS n FROM payments WHERE order_id IN %s AND ready_for_payment", (ids,))
    pending = sum(e2e.query(s, "SELECT COUNT(*) AS n FROM outbox_events WHERE status = 'PENDING'")[0]["n"]
                  for s in ("order", "product"))
    return {"orders": len(orders), "reserved": reserved[0]["n"], "payments": payments[0]["n"],
            "order_results": order_results() - results_before,
            "payment_ready": ready[0]["n"], "outbox_pending": pending}


def load(n, concurrency):
    products = json.loads(STATE.read_text())
    first_user = USER_BASE + int(time.time()) % 100_000 * 10
    emit("first_user", first_user)
    results_before = order_results()

    def one(i):
        e2e.place_order("d128cost", first_user + i, products[i % len(products)], 1)

    emit("load_start", time.time())
    with ThreadPoolExecutor(concurrency) as pool:
        list(pool.map(one, range(n)))
    emit("load_end", time.time())

    deadline = time.time() + 600
    while True:
        c = counts(first_user, n, results_before)
        done = (c["orders"] == n and c["reserved"] == n and c["payments"] == n and c["order_results"] == n
                and c["payment_ready"] == n and c["outbox_pending"] == 0)
        if done or time.time() > deadline:
            break
        time.sleep(1)
    emit("saga_done", time.time())
    for key, value in c.items():
        emit(key, value)
    if not done:
        print("사가가 600초 안에 끝나지 않았다: %s" % c, file=sys.stderr)
        return 1
    return 0


def dump(out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    by_user = e2e.root_query(
        "SELECT USER, EVENT_NAME, COUNT_STAR, SUM_TIMER_WAIT, SUM_CPU_TIME, SUM_LOCK_TIME, SUM_ROWS_EXAMINED "
        "FROM performance_schema.events_statements_summary_by_user_by_event_name "
        "WHERE USER IN %s AND COUNT_STAR > 0 ORDER BY USER, SUM_TIMER_WAIT DESC", (USERS,))
    by_digest = e2e.root_query(
        "SELECT SCHEMA_NAME, COUNT_STAR, SUM_TIMER_WAIT, SUM_CPU_TIME, SUM_LOCK_TIME, SUM_ROWS_EXAMINED, "
        "SUM_ROWS_SENT, LEFT(DIGEST_TEXT, 300) AS DIGEST_TEXT "
        "FROM performance_schema.events_statements_summary_by_digest "
        "WHERE SCHEMA_NAME IN ('peekcart_order', 'peekcart_product', 'peekcart_payment') "
        "ORDER BY SUM_CPU_TIME DESC")
    for name, rows in (("by-user", by_user), ("by-digest", by_digest)):
        if not rows:
            print("%s 표가 비었다" % name, file=sys.stderr)
            return 1
        header = list(rows[0])
        lines = ["\t".join(header)] + ["\t".join(str(r[h]).replace("\t", " ").replace("\n", " ") for h in header)
                                       for r in rows]
        (out / ("%s.tsv" % name)).write_text("\n".join(lines) + "\n")
        emit(name, len(rows))
    return 0


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "seed":
        seed(int(argv[2]), int(argv[3]))
        return 0
    if cmd == "reset":
        reset()
        return 0
    if cmd == "load":
        return load(int(argv[2]), int(argv[3]))
    if cmd == "dump":
        return dump(argv[2])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
