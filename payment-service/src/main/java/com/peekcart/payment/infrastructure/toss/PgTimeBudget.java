package com.peekcart.payment.infrastructure.toss;

import com.peekcart.payment.application.PaymentApprovalProperties;
import com.peekcart.payment.application.RefundProperties;
import org.springframework.stereotype.Component;

import java.time.Duration;

/**
 * PG 호출 시간 예산 (ADR-0018 D3 · ADR-0050). 실행기의 호출 구성대로 최악 시간을 세고, 그보다 짧은 claim lease 와
 * ShedLock 잠금을 부팅 시 거부한다.
 *
 * <ul>
 *   <li>환불 claim lease 가 짧으면 살아있는 claim 이 회수돼 <b>같은 결제에 취소를 두 번 시도</b>한다. lease 는 claim 을 쥐는
 *       가장 긴 경로인 reconcile 1건(조회 → 취소 재시도 → "이미 취소됨" 이면 조회)보다 길어야 한다.</li>
 *   <li>ShedLock 잠금이 1회 실행보다 짧으면 실행이 끝나기 전에 잠금이 풀려 다른 인스턴스가 같은 잡에 들어온다.
 *       환불과 승인의 reconciliation 이 대상이다(dispatch 는 행 claim 작업 큐라 ShedLock 을 쓰지 않는다).</li>
 * </ul>
 *
 * <p>호출 구성이 바뀌면 이 계산도 함께 바꾼다 — {@link RefundExecutor#execute} · {@link RefundExecutor#verifyThenExecute} ·
 * {@link ApprovalExecutor#verify}.
 */
@Component
public class PgTimeBudget {

    private final Duration call;
    private final Duration refundExecute;
    private final Duration refundReconcile;
    private final Duration approvalVerify;

    public PgTimeBudget(TossClientProperties toss, RefundProperties refund, PaymentApprovalProperties approval) {
        call = toss.getTimeout().multipliedBy(2);   // connect + read
        Duration backoffTotal = Duration.ZERO;
        for (int attempt = 1; attempt < refund.getMaxAttempts(); attempt++) {
            backoffTotal = backoffTotal.plus(refund.getRetryBackoff().multipliedBy(1L << (attempt - 1)));
        }
        // 취소 시도 전부 + 백오프 + 마지막 응답이 "이미 취소됨" 이면 조회 1회
        refundExecute = call.multipliedBy(refund.getMaxAttempts()).plus(backoffTotal).plus(call);
        refundReconcile = call.plus(refundExecute);   // 선행 조회 + 실행
        approvalVerify = call;                         // 조회만 한다(재호출 없음, ADR-0023 D5)

        require(refund.getClaimLease().compareTo(refundReconcile) > 0,
                "app.refund.claim-lease(%s) 는 환불 reconcile 1건 최악 %s 보다 길어야 합니다", refund.getClaimLease(), refundReconcile);
        Duration refundRun = refundReconcile.multipliedBy((long) refund.getBatchSize() * refund.getMaxBatchesPerRun());
        require(refund.getLockAtMostFor().compareTo(refundRun) > 0,
                "app.refund.lock-at-most-for(%s) 는 환불 reconciliation 1회 실행 최악 %s 보다 길어야 합니다",
                refund.getLockAtMostFor(), refundRun);
        PaymentApprovalProperties.Approval policy = approval.getApproval();
        Duration approvalRun = approvalVerify.multipliedBy((long) policy.getBatchSize() * policy.getMaxBatchesPerRun());
        require(policy.getLockAtMostFor().compareTo(approvalRun) > 0,
                "app.payment.approval.lock-at-most-for(%s) 는 승인 reconciliation 1회 실행 최악 %s 보다 길어야 합니다",
                policy.getLockAtMostFor(), approvalRun);
    }

    /** 환불 reconcile 1건의 최악 시간. 환불 claim lease 의 하한이다. */
    public Duration refundReconcile() {
        return refundReconcile;
    }

    private static void require(boolean holds, String message, Object... args) {
        if (!holds) {
            throw new IllegalStateException(String.format(message, args));
        }
    }
}
