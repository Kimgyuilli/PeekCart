package com.peekcart.payment.infrastructure.scheduler;

import com.peekcart.payment.application.RefundProperties;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;

/** 환불 dispatch 작업자 (ADR-0050 환불 적용). 작업자 수는 {@code app.refund.dispatch-concurrency} 다. */
@Component
@ConditionalOnProperty(name = "app.scheduling.enabled", havingValue = "true", matchIfMissing = true)
public class RefundDispatchWorkers extends DispatchWorkers {

    public RefundDispatchWorkers(RefundDispatcher dispatcher, RefundProperties properties) {
        super("refund-dispatch", properties.getDispatchConcurrency(), properties.getDispatchIntervalMs(),
                dispatcher::dispatchNext);
    }
}
