package com.peekcart.product.infrastructure;

import com.peekcart.global.lock.DistributedLockManager;
import com.peekcart.product.application.StockReservationService;
import com.peekcart.product.domain.model.Category;
import com.peekcart.product.domain.model.Inventory;
import com.peekcart.product.domain.model.Product;
import com.peekcart.product.domain.model.ReservationStatus;
import com.peekcart.product.domain.model.StockReservation;
import com.peekcart.product.domain.repository.InventoryRepository;
import com.peekcart.product.domain.repository.StockReservationRepository;
import com.peekcart.product.infrastructure.kafka.StockReservationConsumer;
import com.peekcart.support.AbstractIntegrationTest;
import com.peekcart.support.SharedContainers;
import jakarta.persistence.EntityManager;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Import;
import org.springframework.dao.QueryTimeoutException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.context.bean.override.mockito.MockitoSpyBean;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import java.io.PrintWriter;
import java.io.StringWriter;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.SocketTimeoutException;
import java.util.Properties;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.CyclicBarrier;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;

/**
 * <b>consumer 경계</b>의 재고 동시성 계약 가드 (ADR-0051 D1 · D3, 분산 락 없음은 D-025).
 *
 * <p><b>이 테스트는 세 번 쓰였다.</b> 처음에는 분산 락이 전원 획득되면서도 커밋은 낙관락으로 충돌한다는 결함의 재현이었다
 * (락 해제가 커밋보다 먼저였다). 분산 락을 제거한 뒤(ADR-0025 D1)에는 같은 시나리오가 "충돌이 나도 재고가 깨지지 않는다" 는
 * 가드였다. 재고를 조건부 UPDATE 로 바꾼 지금(ADR-0051)은 <b>충돌 자체가 없고</b> DB 행 잠금이 줄을 세운다는 가드다.
 *
 * <p><b>왜 바깥 트랜잭션이 있는 경로여야 하는가.</b> consumer 의 {@code @Transactional} 아래 서비스들이 REQUIRED 로 참여해
 * 물리 트랜잭션이 하나다. 그 경계에서만 행 잠금이 커밋까지 유지된다. 그래서 consumer 빈을 <b>직접</b> 호출한다. Kafka 를
 * 거치지 않지만 트랜잭션 경계는 같다.
 *
 * <p><b>결정적 경합 만들기.</b> 예약 원장 조회(차감 UPDATE 직전)에 배리어를 걸어 모든 스레드를 "멱등 기록은 끝났고 재고
 * 문장은 아직" 지점에 모은다. 커밋 직전에 모으던 이전 판의 배리어는 첫 UPDATE 가 행 잠금을 쥐어 나머지가 도달하지 못한다.
 * sleep 을 쓰지 않는다.
 */
@SpringBootTest
@TestPropertySource(properties = {
        "spring.flyway.enabled=true",
        "spring.flyway.locations=classpath:db/migration"
})
@Import(SharedContainers.class)
@DisplayName("consumer 경계 재고 동시성 계약 (ADR-0051)")
class StockReservationLockBoundaryIntegrationTest extends AbstractIntegrationTest {

    private static final int CONCURRENT_ORDERS = 5;
    private static final int SCARCE_STOCK = 3;
    private static final int BARRIER_TIMEOUT_SECONDS = 30;

    @Autowired StockReservationConsumer consumer;
    @Autowired ReleaseRunner releaseRunner;
    @Autowired JdbcTemplate jdbc;

    @MockitoSpyBean DistributedLockManager lockManager;
    @MockitoSpyBean StockReservationRepository reservationRepository;
    @MockitoSpyBean InventoryRepository inventoryRepository;

    /** 차감 UPDATE 직전에 스레드를 모으는 배리어. null 이면 비활성. */
    private volatile CyclicBarrier preUpdateBarrier;
    /** 스레드마다 첫 차감 UPDATE 직후(잠금을 쥔 채) 서로를 기다리는 래치. null 이면 비활성. */
    private volatile CountDownLatch firstLockHeld;
    private final java.util.Set<Long> firstUpdateThreads = ConcurrentHashMap.newKeySet();
    private final ConcurrentHashMap<Long, String> phases = new ConcurrentHashMap<>();
    private final ConcurrentLinkedQueue<String> phaseHistory = new ConcurrentLinkedQueue<>();
    private long startedNanos;

    @BeforeEach
    void setUp() {
        cleanDatabase();
        preUpdateBarrier = null;
        firstLockHeld = null;
        firstUpdateThreads.clear();
        phases.clear();
        phaseHistory.clear();
        startedNanos = System.nanoTime();

        doAnswer(invocation -> {
            Long orderId = invocation.getArgument(0);
            Object result = invocation.callRealMethod();
            CyclicBarrier barrier = preUpdateBarrier;
            if (barrier != null) {
                phase(orderId, "waiting pre-update barrier; waiting=" + barrier.getNumberWaiting()
                        + "; broken=" + barrier.isBroken());
                barrier.await(BARRIER_TIMEOUT_SECONDS, TimeUnit.SECONDS);
                phase(orderId, "passed pre-update barrier");
            }
            return result;
        }).when(reservationRepository).findByOrderId(anyLong());

        doAnswer(invocation -> {
            Object result = invocation.callRealMethod();
            CountDownLatch latch = firstLockHeld;
            if (latch != null && firstUpdateThreads.add(Thread.currentThread().getId())) {
                phase(-1, "first stock update done productId=" + invocation.getArgument(0));
                latch.countDown();
                // 정렬이 맞으면 상대는 같은 행에서 잠금을 기다리느라 여기 오지 못한다 → 시간 초과 뒤 진행한다.
                // 정렬이 빠지면 둘 다 서로 다른 행을 쥐고 여기를 통과해 교착에 들어간다.
                latch.await(3, TimeUnit.SECONDS);
            }
            return result;
        }).when(inventoryRepository).decreaseStockIfSufficient(anyLong(), anyInt());
    }

    /**
     * 동시 예약이 충돌 없이 줄을 선다 — 재고 3 에 주문 5: 예약 3 · 재고 부족 2 · 예외 0 · 음수 0.
     *
     * <p>모두 같은 순간에 차감 문장에 들어가도 조건 {@code stock >= :q} 가 DB 에서 판정되므로 초과 판매가 없고, 재고 부족은
     * 예외가 아니라 FAILED 원장과 {@code OUT_OF_STOCK} 결과로 첫 전달에서 정해진다.
     */
    @Test
    @DisplayName("동시 예약은 충돌 없이 줄을 선다 — 재고 3 · 주문 5: 예약 3 · 재고 부족 2 · 예외 0 · 음수 0")
    void concurrentReservations_queueWithoutConflict() throws Exception {
        Long productId = createProduct(SCARCE_STOCK);
        preUpdateBarrier = new CyclicBarrier(CONCURRENT_ORDERS, () -> phase(-1, "barrier generation completed"));

        ConcurrentLinkedQueue<String> failures = new ConcurrentLinkedQueue<>();
        CountDownLatch done = new CountDownLatch(CONCURRENT_ORDERS);
        ExecutorService executor = Executors.newFixedThreadPool(CONCURRENT_ORDERS);
        long completionDeadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(BARRIER_TIMEOUT_SECONDS + 30L);
        for (int i = 0; i < CONCURRENT_ORDERS; i++) {
            long orderId = 1000L + i;
            executor.submit(() -> {
                try {
                    phase(orderId, "entering consumer");
                    consumer.handleOrderCreated(orderCreatedMessage("evt-" + orderId, orderId, new long[][]{{productId, 1}}));
                    phase(orderId, "consumer committed");
                } catch (Throwable t) {
                    StringWriter trace = new StringWriter();
                    t.printStackTrace(new PrintWriter(trace));
                    failures.add("orderId=" + orderId + ", last=" + phases.get(orderId) + "\n" + trace);
                } finally {
                    done.countDown();
                }
            });
        }
        try {
            if (!done.await(10, TimeUnit.SECONDS)) {
                captureDiagnostics();
                assertThat(done.await(Math.max(0, completionDeadline - System.nanoTime()), TimeUnit.NANOSECONDS))
                        .as("worker completion; history=%s; failures=%s", phaseHistory, failures).isTrue();
            }
        } finally {
            executor.shutdownNow();
            assertThat(executor.awaitTermination(10, TimeUnit.SECONDS)).as("worker cleanup; phases=%s", phases).isTrue();
        }

        assertThat(failures).as("재고 경로에 충돌 · 재시도 대상 예외가 없어야 한다; history=%s", phaseHistory).isEmpty();
        assertThat(statusCount("RESERVED")).isEqualTo(SCARCE_STOCK);
        assertThat(statusCount("FAILED")).isEqualTo(CONCURRENT_ORDERS - SCARCE_STOCK);
        assertThat(stock(productId)).as("음수 재고 0").isZero();
        assertThat(SCARCE_STOCK - stock(productId))
                .as("원장 불변식: 초기 − 최종 = 예약 원장의 수량 합")
                .isEqualTo(reservedQuantity(productId));
        assertThat(jdbc.queryForObject(
                "SELECT COUNT(*) FROM outbox_events WHERE event_type = 'stock.reservation.result'", Integer.class))
                .as("주문마다 결과 하나").isEqualTo(CONCURRENT_ORDERS);
    }

    /**
     * 품목 순서가 반대인 다품목 주문 둘이 동시에 와도 교착 없이 둘 다 예약된다 (ADR-0051 D3).
     *
     * <p>각 스레드가 첫 차감 UPDATE 로 잠금을 쥔 채 상대를 기다리게 한다. productId 오름차순이면 둘 다 같은 행을 먼저 잡으려 해
     * 한쪽이 기다리고, 기다리지 않은 쪽은 래치 시간 초과 뒤 진행한다. 순서가 받은 대로면 서로 다른 행을 쥐고 상대 행을 기다리는
     * 교착이 되어 한쪽이 롤백된다.
     */
    @Test
    @DisplayName("역순 다품목 주문 둘이 동시에 와도 교착 없이 둘 다 예약된다 — productId 오름차순 차감")
    void reversedMultiItemOrders_doNotDeadlock() throws Exception {
        Long first = createProduct(10);
        Long second = createProduct(10);
        assertThat(first).isLessThan(second);
        firstLockHeld = new CountDownLatch(2);

        ExecutorService executor = Executors.newFixedThreadPool(2);
        try {
            var forward = executor.submit(() -> consumer.handleOrderCreated(
                    orderCreatedMessage("evt-2001", 2001L, new long[][]{{first, 1}, {second, 1}})));
            var reversed = executor.submit(() -> consumer.handleOrderCreated(
                    orderCreatedMessage("evt-2002", 2002L, new long[][]{{second, 1}, {first, 1}})));
            forward.get(30, TimeUnit.SECONDS);
            reversed.get(30, TimeUnit.SECONDS);
        } finally {
            executor.shutdownNow();
            assertThat(executor.awaitTermination(10, TimeUnit.SECONDS)).isTrue();
        }

        assertThat(statusCount("RESERVED")).isEqualTo(2);
        assertThat(stock(first)).isEqualTo(8);
        assertThat(stock(second)).isEqualTo(8);
    }

    /**
     * 회귀 가드 — 재고를 바꾸는 경로(차감 · 복구)가 분산 락을 잡지 않는다 (D-025).
     *
     * <p>누군가 재고 경로에 락을 다시 끼워 넣는 것을 이 테스트가 막는다. 락은 consumer 트랜잭션 안에서 커밋보다 먼저 풀려
     * 직렬화에 기여하지 못한다.
     */
    @Test
    @DisplayName("회귀 가드 — 차감 · 복구 경로 모두 분산 락을 잡지 않는다")
    void inventoryPathsTakeNoDistributedLock() {
        Long productId = createProduct(100);

        consumer.handleOrderCreated(orderCreatedMessage("evt-order-3000", 3000L, new long[][]{{productId, 4}}));
        assertThat(reservationRepository.findByOrderId(3000L)).isPresent()
                .get().extracting(StockReservation::getStatus).isEqualTo(ReservationStatus.RESERVED);

        releaseRunner.release(3000L);

        verify(lockManager, never()).tryLock(anyString(), anyLong(), anyLong(), any(TimeUnit.class));
        verify(lockManager, never()).unlock(anyString());
        assertThat(stock(productId)).as("차감 후 복구가 정상 동작 — 락 없이").isEqualTo(100);
    }

    @Test
    void diagnosticSocketReadHasFiniteTimeout() throws Exception {
        var inspector = lockInspector("jdbc:mysql://127.0.0.1:1/unused");
        var properties = ((DriverManagerDataSource) inspector.getDataSource()).getConnectionProperties();
        assertThat(properties.getProperty("connectTimeout")).isEqualTo("2000");
        assertThat(properties.getProperty("socketTimeout")).isEqualTo("2000");
        try (var server = new ServerSocket(0, 1, InetAddress.getLoopbackAddress())) {
            var release = new CountDownLatch(1);
            var serverPool = Executors.newSingleThreadExecutor();
            serverPool.submit(() -> {
                try (var socket = server.accept()) {
                    release.await(10, TimeUnit.SECONDS); // Accept TCP but send no MySQL handshake.
                }
                return null;
            });
            long started = System.nanoTime();
            try {
                var stalled = lockInspector("jdbc:mysql://127.0.0.1:" + server.getLocalPort() + "/unused");
                assertThatThrownBy(() -> stalled.queryForObject("SELECT 1", Integer.class))
                        .hasRootCauseInstanceOf(SocketTimeoutException.class);
                assertThat(System.nanoTime() - started).isLessThan(TimeUnit.SECONDS.toNanos(10));
            } finally {
                release.countDown();
                server.close();
                serverPool.shutdownNow();
                assertThat(serverPool.awaitTermination(5, TimeUnit.SECONDS)).isTrue();
            }
        }
    }

    @Test
    void diagnosticQueryHasFiniteTimeout() {
        var inspector = lockInspector(SharedContainers.MYSQL.getJdbcUrl());
        assertThat(inspector.getQueryTimeout()).isEqualTo(1);
        long started = System.nanoTime();
        assertThatThrownBy(() -> inspector.execute("SELECT SLEEP(10)"))
                .isInstanceOf(QueryTimeoutException.class);
        assertThat(System.nanoTime() - started).isLessThan(TimeUnit.SECONDS.toNanos(10));
    }

    private JdbcTemplate lockInspector(String jdbcUrl) {
        var dataSource = new DriverManagerDataSource(jdbcUrl, "root", SharedContainers.MYSQL.getPassword());
        var connectionProperties = new Properties();
        connectionProperties.setProperty("connectTimeout", "2000");
        connectionProperties.setProperty("socketTimeout", "2000");
        dataSource.setConnectionProperties(connectionProperties);
        var inspector = new JdbcTemplate(dataSource);
        inspector.setQueryTimeout(1);
        return inspector;
    }

    private void captureDiagnostics() {
        System.out.println("RESERVATION_DIAGNOSTIC history=" + phaseHistory);
        try {
            var inspector = lockInspector(SharedContainers.MYSQL.getJdbcUrl());
            System.out.println("RESERVATION_DIAGNOSTIC locks=" + inspector.queryForList("""
                    SELECT r.OBJECT_NAME, r.INDEX_NAME, r.LOCK_TYPE, r.LOCK_MODE,
                           r.LOCK_DATA, r.THREAD_ID AS requesting_thread,
                           b.THREAD_ID AS blocking_thread
                    FROM performance_schema.data_lock_waits w
                    JOIN performance_schema.data_locks r ON r.ENGINE_LOCK_ID=w.REQUESTING_ENGINE_LOCK_ID
                    JOIN performance_schema.data_locks b ON b.ENGINE_LOCK_ID=w.BLOCKING_ENGINE_LOCK_ID
                    """));
            System.out.println("RESERVATION_DIAGNOSTIC transactions=" + inspector.queryForList(
                    "SELECT trx_id,trx_state,trx_started,trx_wait_started,trx_query FROM information_schema.INNODB_TRX"));
        } catch (RuntimeException failure) {
            diagnosticFailure("database", failure);
        }
        try {
            for (var thread : java.lang.management.ManagementFactory.getThreadMXBean().dumpAllThreads(true, true)) {
                if (thread.getThreadName().startsWith("pool-")) {
                    System.out.println("RESERVATION_DIAGNOSTIC thread=" + thread
                            + "; fullStack=" + java.util.Arrays.toString(thread.getStackTrace()));
                }
            }
        } catch (RuntimeException failure) {
            diagnosticFailure("threads", failure);
        }
    }

    private void diagnosticFailure(String surface, RuntimeException failure) {
        StringWriter trace = new StringWriter();
        failure.printStackTrace(new PrintWriter(trace));
        phase(-1, "diagnostic " + surface + " failed: " + trace);
        System.out.println("RESERVATION_DIAGNOSTIC " + surface + " failed: " + trace);
    }

    private void phase(long orderId, String step) {
        String observation = "elapsedMs=" + TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - startedNanos)
                + "; orderId=" + orderId + "; " + step + "; thread=" + Thread.currentThread().getName()
                + "; txActive=" + TransactionSynchronizationManager.isActualTransactionActive()
                + "; txReadOnly=" + TransactionSynchronizationManager.isCurrentTransactionReadOnly()
                + "; txName=" + TransactionSynchronizationManager.getCurrentTransactionName();
        phases.put(orderId, observation);
        phaseHistory.add(observation);
    }

    private String orderCreatedMessage(String eventId, long orderId, long[][] items) {
        StringBuilder json = new StringBuilder();
        for (long[] item : items) {
            if (!json.isEmpty()) json.append(',');
            json.append("{\"productId\":").append(item[0]).append(",\"quantity\":").append(item[1]).append('}');
        }
        return """
                {"eventId":"%s","payload":{"orderId":%d,"items":[%s]}}""".formatted(eventId, orderId, json);
    }

    private Long createProduct(int stock) {
        EntityManager em = emf.createEntityManager();
        try {
            em.getTransaction().begin();
            Category category = Category.create("테스트 카테고리", null);
            em.persist(category);
            Product product = Product.create(category, "테스트 상품", "설명", 10_000, null);
            em.persist(product);
            em.persist(Inventory.create(product, stock));
            em.getTransaction().commit();
            return product.getId();
        } finally {
            em.close();
        }
    }

    private int stock(Long productId) {
        return jdbc.queryForObject("SELECT stock FROM inventories WHERE product_id = ?", Integer.class, productId);
    }

    private int statusCount(String status) {
        return jdbc.queryForObject("SELECT COUNT(*) FROM stock_reservations WHERE status = ?", Integer.class, status);
    }

    private int reservedQuantity(Long productId) {
        return jdbc.queryForObject("""
                SELECT COALESCE(SUM(j.quantity), 0) FROM stock_reservations r,
                       JSON_TABLE(r.items, '$[*]' COLUMNS (product_id BIGINT PATH '$.productId', quantity INT PATH '$.quantity')) j
                WHERE r.status = 'RESERVED' AND j.product_id = ?
                """, Integer.class, productId);
    }

    /**
     * release 를 {@code order.cancelled} consumer 와 <b>같은 트랜잭션 경계</b>로 실행하는 테스트 전용 빈.
     * 락 관측만이 목적이므로 메시지 파싱·멱등은 태우지 않고 경계만 동일하게 재현한다.
     */
    @TestConfiguration
    static class ReleaseRunnerConfig {
        @Bean
        ReleaseRunner releaseRunner(StockReservationService service) {
            return new ReleaseRunner(service);
        }
    }

    static class ReleaseRunner {
        private final StockReservationService service;

        ReleaseRunner(StockReservationService service) {
            this.service = service;
        }

        @Transactional
        public void release(long orderId) {
            service.release(orderId);
        }
    }
}
