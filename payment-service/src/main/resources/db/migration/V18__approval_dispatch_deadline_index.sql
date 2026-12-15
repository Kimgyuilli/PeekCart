-- ADR-0050: 승인 dispatch 작업자가 기한 지난 WAITING_STOCK 을 (status, dispatch_deadline) 범위로 찾는다.
-- (status, requested_at) 로 찾으면 아직 기한이 남은 대기 행까지 매 조회마다 훑는다.
CREATE INDEX idx_payment_approvals_status_deadline ON payment_approvals (status, dispatch_deadline);
