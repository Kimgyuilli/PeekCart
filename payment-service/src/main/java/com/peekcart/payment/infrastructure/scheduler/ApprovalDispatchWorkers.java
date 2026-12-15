package com.peekcart.payment.infrastructure.scheduler;

import com.peekcart.payment.application.PaymentApprovalProperties;
import lombok.extern.slf4j.Slf4j;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.SmartLifecycle;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.List;

/**
 * 승인 dispatch 작업자 N 개 (ADR-0050). 각 작업자는 {@link ApprovalDispatcher#dispatchNext()} 를 반복하고,
 * 후보가 없을 때만 {@code dispatch-interval-ms} 쉰다.
 *
 * <p>ShedLock 을 쓰지 않는다. 인스턴스와 작업자 사이의 분배는 행 claim({@code FOR UPDATE SKIP LOCKED})이 맡는다.
 * 느린 PG 호출 하나는 작업자 하나만 붙잡는다.
 *
 * <p>자율 writer 라 {@code app.scheduling.enabled} 를 따른다(ADR-0029). 테스트에서는 빈이 없고, 작업자 수명을 검증하는
 * 테스트가 직접 만들고 멈춘다.
 *
 * <p>종료: 멈춤 신호를 받으면 새 claim 을 하지 않고, 진행 중인 단계가 끝나기를 기다린다. Spring 은 그 대기를
 * {@code spring.lifecycle.timeout-per-shutdown-phase} 까지만 한다. 그 안에 끝나지 못한 건은 CLAIMED 로 남아 lease 회수와
 * 조회 확정 경로로 닫힌다. 작업자 스레드는 daemon 이라 JVM 종료를 붙잡지 않는다.
 */
@Slf4j
@Component
@ConditionalOnProperty(name = "app.scheduling.enabled", havingValue = "true", matchIfMissing = true)
public class ApprovalDispatchWorkers implements SmartLifecycle {

    private final ApprovalDispatcher dispatcher;
    private final int concurrency;
    private final long idleMillis;
    private final Object idle = new Object();
    private volatile boolean running;
    private List<Thread> workers = List.of();

    public ApprovalDispatchWorkers(ApprovalDispatcher dispatcher, PaymentApprovalProperties properties) {
        this.dispatcher = dispatcher;
        this.concurrency = properties.getApproval().getDispatchConcurrency();
        this.idleMillis = properties.getApproval().getDispatchIntervalMs();
    }

    @Override
    public synchronized void start() {
        if (running) {
            return;
        }
        running = true;
        List<Thread> started = new ArrayList<>(concurrency);
        for (int i = 1; i <= concurrency; i++) {
            Thread worker = new Thread(this::work, "approval-dispatch-" + i);
            worker.setDaemon(true);
            worker.start();
            started.add(worker);
        }
        workers = List.copyOf(started);
        log.info("승인 dispatch 작업자 시작 — concurrency={}, idleMillis={}", concurrency, idleMillis);
    }

    /** 새 claim 을 멈추고, 진행 중인 단계가 끝나면 callback 을 부른다. */
    @Override
    public void stop(Runnable callback) {
        List<Thread> stopping = signalStop();
        Thread waiter = new Thread(() -> {
            awaitAll(stopping);
            callback.run();
        }, "approval-dispatch-stop");
        waiter.setDaemon(true);
        waiter.start();
    }

    /** 새 claim 을 멈추고 진행 중인 단계가 끝날 때까지 기다린다. */
    @Override
    public void stop() {
        awaitAll(signalStop());
    }

    @Override
    public boolean isRunning() {
        return running;
    }

    private void work() {
        while (running && !Thread.currentThread().isInterrupted()) {
            boolean progressed = false;
            try {
                progressed = dispatcher.dispatchNext();
            } catch (RuntimeException failure) {
                // claim 전 실패는 다음 단계가, claim 후 실패는 CLAIMED 로 남아 reconciliation 이 닫는다.
                log.error("승인 dispatch 단계 실패 — 원장 상태에 따라 다음 단계나 조회로 복구한다", failure);
            }
            if (!progressed) {
                rest();
            }
        }
    }

    private void rest() {
        synchronized (idle) {
            if (!running) {
                return;
            }
            try {
                idle.wait(idleMillis);
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
            }
        }
    }

    private synchronized List<Thread> signalStop() {
        running = false;
        synchronized (idle) {
            idle.notifyAll();
        }
        List<Thread> stopping = workers;
        workers = List.of();
        if (!stopping.isEmpty()) {
            log.info("승인 dispatch 작업자 멈춤 — 새 claim 을 멈추고 작업자 {}개가 진행 중인 단계를 마치기를 기다린다",
                    stopping.size());
        }
        return stopping;
    }

    private static void awaitAll(List<Thread> threads) {
        for (Thread thread : threads) {
            try {
                thread.join();
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
                return;
            }
        }
    }
}
