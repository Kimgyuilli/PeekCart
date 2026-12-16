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
 * product-service 커넥션 풀 예산 (ADR-0052 D3, D-128 §5.7).
 *
 * <p>풀은 커넥션을 동시에 잡을 수 있는 스레드의 합과 같다. 리스너 동시성을 올리고 풀을 그대로 두면 리스너끼리 커넥션을 기다리고,
 * 풀만 키우면 MySQL 연결 예산(scripts/tests/test_connection_budget.py)이 깨진다.
 */
@SpringBootTest
@Import(SharedContainers.class)
@DisplayName("product-service 커넥션 풀 예산")
class ConnectionPoolBudgetIntegrationTest extends AbstractIntegrationTest {

    /** DLQ purge 잡은 {@code @Transactional} 과 {@code @SchedulerLock} 이 같은 메서드라 ShedLock 이 따로 커넥션을 잡을 수 있다. */
    private static final int NESTED = 1;

    @Autowired KafkaListenerEndpointRegistry registry;
    @Autowired DataSource dataSource;
    @Value("${spring.task.scheduling.pool.size}") int schedulingPool;
    /** 동기 수요. 읽기 경로의 DB 진입은 bulkhead 상한이 막는다(ADR-0037). */
    @Value("${peekcart.cache.db-max-concurrency:1}") int readBulkhead;

    @Test
    @DisplayName("동시성은 order.created 만 Pod 당 2 이고 풀은 리스너 · 스케줄 풀 · 중첩 · 읽기 bulkhead 의 합이다")
    void poolCoversEveryConnectionHolder() throws Exception {
        Map<String, Integer> threads = ConnectionPoolBudget.listenerThreads(registry);
        int listenerThreads = threads.values().stream().mapToInt(Integer::intValue).sum();

        assertThat(threads.entrySet().stream().filter(entry -> entry.getValue() != 1)
                .collect(Collectors.toMap(Map.Entry::getKey, Map.Entry::getValue)))
                .as("ADR-0052 D2 동시성. 나머지 리스너는 1").isEqualTo(Map.of("product-svc-order-created-group", 2));
        assertThat(ConnectionPoolBudget.poolSize(dataSource))
                .as("리스너 %d + 스케줄 풀 %d + 중첩 %d + 읽기 bulkhead %d", listenerThreads, schedulingPool, NESTED, readBulkhead)
                .isEqualTo(listenerThreads + schedulingPool + NESTED + readBulkhead);
    }
}
