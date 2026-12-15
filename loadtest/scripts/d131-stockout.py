#!/usr/bin/env python3
"""D-131 재고 소진 run 판정 (docs/plans/D-131.md §3.2).

    python3 -B loadtest/scripts/d131-stockout.py <run 접두사>

<접두사>-stockout-product.tsv(d131-stockout-product.sql)와 <접두사>-stockout-order.tsv(d131-stockout-order.sql)를 읽는다.
주문마다 product 원장 상태와 order 상태를 이어 분류한다. 합계로 보면 수집 중에 order 타임아웃 취소가 끼어 숫자가 흔들린다.

exit: 0 위반 없음(DLQ 로 설명되는 미결 포함), 1 위반, 2 무효 또는 입력 형식 오류.
"""
import collections
import sys

SOLD = {"RESERVED", "APPROVAL_HELD", "CONFIRMED"}

# product 상태
P_SOLD, P_RELEASED, P_OUT, P_EMPTY, P_UNPROCESSED = "판매", "반환", "재고 부족", "품목 없음", "미처리"
# order 상태
O_CONFIRMED, O_UNCONFIRMED, O_CANCELLED = "PENDING 확정", "PENDING 미확정", "CANCELLED"

# 정상 짝. 미처리는 order.created 가 DLQ 로 가 예약 원장이 없는 주문이다. 5분 뒤 order 타임아웃이 취소할 수 있다.
NORMAL = {(P_SOLD, O_CONFIRMED), (P_RELEASED, O_CANCELLED), (P_OUT, O_CANCELLED),
          (P_UNPROCESSED, O_UNCONFIRMED), (P_UNPROCESSED, O_CANCELLED)}
# order 가 예약 결과(stock.reservation.result)를 DLQ 로 보낸 주문. 확정도 취소도 못 하고 PENDING 미확정으로 남고, 5분 뒤 타임아웃
# 취소가 나면 판매 주문은 반환이 도착하기 전까지 판매 × CANCELLED 로 보인다.
RESULT_DLQ = {(P_SOLD, O_UNCONFIRMED), (P_SOLD, O_CANCELLED), (P_OUT, O_UNCONFIRMED)}


class InputError(Exception):
    pass


def rows(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return [line.rstrip("\n").split("\t") for line in handle if line.strip()]
    except OSError as error:
        raise InputError(f"읽지 못함: {path} ({error})")


def number(value, what):
    try:
        return int(value)
    except ValueError:
        raise InputError(f"{what} 가 숫자가 아님: {value!r}")


def load_product(path):
    data = {"initial": None, "products": None, "negative": None, "inv": {}, "res": {}, "dlq": {}}
    for row in rows(path):
        kind = row[0]
        if kind == "initial" and len(row) == 2:
            data["initial"] = number(row[1], "초기 재고")
        elif kind == "inv_summary" and len(row) == 3:
            data["products"], data["negative"] = number(row[1], "상품 수"), number(row[2], "음수 재고 행 수")
        elif kind == "inv" and len(row) == 3:
            data["inv"][number(row[1], "product_id")] = number(row[2], "재고")
        elif kind == "res" and len(row) == 5:
            order, status = number(row[1], "order_id"), row[2]
            entry = data["res"].setdefault(order, {"status": status, "items": []})
            if entry["status"] != status:
                raise InputError(f"주문 {order} 의 원장 상태가 둘이다: {entry['status']} · {status}")
            if row[3] != "NULL":
                entry["items"].append((number(row[3], "product_id"), number(row[4], "수량")))
        elif kind == "dlq" and len(row) == 3:
            data["dlq"][row[1]] = number(row[2], "DLQ 건수")
        else:
            raise InputError(f"product 원자료 형식 오류: {row}")
    if data["initial"] is None or data["products"] is None:
        raise InputError("product 원자료에 initial · inv_summary 가 없다")
    return data


def load_order(path):
    data = {"orders": {}, "dlq": {}}
    for row in rows(path):
        kind = row[0]
        if kind == "ord" and len(row) == 4:
            data["orders"][number(row[1], "order_id")] = (row[2], row[3] == "1")
        elif kind == "dlq" and len(row) == 3:
            data["dlq"][row[1]] = number(row[2], "DLQ 건수")
        else:
            raise InputError(f"order 원자료 형식 오류: {row}")
    return data


def product_state(entry):
    if entry is None or entry["status"] == "CANCEL_REQUESTED":
        return P_UNPROCESSED
    status = entry["status"]
    if status in SOLD:
        return P_SOLD
    if status == "RELEASED":
        return P_RELEASED
    if status == "FAILED":
        return P_OUT if entry["items"] else P_EMPTY
    return f"그 밖({status})"


def order_state(status, confirmed):
    if status == "PENDING":
        return O_CONFIRMED if confirmed else O_UNCONFIRMED
    if status == "CANCELLED":
        return O_CANCELLED
    return f"그 밖({status})"


def judge(product, order):
    """(출력 줄 목록, exit 코드)."""
    initial, orders = product["initial"], order["orders"]
    pairs = collections.Counter()
    sold_qty = collections.Counter()      # 판매 + 반환, 상품별
    holding_qty = collections.Counter()   # 판매(재고를 쥐고 있는 원장), 상품별
    for order_id, (status, confirmed) in orders.items():
        entry = product["res"].get(order_id)
        p_state = product_state(entry)
        pairs[(p_state, order_state(status, confirmed))] += 1
        if p_state in (P_SOLD, P_RELEASED):
            for product_id, quantity in entry["items"]:
                sold_qty[product_id] += quantity
                if p_state == P_SOLD:
                    holding_qty[product_id] += quantity
    orphans = sorted(set(product["res"]) - set(orders))

    out = [f"초기 재고 {initial}, 주문 {len(orders)}, 상품 {product['products']}"]
    out.append("분류 (product 원장 × order 상태):")
    out += [f"  {p} × {o}\t{n}" for (p, o), n in sorted(pairs.items())]
    if orphans:
        out.append(f"  order 에 없는 원장\t{len(orphans)} (예: {orphans[:5]})")

    invalid = []
    if len(orders) <= initial:
        invalid.append(f"주문 {len(orders)} 이 초기 재고 {initial} 이하라 재고가 바닥나지 않는다")
    if len(sold_qty) > 1:
        invalid.append(f"판매 상품이 {len(sold_qty)}개다(contend 가 아니다): {sorted(sold_qty)}")
    if invalid:
        out += [f"무효: {reason}" for reason in invalid]
        return out, 2

    violations = 0

    def verdict(label, ok, detail):
        nonlocal violations
        violations += 0 if ok else 1
        out.append(f"{label}: {'통과' if ok else '위반'} ({detail})")

    sold = sum(sold_qty.values())
    released = sum(n for (p, _), n in pairs.items() if p == P_RELEASED)
    verdict("K1 판매 수 = 초기 재고", sold == initial, f"판매 {sold}, 그중 반환 원장 {released}건, 초기 재고 {initial}")

    target = next(iter(sold_qty), None)
    drop = initial - product["inv"].get(target, initial) if target is not None else 0
    holding = holding_qty.get(target, 0)
    others = sorted(p for p in product["inv"] if p != target)
    verdict("K2 음수 재고 0", product["negative"] == 0 and drop == holding and not others,
            f"음수 재고 행 {product['negative']}, 판매 상품 재고 감소 {drop} · 판매 원장 수량 {holding}, "
            f"다른 상품 재고 변화 {len(others)}개" + (f" {others[:5]}" if others else ""))

    unprocessed = sum(n for (p, _), n in pairs.items() if p == P_UNPROCESSED)
    created_dlq = product["dlq"].get("order.created", 0)
    result_late = sum(n for pair, n in pairs.items() if pair in RESULT_DLQ)
    result_dlq = order["dlq"].get("stock.reservation.result", 0)
    broken = {pair: n for pair, n in pairs.items() if pair not in NORMAL and pair not in RESULT_DLQ}
    reasons = []
    if broken:
        reasons.append("어긋난 분류 " + ", ".join(f"{p} × {o} {n}" for (p, o), n in sorted(broken.items())))
    if orphans:
        reasons.append(f"order 에 없는 원장 {len(orphans)}")
    if unprocessed != created_dlq:
        reasons.append(f"미처리 {unprocessed} ≠ product DLQ order.created {created_dlq}")
    if result_late > result_dlq:
        reasons.append(f"order 반영 대기 {result_late} > order DLQ stock.reservation.result {result_dlq}")
    rejected = sum(n for (p, _), n in pairs.items() if p == P_OUT)
    if reasons:
        verdict("K3 나머지는 재고 부족 거절", False, "; ".join(reasons))
    elif unprocessed or result_late:
        out.append(f"K3 나머지는 재고 부족 거절: 거절 외 미결 {unprocessed + result_late}건 "
                   f"(재고 부족 거절 {rejected}, order.created DLQ 미처리 {unprocessed}, "
                   f"예약 결과 DLQ 로 order 반영 대기 {result_late})")
    else:
        verdict("K3 나머지는 재고 부족 거절", True, f"재고 부족 거절 {rejected} = 주문 {len(orders)} − 판매 원장 "
                f"{len(orders) - rejected}")

    out.append("판정: " + (f"위반 {violations}건" if violations else "위반 없음"))
    return out, 1 if violations else 0


def main(argv):
    if len(argv) != 2:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    prefix = argv[1]
    try:
        product = load_product(f"{prefix}-stockout-product.tsv")
        order = load_order(f"{prefix}-stockout-order.tsv")
    except InputError as error:
        print(f"D-131 재고 소진 판정 {prefix}\n입력 오류: {error}")
        return 2
    lines, code = judge(product, order)
    print(f"D-131 재고 소진 판정 {prefix}")
    print("\n".join(lines))
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv))
