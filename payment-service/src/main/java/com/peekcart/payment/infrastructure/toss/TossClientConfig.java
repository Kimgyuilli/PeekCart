package com.peekcart.payment.infrastructure.toss;

import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.boot.web.client.ClientHttpRequestFactories;
import org.springframework.boot.web.client.ClientHttpRequestFactorySettings;
import org.springframework.boot.web.client.RestClientCustomizer;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/**
 * PG 호출 타임아웃 배선 (ADR-0018 D3 · ADR-0050).
 *
 * <p>타임아웃을 실제로 걸지 않으면 claim lease 와 ShedLock 잠금의 부팅 검증({@link PgTimeBudget})이 <b>근거 없는 계산</b>이
 * 된다 — 호출이 무기한 늘어지면 lease 가 먼저 만료돼 살아있는 호출을 다른 인스턴스가 회수한다. 그래서 같은 정책값
 * ({@code toss.payments.timeout})을 실제 커넥션에 적용한다.
 *
 * <p>{@code RestClientCustomizer} 로 두는 이유: 클라이언트가 직접 {@code requestFactory} 를 세팅하면
 * 테스트의 {@code MockRestServiceServer} 바인딩까지 덮어써 계약 테스트가 불가능해진다.
 */
@Configuration
@EnableConfigurationProperties(TossClientProperties.class)
public class TossClientConfig {

    @Bean
    public RestClientCustomizer tossTimeoutCustomizer(TossClientProperties properties) {
        ClientHttpRequestFactorySettings settings = ClientHttpRequestFactorySettings.DEFAULTS
                .withConnectTimeout(properties.getTimeout())
                .withReadTimeout(properties.getTimeout());
        return builder -> builder.requestFactory(ClientHttpRequestFactories.get(settings));
    }
}
