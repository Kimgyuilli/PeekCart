-- D-131 재고 소진 run 원자료 (order 스키마). 판정은 loadtest/scripts/d131-stockout.py 가 낸다.
--
-- 주문마다 상태와 예약 확정 여부를 남긴다. order 는 취소 사유를 DB 에 남기지 않으므로 재고 부족 거절인지는 product 원장과
-- 주문 단위로 이어서 가른다(docs/plans/D-131.md §3.2). orders.id 가 product 원장의 order_id 다.
--
-- 적용(-N -B, 첫 열이 행 종류):
--   kubectl -n peekcart exec -i deploy/mysql -- mysql -N -B -upeekcart_order -ppeekcart_order peekcart_order < d131-stockout-order.sql
--
--   ord  <order_id> <status> <예약 확정 1|0>
--   dlq  <origin_topic> <건수>

SELECT 'ord', id, status, reservation_confirmed_at IS NOT NULL FROM orders ORDER BY id;

SELECT 'dlq', origin_topic, COUNT(*) FROM dead_letter_records GROUP BY origin_topic ORDER BY origin_topic;
