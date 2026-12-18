package com.peekcart.payment.infrastructure.scheduler;

import com.peekcart.support.FixtureJdbc;
import com.peekcart.payment.application.PaymentRefundService;
import com.peekcart.payment.application.RefundProperties;
import com.peekcart.payment.domain.model.Payment;
import com.peekcart.payment.domain.model.PaymentRefund;
import com.peekcart.payment.domain.model.PaymentStatus;
import com.peekcart.payment.domain.model.RefundStatus;
import com.peekcart.payment.domain.repository.PaymentRefundRepository;
import com.peekcart.payment.domain.repository.PaymentRepository;
import com.peekcart.payment.infrastructure.toss.TossOutcome;
import com.peekcart.payment.infrastructure.toss.TossPaymentClient;
import com.peekcart.support.AbstractIntegrationTest;
import com.peekcart.support.SharedContainers;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.ApplicationContext;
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
import java.util.Optional;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * 환불 dispatch 작업 큐 (ADR-0050 환불 적용, D-129 PR-C). 실행기는 실제 {@code RefundExecutor} 이고 PG 클라이언트만 대역이다.
 *
 * <p>claim 트랜잭션을 연 채 붙잡을 때는 claim 이 행을 잠근 다음 CAS 로 CLAIMED 를 쓰는 지점에서 {@link #HOLDER} 스레드만
 * 멈춘다. 그래야 잠금 범위가 운영 경로의 claim 과 같다.
 */
@SpringBootTest
@Import(SharedContainers.class)
@TestPropertySource(properties = {"spring.flyway.enabled=true", "spring.flyway.locations=classpath:db/migration"})
class RefundDispatchWorkersIntegrationTest extends AbstractIntegrationTest {

    private static final String HOLDER = "refund-claim-holder";

    @Autowired PaymentRefundService refundService;
    @Autowired RefundDispatcher dispatcher;
    @Autowired PaymentRepository payments;
    @Autowired ApplicationContext context;
    /** fixture 쓰기는 커밋한다. 풀이 autocommit 을 꺼서 트랜잭션 밖 쓰기는 반납 때 롤백된다(D-128 P9). */
    JdbcTemplate jdbc;

    @Autowired
    void jdbcFixture(javax.sql.DataSource dataSource, org.springframework.transaction.support.TransactionTemplate transactions) {
        jdbc = FixtureJdbc.committing(dataSource, transactions);
    }

    @MockitoSpyBean PaymentRefundRepository refunds;
    @MockitoBean TossPaymentClient pg;

    private final CountDownLatch held = new CountDownLatch(1);
    private final CountDownLatch release = new CountDownLatch(1);
    private final List<DispatchWorkers> started = new ArrayList<>();

    @BeforeEach
    void setUp() {
        cleanDatabase();
        doAnswer(call -> {
            if (HOLDER.equals(Thread.currentThread().getName())) {
                held.countDown();
                release.await(30, TimeUnit.SECONDS);
            }
            return call.callRealMethod();
        }).when(refunds).claimRequested(anyLong(), any(LocalDateTime.class));
    }

    @AfterEach
    void tearDown() {
        release.countDown();
        started.forEach(DispatchWorkers::stop);
    }

    @Test
    @DisplayName("막힘 해소 — PG 취소 하나가 붙잡혀도 나머지 작업자가 다른 환불을 확정한다")
    void slowCancelHoldsOnlyOneWorker() {
        requestRefunds(1, 2, 3);
        CountDownLatch entered = new CountDownLatch(1);
        when(pg.cancel(anyString(), anyString(), anyString())).thenAnswer(call -> {
            if ("key-1".equals(call.getArgument(0))) {
                entered.countDown();
                release.await(30, TimeUnit.SECONDS);
            }
            return TossOutcome.succeeded("{\"status\":\"CANCELED\"}");
        });

        start(3);

        await().atMost(Duration.ofSeconds(10)).until(() -> entered.getCount() == 0);
        await().atMost(Duration.ofSeconds(10)).untilAsserted(() -> {
            assertThat(status(2)).isEqualTo(RefundStatus.SUCCEEDED);
            assertThat(status(3)).isEqualTo(RefundStatus.SUCCEEDED);
        });
        assertThat(status(1)).isEqualTo(RefundStatus.CLAIMED);

        release.countDown();
        await().atMost(Duration.ofSeconds(10)).until(() -> status(1) == RefundStatus.SUCCEEDED);
    }

    @Test
    @DisplayName("주문당 1회 — 작업자 3개가 같은 후보 집합을 두고 경쟁해도 환불마다 PG 취소 1회, generation 1")
    void eachRefundIsCancelledOnceUnderContention() {
        long[] orders = {1, 2, 3, 4, 5, 6, 7, 8, 9, 10};
        requestRefunds(orders);
        Map<String, AtomicInteger> calls = new ConcurrentHashMap<>();
        when(pg.cancel(anyString(), anyString(), anyString())).thenAnswer(call -> {
            calls.computeIfAbsent(call.getArgument(0), key -> new AtomicInteger()).incrementAndGet();
            return TossOutcome.succeeded("{\"status\":\"CANCELED\"}");
        });

        start(3);

        await().atMost(Duration.ofSeconds(20)).untilAsserted(() -> {
            for (long order : orders) {
                assertThat(status(order)).isEqualTo(RefundStatus.SUCCEEDED);
            }
        });
        assertThat(calls).hasSize(orders.length);
        assertThat(calls.values()).allSatisfy(count -> assertThat(count.get()).isEqualTo(1));
        for (long order : orders) {
            assertThat(refunds.findByOrderId(order).orElseThrow().getGeneration()).isEqualTo(1);
        }
    }

    @Test
    @DisplayName("건너뛰기 — 다른 claim 이 잡은 행을 기다리지 않고 다음 환불을 claim 한다 (SKIP LOCKED)")
    void skipsRowLockedByAnotherClaim() throws Exception {
        requestRefunds(1, 2);
        jdbc.update("UPDATE payment_refunds SET requested_at = ? WHERE order_id = 1", LocalDateTime.now().minusMinutes(1));
        FutureTask<Optional<PaymentRefund>> holder = new FutureTask<>(refundService::claimNextRequested);
        Thread thread = new Thread(holder, HOLDER);
        thread.setDaemon(true);
        thread.start();
        assertThat(held.await(10, TimeUnit.SECONDS)).as("claim 이 환불 행을 잡지 못했다").isTrue();

        FutureTask<Optional<PaymentRefund>> contender = new FutureTask<>(refundService::claimNextRequested);
        new Thread(contender, "contender").start();
        Optional<PaymentRefund> next = contender.get(5, TimeUnit.SECONDS);

        assertThat(next).get().extracting(PaymentRefund::getOrderId).isEqualTo(2L);
        release.countDown();
        assertThat(holder.get(10, TimeUnit.SECONDS)).get().extracting(PaymentRefund::getOrderId).isEqualTo(1L);
    }

    @Test
    @DisplayName("재시도 — 일시 실패 뒤 같은 멱등키로 다시 불러 같은 claim(generation 1) 안에서 확정한다")
    void retryFinishesWithinTheSameClaim() {
        requestRefunds(1);
        when(pg.cancel(anyString(), anyString(), anyString()))
                .thenReturn(TossOutcome.transient_("PROVIDER_ERROR", "{}"))
                .thenReturn(TossOutcome.succeeded("{\"status\":\"CANCELED\"}"));

        assertThat(dispatcher.dispatchNext()).isTrue();

        PaymentRefund refund = refunds.findByOrderId(1L).orElseThrow();
        assertThat(refund.getStatus()).isEqualTo(RefundStatus.SUCCEEDED);
        assertThat(refund.getGeneration()).isEqualTo(1);
        assertThat(refund.getAttempts()).isEqualTo(2);
        verify(pg, times(2)).cancel(eq("key-1"), anyString(), eq("refund-1"));
        assertThat(payments.findByOrderId(1L).orElseThrow().getStatus()).isEqualTo(PaymentStatus.REFUNDED);
        assertThat(dispatcher.dispatchNext()).isFalse();
    }

    @Test
    @DisplayName("app.scheduling.enabled=false 면 환불 dispatch 작업자가 없다 — 테스트의 자율 writer 기본 off (ADR-0029)")
    void workersAreAbsentWhenSchedulingDisabled() {
        assertThat(context.getBeanProvider(RefundDispatchWorkers.class).getIfAvailable()).isNull();
    }

    private void start(int concurrency) {
        RefundProperties properties = new RefundProperties();
        properties.setDispatchConcurrency(concurrency);
        properties.setDispatchIntervalMs(1000);
        RefundDispatchWorkers workers = new RefundDispatchWorkers(dispatcher, properties);
        started.add(workers);
        workers.start();
    }

    private void requestRefunds(long... orders) {
        for (long order : orders) {
            Payment payment = Payment.create(order, 42L, 50_000L);
            payment.assignPaymentKey("key-" + order);
            payment.approve("카드", LocalDateTime.now());
            refundService.requestRefund(payments.save(payment), "PAID_BUT_CANCELLED");
        }
    }

    private RefundStatus status(long order) {
        return refunds.findByOrderId(order).orElseThrow().getStatus();
    }
}
