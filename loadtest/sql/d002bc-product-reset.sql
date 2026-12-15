-- D-002b'/c run 사이 초기화 (product 스키마). 재고를 되돌리고 예약 원장을 비운다.
--
-- 적용: kubectl -n peekcart exec -i deploy/mysql -- \
--         mysql -upeekcart_product -ppeekcart_product peekcart_product < d002bc-product-reset.sql
--
-- products/categories 는 **지우지 않는다** — 지우면 admin API 로 다시 만들어야 하고
-- (d002bc-seed-products.sh), order 의 product_price_cache 가 새 productId 를 모르게 된다.
-- 재고만 초기값으로 되돌린다.
--
-- 초기 재고는 호출자가 같은 세션에서 먼저 `SET @stock = <값>;` 을 보내 정한다. 보내지 않으면 100,000 이다.
-- 재고 소진 run(D-131)은 d078-s3-run.sh 의 STOCK 이 이 변수로 낮춘다. 검증 SQL 의 @initial_stock 에도 같은 값을 넘긴다.

SET @stock = COALESCE(@stock, 100000);

DELETE FROM stock_reservations;
DELETE FROM outbox_events;
DELETE FROM processed_events;
DELETE FROM dead_letter_records;

UPDATE inventories SET stock = @stock, updated_at = NOW(6);

SELECT (SELECT COUNT(*) FROM products)           AS products,
       (SELECT MIN(stock) FROM inventories)      AS min_stock,
       (SELECT COUNT(*) FROM stock_reservations) AS reservations;
