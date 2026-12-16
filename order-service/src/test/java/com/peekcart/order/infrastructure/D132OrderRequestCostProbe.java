package com.peekcart.order.infrastructure;

import com.peekcart.order.application.CartCommandService;
import com.peekcart.order.application.OrderCommandService;
import com.peekcart.order.application.dto.AddCartItemCommand;
import com.peekcart.order.application.dto.CreateOrderCommand;
import com.peekcart.support.AbstractIntegrationTest;
import com.peekcart.support.FixtureJdbc;
import com.peekcart.support.SharedContainers;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Timer;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Tag;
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
import java.util.concurrent.TimeUnit;
import java.util.function.LongConsumer;

/**
 * D-132 — order-service 동기 경로(장바구니 추가, 주문 생성)의 요청당 커넥션 점유 구성을 로컬에서 잰다.
 * <b>측정용 probe 이고 계약 시험이 아니다.</b> 정규 {@code test} 목록에 넣지 않고 {@code costProbeTest} 로만 돈다.
 * 수치는 GKE 로 옮기지 않는다. 요청당 문장 수와 그 종류, 커넥션 사용 횟수를 쓰고, 시간은 로컬 비율로만 본다.
 *
 * <pre>./gradlew :order-service:costProbeTest -i | grep D132-PROBE</pre>
 */
@SpringBootTest
@Import(SharedContainers.class)
@Tag("cost-probe")
class D132OrderRequestCostProbe extends AbstractIntegrationTest {

    private static final long PRODUCT_ID = 1L;
    private static final int WARMUP = 200;
    private static final int REQUESTS = 1000;
    private static final CreateOrderCommand ORDER =
            new CreateOrderCommand("수령인", "010-0000-0000", "00000", "서울");

    @Autowired CartCommandService carts;
    @Autowired OrderCommandService orders;
    @Autowired MeterRegistry meterRegistry;
    @Autowired DataSource dataSource;
    @Autowired TransactionTemplate transactions;

    @BeforeEach
    void setUp() {
        cleanDatabase();
        JdbcTemplate fixture = FixtureJdbc.committing(dataSource, transactions);
        fixture.update("INSERT INTO product_price_cache (product_id, unit_price, source_version, updated_at, product_name, "
                + "product_status) VALUES (?, 10000, 1, NOW(6), 'probe', 'ACTIVE')", PRODUCT_ID);
    }

    @Test
    void measure() throws Exception {
        for (long user = 1; user <= WARMUP; user++) {
            carts.addItem(user, new AddCartItemCommand(PRODUCT_ID, 1));
            orders.createOrder(user, ORDER);
        }
        long firstUser = 10_000;
        phase("cart-add-new-cart", firstUser, user -> carts.addItem(user, new AddCartItemCommand(PRODUCT_ID, 1)));
        phase("order-create", firstUser, user -> orders.createOrder(user, ORDER));
        // 주문 뒤 장바구니는 비었지만 행은 남는다. k6 의 VU 는 반복마다 같은 사용자라 이쪽이 부하의 정상 상태다.
        phase("cart-add-existing-cart", firstUser, user -> carts.addItem(user, new AddCartItemCommand(PRODUCT_ID, 1)));
    }

    private void phase(String name, long firstUser, LongConsumer request) throws Exception {
        try (Connection root = root(); Statement statement = root.createStatement()) {
            statement.execute("USE " + SharedContainers.MYSQL.getDatabaseName());
            statement.execute("TRUNCATE TABLE performance_schema.events_statements_summary_by_digest");
            Timer usage = meterRegistry.find("hikaricp.connections.usage").timer();
            long usageCount = usage.count();
            double usageMs = usage.totalTime(TimeUnit.MILLISECONDS);
            long started = System.nanoTime();
            for (long user = firstUser; user < firstUser + REQUESTS; user++) {
                request.accept(user);
            }
            double elapsedMs = (System.nanoTime() - started) / 1e6;
            long usages = usage.count() - usageCount;
            double heldMs = usage.totalTime(TimeUnit.MILLISECONDS) - usageMs;
            System.out.printf("D132-PROBE %s requests=%d wall_ms_per_request=%.3f usages_per_request=%.2f "
                            + "hold_ms_per_usage=%.3f%n",
                    name, REQUESTS, elapsedMs / REQUESTS, (double) usages / REQUESTS, heldMs / Math.max(1, usages));
            printDigests(statement, name);
        }
    }

    private static void printDigests(Statement statement, String name) throws Exception {
        double calls = 0;
        double serverMs = 0;
        try (ResultSet rows = statement.executeQuery("SELECT LEFT(DIGEST_TEXT, 110) AS digest, COUNT_STAR AS calls, "
                + "SUM_TIMER_WAIT / 1e9 AS total_ms FROM performance_schema.events_statements_summary_by_digest "
                + "WHERE SCHEMA_NAME = DATABASE() AND DIGEST_TEXT NOT LIKE '%performance_schema%' "
                + "ORDER BY COUNT_STAR DESC, SUM_TIMER_WAIT DESC")) {
            while (rows.next()) {
                calls += rows.getLong("calls");
                serverMs += rows.getDouble("total_ms");
                System.out.printf("D132-PROBE %s digest per_request=%.2f server_ms=%.3f %s%n", name,
                        rows.getLong("calls") / (double) REQUESTS, rows.getDouble("total_ms") / REQUESTS,
                        rows.getString("digest").replaceAll("\\s+", " "));
            }
        }
        System.out.printf("D132-PROBE %s statements_per_request=%.2f server_ms_per_request=%.3f%n",
                name, calls / REQUESTS, serverMs / REQUESTS);
    }

    private static Connection root() throws Exception {
        return DriverManager.getConnection(SharedContainers.MYSQL.getJdbcUrl(), "root", SharedContainers.MYSQL.getPassword());
    }
}
