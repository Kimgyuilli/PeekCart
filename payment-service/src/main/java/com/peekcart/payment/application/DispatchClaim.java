package com.peekcart.payment.application;

import com.peekcart.payment.domain.model.PaymentApproval;

import java.util.Optional;

/**
 * READY 1건 claim 의 결과 (ADR-0050).
 *
 * <p>작업자는 후보가 있는 동안 쉬지 않는다. 그래서 "후보가 없었다" 와 "후보를 PG 없이 닫았다" 를 구분한다.
 * 둘 다 PG 호출은 없지만 뒤쪽은 다음 후보가 남아 있을 수 있다.
 */
public final class DispatchClaim {

    private static final DispatchClaim NONE = new DispatchClaim(false, null);
    private static final DispatchClaim CLOSED_WITHOUT_PG = new DispatchClaim(true, null);

    private final boolean progressed;
    private final PaymentApproval claimed;

    private DispatchClaim(boolean progressed, PaymentApproval claimed) {
        this.progressed = progressed;
        this.claimed = claimed;
    }

    static DispatchClaim none() {
        return NONE;
    }

    static DispatchClaim closedWithoutPg() {
        return CLOSED_WITHOUT_PG;
    }

    static DispatchClaim claimed(PaymentApproval approval) {
        return new DispatchClaim(true, approval);
    }

    /** READY 후보를 하나 처리했는가 (claim 했거나 PG 없이 닫았다). */
    public boolean progressed() {
        return progressed;
    }

    /** CLAIMED 를 커밋한 원장. 호출자가 트랜잭션 밖에서 PG 를 1회 부른다. */
    public Optional<PaymentApproval> claimed() {
        return Optional.ofNullable(claimed);
    }
}
