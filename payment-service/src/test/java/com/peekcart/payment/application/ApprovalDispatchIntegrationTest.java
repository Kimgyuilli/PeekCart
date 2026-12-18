package com.peekcart.payment.application;

import com.peekcart.support.FixtureJdbc;
import com.peekcart.payment.domain.model.ApprovalStatus;
import com.peekcart.payment.domain.model.Payment;
import com.peekcart.payment.domain.model.PaymentStatus;
import com.peekcart.payment.domain.repository.PaymentRepository;
import com.peekcart.payment.domain.repository.PaymentApprovalRepository;
import com.peekcart.payment.domain.repository.PaymentRefundRepository;
import com.peekcart.payment.infrastructure.scheduler.ApprovalDispatchWorkers;
import com.peekcart.payment.infrastructure.scheduler.ApprovalDispatcher;
import com.peekcart.payment.infrastructure.toss.ApprovalExecutor;
import com.peekcart.support.AbstractIntegrationTest;
import com.peekcart.support.SharedContainers;
import com.peekcart.support.fixture.PaymentFixture;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.DisplayName;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.context.ApplicationContext;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.TestPropertySource;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import java.time.LocalDateTime;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

@SpringBootTest
@Import(SharedContainers.class)
@TestPropertySource(properties = {"spring.flyway.enabled=true", "spring.flyway.locations=classpath:db/migration"})
class ApprovalDispatchIntegrationTest extends AbstractIntegrationTest {
    @Autowired PaymentCommandService commandService;
    @Autowired PaymentApprovalService service;
    @Autowired PaymentRepository payments;
    @Autowired PaymentApprovalRepository approvals;
    @Autowired PaymentRefundRepository refunds;
    @Autowired ApprovalDispatcher dispatcher;
    @Autowired ApplicationContext context;
    /** fixture 쓰기는 커밋한다. 풀이 autocommit 을 꺼서 트랜잭션 밖 쓰기는 반납 때 롤백된다(D-128 P9). */
    JdbcTemplate jdbc;

    @Autowired
    void jdbcFixture(javax.sql.DataSource dataSource, org.springframework.transaction.support.TransactionTemplate transactions) {
        jdbc = FixtureJdbc.committing(dataSource, transactions);
    }

    @MockitoBean ApprovalExecutor executor;
    private static final long ORDER = PaymentFixture.DEFAULT_ORDER_ID;

    @BeforeEach
    void setup() {
        cleanDatabase();
        Payment payment = Payment.create(ORDER, PaymentFixture.DEFAULT_USER_ID, PaymentFixture.DEFAULT_AMOUNT);
        payment.markReadyForPayment(LocalDateTime.now().plusMinutes(15));
        payments.save(payment);
    }

    @Test
    @DisplayName("[SAGA-APPROVAL-FENCE-DISPATCH]")
    void acceptsWithoutPgAndDispatchesOnlyAfterProtection() {
        accept();
        assertThat(approvals.findByOrderId(ORDER).orElseThrow().getStatus()).isEqualTo(ApprovalStatus.WAITING_STOCK);
        drain();
        verifyNoInteractions(executor);
        assertThat(service.claimForReconcile(ORDER)).isEmpty();
        service.applyStockApprovalResult(ORDER, true);
        when(executor.execute(any())).thenAnswer(call -> {
            assertThat(TransactionSynchronizationManager.isActualTransactionActive()).isFalse();
            assertThat(approvals.findByOrderId(ORDER).orElseThrow().getStatus()).isEqualTo(ApprovalStatus.CLAIMED);
            return succeeded();
        });
        drain();
        drain();
        service.applyStockApprovalResult(ORDER, true);
        verify(executor, times(1)).execute(any());
        assertThat(payments.findByOrderId(ORDER).orElseThrow().getStatus()).isEqualTo(PaymentStatus.APPROVED);
    }

    @Test
    void rejectionNeverChargesAndPublishesFailure() {
        accept();
        service.applyStockApprovalResult(ORDER, false);
        service.applyStockApprovalResult(ORDER, true);
        drain();
        assertFailedWithoutPg();
    }

    @Test
    void lostReplyExpiresWithoutPgAndLateReplyCannotReopen() {
        accept();
        expireDeadline();
        drain();
        service.applyStockApprovalResult(ORDER, true);
        drain();
        assertFailedWithoutPg();
    }

    @Test
    void readyButExpiredNeverCharges() {
        accept();
        service.applyStockApprovalResult(ORDER, true);
        expireDeadline();
        drain();
        assertFailedWithoutPg();
    }

    @Test
    void cancellationBeforeDispatchSendsFailureEvenWhenPaymentAlreadyCancelled() {
        accept();
        service.applyStockApprovalResult(ORDER, true);
        cancel();
        drain();
        assertFailedWithoutPg();
        assertThat(payments.findByOrderId(ORDER).orElseThrow().getStatus()).isEqualTo(PaymentStatus.CANCELLED);
    }

    @Test
    void crashAfterClaimDoesNotCallPgAgain() {
        accept();
        service.applyStockApprovalResult(ORDER, true);
        assertThat(service.claimNextReady().claimed()).isPresent();
        jdbc.update("UPDATE payment_approvals SET claimed_at = ? WHERE order_id = ?",
                LocalDateTime.now().minusMinutes(10), ORDER);
        drain();
        verifyNoInteractions(executor);
        var recovered = service.claimForReconcile(ORDER).orElseThrow();
        service.finalizeApproval(ORDER, recovered.getGeneration(),
                ApprovalOutcome.succeeded("카드", LocalDateTime.now(), "{}"), 0);
        assertThat(payments.findByOrderId(ORDER).orElseThrow().getStatus()).isEqualTo(PaymentStatus.APPROVED);
    }

    @Test
    void cancellationDuringPgRoutesSuccessToRefund() throws Exception {
        accept();
        service.applyStockApprovalResult(ORDER, true);
        var entered = new CountDownLatch(1);
        var finish = new CountDownLatch(1);
        when(executor.execute(any())).thenAnswer(call -> {
            entered.countDown();
            if (!finish.await(10, TimeUnit.SECONDS)) throw new IllegalStateException("test PG stalled");
            return succeeded();
        });
        var pool = Executors.newSingleThreadExecutor();
        try {
            var future = pool.submit(this::drain);
            assertThat(entered.await(10, TimeUnit.SECONDS)).isTrue();
            cancel();
            expireDeadline();
            assertThat(service.claimNextReady().progressed()).isFalse();
            finish.countDown();
            future.get(10, TimeUnit.SECONDS);
            assertThat(refunds.findByOrderId(ORDER)).isPresent();
            assertThat(approvals.findByOrderId(ORDER).orElseThrow().getStatus()).isEqualTo(ApprovalStatus.SUCCEEDED);
            verify(executor, times(1)).execute(any());
        } finally {
            finish.countDown();
            pool.shutdownNow();
        }
    }

    @Test
    void concurrentDispatchClaimsHaveOneOwner() throws Exception {
        accept();
        service.applyStockApprovalResult(ORDER, true);
        var pool = Executors.newFixedThreadPool(2);
        var start = new CountDownLatch(1);
        try {
            var first = pool.submit(() -> { start.await(); return service.claimNextReady().claimed().isPresent(); });
            var second = pool.submit(() -> { start.await(); return service.claimNextReady().claimed().isPresent(); });
            start.countDown();
            boolean firstWon = first.get(10, TimeUnit.SECONDS);
            boolean secondWon = second.get(10, TimeUnit.SECONDS);
            assertThat(firstWon ^ secondWon).isTrue();
            assertThat(approvals.findByOrderId(ORDER).orElseThrow().getGeneration()).isEqualTo(1);
        } finally {
            pool.shutdownNow();
        }
    }

    @Test
    @DisplayName("app.scheduling.enabled=false 면 dispatch 작업자가 없다 — 테스트의 자율 writer 기본 off (ADR-0029)")
    void workersAreAbsentWhenSchedulingDisabled() {
        assertThat(context.getBeanProvider(ApprovalDispatchWorkers.class).getIfAvailable()).isNull();
    }

    /** 작업자 한 명이 후보가 없을 때까지 단계를 반복하는 것과 같다. 끝나지 않으면 단계가 진행을 거짓으로 보고하는 것이다. */
    private void drain() {
        for (int step = 0; step < 100; step++) {
            if (!dispatcher.dispatchNext()) {
                return;
            }
        }
        throw new AssertionError("dispatch 단계가 100번 넘게 진행을 보고했다");
    }

    private void accept() {
        assertThat(commandService.confirmPayment(PaymentFixture.DEFAULT_USER_ID,
                new com.peekcart.payment.application.dto.ConfirmPaymentCommand(PaymentFixture.DEFAULT_PAYMENT_KEY,
                        ORDER, PaymentFixture.DEFAULT_AMOUNT, payments.findByOrderId(ORDER).orElseThrow().getPgOrderId())).status()).isEqualTo("PENDING");
    }

    private void expireDeadline() {
        jdbc.update("UPDATE payment_approvals SET dispatch_deadline = ? WHERE order_id = ?",
                LocalDateTime.now().minusSeconds(1), ORDER);
    }

    private void cancel() {
        var payment = payments.findByOrderId(ORDER).orElseThrow();
        payment.cancelBeforePayment();
        payments.save(payment);
    }

    private ApprovalExecutor.CallResult succeeded() {
        return new ApprovalExecutor.CallResult(ApprovalOutcome.succeeded("카드", LocalDateTime.now(), "{}"), 1);
    }

    private void assertFailedWithoutPg() {
        verifyNoInteractions(executor);
        assertThat(approvals.findByOrderId(ORDER).orElseThrow().getStatus()).isEqualTo(ApprovalStatus.FAILED);
        assertThat(jdbc.queryForObject("SELECT COUNT(*) FROM outbox_events WHERE event_type='payment.failed'", Integer.class))
                .isEqualTo(1);
    }
}
