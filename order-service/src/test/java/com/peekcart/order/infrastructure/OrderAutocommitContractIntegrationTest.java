package com.peekcart.order.infrastructure;

import com.peekcart.global.idempotency.ProcessedEvent;
import com.peekcart.global.idempotency.ProcessedEventRepository;
import com.peekcart.order.infrastructure.kafka.OrderEventConsumer;
import com.peekcart.support.AbstractIntegrationTest;
import com.peekcart.support.FixtureJdbc;
import com.peekcart.support.SharedContainers;
import com.peekcart.support.TransactionlessWriteGuard;
import com.zaxxer.hikari.HikariDataSource;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import javax.sql.DataSource;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.Statement;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicLong;

import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;

/**
 * order-service 풀의 autocommit 계약 (D-128 PR-B3, see ADR-0052).
 *
 * <p>풀은 autocommit 을 끄고 커밋은 트랜잭션이 맡는다. 그래서 트랜잭션마다 나가던 {@code SET autocommit} 두 번이 없어지고,
 * 대신 트랜잭션 밖 쓰기는 반납 때 롤백된다. 이 시험은 그 두 결과와, 커밋 없이 반납된 쓰기를 시험에서 실패시키는 가드
 * ({@link TransactionlessWriteGuard})를 함께 본다.
 */
@SpringBootTest
@Import(SharedContainers.class)
@DisplayName("order-service 풀 autocommit 계약")
class OrderAutocommitContractIntegrationTest extends AbstractIntegrationTest {

    private static final String GROUP = "order-svc-stock-result-group";
    private static final int TRANSACTIONS = 20;
    /** 새 연결 하나가 초기화에서 보내는 {@code SET autocommit} 수(드라이버 1, Hikari 1). */
    private static final int SET_AUTOCOMMIT_PER_NEW_CONNECTION = 2;

    @Autowired DataSource dataSource;
    @Autowired TransactionTemplate transactions;
    @Autowired OrderEventConsumer consumer;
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

    /**
     * {@code provider_disables_autocommit} 은 Hibernate 에게 풀이 autocommit 을 이미 껐다고 알린다. 그래서 트랜잭션 시작 때
     * autocommit 을 확인하려고 커넥션을 먼저 잡지 않고, 첫 문장에서 잡는다. 커넥션을 쥐는 구간이 그만큼 짧다.
     */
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

    /** 가드를 거치지 않는 풀 자체에서, 트랜잭션 밖 쓰기는 오류 없이 실행되고 반납 때 사라진다. */
    @Test
    @DisplayName("트랜잭션 밖 쓰기는 반납 때 롤백되고, 트랜잭션 안 쓰기는 커밋된다")
    void writeOutsideTransactionIsRolledBackOnReturn() throws Exception {
        HikariDataSource pool = dataSource.unwrap(HikariDataSource.class);
        JdbcTemplate unguarded = new JdbcTemplate(pool);

        assertThat(unguarded.update(insertProcessedEvent(), "outside-tx", GROUP)).isEqualTo(1);
        assertThat(processedEvents("outside-tx")).as("반납 때 롤백").isZero();

        new TransactionTemplate(new DataSourceTransactionManager(pool))
                .executeWithoutResult(status -> unguarded.update(insertProcessedEvent(), "inside-tx", GROUP));
        assertThat(processedEvents("inside-tx")).isEqualTo(1);
    }

    @Test
    @DisplayName("시험 가드는 커밋하지 않은 쓰기를 남긴 채 반납된 커넥션을 기록한다")
    void guardRecordsUncommittedWriteOnReturn() {
        JdbcTemplate guarded = new JdbcTemplate(dataSource);

        assertThat(guarded.update(insertProcessedEvent(), "guarded-outside", GROUP)).isEqualTo(1);
        assertThat(TransactionlessWriteGuard.drainViolations()).singleElement().asString()
                .contains("커밋하지 않은 쓰기").contains("INSERT INTO processed_events");
        assertThat(processedEvents("guarded-outside")).isZero();

        transactions.executeWithoutResult(status -> guarded.update(insertProcessedEvent(), "guarded-inside", GROUP));
        assertThat(TransactionlessWriteGuard.drainViolations()).isEmpty();
        assertThat(processedEvents("guarded-inside")).isEqualTo(1);
    }

    /**
     * 실제 소비 트랜잭션({@code stock.reservation.result} 중복 전달) 20회는 {@code SET autocommit} 을 보내지 않는다. 같은 구간의 COMMIT
     * 수로 문장이 실제로 집계됐는지 확인한다 — 집계가 비어 있어 0 이 나오는 false-green 을 막는다. 방식은 P3 probe 와 같은
     * {@code performance_schema} 문장 요약이다.
     *
     * <p>문장 요약은 서버 전체 집계다. 같은 구간에 이 JVM 의 풀(이 context 나 캐시된 다른 context)이 연결을 새로 열면, 그 연결은
     * {@code SET autocommit} 을 두 번 보낸다. 드라이버가 접속을 초기화하며 {@code SET autocommit=1} 을, Hikari 가 연결을 준비하며
     * {@code SET autocommit=0} 을 보낸다(Connector/J 9.6.0, Hikari 6.3.3 {@code PoolBase.setupConnection}, 새 연결의
     * {@code events_statements_history} 로 확인). 고정 풀은 context 기동 뒤에 뒤에서 채워지므로 구간 안의 0건을 단언하면 시험 순서에
     * 따라 깨진다(2026-12-16 main CI, 연결 2개에서 4건). 그래서 구간 안의 {@code SET autocommit} 이 구간 안에 새로 열린 서버 연결
     * 수({@code Connections} 상태 차분)의 두 배 이하인지 본다. 문장 수를 먼저 읽고 연결 수를 나중에 읽으므로, 센 문장은 모두 이미 센
     * 연결의 것이다. 트랜잭션이 보내면 트랜잭션마다 1~2건이 더해져 20건 이상이 된다. 그 몫이 새 연결 몫에 묻히지 않도록, 구간 전에
     * 이 context 의 풀이 다 차고 서버 연결 수가 멈출 때까지 기다린다.
     */
    @Test
    @DisplayName("소비 트랜잭션은 SET autocommit 을 보내지 않는다")
    void consumerTransactionsSendNoSetAutocommit() throws Exception {
        String eventId = "11111111-2222-4333-8444-555555555555";
        fixture.update(insertProcessedEvent(), eventId, GROUP);
        String message = "{\"eventId\":\"" + eventId + "\",\"payload\":{\"orderId\":1,\"reserved\":true}}";
        HikariDataSource pool = dataSource.unwrap(HikariDataSource.class);
        await().atMost(30, TimeUnit.SECONDS).untilAsserted(() -> assertThat(pool.getHikariPoolMXBean().getTotalConnections())
                .as("구간 전 풀 채움").isEqualTo(pool.getMaximumPoolSize()));

        // 측정 연결은 하나만 열고 그 연결로 비우고 센다. 이 연결은 구간 전에 열려 연결 수 차분에 들지 않는다.
        try (Connection root = root(); Statement statement = root.createStatement()) {
            statement.execute("USE " + SharedContainers.MYSQL.getDatabaseName());
            awaitNoNewConnections(statement);
            statement.execute("TRUNCATE TABLE performance_schema.events_statements_summary_by_digest");
            long connectionsBefore = serverConnections(statement);
            for (int i = 0; i < TRANSACTIONS; i++) {
                consumer.handleStockReservationResult(message);
            }
            long setAutocommit = statementCalls(statement, "SET `autocommit` = ?");
            long openedInWindow = serverConnections(statement) - connectionsBefore;

            assertThat(statementCalls(statement, "COMMIT")).as("소비 트랜잭션 커밋").isEqualTo(TRANSACTIONS);
            assertThat(setAutocommit).as("SET autocommit 은 구간 안에 새로 연 연결의 초기화 문장뿐이다(새 연결 %d)", openedInWindow)
                    .isLessThanOrEqualTo(SET_AUTOCOMMIT_PER_NEW_CONNECTION * openedInWindow);
        }
    }

    /**
     * 구간 직전에 접속한 연결이 구간 안에서 초기화 문장을 보내면 문장은 세고 연결은 차분에 들지 않는다. 다른 context 의 풀이 채워지는
     * 중일 수 있으므로, 서버 연결 수가 1초 동안 그대로일 때까지 기다린 뒤 구간을 연다.
     */
    private static void awaitNoNewConnections(Statement statement) {
        AtomicLong previous = new AtomicLong(-1);
        await().atMost(30, TimeUnit.SECONDS).pollInterval(1, TimeUnit.SECONDS).until(() -> {
            long current = serverConnections(statement);
            return previous.getAndSet(current) == current;
        });
    }

    private static long serverConnections(Statement statement) throws Exception {
        try (ResultSet rows = statement.executeQuery("SHOW GLOBAL STATUS LIKE 'Connections'")) {
            rows.next();
            return rows.getLong(2);
        }
    }

    private static String insertProcessedEvent() {
        return "INSERT INTO processed_events (event_id, consumer_group, processed_at) VALUES (?, ?, NOW(6))";
    }

    private int processedEvents(String eventId) {
        return fixture.queryForObject("SELECT COUNT(*) FROM processed_events WHERE event_id = ?", Integer.class, eventId);
    }

    private static Connection root() throws Exception {
        return DriverManager.getConnection(SharedContainers.MYSQL.getJdbcUrl(), "root", SharedContainers.MYSQL.getPassword());
    }

    private static long statementCalls(Statement statement, String digestText) throws Exception {
        try (ResultSet rows = statement.executeQuery("SELECT COALESCE(SUM(COUNT_STAR), 0) "
                + "FROM performance_schema.events_statements_summary_by_digest "
                + "WHERE SCHEMA_NAME = DATABASE() AND DIGEST_TEXT = '" + digestText.replace("'", "''") + "'")) {
            rows.next();
            return rows.getLong(1);
        }
    }
}
