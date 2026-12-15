package com.peekcart.payment.application;

import jakarta.validation.constraints.AssertTrue;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotNull;
import lombok.Getter;
import lombok.Setter;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.validation.annotation.Validated;

import java.time.Duration;

/**
 * 환불 경로 동작 정책 (ADR-0018 · ADR-0007 base 소유).
 *
 * <p>연결 정보가 아니라 <b>동작 규약</b>이므로 프로파일이 아닌 base {@code application.yml} 이
 * 단독 소유한다. 값들 사이의 관계가 깨지면 부팅을 실패시킨다 — 예를 들어 claim lease 가 PG 호출
 * 소요보다 짧으면 살아있는 claim 을 다른 인스턴스가 회수해 <b>같은 결제에 두 번 취소를 시도</b>한다.
 * PG 호출 시간이 걸린 관계(claim lease · ShedLock 잠금)는 PG 타임아웃을 소유한 Toss 클라이언트 쪽
 * {@code PgTimeBudget} 이 실행기의 호출 구성대로 검증한다(ADR-0050).
 */
@Getter
@Setter
@Validated
@ConfigurationProperties(prefix = "app.refund")
public class RefundProperties {

    /** stale claim 판정 기준. 이 시간을 넘긴 CLAIMED 는 reconciliation 이 회수한다. */
    @NotNull
    private Duration claimLease;

    /** PG 호출 최대 시도 횟수(첫 호출 포함). */
    @Min(1)
    private int maxAttempts;

    /** 재시도 백오프 초기 간격(지수 증가). */
    @NotNull
    private Duration retryBackoff;

    /** reconciliation 1회 실행당 조회 건수(배치 크기). */
    @Min(1)
    private int batchSize;

    /** 1회 실행당 최대 배치 수 — 한 배치가 계속 미확정이어도 다음 배치가 굶지 않게 한다. */
    @Min(1)
    private int maxBatchesPerRun;

    /** 인스턴스당 환불 dispatch 작업자 수 (ADR-0050). 인스턴스의 동시 PG 취소 호출 상한이기도 하다. */
    @Min(1)
    private int dispatchConcurrency;

    /** 후보가 없을 때 dispatch 작업자가 쉬는 시간(ms). 후보가 있는 동안에는 쉬지 않는다 (ADR-0050). */
    @Min(1000)
    private long dispatchIntervalMs;

    /** reconciliation 실행 간격(ms). */
    @Min(1000)
    private long reconcileIntervalMs;

    /** reconciliation ShedLock lockAtMostFor. 1회 실행 최악 시간보다 길어야 한다(PgTimeBudget 이 부팅 시 검증). */
    @NotNull
    private Duration lockAtMostFor;

    /** 결과 불명(UNRESOLVED) 상태를 자동 확정 시도하는 상한. 초과 시 수동 종결 대상. */
    @NotNull
    private Duration unresolvedLimit;

    /** 미해결 상한은 claim lease 보다 길어야 한다(회수 전에 수동 종결로 넘어가면 안 된다). */
    @AssertTrue(message = "app.refund.unresolved-limit 는 claim-lease 보다 길어야 합니다")
    public boolean isUnresolvedLimitLongerThanClaimLease() {
        if (unresolvedLimit == null || claimLease == null) {
            return true;
        }
        return unresolvedLimit.compareTo(claimLease) > 0;
    }
}
