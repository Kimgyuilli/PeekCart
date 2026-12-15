#!/usr/bin/env python3
"""D-129 결제 부하 run 의 불변식 대조 (docs/plans/D-129.md §4.4 · §4.5).

입력은 러너(d129-run.sh)가 같은 접두사 P 로 남긴 파일이다.

  P-ledger.json        PG stub 호출 기록 (GET /__ledger 응답 그대로)
  P-orders.tsv         order_id status                         (peekcart_order.orders, id 를 order_id 로)
  P-compensations.tsv  order_id reason status                  (peekcart_order.order_compensations)
  P-payments.tsv       order_id status                         (peekcart_payment.payments)
  P-approvals.tsv      order_id payment_key status generation failure_code requested_at resolved_at
  P-refunds.tsv        order_id status                         (peekcart_payment.payment_refunds)
  P-reservations.tsv   order_id status                         (peekcart_product.stock_reservations)
  P-stock-verify.txt   loadtest/sql/d002bc-verify.sql 출력(머리줄 포함 batch 모드)
  P-meta.json          {"stub_restart_count", "pod_kill", "k6_end_epoch", "backlog_zero_epoch"}
  P-prom-backlog.json  query_range: max by (status)(payment_approval_backlog{application="payment-service"})   (선택)
  P-prom-oldest.json   query_range: max by (status)(payment_approval_oldest_age_seconds{...})                  (선택)

TSV 는 머리줄이 있고 NULL 은 mysql batch 모드처럼 문자열 NULL 이다.

판정
  I1 주문당 stub 승인 호출 1회 이하
  I2 고아 과금 0 — stub 이 과금으로 남긴 승인마다 로컬 결제 APPROVED 이거나 환불 SUCCEEDED + stub 취소 호출
  I3 상태 일치 — 원장이 모두 종결된 주문의 상태 묶음이 아래 FINAL_STATES 중 script 가 허용하는 것과 같다. 재고 불변식 포함
  I4 미확정 0 — 승인 · 환불 원장이 종결되지 않은 주문이 없다
무효(run 을 버린다): stub 기록 0건, stub 재시작, stub 을 거치지 않은 확정, 이 run 이 만들지 않은 승인 호출

exit: 0 통과 · 1 불변식 위반 · 2 무효 · 3 입력 오류
"""
import argparse
import csv
import json
import math
import re
import sys
from datetime import datetime
from pathlib import Path

# 최종 상태 묶음. 근거(코드 경로)는 각 항목 주석에 둔다. 키 순서는 TUPLE_FIELDS 와 같다.
TUPLE_FIELDS = ("order", "payment", "approval", "refund", "reservation", "compensation")
FINAL_STATES = {
    # 첫 호출 또는 조회 확정으로 과금 성립.
    # PaymentApprovalService.succeed · OrderEventConsumer.handlePaymentCompleted · StockReservationService.confirm
    "CHARGED": ("PAYMENT_COMPLETED", "APPROVED", "SUCCEEDED", None, "CONFIRMED", None),
    # 4xx 확정 거절 또는 조회 ABORTED/EXPIRED.
    # PaymentApprovalService.fail · OrderEventConsumer.handlePaymentFailed(order.cancel) · StockReservationService.releaseAfterPaymentFailed
    "DECLINED": ("CANCELLED", "FAILED", "FAILED", None, "RELEASED", None),
    # 로컬 취소 뒤 PG 성공(고아 과금) → 환불. payments 는 CANCELLED 로 남는다.
    # PaymentApprovalService.routeOrphanedCharge · PaymentRefundService(markRefunded 는 APPROVED 일 때만)
    "ORPHAN_REFUNDED": ("CANCELLED", "CANCELLED", "SUCCEEDED", "SUCCEEDED", "RELEASED", None),
    # 승인 확정이 order.cancelled 소비보다 먼저 커밋된 경합 변형 → 보상 원장 경유 환불.
    # OrderEventConsumer.handlePaymentCompleted(CANCELLED 주문) · PaymentRefundService
    "COMPENSATED_REFUNDED": ("CANCELLED", "REFUNDED", "SUCCEEDED", "SUCCEEDED", "RELEASED", "PAID_BUT_CANCELLED:RESOLVED"),
    # dispatch claim 전에 주문 취소 → PG 호출 없이 실패. PaymentApprovalService.claimForDispatch(APPROVAL_NOT_DISPATCHABLE)
    "CANCELLED_BEFORE_DISPATCH": ("CANCELLED", "CANCELLED", "FAILED", None, "RELEASED", None),
}
CHARGED_SCRIPTS = {"ok", "cslow", "chang", "cpend-charged"}
UNCHARGED_SCRIPTS = {"cfail", "cpend-void"}
ALLOWED = {
    **{s: {"CHARGED", "ORPHAN_REFUNDED", "COMPENSATED_REFUNDED", "CANCELLED_BEFORE_DISPATCH"} for s in CHARGED_SCRIPTS},
    **{s: {"DECLINED", "CANCELLED_BEFORE_DISPATCH"} for s in UNCHARGED_SCRIPTS},
}
APPROVAL_OPEN = {"WAITING_STOCK", "READY", "CLAIMED", "UNRESOLVED", "RECOVERY_PENDING"}
REFUND_OPEN = {"REQUESTED", "CLAIMED", "UNRESOLVED"}
CONFIRM_PATH = "/v1/payments/confirm"
KEY_RE = re.compile(r"^e2e-(%s)-(\d+)$" % "|".join(sorted(CHARGED_SCRIPTS | UNCHARGED_SCRIPTS, key=len, reverse=True)))


class InputError(Exception):
    pass


def read_tsv(path, required):
    if not path.exists():
        raise InputError("없음: %s" % path)
    with path.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        header = reader.fieldnames or []
        rows = list(reader)
    missing = [c for c in required if c not in header]
    if missing:
        raise InputError("%s 에 열이 없다: %s" % (path.name, ", ".join(missing)))
    return [{k: (None if v == "NULL" else v) for k, v in r.items()} for r in rows]


def by_order(rows, value):
    out = {}
    for r in rows:
        oid = int(r["order_id"])
        if oid in out:
            raise InputError("order_id %d 가 두 번 나온다 — UNIQUE 위반이거나 덤프 오류" % oid)
        out[oid] = value(r)
    return out


def parse_key(payment_key):
    m = KEY_RE.match(payment_key or "")
    return (m.group(1), int(m.group(2))) if m else (None, None)


def parse_stock(path):
    """d002bc-verify.sql 출력에서 음수 재고 행 수와 불일치 품목 수를 읽는다.

    batch 모드는 빈 결과 집합을 아무것도 찍지 않는다. 불일치 결과 집합은 마지막이라, 머리줄이 없으면 0건이다.
    """
    lines = path.read_text(encoding="utf-8").splitlines()
    try:
        negative = int(lines[lines.index("negative_stock_rows") + 1])
    except (ValueError, IndexError):
        raise InputError("%s 에서 negative_stock_rows 를 읽지 못했다" % path.name)
    mismatched = 0
    for i, line in enumerate(lines):
        if line.startswith("product_id\tfinal_stock"):
            mismatched = len([l for l in lines[i + 1:] if l.strip()])
    return negative, mismatched


def prom_max(path, status):
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    values = [float(v) for series in data.get("data", {}).get("result", [])
              if series.get("metric", {}).get("status") == status
              for _, v in series.get("values", [])]
    return max(values) if values else None


def percentile(sorted_values, q):
    if not sorted_values:
        return None
    return sorted_values[max(0, math.ceil(q * len(sorted_values)) - 1)]


def verify(prefix):
    p = lambda name: Path("%s-%s" % (prefix, name))
    try:
        ledger = json.loads(p("ledger.json").read_text(encoding="utf-8"))["calls"]
        meta = json.loads(p("meta.json").read_text(encoding="utf-8"))
    except (OSError, KeyError, ValueError) as e:
        raise InputError("ledger/meta 를 읽지 못했다: %s" % e)
    orders = by_order(read_tsv(p("orders.tsv"), ["order_id", "status"]), lambda r: r["status"])
    payments = by_order(read_tsv(p("payments.tsv"), ["order_id", "status"]), lambda r: r["status"])
    approvals = by_order(read_tsv(p("approvals.tsv"), ["order_id", "payment_key", "status", "generation",
                                                       "failure_code", "requested_at", "resolved_at"]), dict)
    refunds = by_order(read_tsv(p("refunds.tsv"), ["order_id", "status"]), lambda r: r["status"])
    reservations = by_order(read_tsv(p("reservations.tsv"), ["order_id", "status"]), lambda r: r["status"])
    compensations = {}
    for r in read_tsv(p("compensations.tsv"), ["order_id", "reason", "status"]):
        compensations.setdefault(int(r["order_id"]), []).append("%s:%s" % (r["reason"], r["status"]))
    negative_stock, mismatched_stock = parse_stock(p("stock-verify.txt"))

    invalid, violations = [], {"I1": [], "I2": [], "I3": [], "I4": []}
    confirms, cancels = {}, {}
    for call in ledger:
        key = call.get("paymentKey")
        if call.get("method") == "POST" and call.get("path") == CONFIRM_PATH:
            confirms[key] = confirms.get(key, 0) + 1
        elif call.get("method") == "POST" and str(call.get("path", "")).endswith("/cancel"):
            cancels[key] = cancels.get(key, 0) + 1

    # --- 무효 ---------------------------------------------------------------------------------------------
    if not confirms:
        invalid.append("stub 승인 호출 기록 0건 — stub 을 거치지 않았거나 기록이 비었다")
    if int(meta.get("stub_restart_count", 0)) > 0:
        invalid.append("stub 재시작 %s회 — 메모리 기록이 사라졌다" % meta["stub_restart_count"])
    approval_keys = {a["payment_key"]: oid for oid, a in approvals.items()}
    foreign = sorted(k for k in confirms if k not in approval_keys)
    if foreign:
        invalid.append("승인 원장에 없는 키의 stub 승인 호출 %d건 (예: %s) — 이전 run 기록이 섞였다" % (len(foreign), foreign[0]))
    pre_call_stops = []   # PG 호출 전 중단(D-084): claim 은 커밋됐는데 stub 호출이 없다
    for oid, a in approvals.items():
        called = confirms.get(a["payment_key"], 0) > 0
        if int(a["generation"]) >= 1 and not called:
            if a["status"] in ("UNRESOLVED", "RECOVERY_PENDING", "CLAIMED"):
                pre_call_stops.append(oid)
            else:
                invalid.append("주문 %d: claim 된 승인이 stub 호출 없이 %s 로 닫혔다 — stub 을 거치지 않은 확정" % (oid, a["status"]))

    # --- I1 ------------------------------------------------------------------------------------------------
    for key, n in sorted(confirms.items()):
        if n > 1:
            violations["I1"].append("%s 승인 호출 %d회" % (key, n))

    # --- I2 ------------------------------------------------------------------------------------------------
    for key in sorted(confirms):
        script, oid = parse_key(key)
        if script in CHARGED_SCRIPTS:
            refunded = refunds.get(oid) == "SUCCEEDED" and cancels.get(key, 0) > 0
            if payments.get(oid) != "APPROVED" and not refunded:
                violations["I2"].append("주문 %s(%s): PG 과금인데 결제 %s, 환불 %s, stub 취소 %d회"
                                        % (oid, script, payments.get(oid), refunds.get(oid), cancels.get(key, 0)))
        elif script in UNCHARGED_SCRIPTS and cancels.get(key, 0) > 0:
            violations["I2"].append("주문 %s(%s): 과금되지 않은 결제에 stub 취소 호출" % (oid, script))

    # --- I3 · I4 --------------------------------------------------------------------------------------------
    classes = {}
    for oid, a in sorted(approvals.items()):
        script, key_oid = parse_key(a["payment_key"])
        if script is None or key_oid != oid:
            violations["I3"].append("주문 %d: paymentKey %s 가 이 run 의 규칙(e2e-<script>-<주문 id>)과 다르다" % (oid, a["payment_key"]))
            continue
        if a["status"] in APPROVAL_OPEN or refunds.get(oid) in REFUND_OPEN:
            label = "D-084(PG 호출 전 중단)" if oid in pre_call_stops else "미확정"
            violations["I4"].append("주문 %d(%s): %s 승인 %s · 환불 %s" % (oid, script, label, a["status"], refunds.get(oid)))
            continue
        comp = compensations.get(oid)
        actual = (orders.get(oid), payments.get(oid), a["status"], refunds.get(oid), reservations.get(oid),
                  ",".join(sorted(comp)) if comp else None)
        matched = [name for name in sorted(ALLOWED[script]) if FINAL_STATES[name] == actual]
        if not matched:
            violations["I3"].append("주문 %d(%s): %s" % (oid, script, dict(zip(TUPLE_FIELDS, actual))))
        else:
            classes[matched[0]] = classes.get(matched[0], 0) + 1
    if negative_stock:
        violations["I3"].append("음수 재고 %d행" % negative_stock)
    if mismatched_stock:
        violations["I3"].append("재고 불변식 불일치 품목 %d개 (d002bc-verify.sql)" % mismatched_stock)

    # --- 비교 지표 ------------------------------------------------------------------------------------------
    latencies = sorted(
        (datetime.fromisoformat(a["resolved_at"]) - datetime.fromisoformat(a["requested_at"])).total_seconds()
        for a in approvals.values() if a["status"] in ("SUCCEEDED", "FAILED") and a["resolved_at"])
    k6_end, zero = meta.get("k6_end_epoch"), meta.get("backlog_zero_epoch")
    metrics = {
        "C1_ready_backlog_max": prom_max(p("prom-backlog.json"), "ready"),
        "C2_ready_oldest_age_max_s": prom_max(p("prom-oldest.json"), "ready"),
        "C3_approval_latency_p50_s": percentile(latencies, 0.50),
        "C3_approval_latency_p99_s": percentile(latencies, 0.99),
        "C4_drain_after_k6_s": (zero - k6_end) if (k6_end is not None and zero is not None) else None,
    }
    orders_without_approval = sorted(set(orders) - set(approvals))
    return {
        "invalid": invalid,
        "violations": violations,
        "classes": classes,
        "pre_call_stops": len(pre_call_stops),
        "approvals": len(approvals),
        "orders_without_approval": len(orders_without_approval),
        "confirm_calls": sum(confirms.values()),
        "metrics": metrics,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--prefix", required=True, help="러너 산출 접두사 P (P-ledger.json 등)")
    args = ap.parse_args(argv)
    try:
        result = verify(args.prefix)
    except InputError as e:
        print("입력 오류: %s" % e, file=sys.stderr)
        return 3
    Path("%s-verify.json" % args.prefix).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    failed = [k for k, v in result["violations"].items() if v]
    verdict = "무효" if result["invalid"] else ("위반 " + ",".join(failed) if failed else "통과")
    print("판정: %s · 승인 %d건 · stub 승인 호출 %d회 · 분류 %s · PG 호출 전 중단 %d건 · 승인 없는 주문 %d건"
          % (verdict, result["approvals"], result["confirm_calls"], result["classes"], result["pre_call_stops"],
             result["orders_without_approval"]))
    for reason in result["invalid"]:
        print("  무효: %s" % reason)
    for name, items in result["violations"].items():
        for item in items[:20]:
            print("  %s: %s" % (name, item))
        if len(items) > 20:
            print("  %s: ... 외 %d건" % (name, len(items) - 20))
    print("지표: %s" % json.dumps(result["metrics"], ensure_ascii=False))
    return 2 if result["invalid"] else (1 if failed else 0)


if __name__ == "__main__":
    sys.exit(main())
