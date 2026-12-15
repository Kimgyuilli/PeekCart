package com.peekcart.payment.infrastructure.scheduler;

import lombok.extern.slf4j.Slf4j;
import org.springframework.context.SmartLifecycle;

import java.util.ArrayList;
import java.util.List;
import java.util.function.BooleanSupplier;

/**
 * 행 claim 작업 큐의 작업자 N 개 (ADR-0050). 각 작업자는 한 단계({@code step})를 반복하고, 후보가 없을 때만
 * {@code idleMillis} 쉰다. 승인 dispatch 와 환불 dispatch 가 쓴다.
 *
 * <p>ShedLock 을 쓰지 않는다. 인스턴스와 작업자 사이의 분배는 단계 안의 행 claim({@code FOR UPDATE SKIP LOCKED})이 맡는다.
 * 느린 PG 호출 하나는 작업자 하나만 붙잡는다.
 *
 * <p>자율 writer 라 하위 클래스는 {@code app.scheduling.enabled} 를 따른다(ADR-0029). 테스트에서는 빈이 없고, 작업자 수명을
 * 검증하는 테스트가 직접 만들고 멈춘다.
 *
 * <p>종료: 멈춤 신호를 받으면 새 claim 을 하지 않고, 진행 중인 단계가 끝나기를 기다린다. Spring 은 그 대기를
 * {@code spring.lifecycle.timeout-per-shutdown-phase} 까지만 한다. 그 안에 끝나지 못한 건은 CLAIMED 로 남아 lease 회수와
 * 조회 확정 경로로 닫힌다. 작업자 스레드는 daemon 이라 JVM 종료를 붙잡지 않는다.
 */
@Slf4j
public abstract class DispatchWorkers implements SmartLifecycle {

    private final String name;
    private final int concurrency;
    private final long idleMillis;
    private final BooleanSupplier step;
    private final Object idle = new Object();
    private volatile boolean running;
    private List<Thread> workers = List.of();

    /**
     * @param step 한 단계. 처리한 후보가 있으면 true, 지금 후보가 없으면 false 를 돌려준다
     */
    protected DispatchWorkers(String name, int concurrency, long idleMillis, BooleanSupplier step) {
        this.name = name;
        this.concurrency = concurrency;
        this.idleMillis = idleMillis;
        this.step = step;
    }

    @Override
    public synchronized void start() {
        if (running) {
            return;
        }
        running = true;
        List<Thread> started = new ArrayList<>(concurrency);
        for (int i = 1; i <= concurrency; i++) {
            Thread worker = new Thread(this::work, name + "-" + i);
            worker.setDaemon(true);
            worker.start();
            started.add(worker);
        }
        workers = List.copyOf(started);
        log.info("{} 작업자 시작 — concurrency={}, idleMillis={}", name, concurrency, idleMillis);
    }

    /** 새 claim 을 멈추고, 진행 중인 단계가 끝나면 callback 을 부른다. */
    @Override
    public void stop(Runnable callback) {
        List<Thread> stopping = signalStop();
        Thread waiter = new Thread(() -> {
            awaitAll(stopping);
            callback.run();
        }, name + "-stop");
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
                progressed = step.getAsBoolean();
            } catch (RuntimeException failure) {
                // claim 전 실패는 다음 단계가, claim 후 실패는 CLAIMED 로 남아 reconciliation 이 닫는다.
                log.error("{} 단계 실패 — 원장 상태에 따라 다음 단계나 조회로 복구한다", name, failure);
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
            log.info("{} 작업자 멈춤 — 새 claim 을 멈추고 작업자 {}개가 진행 중인 단계를 마치기를 기다린다",
                    name, stopping.size());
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
