package com.peekcart.payment.infrastructure.scheduler;

import com.peekcart.payment.application.DispatchClaim;
import com.peekcart.payment.application.PaymentApprovalService;
import com.peekcart.payment.infrastructure.toss.ApprovalExecutor;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

/**
 * 승인 dispatch 의 한 단계 (ADR-0050 · ADR-0034 D3). 작업자({@link ApprovalDispatchWorkers})가 이것을 반복한다.
 *
 * <p>한 단계에서 기한 지난 WAITING_STOCK 1건과 READY 1건을 하나씩 처리한다. 한쪽 후보가 계속 있어도 다른 쪽이 굶지 않는다.
 * READY 는 claim 트랜잭션이 CLAIMED 를 커밋한 뒤 트랜잭션 밖에서 PG 를 1회 부르고, 확정 트랜잭션이 generation 을 확인한다.
 * claim 이후의 실패는 CLAIMED 로 남아 조회 전용 reconciliation 이 닫는다.
 */
@Component
@RequiredArgsConstructor
public class ApprovalDispatcher {

    private final PaymentApprovalService approvalService;
    private final ApprovalExecutor approvalExecutor;

    /** @return 처리한 후보가 있으면 true. false 면 지금은 후보가 없다. */
    public boolean dispatchNext() {
        boolean closedExpired = approvalService.closeNextExpiredWaiting();
        DispatchClaim claim = approvalService.claimNextReady();
        claim.claimed().ifPresent(approval -> {
            ApprovalExecutor.CallResult result = approvalExecutor.execute(approval);
            approvalService.finalizeApproval(approval.getOrderId(), approval.getGeneration(),
                    result.outcome(), result.attempts());
        });
        return closedExpired || claim.progressed();
    }
}
