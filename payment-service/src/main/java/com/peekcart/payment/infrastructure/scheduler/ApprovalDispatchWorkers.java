package com.peekcart.payment.infrastructure.scheduler;

import com.peekcart.payment.application.PaymentApprovalProperties;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;

/** 승인 dispatch 작업자 (ADR-0050). 작업자 수는 {@code app.payment.approval.dispatch-concurrency} 다. */
@Component
@ConditionalOnProperty(name = "app.scheduling.enabled", havingValue = "true", matchIfMissing = true)
public class ApprovalDispatchWorkers extends DispatchWorkers {

    public ApprovalDispatchWorkers(ApprovalDispatcher dispatcher, PaymentApprovalProperties properties) {
        super("approval-dispatch", properties.getApproval().getDispatchConcurrency(),
                properties.getApproval().getDispatchIntervalMs(), dispatcher::dispatchNext);
    }
}
