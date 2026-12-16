package com.peekcart.global.config;

import com.peekcart.support.AbstractIntegrationTest;
import com.peekcart.support.ConnectionPoolBudget;
import com.peekcart.support.SharedContainers;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import org.springframework.kafka.config.KafkaListenerEndpointRegistry;

import javax.sql.DataSource;
import java.util.Map;
import java.util.stream.Collectors;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * payment-service 커넥션 풀 예산 (ADR-0052 D3, D-128 §5.7).
 *
 * <p>풀은 커넥션을 동시에 잡을 수 있는 스레드의 합과 같다. 리스너 동시성을 올리고 풀을 그대로 두면 리스너끼리 커넥션을 기다리고,
 * 풀만 키우면 MySQL 연결 예산(scripts/tests/test_connection_budget.py)이 깨진다.
 */
@SpringBootTest
@Import(SharedContainers.class)
@DisplayName("payment-service 커넥션 풀 예산")
class ConnectionPoolBudgetIntegrationTest extends AbstractIntegrationTest {

    /**
     * 커넥션 둘을 잡는 경로: 승인 복구 결과 리스너(트랜잭션 안에서 finalizeApproval 이 REQUIRES_NEW)와 DLQ purge 잡
     * ({@code @Transactional} 과 {@code @SchedulerLock} 이 같은 메서드).
     */
    private static final int NESTED = 2;
    /** D-129 승인 API(초당 40건, 반복마다 prepare 재시도와 confirm) 추정 160회 × 10ms ÷ 가동률 0.5. S0 에서 대기 0 으로 확인한다. */
    private static final int SYNC = 4;

    @Autowired KafkaListenerEndpointRegistry registry;
    @Autowired DataSource dataSource;
    @Value("${spring.task.scheduling.pool.size}") int schedulingPool;
    /** dispatch 작업자. PG 호출 중에는 커넥션을 잡지 않지만 claim · 확정 트랜잭션에서 하나씩 잡는다(ADR-0050). */
    @Value("${app.payment.approval.dispatch-concurrency}") int approvalWorkers;
    @Value("${app.refund.dispatch-concurrency}") int refundWorkers;

    @Test
    @DisplayName("동시성은 order.created 6 · stock.reservation.result 3 이고 풀은 리스너 · 스케줄 풀 · 작업자 · 중첩 · 동기 수요의 합이다")
    void poolCoversEveryConnectionHolder() throws Exception {
        Map<String, Integer> threads = ConnectionPoolBudget.listenerThreads(registry);
        int listenerThreads = threads.values().stream().mapToInt(Integer::intValue).sum();

        assertThat(threads.entrySet().stream().filter(entry -> entry.getValue() != 1)
                .collect(Collectors.toMap(Map.Entry::getKey, Map.Entry::getValue)))
                .as("ADR-0052 D2 동시성. 나머지 리스너는 1").isEqualTo(Map.of("payment-svc-order-created-group", 6, "payment-svc-stock-result-group", 3));
        assertThat(ConnectionPoolBudget.poolSize(dataSource))
                .as("리스너 %d + 스케줄 풀 %d + 작업자 %d + 중첩 %d + 동기 %d", listenerThreads, schedulingPool, approvalWorkers + refundWorkers, NESTED, SYNC)
                .isEqualTo(listenerThreads + schedulingPool + approvalWorkers + refundWorkers + NESTED + SYNC);
    }
}
