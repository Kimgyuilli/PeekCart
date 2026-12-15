package com.peekcart.payment.infrastructure.toss;

import jakarta.validation.constraints.NotNull;
import lombok.Getter;
import lombok.Setter;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.validation.annotation.Validated;

import java.time.Duration;

/**
 * Toss 클라이언트의 동작 정책 (ADR-0018 D3 · ADR-0050). 승인 · 조회 · 취소가 같은 클라이언트를 쓴다.
 *
 * <p>같은 {@code toss.payments} 아래의 {@code secret-key} · {@code base-url} 은 연결 정보라 프로파일이 정하지만, 타임아웃은
 * 동작 정책이라 base {@code application.yml} 만 소유한다(ADR-0007).
 */
@Getter
@Setter
@Validated
@ConfigurationProperties(prefix = "toss.payments")
public class TossClientProperties {

    /**
     * PG 호출 1회의 타임아웃. connect · read 각각에 적용되므로 <b>호출 1회의 최악은 이 값의 2배</b>다
     * (연결에 거의 다 쓰고 읽기에서 또 기다리는 경우). {@link PgTimeBudget} 이 이를 반영한다.
     */
    @NotNull
    private Duration timeout;
}
