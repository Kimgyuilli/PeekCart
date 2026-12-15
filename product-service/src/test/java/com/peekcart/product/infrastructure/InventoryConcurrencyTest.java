package com.peekcart.product.infrastructure;

import com.peekcart.global.outbox.dto.ApprovalRecoveryExecutePayload;
import com.peekcart.global.outbox.dto.ReservedItemPayload;
import com.peekcart.product.application.InventoryService;
import com.peekcart.product.application.StockReservationService;
import com.peekcart.product.domain.model.Category;
import com.peekcart.product.domain.model.Inventory;
import com.peekcart.product.domain.model.Product;
import com.peekcart.product.domain.model.ReservationStatus;
import com.peekcart.product.domain.model.StockReservation;
import com.peekcart.product.domain.repository.InventoryRepository;
import com.peekcart.product.domain.repository.StockReservationRepository;
import com.peekcart.support.AbstractIntegrationTest;
import com.peekcart.support.SharedContainers;
import jakarta.persistence.EntityManager;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.test.context.TestPropertySource;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.Callable;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;

/**
 * 재고 조건부 UPDATE 의 계약을 실제 MySQL 에서 본다 (ADR-0051 D1 · D2 · D6).
 *
 * <p>이전 판은 엔티티 차감의 동시 커밋에서 낙관락 충돌이 <b>나야</b> 통과했다(ADR-0025 D1). 지금 재고 경로는 충돌이 없고,
 * 같은 행의 쓰기는 행 잠금으로 줄을 선다. 그래서 여기서 보는 것은 충돌 수가 아니라 <b>충돌 없이 정합</b>하다는 것이다.
 */
@SpringBootTest
@TestPropertySource(properties = {
        "spring.flyway.enabled=true",
        "spring.flyway.locations=classpath:db/migration"
})
@Import(SharedContainers.class)
@DisplayName("재고 조건부 UPDATE 통합 테스트 (ADR-0051)")
class InventoryConcurrencyTest extends AbstractIntegrationTest {

    private static final int THREADS = 10;

    @Autowired InventoryService inventoryService;
    @Autowired InventoryRepository inventoryRepository;
    @Autowired StockReservationService reservationService;
    @Autowired StockReservationRepository reservationRepository;
    @Autowired JdbcTemplate jdbc;
    @Autowired PlatformTransactionManager transactionManager;

    @BeforeEach
    void setUp() {
        cleanDatabase();
    }

    @Test
    @DisplayName("D1: 재고 5 에 동시 차감 10개 — 성공 5 · 거절 5 · 음수 0, 버전은 성공한 문장만큼 오른다")
    void concurrentDecrease_neverGoesNegative() throws Exception {
        Long productId = createProduct(5);

        List<Boolean> results = runConcurrently(() -> inventoryService.decreaseStockIfSufficient(productId, 1));

        assertThat(results).filteredOn(Boolean::booleanValue).hasSize(5);
        assertThat(results).filteredOn(ok -> !ok).hasSize(5);
        assertThat(stock(productId)).isZero();
        assertThat(version(productId)).isEqualTo(5);
    }

    @Test
    @DisplayName("D2: 동시 반환 10개 — lost update 없이 모두 더해진다")
    void concurrentRestore_losesNoUpdate() throws Exception {
        Long productId = createProduct(0);

        runConcurrently(() -> {
            inventoryService.restoreStock(productId, 1);
            return true;
        });

        assertThat(stock(productId)).isEqualTo(THREADS);
        assertThat(version(productId)).isEqualTo(THREADS);
    }

    /**
     * 같은 행의 두 번째 차감은 실패하지 않고 첫 트랜잭션의 커밋을 기다린다. 충돌을 재시도로 흡수하던 구조와 달리 DB 가
     * 줄을 세운다는 것을 InnoDB 의 잠금 대기로 직접 본다.
     */
    @Test
    @DisplayName("D1: 같은 행의 두 번째 차감은 실패 · 재시도 없이 첫 커밋까지 행 잠금으로 기다린다")
    void secondDecreaseWaitsOnRowLockUntilFirstCommits() throws Exception {
        Long productId = createProduct(100);
        TransactionTemplate tx = new TransactionTemplate(transactionManager);
        CountDownLatch locked = new CountDownLatch(1);
        CountDownLatch commit = new CountDownLatch(1);
        ExecutorService pool = Executors.newFixedThreadPool(2);
        try {
            Future<Boolean> first = pool.submit(() -> tx.execute(status -> {
                boolean decreased = inventoryService.decreaseStockIfSufficient(productId, 1);
                locked.countDown();
                awaitLatch(commit);
                return decreased;
            }));
            assertThat(locked.await(10, TimeUnit.SECONDS)).isTrue();
            Future<Boolean> second = pool.submit(() -> inventoryService.decreaseStockIfSufficient(productId, 1));

            await().atMost(Duration.ofSeconds(10)).until(() -> inventoryLockWaits() == 1);
            assertThat(second.isDone()).as("첫 트랜잭션이 커밋 전이라 두 번째 문장은 잠금을 기다린다").isFalse();

            commit.countDown();
            assertThat(first.get(10, TimeUnit.SECONDS)).isTrue();
            assertThat(second.get(10, TimeUnit.SECONDS)).isTrue();
        } finally {
            commit.countDown();
            pool.shutdownNow();
        }
        assertThat(stock(productId)).isEqualTo(98);
    }

    /** {@code clearAutomatically} 가 없으면 같은 트랜잭션이 다시 읽은 엔티티가 UPDATE 전 값이다 (ADR-0051 D6). */
    @Test
    @DisplayName("D6: 같은 트랜잭션에서 차감 · 반환 뒤 다시 읽은 재고는 바뀐 값이다")
    void rereadInSameTransactionSeesUpdatedStock() {
        Long productId = createProduct(100);

        new TransactionTemplate(transactionManager).executeWithoutResult(status -> {
            assertThat(inventoryRepository.findByProductId(productId).orElseThrow().getStock()).isEqualTo(100);

            assertThat(inventoryService.decreaseStockIfSufficient(productId, 7)).isTrue();
            assertThat(inventoryRepository.findByProductId(productId).orElseThrow().getStock()).isEqualTo(93);

            inventoryService.restoreStock(productId, 7);
            assertThat(inventoryRepository.findByProductId(productId).orElseThrow().getStock()).isEqualTo(100);
        });
    }

    /**
     * 승인 복구는 예약 원장 엔티티를 바꾼 뒤({@code releaseForRecovery}) 같은 트랜잭션에서 재고를 더한다. JPQL bulk UPDATE 는
     * 다른 테이블의 대기 변경을 내보내지 않으므로, {@code flushAutomatically} 가 없으면 이어지는 clear 가 원장 해제를 버린다
     * (PR #267 의 flush 누락과 같은 형태, ADR-0051 D6).
     */
    @Test
    @DisplayName("D6: 재고 UPDATE 앞의 원장 엔티티 변경은 clear 에 버려지지 않고 함께 커밋된다")
    void pendingLedgerChangeBeforeStockUpdateSurvives() {
        Long productId = createProduct(100);
        reservationService.reserve(77L, "evt-flush", List.of(new ReservedItemPayload(productId, 10)));
        reservationService.holdForApproval(77L);
        long version = reservationRepository.findByOrderId(77L).orElseThrow().getVersion();

        reservationService.executeRecovery(new ApprovalRecoveryExecutePayload("recovery-flush", 77L, 1, version));

        StockReservation after = reservationRepository.findByOrderId(77L).orElseThrow();
        assertThat(after.getStatus()).isEqualTo(ReservationStatus.RELEASED);
        assertThat(after.getRecoveryId()).isEqualTo("recovery-flush");
        assertThat(stock(productId)).isEqualTo(100);
    }

    private List<Boolean> runConcurrently(Callable<Boolean> work) throws Exception {
        CountDownLatch start = new CountDownLatch(1);
        ExecutorService pool = Executors.newFixedThreadPool(THREADS);
        try {
            List<Future<Boolean>> futures = new ArrayList<>();
            for (int i = 0; i < THREADS; i++) {
                futures.add(pool.submit(() -> {
                    awaitLatch(start);
                    return work.call();
                }));
            }
            start.countDown();
            List<Boolean> results = new ArrayList<>();
            for (Future<Boolean> future : futures) {
                results.add(future.get(30, TimeUnit.SECONDS));
            }
            return results;
        } finally {
            pool.shutdownNow();
        }
    }

    private static void awaitLatch(CountDownLatch latch) {
        try {
            if (!latch.await(30, TimeUnit.SECONDS)) throw new IllegalStateException("latch timeout");
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException(e);
        }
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

    private int version(Long productId) {
        return jdbc.queryForObject("SELECT version FROM inventories WHERE product_id = ?", Integer.class, productId);
    }

    /** 앱 계정은 performance_schema 권한이 없어 root 로 연다(StockReservationLockBoundaryIntegrationTest 와 같은 방식). */
    private long inventoryLockWaits() {
        var root = new JdbcTemplate(new DriverManagerDataSource(
                SharedContainers.MYSQL.getJdbcUrl(), "root", SharedContainers.MYSQL.getPassword()));
        return root.queryForObject("""
                SELECT COUNT(*) FROM performance_schema.data_lock_waits w
                JOIN performance_schema.data_locks r ON r.ENGINE_LOCK_ID = w.REQUESTING_ENGINE_LOCK_ID
                WHERE r.OBJECT_NAME = 'inventories'
                """, Long.class);
    }
}
