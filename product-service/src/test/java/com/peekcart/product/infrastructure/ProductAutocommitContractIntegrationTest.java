package com.peekcart.product.infrastructure;

import com.peekcart.global.idempotency.ProcessedEvent;
import com.peekcart.global.idempotency.ProcessedEventRepository;
import com.peekcart.product.infrastructure.kafka.StockReservationConsumer;
import com.peekcart.support.AbstractIntegrationTest;
import com.peekcart.support.AutocommitStatementProbe;
import com.peekcart.support.FixtureJdbc;
import com.peekcart.support.SharedContainers;
import com.zaxxer.hikari.HikariDataSource;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.support.TransactionTemplate;

import javax.sql.DataSource;
import java.sql.Connection;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * product-service 풀의 autocommit 계약 (D-128 P9, see ADR-0052). order 의 {@code OrderAutocommitContractIntegrationTest} 와 같은 계약이다.
 *
 * <p>풀은 autocommit 을 끄고 커밋은 트랜잭션이 맡는다. 그래서 트랜잭션마다 나가던 {@code SET autocommit} 두 번이 없어진다.
 * 트랜잭션 밖 쓰기는 반납 때 롤백되고, 시험에서는 {@code TransactionlessWriteGuard} 가 실패시킨다.
 */
@SpringBootTest
@Import(SharedContainers.class)
@DisplayName("product-service 풀 autocommit 계약")
class ProductAutocommitContractIntegrationTest extends AbstractIntegrationTest {

    private static final String GROUP = "product-svc-order-created-group";
    private static final int TRANSACTIONS = 20;

    @Autowired DataSource dataSource;
    @Autowired TransactionTemplate transactions;
    @Autowired StockReservationConsumer consumer;
    @Autowired ProcessedEventRepository processedEventRepository;

    JdbcTemplate fixture;

    @BeforeEach
    void setUp() {
        cleanDatabase();
        fixture = FixtureJdbc.committing(dataSource, transactions);
    }

    @Test
    @DisplayName("풀이 내주는 커넥션은 autocommit 이 꺼져 있다")
    void poolHandsOutConnectionsWithAutocommitOff() throws Exception {
        try (Connection connection = dataSource.getConnection()) {
            assertThat(connection.getAutoCommit()).isFalse();
        }
    }

    /** {@code provider_disables_autocommit} 이라 트랜잭션 시작 때 autocommit 을 확인하려고 커넥션을 먼저 잡지 않는다. */
    @Test
    @DisplayName("트랜잭션을 시작해도 첫 문장 전에는 커넥션을 잡지 않는다")
    void transactionAcquiresConnectionAtFirstStatement() throws Exception {
        var pool = dataSource.unwrap(HikariDataSource.class).getHikariPoolMXBean();
        int idle = pool.getActiveConnections();

        transactions.executeWithoutResult(status -> {
            assertThat(pool.getActiveConnections()).as("시작 직후").isEqualTo(idle);
            processedEventRepository.saveIfAbsent(ProcessedEvent.create("first-statement", GROUP));
            assertThat(pool.getActiveConnections()).as("첫 문장 뒤").isEqualTo(idle + 1);
        });
    }

    /**
     * 실제 소비 트랜잭션({@code order.created} 중복 전달) 20회는 {@code SET autocommit} 을 보내지 않는다. 같은 구간의 COMMIT 수로
     * 문장이 실제로 집계됐는지 확인한다. 구간 안에 새로 열린 연결의 초기화 문장은 빼고 본다({@link AutocommitStatementProbe}).
     */
    @Test
    @DisplayName("소비 트랜잭션은 SET autocommit 을 보내지 않는다")
    void consumerTransactionsSendNoSetAutocommit() throws Exception {
        String eventId = "33333333-4444-4555-8666-777777777777";
        fixture.update("INSERT INTO processed_events (event_id, consumer_group, processed_at) VALUES (?, ?, NOW(6))",
                eventId, GROUP);
        String message = "{\"eventId\":\"" + eventId + "\",\"payload\":{}}";

        var window = AutocommitStatementProbe.measure(dataSource, TRANSACTIONS, () -> {
            for (int i = 0; i < TRANSACTIONS; i++) {
                consumer.handleOrderCreated(message);
            }
        });

        assertThat(window.commits()).as("소비 트랜잭션 커밋").isEqualTo(TRANSACTIONS);
        assertThat(window.setAutocommit()).as("SET autocommit 은 구간 안에 새로 연 연결의 초기화 문장뿐이다(새 연결 %d)",
                        window.openedConnections())
                .isLessThanOrEqualTo(AutocommitStatementProbe.SET_AUTOCOMMIT_PER_NEW_CONNECTION * window.openedConnections());
    }
}
