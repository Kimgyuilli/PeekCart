package com.peekcart.payment.infrastructure.scheduler;

import com.peekcart.support.FixtureJdbc;
import com.peekcart.payment.application.ApprovalOutcome;
import com.peekcart.payment.application.DispatchClaim;
import com.peekcart.payment.application.PaymentApprovalProperties;
import com.peekcart.payment.application.PaymentApprovalService;
import com.peekcart.payment.domain.model.ApprovalStatus;
import com.peekcart.payment.domain.model.Payment;
import com.peekcart.payment.domain.model.PaymentApproval;
import com.peekcart.payment.domain.model.PaymentStatus;
import com.peekcart.payment.domain.repository.PaymentApprovalRepository;
import com.peekcart.payment.domain.repository.PaymentRepository;
import com.peekcart.payment.infrastructure.toss.ApprovalExecutor;
import com.peekcart.support.AbstractIntegrationTest;
import com.peekcart.support.SharedContainers;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.context.bean.override.mockito.MockitoSpyBean;

import java.time.Duration;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.Supplier;

import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.when;

/**
 * 승인 dispatch 작업 큐 (ADR-0050, D-129 PR-B). 작업자 수명은 테스트가 직접 열고 닫는다 — 컨텍스트의 작업자 빈은
 * {@code app.scheduling.enabled} 기본 off 라 없다(ADR-0029).
 *
 * <p>claim 트랜잭션을 실제로 연 채 붙잡을 때는 claim 이 원장 행을 잠근 다음 결제를 읽는 지점에서 {@link #HOLDER} 스레드만
 * 멈춘다. 그래야 잠금 범위가 운영 경로의 claim 과 같다.
 */
@SpringBootTest
@Import(SharedContainers.class)
@TestPropertySource(properties = {"spring.flyway.enabled=true", "spring.flyway.locations=classpath:db/migration"})
class ApprovalDispatchWorkersIntegrationTest extends AbstractIntegrationTest {

    private static final String HOLDER = "claim-holder";
    private static final long USER = 1L;
    private static final long AMOUNT = 10_000L;

    @Autowired PaymentApprovalService approvalService;
    @Autowired PaymentApprovalRepository approvals;
    @Autowired ApprovalDispatcher dispatcher;
    /** fixture 쓰기는 커밋한다. 풀이 autocommit 을 꺼서 트랜잭션 밖 쓰기는 반납 때 롤백된다(D-128 P9). */
    JdbcTemplate jdbc;

    @Autowired
    void jdbcFixture(javax.sql.DataSource dataSource, org.springframework.transaction.support.TransactionTemplate transactions) {
        jdbc = FixtureJdbc.committing(dataSource, transactions);
    }

    @MockitoSpyBean PaymentRepository payments;
    @MockitoBean ApprovalExecutor executor;

    private final CountDownLatch held = new CountDownLatch(1);
    private final CountDownLatch release = new CountDownLatch(1);
    private final List<ApprovalDispatchWorkers> started = new ArrayList<>();

    @BeforeEach
    void setUp() {
        cleanDatabase();
        doAnswer(call -> {
            if (HOLDER.equals(Thread.currentThread().getName())) {
                held.countDown();
                release.await(30, TimeUnit.SECONDS);
            }
            return call.callRealMethod();
        }).when(payments).findByOrderId(anyLong());
    }

    @AfterEach
    void tearDown() {
        release.countDown();
        started.forEach(ApprovalDispatchWorkers::stop);
    }

    @Test
    @DisplayName("막힘 해소 — PG 호출 하나가 붙잡혀도 나머지 작업자가 다른 승인을 확정한다 (N=4)")
    void slowPgCallHoldsOnlyOneWorker() {
        readyOrders(1, 2, 3, 4);
        CountDownLatch entered = new CountDownLatch(1);
        when(executor.execute(any())).thenAnswer(call -> {
            if (((PaymentApproval) call.getArgument(0)).getOrderId() == 1L) {
                entered.countDown();
                release.await(30, TimeUnit.SECONDS);
            }
            return succeeded();
        });

        start(4);

        await().atMost(Duration.ofSeconds(10)).until(() -> entered.getCount() == 0);
        await().atMost(Duration.ofSeconds(10)).untilAsserted(() -> {
            assertThat(status(2)).isEqualTo(ApprovalStatus.SUCCEEDED);
            assertThat(status(3)).isEqualTo(ApprovalStatus.SUCCEEDED);
            assertThat(status(4)).isEqualTo(ApprovalStatus.SUCCEEDED);
        });
        assertThat(status(1)).isEqualTo(ApprovalStatus.CLAIMED);

        release.countDown();
        await().atMost(Duration.ofSeconds(10)).until(() -> status(1) == ApprovalStatus.SUCCEEDED);
    }

    @Test
    @DisplayName("주문당 1회 — 작업자 4개가 같은 후보 집합을 두고 경쟁해도 주문마다 PG 호출 1회, generation 1")
    void eachOrderIsCalledOnceUnderContention() {
        long[] orders = new long[20];
        for (int i = 0; i < orders.length; i++) {
            orders[i] = i + 1;
        }
        readyOrders(orders);
        Map<Long, AtomicInteger> calls = new ConcurrentHashMap<>();
        when(executor.execute(any())).thenAnswer(call -> {
            calls.computeIfAbsent(((PaymentApproval) call.getArgument(0)).getOrderId(), id -> new AtomicInteger())
                    .incrementAndGet();
            return succeeded();
        });

        start(4);

        await().atMost(Duration.ofSeconds(20)).untilAsserted(() -> {
            for (long order : orders) {
                assertThat(status(order)).isEqualTo(ApprovalStatus.SUCCEEDED);
            }
        });
        assertThat(calls).hasSize(orders.length);
        assertThat(calls.values()).allSatisfy(count -> assertThat(count.get()).isEqualTo(1));
        for (long order : orders) {
            assertThat(approvals.findByOrderId(order).orElseThrow().getGeneration()).isEqualTo(1);
        }
    }

    @Test
    @DisplayName("종료 — 멈춘 뒤 새 claim 이 없고, 마치지 못한 건은 CLAIMED 로 남아 reconcile 이 확정하며 재승인은 0회다")
    void stopStopsNewClaimsAndLeavesInFlightForReconciliation() throws Exception {
        readyOrders(1);
        CountDownLatch entered = new CountDownLatch(1);
        AtomicInteger approvalCalls = new AtomicInteger();
        when(executor.execute(any())).thenAnswer(call -> {
            approvalCalls.incrementAndGet();
            entered.countDown();
            release.await(30, TimeUnit.SECONDS);
            return succeeded();
        });
        ApprovalDispatchWorkers workers = start(2);
        await().atMost(Duration.ofSeconds(10)).until(() -> entered.getCount() == 0);

        CountDownLatch stopped = new CountDownLatch(1);
        workers.stop(stopped::countDown);
        assertThat(workers.isRunning()).isFalse();

        readyOrders(2, 3);
        await().during(Duration.ofMillis(800)).atMost(Duration.ofSeconds(2)).untilAsserted(() -> {
            assertThat(status(2)).isEqualTo(ApprovalStatus.READY);
            assertThat(status(3)).isEqualTo(ApprovalStatus.READY);
        });
        assertThat(stopped.getCount()).as("진행 중인 PG 호출이 끝나기 전에는 멈춤이 끝나지 않는다").isEqualTo(1);

        // 종료 유예 안에 끝나지 못했다고 보고, lease 만료 뒤 reconciliation 이 조회로 확정한다.
        jdbc.update("UPDATE payment_approvals SET claimed_at = ? WHERE order_id = 1", LocalDateTime.now().minusMinutes(10));
        PaymentApproval recovered = approvalService.claimForReconcile(1L).orElseThrow();
        approvalService.finalizeApproval(1L, recovered.getGeneration(),
                ApprovalOutcome.succeeded("카드", LocalDateTime.now(), "{}"), 0);

        release.countDown();
        assertThat(stopped.await(10, TimeUnit.SECONDS)).isTrue();
        assertThat(approvalCalls.get()).isEqualTo(1);
        PaymentApproval closed = approvals.findByOrderId(1L).orElseThrow();
        assertThat(closed.getStatus()).isEqualTo(ApprovalStatus.SUCCEEDED);
        assertThat(closed.getGeneration()).isEqualTo(2);
        assertThat(payments.findByOrderId(1L).orElseThrow().getStatus()).isEqualTo(PaymentStatus.APPROVED);
    }

    @Test
    @DisplayName("건너뛰기 — 다른 claim 이 잡은 행을 기다리지 않고 다음 후보를 claim 한다 (SKIP LOCKED)")
    void skipsRowLockedByAnotherClaim() throws Exception {
        readyOrders(1, 2);
        FutureTask<DispatchClaim> holder = holdClaim();

        DispatchClaim next = within(approvalService::claimNextReady);

        assertThat(next.claimed()).get().extracting(PaymentApproval::getOrderId).isEqualTo(2L);
        release.countDown();
        assertThat(holder.get(10, TimeUnit.SECONDS).claimed()).get()
                .extracting(PaymentApproval::getOrderId).isEqualTo(1L);
    }

    @Test
    @DisplayName("회신 경합 — claim 이 행을 잡은 동안 회신 전이(더 오래된 대기 포함) · 신규 접수 · 주문 취소가 막히지 않는다")
    void claimDoesNotBlockReplyTransitionsOrAdmission() throws Exception {
        readyOrders(1);
        waitingOrder(5);
        jdbc.update("UPDATE payment_approvals SET requested_at = ? WHERE order_id = 5", LocalDateTime.now().minusHours(1));
        waitingOrder(6);
        Payment admission = readyPayment(7);
        FutureTask<DispatchClaim> holder = holdClaim();

        within(() -> {
            approvalService.applyStockApprovalResult(5L, true);
            return null;
        });
        within(() -> {
            approvalService.applyStockApprovalResult(6L, true);
            return null;
        });
        within(() -> approvalService.beginApproval(USER, 7L, "key-7", AMOUNT, admission.getPgOrderId()));
        within(() -> {
            Payment cancelled = payments.findByOrderId(1L).orElseThrow();
            cancelled.cancelBeforePayment();
            return payments.save(cancelled);
        });

        assertThat(status(5)).isEqualTo(ApprovalStatus.READY);
        assertThat(status(6)).isEqualTo(ApprovalStatus.READY);
        assertThat(status(7)).isEqualTo(ApprovalStatus.WAITING_STOCK);
        release.countDown();
        // 붙잡혀 있던 claim 은 취소된 결제를 보고 PG 없이 닫는다.
        assertThat(holder.get(10, TimeUnit.SECONDS).claimed()).isEmpty();
        assertThat(status(1)).isEqualTo(ApprovalStatus.FAILED);
    }

    /** {@link #HOLDER} 스레드에서 claim 을 시작하고, 원장 행을 잠근 채 멈출 때까지 기다린다. */
    private FutureTask<DispatchClaim> holdClaim() throws InterruptedException {
        FutureTask<DispatchClaim> task = new FutureTask<>(approvalService::claimNextReady);
        Thread thread = new Thread(task, HOLDER);
        thread.setDaemon(true);
        thread.start();
        assertThat(held.await(10, TimeUnit.SECONDS)).as("claim 이 원장 행을 잡지 못했다").isTrue();
        return task;
    }

    /** 잠금을 기다리면 lock wait timeout(50초)보다 훨씬 먼저 실패하게 5초 안에 끝나야 한다. */
    private static <T> T within(Supplier<T> action) throws Exception {
        FutureTask<T> task = new FutureTask<>(action::get);
        Thread thread = new Thread(task, "contender");
        thread.setDaemon(true);
        thread.start();
        return task.get(5, TimeUnit.SECONDS);
    }

    private ApprovalDispatchWorkers start(int concurrency) {
        PaymentApprovalProperties properties = new PaymentApprovalProperties();
        properties.getApproval().setDispatchConcurrency(concurrency);
        properties.getApproval().setDispatchIntervalMs(50);
        ApprovalDispatchWorkers workers = new ApprovalDispatchWorkers(dispatcher, properties);
        started.add(workers);
        workers.start();
        return workers;
    }

    private void readyOrders(long... orders) {
        for (long order : orders) {
            waitingOrder(order);
            approvalService.applyStockApprovalResult(order, true);
        }
    }

    private void waitingOrder(long order) {
        Payment payment = readyPayment(order);
        approvalService.beginApproval(USER, order, "key-" + order, AMOUNT, payment.getPgOrderId());
    }

    private Payment readyPayment(long order) {
        Payment payment = Payment.create(order, USER, AMOUNT);
        payment.markReadyForPayment(LocalDateTime.now().plusMinutes(15));
        return payments.save(payment);
    }

    private ApprovalStatus status(long order) {
        return approvals.findByOrderId(order).orElseThrow().getStatus();
    }

    private static ApprovalExecutor.CallResult succeeded() {
        return new ApprovalExecutor.CallResult(ApprovalOutcome.succeeded("카드", LocalDateTime.now(), "{}"), 1);
    }
}
