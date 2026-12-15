#!/usr/bin/env python3
"""PG stub self-test (계획 P2 · §5).

stub 이 조용히 썩는 것을 막는다 — 특히 `GET /payments/{key}` 가 빠지면
`ALREADY_CANCELED` 분기와 reconciliation 이 도달 불가가 되는데, E2E 만으로는
그것이 "시나리오 미도달" 로 보일 뿐 원인을 짚어주지 않는다.
"""
import json
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import stub

FAILURES = []


CHECKS = 0


def check(name, cond, detail=""):
    global CHECKS
    CHECKS += 1
    if cond:
        print("  ok   %s" % name)
    else:
        print("  FAIL %s %s" % (name, detail))
        FAILURES.append(name)


def call(base, method, path, headers=None, body=None, timeout=5):
    req = urllib.request.Request(base + path, method=method, headers=headers or {})
    if method == "POST":
        req.data = json.dumps(body or {}).encode("utf-8")
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def identity_of(body):
    return {k: body.get(k) for k in ("paymentKey", "orderId", "totalAmount")}


def check_fault_injection_scripts(base):
    """D-129 승인 장애 주입 script. 승인 응답과 조회가 서로 다른 진실을 말해야 의미가 있다.

    조회 판정은 상태만 보지 않고 식별자 3개까지 본다. 승인 기록이 없을 때 조회는 식별자 없는 DONE 으로
    떨어지므로(아래 '나머지 script' 분기), 상태만 보면 기록 누락을 놓친다.
    """
    def confirm(key, order_id, timeout=5):
        return call(base, "POST", "/v1/payments/confirm",
                    body={"paymentKey": key, "orderId": order_id, "amount": 20000}, timeout=timeout)

    def lookup(key, order_id, status):
        code, body = call(base, "GET", "/v1/payments/" + key)
        expected = {"paymentKey": key, "orderId": order_id, "totalAmount": 20000}
        return code == 200 and body.get("status") == status and identity_of(body) == expected, (code, body)

    status, body = confirm("e2e-cpend-charged-1", "pc_cpend_c1")
    check("cpend-charged confirm → 500 (결과 불명)", status == 500 and body["code"] == "STUB_RESULT_UNKNOWN",
          "got %s %s" % (status, body))
    ok, got = lookup("e2e-cpend-charged-1", "pc_cpend_c1", "DONE")
    check("cpend-charged 조회 → DONE (과금됨)", ok, str(got))

    status, body = confirm("e2e-cpend-void-1", "pc_cpend_v1")
    check("cpend-void confirm → 500 (결과 불명)", status == 500 and body["code"] == "STUB_RESULT_UNKNOWN",
          "got %s %s" % (status, body))
    ok, got = lookup("e2e-cpend-void-1", "pc_cpend_v1", "ABORTED")
    check("cpend-void 조회 → ABORTED (과금 안 됨)", ok, str(got))
    status, body = call(base, "POST", "/v1/payments/e2e-cpend-void-1/cancel")
    check("cpend-void 취소 → 400 (과금되지 않은 결제)",
          status == 400 and body["code"] == "NOT_CANCELABLE_PAYMENT", "got %s %s" % (status, body))

    saved = stub.SLOW_SLEEP, stub.HANG_SLEEP
    stub.SLOW_SLEEP, stub.HANG_SLEEP = 0.3, 1.5
    try:
        started = time.monotonic()
        status, body = confirm("e2e-cslow-1", "pc_cslow_1")
        elapsed = time.monotonic() - started
        check("cslow confirm → SLOW_SLEEP 뒤 200 DONE",
              status == 200 and body["status"] == "DONE" and elapsed >= 0.3, "got %s %s %.2fs" % (status, body, elapsed))

        timed_out = False
        try:
            confirm("e2e-chang-1", "pc_chang_1", timeout=0.3)
        except (TimeoutError, socket.timeout, urllib.error.URLError):
            timed_out = True
        check("chang confirm → 클라이언트 타임아웃", timed_out)
        # stub 은 아직 sleep 중이다. 승인 기록이 sleep 전에 저장됐어야 조회가 식별자 있는 DONE 을 본다.
        ok, got = lookup("e2e-chang-1", "pc_chang_1", "DONE")
        check("chang 조회 → 응답 전에도 DONE (타임아웃인데 과금됨)", ok, str(got))
    finally:
        stub.SLOW_SLEEP, stub.HANG_SLEEP = saved

    for key in ("e2e-cpend-charged-1", "e2e-cslow-1", "e2e-chang-1"):
        status, body = call(base, "POST", "/v1/payments/%s/cancel" % key)
        canceled = sum(c["cancelAmount"] for c in body.get("cancels", []))
        check("%s 취소 → 200 전액 취소 (고아 과금 환불 경로)" % key,
              status == 200 and body.get("status") == "CANCELED" and canceled == 20000, "got %s %s" % (status, body))


def main():
    server = ThreadingHTTPServer(("127.0.0.1", 0), stub.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % server.server_address[1]

    print("PG stub self-test @ %s" % base)

    status, body = call(base, "POST", "/v1/payments/confirm", body={"paymentKey": "e2e-ok-9", "orderId": "pc_test_9", "amount": 20000})
    check("confirm ok script → 200 + approvedAt/method",
          status == 200 and body["method"] and body["approvedAt"]
          and body["orderId"] == "pc_test_9" and body["totalAmount"] == 20000, "got %s %s" % (status, body))

    status, body = call(base, "POST", "/v1/payments/confirm", body={"paymentKey": "e2e-cfail-9", "orderId": "pc_test_9", "amount": 20000})
    check("confirm cfail script → 400 (시나리오 A 의 실패 지점)",
          status == 400 and body["code"] == "REJECT_CARD_COMPANY", "got %s %s" % (status, body))

    status, body = call(base, "POST", "/v1/payments/confirm", body={"paymentKey": "typo-key", "orderId": "pc_test_9", "amount": 20000})
    check("미등록 키 confirm → 500 STUB_UNSCRIPTED_KEY — 조용한 성공 차단",
          status == 500 and body["code"] == "STUB_UNSCRIPTED_KEY", "got %s %s" % (status, body))

    status, body = call(base, "POST", "/v1/payments/typo-key/cancel")
    check("미등록 키 cancel → 500 STUB_UNSCRIPTED_KEY",
          status == 500 and body["code"] == "STUB_UNSCRIPTED_KEY", "got %s %s" % (status, body))

    status, body = call(base, "GET", "/v1/payments/typo-key")
    check("미등록 키 조회 → 500 STUB_UNSCRIPTED_KEY",
          status == 500 and body["code"] == "STUB_UNSCRIPTED_KEY", "got %s %s" % (status, body))

    status, _ = call(base, "POST", "/v1/payments/e2e-ok-1/cancel", {"Idempotency-Key": "refund-1"})
    check("ok script → 200", status == 200, "got %s" % status)

    status, body = call(base, "POST", "/v1/payments/e2e-4xx-1/cancel")
    check("4xx script → 400 + code", status == 400 and body["code"] == "NOT_CANCELABLE_AMOUNT",
          "got %s %s" % (status, body))

    status, _ = call(base, "POST", "/v1/payments/e2e-transient-1/cancel")
    check("transient script → 500", status == 500, "got %s" % status)

    for name in ("full", "part", "fail"):
        status, body = call(base, "POST", "/v1/payments/e2e-already-%s-1/cancel" % name)
        check("already-%s script → 400 ALREADY_CANCELED_PAYMENT" % name,
              status == 400 and body["code"] == "ALREADY_CANCELED_PAYMENT", "got %s %s" % (status, body))

    status, body = call(base, "GET", "/v1/payments/e2e-already-full-1")
    total = sum(c["cancelAmount"] for c in body.get("cancels", []))
    check("already-full 조회 → 전액 취소", status == 200 and total == stub.AMOUNT,
          "got %s total=%s" % (status, total))

    status, body = call(base, "GET", "/v1/payments/e2e-already-part-1")
    total = sum(c["cancelAmount"] for c in body.get("cancels", []))
    check("already-part 조회 → 금액 부족(전액 아님)", status == 200 and 0 < total < stub.AMOUNT,
          "got %s total=%s" % (status, total))

    status, _ = call(base, "GET", "/v1/payments/e2e-already-fail-1")
    check("already-fail 조회 → 500", status == 500, "got %s" % status)

    # 승인 결과의 identity는 최초 confirm에서만 얻는다. 조회/재시도가 덮어쓰지 않는다.
    status, body = call(base, "GET", "/v1/payments/e2e-ok-9")
    original = {"paymentKey": "e2e-ok-9", "orderId": "pc_test_9", "totalAmount": 20000}
    check("confirmed identity persisted in query", status == 200 and all(body.get(k) == v for k, v in original.items()))
    for field, value in (("orderId", "pc_other_9"), ("amount", 19999)):
        changed = {"paymentKey": "e2e-ok-9", "orderId": "pc_test_9", "amount": 20000, field: value}
        status, body = call(base, "POST", "/v1/payments/confirm", body=changed)
        check("repeat cannot overwrite " + field, status == 409 and body["code"] == "STUB_IDENTITY_MISMATCH")
    _, body = call(base, "GET", "/v1/payments/e2e-ok-9")
    check("mismatch preserves original identity", all(body.get(k) == v for k, v in original.items()))
    for invalid in ({"orderId": "1"}, {"orderId": 123456}, {"amount": "20000"}, {"amount": True}, {"amount": -1}):
        request = {"paymentKey": "e2e-ok-invalid", "orderId": "pc_invalid", "amount": 20000, **invalid}
        status, body = call(base, "POST", "/v1/payments/confirm", body=request)
        check("invalid identity rejected " + repr(invalid), status == 400 and body["code"] == "STUB_INVALID_IDENTITY")
    status, body = call(base, "GET", "/v1/payments/e2e-fence-unseen")
    check("unseen approval has no invented identity", status == 404 and body["code"] == "STUB_UNKNOWN_APPROVAL")
    fence = {"paymentKey": "e2e-fence-identity", "orderId": "pc_fence_9", "amount": 20000}
    status, _ = call(base, "POST", "/v1/payments/confirm", body=fence)
    check("fence pending confirm", status == 500)
    for expected in ("READY", "ABORTED"):
        if expected == "ABORTED":
            call(base, "POST", "/__resolve-approval/e2e-fence-identity")
        status, body = call(base, "GET", "/v1/payments/e2e-fence-identity")
        check("fence identity retained " + expected, status == 200 and body.get("status") == expected
              and body.get("paymentKey") == fence["paymentKey"] and body.get("orderId") == fence["orderId"]
              and body.get("totalAmount") == fence["amount"])

    check_fault_injection_scripts(base)

    # 원장: paymentKey 별 script 이므로 서로 다른 키의 호출이 섞이지 않는다
    _, ledger = call(base, "GET", "/__ledger")
    calls = ledger["calls"]
    ok_calls = [c for c in calls if c["paymentKey"] == "e2e-ok-1"]
    check("원장이 Idempotency-Key 를 기록한다",
          len(ok_calls) == 1 and ok_calls[0]["idempotencyKey"] == "refund-1", str(ok_calls))

    already_full = [(c["method"]) for c in calls if c["paymentKey"] == "e2e-already-full-1"]
    check("already-full ledger 순서 = POST → GET", already_full == ["POST", "GET"], str(already_full))

    check("원장이 순번을 매긴다", [c["seq"] for c in calls] == list(range(1, len(calls) + 1)))

    status, _ = call(base, "DELETE", "/__ledger")
    _, ledger = call(base, "GET", "/__ledger")
    check("원장 초기화", status == 200 and ledger["calls"] == [])

    status, _ = call(base, "GET", "/v1/nope")
    check("모르는 경로는 404 — 조용한 200 금지", status == 404, "got %s" % status)

    server.shutdown()
    if FAILURES:
        print("\n%d 건 실패: %s" % (len(FAILURES), ", ".join(FAILURES)))
        return 1
    print("\nself-test 통과 (%d 검사)" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())
