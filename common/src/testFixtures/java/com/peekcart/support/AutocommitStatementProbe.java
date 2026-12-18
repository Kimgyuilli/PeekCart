package com.peekcart.support;

import com.zaxxer.hikari.HikariDataSource;

import javax.sql.DataSource;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.Statement;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicLong;

import org.awaitility.core.ConditionTimeoutException;

import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;

/**
 * 풀의 autocommit 계약을 재는 {@code performance_schema} 문장 요약 probe (D-128 PR-B3, P9). order · payment · product 계약 시험이 쓴다.
 *
 * <p>문장 요약은 서버 전체 집계다. 같은 구간에 이 JVM 의 풀(이 context 나 캐시된 다른 context)이 연결을 새로 열면, 그 연결은
 * {@code SET autocommit} 을 두 번 보낸다. 드라이버가 접속을 초기화하며 {@code SET autocommit=1} 을, Hikari 가 연결을 준비하며
 * {@code SET autocommit=0} 을 보낸다(Connector/J 9.6.0, Hikari 6.3.3 {@code PoolBase.setupConnection}, 새 연결의
 * {@code events_statements_history} 로 확인). 고정 풀은 context 기동 뒤에 뒤에서 채워지므로 구간 안의 0건을 단언하면 시험 순서에
 * 따라 깨진다(2026-12-16 main CI, 연결 2개에서 4건). 그래서 구간 안의 {@code SET autocommit} 과 구간 안에 새로 열린 서버 연결
 * 수({@code Connections} 상태 차분)를 함께 낸다. 문장 수를 먼저 읽고 연결 수를 나중에 읽으므로, 센 문장은 모두 이미 센 연결의
 * 것이다. 그 몫이 새 연결 몫에 묻히지 않도록, 구간 전에 이 context 의 풀이 다 차고 서버 연결 수가 멈출 때까지 기다린다.
 *
 * <p>서버는 클라이언트에 OK 를 보낸 뒤에 문장 이벤트를 끝내고 요약에 더한다(MySQL 8.0 {@code dispatch_command} 의
 * {@code send_statement_status} 다음 {@code MYSQL_END_STATEMENT}). 그래서 {@code work} 가 돌아온 직후에는 마지막 COMMIT 이 아직
 * 요약에 없을 수 있다(2026-12-19 main CI, 같은 방식의 멱등 시험에서 COMMIT 1건). 기대한 COMMIT 수가 요약에 보일 때까지 기다린 뒤
 * 나머지를 읽는다. 한 연결의 문장은 다음 문장 처리 전에 요약에 더해지므로, 그 연결의 마지막 COMMIT 이 보이면 앞 문장도 모두 보인다.
 */
public final class AutocommitStatementProbe {

    /** 새 연결 하나가 초기화에서 보내는 {@code SET autocommit} 수(드라이버 1, Hikari 1). */
    public static final int SET_AUTOCOMMIT_PER_NEW_CONNECTION = 2;

    /** 측정 구간의 문장 수와 그 구간에 새로 열린 서버 연결 수. */
    public record Window(long setAutocommit, long commits, long openedConnections) {
    }

    private AutocommitStatementProbe() {
    }

    /**
     * 풀이 다 찬 뒤 문장 요약을 비우고 {@code work} 를 실행해, 그 구간의 문장 수를 센다. COMMIT 이 {@code expectedCommits} 건 이상
     * 요약에 보일 때까지 기다린 뒤 센다. 끝내 모자라면 그대로 돌려주어 호출부의 커밋 수 단언이 실패하게 한다.
     */
    public static Window measure(DataSource dataSource, long expectedCommits, Runnable work) throws Exception {
        HikariDataSource pool = dataSource.unwrap(HikariDataSource.class);
        await().atMost(30, TimeUnit.SECONDS).untilAsserted(() -> assertThat(pool.getHikariPoolMXBean().getTotalConnections())
                .as("구간 전 풀 채움").isEqualTo(pool.getMaximumPoolSize()));

        // 측정 연결은 하나만 열고 그 연결로 비우고 센다. 이 연결은 구간 전에 열려 연결 수 차분에 들지 않는다.
        try (Connection root = root(); Statement statement = root.createStatement()) {
            statement.execute("USE " + SharedContainers.MYSQL.getDatabaseName());
            awaitNoNewConnections(statement);
            statement.execute("TRUNCATE TABLE performance_schema.events_statements_summary_by_digest");
            long connectionsBefore = serverConnections(statement);
            work.run();
            awaitCommits(statement, expectedCommits);
            long setAutocommit = statementCalls(statement, "SET `autocommit` = ?");
            long commits = statementCalls(statement, "COMMIT");
            return new Window(setAutocommit, commits, serverConnections(statement) - connectionsBefore);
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

    private static void awaitCommits(Statement statement, long expected) {
        try {
            await().atMost(10, TimeUnit.SECONDS).until(() -> statementCalls(statement, "COMMIT") >= expected);
        } catch (ConditionTimeoutException e) {
            // 모자란 수는 호출부의 커밋 수 단언이 드러낸다.
        }
    }

    private static long serverConnections(Statement statement) throws Exception {
        try (ResultSet rows = statement.executeQuery("SHOW GLOBAL STATUS LIKE 'Connections'")) {
            rows.next();
            return rows.getLong(2);
        }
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
