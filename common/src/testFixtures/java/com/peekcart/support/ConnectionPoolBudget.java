package com.peekcart.support;

import com.zaxxer.hikari.HikariDataSource;
import org.springframework.kafka.config.KafkaListenerEndpointRegistry;
import org.springframework.kafka.listener.ConcurrentMessageListenerContainer;
import org.springframework.kafka.listener.MessageListenerContainer;

import javax.sql.DataSource;
import java.sql.SQLException;
import java.util.Map;
import java.util.TreeMap;

/**
 * 서비스 커넥션 풀 예산의 시험 지원 (ADR-0052 D3, D-128 §5.7).
 *
 * <p>풀은 커넥션을 동시에 잡을 수 있는 스레드의 합이다. 업무 리스너 스레드, 스케줄 풀(outbox poller 포함), 커넥션을 잡는 작업자,
 * 한 스레드가 커넥션 둘을 잡는 경로, 동기 요청 수요. 리스너 스레드는 등록된 컨테이너의 동시성으로 센다. 그래서 동시성을 올리고
 * 풀을 그대로 두면 서비스의 {@code ConnectionPoolBudgetIntegrationTest} 가 실패한다. 시험에서는 리스너가 멈춰 있어도(ADR-0029)
 * 컨테이너는 등록돼 있어 동시성을 읽을 수 있다.
 */
public final class ConnectionPoolBudget {

    private ConnectionPoolBudget() {
    }

    /** 리스너 id 별 소비 스레드 수. */
    public static Map<String, Integer> listenerThreads(KafkaListenerEndpointRegistry registry) {
        Map<String, Integer> threads = new TreeMap<>();
        for (MessageListenerContainer container : registry.getListenerContainers()) {
            int concurrency = container instanceof ConcurrentMessageListenerContainer<?, ?> concurrent
                    ? concurrent.getConcurrency() : 1;
            threads.put(container.getListenerId(), concurrency);
        }
        return threads;
    }

    /** 실제로 만들어진 Hikari 풀의 최대 크기. 설정 키가 아니라 풀에서 읽어 바인딩까지 확인한다. */
    public static int poolSize(DataSource dataSource) throws SQLException {
        return dataSource.unwrap(HikariDataSource.class).getMaximumPoolSize();
    }
}
