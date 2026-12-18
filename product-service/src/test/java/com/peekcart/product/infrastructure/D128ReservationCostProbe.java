package com.peekcart.product.infrastructure;

import com.peekcart.support.FixtureJdbc;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.peekcart.global.outbox.dto.KafkaEventEnvelope;
import com.peekcart.global.outbox.dto.OrderCreatedPayload;
import com.peekcart.global.outbox.dto.OrderItemPayload;
import com.peekcart.product.domain.model.Category;
import com.peekcart.product.domain.model.Inventory;
import com.peekcart.product.domain.model.Product;
import com.peekcart.support.AbstractIntegrationTest;
import com.peekcart.support.IntegrationTestConfig;
import com.peekcart.support.SharedContainers;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Timer;
import jakarta.persistence.EntityManager;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.kafka.config.KafkaListenerEndpointRegistry;
import org.springframework.kafka.config.TopicBuilder;
import org.springframework.kafka.core.KafkaAdmin;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.listener.ConcurrentMessageListenerContainer;
import org.springframework.kafka.listener.MessageListenerContainer;
import org.springframework.test.annotation.DirtiesContext;
import org.springframework.test.context.TestPropertySource;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.Statement;
import java.time.Duration;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;

import static org.awaitility.Awaitility.await;

/**
 * D-128 P3 — product 예약 소비의 레코드당 비용 구성을 로컬에서 잰다. <b>측정용 probe 이고 계약 시험이 아니다.</b>
 * 정규 {@code test} 목록에 넣지 않고 전용 태스크 {@code costProbeTest} 로만 돈다(skip 으로 남기면 flyway-contract 증적이
 * 실패로 읽는다, D-130). 수치는 GKE 로 옮기지 않는다 — 레코드당 문장 수와
 * 시간의 비율만 쓴다(docs/plans/D-128.md P3).
 *
 * <pre>./gradlew :product-service:costProbeTest -i | grep D128-PROBE</pre>
 */
@SpringBootTest
@TestPropertySource(properties = {
        "spring.flyway.enabled=true", "spring.flyway.locations=classpath:db/migration",
        // ADR-0029: 리스너 처리 자체가 재는 대상이라 켠다. 수명은 아래 @DirtiesContext 로 이 클래스에 가둔다.
        "app.kafka.listener.enabled=true"
})
@Import({IntegrationTestConfig.class, SharedContainers.class})
@DirtiesContext(classMode = DirtiesContext.ClassMode.AFTER_CLASS)
@Tag("cost-probe")
class D128ReservationCostProbe extends AbstractIntegrationTest {

    private static final String TOPIC = "order.created";
    private static final String TIMER_NAME = "product-svc-order-created-group-0";
    private static final int PRODUCTS = 200;
    private static final int WARMUP = 300;
    private static final int RECORDS = 1500;

    @Autowired KafkaListenerEndpointRegistry registry;
    @Autowired KafkaTemplate<String, String> template;
    @Autowired KafkaAdmin kafkaAdmin;
    @Autowired ObjectMapper mapper;
    @Autowired MeterRegistry meterRegistry;
    /** fixture 쓰기는 커밋한다. 풀이 autocommit 을 꺼서 트랜잭션 밖 쓰기는 반납 때 롤백된다(D-128 P9). */
    JdbcTemplate jdbc;

    @Autowired
    void jdbcFixture(javax.sql.DataSource dataSource, org.springframework.transaction.support.TransactionTemplate transactions) {
        jdbc = FixtureJdbc.committing(dataSource, transactions);
    }

    private final List<Long> productIds = new ArrayList<>();
    private long nextOrderId = 1;

    @BeforeEach
    void prepare() {
        cleanDatabase();
        kafkaAdmin.createOrModifyTopics(TopicBuilder.name(TOPIC).partitions(3).replicas(1).build());
        cleanKafkaTopics(SharedContainers.KAFKA.getBootstrapServers(), TOPIC);
        EntityManager em = emf.createEntityManager();
        try {
            em.getTransaction().begin();
            Category category = Category.create("d128 probe", null);
            em.persist(category);
            for (int i = 0; i < PRODUCTS; i++) {
                Product product = Product.create(category, "d128-" + i, "probe", 10_000, null);
                em.persist(product);
                em.persist(Inventory.create(product, 1_000_000));
                productIds.add(product.getId());
            }
            em.getTransaction().commit();
        } finally {
            em.close();
        }
        // 컨텍스트가 뜰 때 리스너는 파티션이 늘기 전의 토픽을 구독했다. 늘어난 파티션은 metadata 갱신(기본 5분) 전까지 받지
        // 못하므로(D-107 ②) 이 리스너만 다시 켜서 새 metadata 로 구독하게 한다.
        MessageListenerContainer listener = registry.getListenerContainer("product-svc-order-created-group");
        listener.stop();
        // 레코드당 비용은 단일 스레드로 잰다(판정의 로컬 기준 LOCAL 이 이 값이다). 운영 동시성(ADR-0052 D2)이면 자식마다 타이머가
        // 갈려 TIMER_NAME(-0) 하나로는 건수가 모자라고, 스레드끼리 DB 를 나눠 써 단일 스레드 값이 아니다.
        ((ConcurrentMessageListenerContainer<?, ?>) listener).setConcurrency(1);
        listener.start();
        awaitListenerAssignment(registry);
    }

    @Test
    void measureReservationCost() throws Exception {
        sendAndAwait(WARMUP);   // JIT · 커넥션 풀 · 캐시를 데운다. 분석에서 뺀다.

        truncateStatementDigests();
        Timer timer = timer();
        long countBefore = timer.count();
        double secondsBefore = timer.totalTime(TimeUnit.SECONDS);
        long started = System.nanoTime();
        sendAndAwait(RECORDS);
        double wall = (System.nanoTime() - started) / 1e9;
        long records = timer.count() - countBefore;
        double listenerSeconds = timer.totalTime(TimeUnit.SECONDS) - secondsBefore;

        System.out.printf("D128-PROBE product records=%d wall_s=%.2f throughput_per_s=%.1f listener_mean_ms=%.2f%n",
                records, wall, records / wall, listenerSeconds / records * 1000);
        printStatementDigests(records);
    }

    private void sendAndAwait(int count) throws Exception {
        long target = countReservations() + count;
        List<CompletableFuture<?>> sends = new ArrayList<>();
        for (int i = 0; i < count; i++) {
            long orderId = nextOrderId++;
            long productId = productIds.get((int) (orderId % PRODUCTS));
            OrderCreatedPayload payload = new OrderCreatedPayload(orderId, "D128-" + orderId, 1L, 10_000L,
                    List.of(new OrderItemPayload(productId, 1, 10_000L)), "probe", "probe");
            String envelope = mapper.writeValueAsString(
                    new KafkaEventEnvelope(UUID.randomUUID().toString(), TOPIC, LocalDateTime.now(), payload));
            sends.add(template.send(TOPIC, Long.toString(orderId), envelope));
        }
        CompletableFuture.allOf(sends.toArray(CompletableFuture[]::new)).orTimeout(30, TimeUnit.SECONDS).join();
        await().atMost(Duration.ofMinutes(5)).pollInterval(Duration.ofMillis(200)).until(() -> countReservations() >= target);
    }

    private long countReservations() {
        Long n = jdbc.queryForObject("SELECT COUNT(*) FROM stock_reservations", Long.class);
        return n == null ? 0 : n;
    }

    private Timer timer() {
        return await().atMost(Duration.ofSeconds(10)).until(
                () -> meterRegistry.find("spring.kafka.listener").tag("name", TIMER_NAME).tag("result", "success").timer(),
                found -> found != null);
    }

    private static Connection root() throws Exception {
        return DriverManager.getConnection(SharedContainers.MYSQL.getJdbcUrl(), "root", SharedContainers.MYSQL.getPassword());
    }

    private static void truncateStatementDigests() throws Exception {
        try (Connection connection = root(); Statement statement = connection.createStatement()) {
            statement.execute("TRUNCATE TABLE performance_schema.events_statements_summary_by_digest");
        }
    }

    /** 이 스키마의 문장 묶음별 레코드당 횟수와 레코드당 시간(ms). 서버 안 실행 시간이라 네트워크 왕복은 빠진다. */
    private static void printStatementDigests(long records) throws Exception {
        String sql = "SELECT LEFT(DIGEST_TEXT, 90) AS digest, COUNT_STAR AS calls, SUM_TIMER_WAIT / 1e9 AS total_ms "
                + "FROM performance_schema.events_statements_summary_by_digest "
                + "WHERE SCHEMA_NAME = DATABASE() ORDER BY SUM_TIMER_WAIT DESC";
        double totalCalls = 0;
        double totalMs = 0;
        try (Connection connection = root(); Statement statement = connection.createStatement()) {
            statement.execute("USE " + SharedContainers.MYSQL.getDatabaseName());
            try (ResultSet rows = statement.executeQuery(sql)) {
                while (rows.next()) {
                    long calls = rows.getLong("calls");
                    double ms = rows.getDouble("total_ms");
                    totalCalls += calls;
                    totalMs += ms;
                    System.out.printf("D128-PROBE product digest per_record_calls=%.2f per_record_ms=%.3f %s%n",
                            (double) calls / records, ms / records, rows.getString("digest").replaceAll("\\s+", " "));
                }
            }
        }
        System.out.printf("D128-PROBE product statements_per_record=%.2f db_ms_per_record=%.3f%n",
                totalCalls / records, totalMs / records);
    }
}
