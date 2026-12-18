package com.peekcart.global.idempotency;

import com.peekcart.support.AbstractIntegrationTest;
import com.peekcart.support.FixtureJdbc;
import com.peekcart.support.SharedContainers;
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
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.Statement;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;

/**
 * 멱등 기록 계약 (D-128 P8). 처리 이력은 없을 때만 한 문장으로 기록하고, 중복이면 예외 없이 {@code false} 다.
 *
 * <p>동시 중복은 앞 트랜잭션이 기록하고 커밋하기 전에 뒤 트랜잭션이 같은 키로 들어오는 경우다. 뒤 트랜잭션은 앞이 끝날 때까지
 * 기다렸다가 앞의 결과를 따른다. 중복으로 판정된 호출자도 자기 트랜잭션을 정상 커밋해야 한다. 커밋이 실패하면 메시지가 재처리로
 * 넘어가고, 재처리가 같은 길을 밟으면 끝내 DLQ 로 간다.
 */
@SpringBootTest
@Import(SharedContainers.class)
@DisplayName("멱등 기록 계약 — 한 문장 기록과 동시 중복")
class IdempotencyCheckerIntegrationTest extends AbstractIntegrationTest {

    private static final String GROUP = "order-svc-stock-result-group";
    private static final String EVENT = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee";

    @Autowired IdempotencyChecker checker;
    @Autowired TransactionTemplate transactions;
    @Autowired DataSource dataSource;

    JdbcTemplate fixture;

    @BeforeEach
    void setUp() {
        cleanDatabase();
        fixture = FixtureJdbc.committing(dataSource, transactions);
    }

    @Test
    @DisplayName("새 이벤트는 action 을 한 번 실행하고 이력 한 행을 남긴다")
    void newEventRunsActionOnce() {
        AtomicInteger runs = new AtomicInteger();

        Boolean executed = transactions.execute(status -> checker.executeIfNew(EVENT, GROUP, runs::incrementAndGet));

        assertThat(executed).isTrue();
        assertThat(runs).hasValue(1);
        assertThat(processedEvents()).isEqualTo(1);
    }

    @Test
    @DisplayName("커밋된 중복은 action 을 실행하지 않고 호출자 트랜잭션은 정상 커밋된다")
    void committedDuplicateSkipsActionAndCommits() {
        transactions.executeWithoutResult(status -> checker.executeIfNew(EVENT, GROUP, () -> { }));
        AtomicInteger runs = new AtomicInteger();

        Boolean executed = transactions.execute(status -> checker.executeIfNew(EVENT, GROUP, runs::incrementAndGet));

        assertThat(executed).isFalse();
        assertThat(runs).hasValue(0);
        assertThat(processedEvents()).isEqualTo(1);
    }

    @Test
    @DisplayName("앞 트랜잭션이 커밋하면 기다리던 뒤 트랜잭션은 중복으로 판정되고 정상 커밋된다")
    void concurrentDuplicateWaitsAndCommitsAsDuplicate() throws Exception {
        CountDownLatch firstRecorded = new CountDownLatch(1);
        CountDownLatch releaseFirst = new CountDownLatch(1);
        CompletableFuture<Boolean> first = CompletableFuture.supplyAsync(() -> transactions.execute(status ->
                checker.executeIfNew(EVENT, GROUP, () -> {
                    firstRecorded.countDown();
                    awaitQuietly(releaseFirst);
                })));
        assertThat(firstRecorded.await(10, TimeUnit.SECONDS)).isTrue();

        AtomicInteger secondRuns = new AtomicInteger();
        CompletableFuture<Boolean> second = CompletableFuture.supplyAsync(() -> transactions.execute(status ->
                checker.executeIfNew(EVENT, GROUP, secondRuns::incrementAndGet)));
        awaitLockWait();
        assertThat(second).as("앞 트랜잭션이 끝나기 전에는 판정하지 않는다").isNotDone();

        releaseFirst.countDown();

        assertThat(first.get(10, TimeUnit.SECONDS)).isTrue();
        assertThat(second.get(10, TimeUnit.SECONDS)).as("커밋까지 예외 없이 중복 판정").isFalse();
        assertThat(secondRuns).hasValue(0);
        assertThat(processedEvents()).isEqualTo(1);
    }

    @Test
    @DisplayName("앞 트랜잭션이 롤백하면 기다리던 뒤 트랜잭션이 새 이벤트로 기록하고 action 을 실행한다")
    void concurrentDuplicateTakesOverWhenFirstRollsBack() throws Exception {
        CountDownLatch firstRecorded = new CountDownLatch(1);
        CountDownLatch releaseFirst = new CountDownLatch(1);
        CompletableFuture<Boolean> first = CompletableFuture.supplyAsync(() -> transactions.execute(status ->
                checker.executeIfNew(EVENT, GROUP, () -> {
                    firstRecorded.countDown();
                    awaitQuietly(releaseFirst);
                    status.setRollbackOnly();
                })));
        assertThat(firstRecorded.await(10, TimeUnit.SECONDS)).isTrue();

        AtomicInteger secondRuns = new AtomicInteger();
        CompletableFuture<Boolean> second = CompletableFuture.supplyAsync(() -> transactions.execute(status ->
                checker.executeIfNew(EVENT, GROUP, secondRuns::incrementAndGet)));
        awaitLockWait();

        releaseFirst.countDown();

        first.get(10, TimeUnit.SECONDS);
        assertThat(second.get(10, TimeUnit.SECONDS)).isTrue();
        assertThat(secondRuns).hasValue(1);
        assertThat(processedEvents()).isEqualTo(1);
    }

    /**
     * 판정 한 번은 {@code processed_events} 에 INSERT 한 문장이고 조회가 없다. 같은 구간의 COMMIT 수로 문장이 실제로 집계됐는지
     * 확인한다 — 집계가 비어 0 이 나오는 false-green 을 막는다. 서버는 OK 를 보낸 뒤에 문장을 요약에 더하므로, 두 번째 COMMIT 이
     * 요약에 보일 때까지 기다린 뒤 센다(2026-12-19 main CI 에서 COMMIT 1건으로 실패, {@code AutocommitStatementProbe} 참고).
     */
    @Test
    @DisplayName("판정 한 번은 조회 없이 INSERT 한 문장이다")
    void oneStatementPerDecision() throws Exception {
        try (Connection root = root(); Statement statement = root.createStatement()) {
            statement.execute("USE " + SharedContainers.MYSQL.getDatabaseName());
            statement.execute("TRUNCATE TABLE performance_schema.events_statements_summary_by_digest");

            transactions.executeWithoutResult(status -> checker.executeIfNew(EVENT, GROUP, () -> { }));
            transactions.executeWithoutResult(status -> checker.executeIfNew(EVENT, GROUP, () -> { }));

            await().atMost(10, TimeUnit.SECONDS).untilAsserted(() ->
                    assertThat(statementCalls(statement, "COMMIT")).as("집계 확인").isGreaterThanOrEqualTo(2));
            assertThat(statementCalls(statement, "SELECT %processed_events%")).as("조회").isZero();
            assertThat(statementCalls(statement, "INSERT %processed_events%")).as("기록").isEqualTo(2);
        }
    }

    /** 뒤 트랜잭션이 앞 트랜잭션의 행 잠금을 기다리기 시작할 때까지 기다린다. 시간으로 짐작하지 않는다. */
    private static void awaitLockWait() {
        await().atMost(10, TimeUnit.SECONDS).until(() -> {
            try (Connection root = root(); Statement statement = root.createStatement();
                 ResultSet rows = statement.executeQuery("SELECT COUNT(*) FROM performance_schema.data_lock_waits")) {
                rows.next();
                return rows.getLong(1) > 0;
            }
        });
    }

    private static void awaitQuietly(CountDownLatch latch) {
        try {
            if (!latch.await(30, TimeUnit.SECONDS)) {
                throw new IllegalStateException("시험이 앞 트랜잭션을 풀지 않았다");
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException(e);
        }
    }

    private int processedEvents() {
        return fixture.queryForObject("SELECT COUNT(*) FROM processed_events WHERE event_id = ? AND consumer_group = ?",
                Integer.class, EVENT, GROUP);
    }

    private static Connection root() throws Exception {
        return DriverManager.getConnection(SharedContainers.MYSQL.getJdbcUrl(), "root", SharedContainers.MYSQL.getPassword());
    }

    private static long statementCalls(Statement statement, String digestPattern) throws Exception {
        try (ResultSet rows = statement.executeQuery("SELECT COALESCE(SUM(COUNT_STAR), 0) "
                + "FROM performance_schema.events_statements_summary_by_digest "
                + "WHERE SCHEMA_NAME = DATABASE() AND DIGEST_TEXT LIKE '" + digestPattern.replace("'", "''") + "'")) {
            rows.next();
            return rows.getLong(1);
        }
    }
}
