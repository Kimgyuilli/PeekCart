package com.peekcart.payment.application;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.boot.autoconfigure.context.ConfigurationPropertiesAutoConfiguration;
import org.springframework.boot.autoconfigure.validation.ValidationAutoConfiguration;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import static org.assertj.core.api.Assertions.assertThat;

/**
 * 환불 정책값 fail-fast 검증 (ADR-0007).
 *
 * <p>PG 호출 시간이 걸린 관계(claim lease · ShedLock 잠금)는 PG 타임아웃을 소유한 쪽의
 * {@code PgTimeBudget} 이 검증한다(PgTimeBudgetTest). 여기서는 환불 정책값만의 관계를 본다.
 */
@DisplayName("RefundProperties 상호관계 fail-fast")
class RefundPropertiesBindingTest {

    private final ApplicationContextRunner runner = new ApplicationContextRunner()
            .withConfiguration(org.springframework.boot.autoconfigure.AutoConfigurations.of(
                    ConfigurationPropertiesAutoConfiguration.class, ValidationAutoConfiguration.class))
            .withUserConfiguration(TestConfig.class);

    @Test
    @DisplayName("정상 조합은 바인딩된다")
    void validCombination() {
        runner.withPropertyValues(base("24h", 2))
                .run(context -> {
                    assertThat(context).hasNotFailed();
                    assertThat(context.getBean(RefundProperties.class).getDispatchConcurrency()).isEqualTo(2);
                });
    }

    @Test
    @DisplayName("unresolved-limit 가 claim-lease 보다 짧으면 부팅 실패")
    void unresolvedLimitTooShort_failsFast() {
        runner.withPropertyValues(base("1m", 2))
                .run(context -> assertThat(context).hasFailed());
    }

    @Test
    @DisplayName("dispatch-concurrency 가 0 이면 부팅 실패 — 환불 dispatch 작업자가 하나도 없게 된다 (ADR-0050)")
    void zeroDispatchConcurrency_failsFast() {
        runner.withPropertyValues(base("24h", 0))
                .run(context -> assertThat(context).hasFailed());
    }

    private static String[] base(String unresolvedLimit, int concurrency) {
        return new String[]{
                "app.refund.claim-lease=5m",
                "app.refund.max-attempts=3",
                "app.refund.retry-backoff=2s",
                "app.refund.batch-size=5",
                "app.refund.max-batches-per-run=2",
                "app.refund.dispatch-concurrency=" + concurrency,
                "app.refund.dispatch-interval-ms=30000",
                "app.refund.reconcile-interval-ms=300000",
                "app.refund.lock-at-most-for=20m",
                "app.refund.unresolved-limit=" + unresolvedLimit
        };
    }

    @EnableConfigurationProperties(RefundProperties.class)
    static class TestConfig {
    }
}
