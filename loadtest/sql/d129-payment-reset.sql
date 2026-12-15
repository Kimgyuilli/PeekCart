-- D-129 — run 사이 payment 스키마 초기화 (docs/plans/D-129.md P7). order · product 는 d002bc-reset.sql · d002bc-product-reset.sql.
--
-- 지우는 것: 결제 · 승인 · 환불 원장과 그 marker, 발행 · 소비 · DLQ 기록, 복구 감사, 웹훅 기록.
-- 남기는 것: shedlock(잠금 행), dead_letter_record_ids(DLQ 원장 ID 예약 — 지우면 이미 쓴 번호를 다시 낸다).
--
-- 적용: kubectl -n peekcart exec -i deploy/mysql -- mysql -upeekcart_payment -ppeekcart_payment peekcart_payment < d129-payment-reset.sql
SET FOREIGN_KEY_CHECKS = 0;
DELETE FROM approval_recovery_audit;
DELETE FROM approval_recoveries;
DELETE FROM payment_refunds;
DELETE FROM payment_approvals;
DELETE FROM payment_cancellations;
DELETE FROM payment_reservation_results;
DELETE FROM payments;
DELETE FROM outbox_events;
DELETE FROM processed_events;
DELETE FROM dead_letter_records;
DELETE FROM webhook_logs;
SET FOREIGN_KEY_CHECKS = 1;

SELECT (SELECT COUNT(*) FROM payments)            AS payments,
       (SELECT COUNT(*) FROM payment_approvals)   AS approvals,
       (SELECT COUNT(*) FROM payment_refunds)     AS refunds,
       (SELECT COUNT(*) FROM outbox_events)       AS outbox,
       (SELECT COUNT(*) FROM dead_letter_records) AS dlq;
