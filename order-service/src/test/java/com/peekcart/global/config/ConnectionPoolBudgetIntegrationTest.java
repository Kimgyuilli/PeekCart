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
 * order-service 커넥션 풀 예산 (ADR-0052 D3, D-128 §5.7).
 *
 * <p>풀은 커넥션을 동시에 잡을 수 있는 스레드의 합과 같다. 리스너 동시성을 올리고 풀을 그대로 두면 리스너끼리 커넥션을 기다리고,
 * 풀만 키우면 MySQL 연결 예산(scripts/tests/test_connection_budget.py)이 깨진다.
 */
@SpringBootTest
@Import(SharedContainers.class)
@DisplayName("order-service 커넥션 풀 예산")
class ConnectionPoolBudgetIntegrationTest extends AbstractIntegrationTest {

    /** DLQ purge 잡은 {@code @Transactional} 과 {@code @SchedulerLock} 이 같은 메서드라 ShedLock 이 따로 커넥션을 잡을 수 있다. */
    private static final int NESTED = 1;
    /** 장바구니 추가 · 주문 생성 초당 340회 × 점유 22.6ms ÷ 가동률 0.5 (D-132 §2.1, P4 최악). */
    private static final int SYNC = 16;

    @Autowired KafkaListenerEndpointRegistry registry;
    @Autowired DataSource dataSource;
    @Value("${spring.task.scheduling.pool.size}") int schedulingPool;

    @Test
    @DisplayName("동시성은 stock.reservation.result 만 3 이고 풀은 리스너 · 스케줄 풀 · 중첩 · 동기 수요의 합이다")
    void poolCoversEveryConnectionHolder() throws Exception {
        Map<String, Integer> threads = ConnectionPoolBudget.listenerThreads(registry);
        int listenerThreads = threads.values().stream().mapToInt(Integer::intValue).sum();

        assertThat(threads.entrySet().stream().filter(entry -> entry.getValue() != 1)
                .collect(Collectors.toMap(Map.Entry::getKey, Map.Entry::getValue)))
                .as("ADR-0052 D2 동시성. 나머지 리스너는 1").isEqualTo(Map.of("order-svc-stock-result-group", 3));
        assertThat(ConnectionPoolBudget.poolSize(dataSource))
                .as("리스너 %d + 스케줄 풀 %d + 중첩 %d + 동기 %d", listenerThreads, schedulingPool, NESTED, SYNC)
                .isEqualTo(listenerThreads + schedulingPool + NESTED + SYNC);
    }
}
