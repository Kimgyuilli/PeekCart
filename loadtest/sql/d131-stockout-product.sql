-- D-131 재고 소진 run 원자료 (product 스키마). 판정은 loadtest/scripts/d131-stockout.py 가 낸다.
--
-- 합계가 아니라 주문마다 예약 원장 상태와 품목을 남긴다. 판정이 order 상태와 주문 단위로 이어 분류해야 수집 중에 order
-- 타임아웃 취소가 끼어도 흔들리지 않는다(docs/plans/D-131.md §3.2).
-- 호출자가 같은 세션에서 먼저 `SET @initial_stock = <값>;` 을 보낸다. 보내지 않으면 100,000 이다(d002bc-verify.sql 과 같다).
--
-- 적용(-N -B, 첫 열이 행 종류):
--   kubectl -n peekcart exec -i deploy/mysql -- mysql -N -B -upeekcart_product -ppeekcart_product peekcart_product < d131-stockout-product.sql
--
--   initial      <초기 재고>
--   inv_summary  <상품 수> <음수 재고 행 수>
--   inv          <product_id> <stock>                         재고가 초기값과 다른 상품만
--   res          <order_id> <status> <product_id> <quantity>  품목마다 한 줄. 품목이 없거나(tombstone) 빈 배열이면 NULL 한 줄
--   dlq          <origin_topic> <건수>

SET @initial_stock = COALESCE(@initial_stock, 100000);

SELECT 'initial', @initial_stock;

SELECT 'inv_summary', COUNT(*), COALESCE(SUM(stock < 0), 0) FROM inventories;

SELECT 'inv', product_id, stock FROM inventories WHERE stock <> @initial_stock ORDER BY product_id;

SELECT 'res', r.order_id, r.status, j.product_id, j.quantity
FROM stock_reservations r
LEFT JOIN JSON_TABLE(
    r.items, '$[*]' COLUMNS (
        product_id BIGINT PATH '$.productId',
        quantity   INT    PATH '$.quantity'
    )
) AS j ON TRUE
ORDER BY r.order_id, j.product_id;

SELECT 'dlq', origin_topic, COUNT(*) FROM dead_letter_records GROUP BY origin_topic ORDER BY origin_topic;
