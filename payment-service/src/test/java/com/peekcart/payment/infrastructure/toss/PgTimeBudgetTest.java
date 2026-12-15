package com.peekcart.payment.infrastructure.toss;

import com.peekcart.payment.application.PaymentApprovalProperties;
import com.peekcart.payment.application.RefundProperties;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.boot.context.properties.bind.Binder;
import org.springframework.boot.context.properties.source.ConfigurationPropertySources;
import org.springframework.boot.env.YamlPropertySourceLoader;
import org.springframework.core.env.PropertySource;
import org.springframework.core.io.ClassPathResource;

import java.time.Duration;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

/**
 * PG 호출 시간 예산의 부팅 검증 (ADR-0050, D-129 PR-C). 호출 1회 최악은 timeout × 2(connect + read)다.
 * 기본값에서 환불 reconcile 1건 최악 = 조회 20s + 취소 20s × 3 + 백오프 6s + "이미 취소됨" 조회 20s = 106s.
 */
@DisplayName("PgTimeBudget — claim lease · ShedLock 잠금이 PG 호출 최악 시간을 덮는지 부팅 시 검증")
class PgTimeBudgetTest {

    private static final Duration TIMEOUT = Duration.ofSeconds(10);

    @Test
    @DisplayName("base application.yml 의 값은 검증을 통과하고, 옛 키 app.refund.pg-timeout 은 남아 있지 않다")
    void baseConfigurationPassesAndOldKeyIsGone() throws Exception {
        List<PropertySource<?>> sources = new YamlPropertySourceLoader()
                .load("application.yml", new ClassPathResource("application.yml"));
        assertThat(sources).noneMatch(source -> source.containsProperty("app.refund.pg-timeout"));

        Binder binder = new Binder(ConfigurationPropertySources.from(sources));
        TossClientProperties toss = binder.bind("toss.payments", TossClientProperties.class).get();
        RefundProperties refund = binder.bind("app.refund", RefundProperties.class).get();
        PaymentApprovalProperties approval = binder.bind("app.payment", PaymentApprovalProperties.class).get();

        assertThat(new PgTimeBudget(toss, refund, approval).refundReconcile()).isEqualTo(Duration.ofSeconds(106));
    }

    @Test
    @DisplayName("환불 claim-lease 가 reconcile 1건 최악보다 짧으면 부팅 실패 — 살아있는 claim 이 회수돼 취소를 두 번 시도한다")
    void refundClaimLeaseShorterThanReconcile_fails() {
        assertThatThrownBy(() -> new PgTimeBudget(toss(), refund(Duration.ofSeconds(100), Duration.ofMinutes(20)), approval(1)))
                .isInstanceOf(IllegalStateException.class)
                .hasMessageContaining("app.refund.claim-lease");
    }

    @Test
    @DisplayName("환불 claim-lease 가 reconcile 1건 최악과 같아도 부팅 실패 — 등호는 회수 전에 끝남을 보장하지 못한다")
    void refundClaimLeaseEqualToReconcile_fails() {
        assertThatThrownBy(() -> new PgTimeBudget(toss(), refund(Duration.ofSeconds(106), Duration.ofMinutes(20)), approval(1)))
                .isInstanceOf(IllegalStateException.class)
                .hasMessageContaining("app.refund.claim-lease");
    }

    @Test
    @DisplayName("환불 lock-at-most-for 가 reconciliation 1회 실행 최악(106s × 5 × 2)보다 짧으면 부팅 실패")
    void refundLockShorterThanRun_fails() {
        assertThatThrownBy(() -> new PgTimeBudget(toss(), refund(Duration.ofMinutes(5), Duration.ofMinutes(17)), approval(1)))
                .isInstanceOf(IllegalStateException.class)
                .hasMessageContaining("app.refund.lock-at-most-for");
    }

    @Test
    @DisplayName("승인 reconciliation 의 예전 예산(20 × 5 × 20s = 2,000s)은 잠금 10분을 넘어 부팅 실패")
    void approvalLockShorterThanRun_fails() {
        assertThatThrownBy(() -> new PgTimeBudget(toss(), refund(Duration.ofMinutes(5), Duration.ofMinutes(20)), approval(5)))
                .isInstanceOf(IllegalStateException.class)
                .hasMessageContaining("app.payment.approval.lock-at-most-for");
    }

    private static TossClientProperties toss() {
        TossClientProperties properties = new TossClientProperties();
        properties.setTimeout(TIMEOUT);
        return properties;
    }

    private static RefundProperties refund(Duration claimLease, Duration lockAtMostFor) {
        RefundProperties properties = new RefundProperties();
        properties.setClaimLease(claimLease);
        properties.setMaxAttempts(3);
        properties.setRetryBackoff(Duration.ofSeconds(2));
        properties.setBatchSize(5);
        properties.setMaxBatchesPerRun(2);
        properties.setLockAtMostFor(lockAtMostFor);
        return properties;
    }

    private static PaymentApprovalProperties approval(int maxBatchesPerRun) {
        PaymentApprovalProperties properties = new PaymentApprovalProperties();
        properties.getApproval().setBatchSize(20);
        properties.getApproval().setMaxBatchesPerRun(maxBatchesPerRun);
        properties.getApproval().setLockAtMostFor(Duration.ofMinutes(10));
        return properties;
    }
}
