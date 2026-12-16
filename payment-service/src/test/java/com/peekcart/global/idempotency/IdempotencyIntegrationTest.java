package com.peekcart.global.idempotency;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.peekcart.global.outbox.dto.KafkaEventEnvelope;
import com.peekcart.global.outbox.dto.OrderCreatedPayload;
import com.peekcart.payment.domain.repository.PaymentRepository;
import com.peekcart.support.AbstractIntegrationTest;
import com.peekcart.support.IntegrationTestConfig;
import com.peekcart.support.SharedContainers;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Timer;
import jakarta.persistence.EntityManager;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import org.springframework.kafka.config.KafkaListenerEndpointRegistry;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.test.annotation.DirtiesContext;
import org.springframework.test.context.TestPropertySource;

import java.time.LocalDateTime;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.TimeUnit;

import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;

/**
 * Consumer 멱등성 통합 테스트 (Order peel PR-a 후 — root 잔류 {@code PaymentEventConsumer} 대상).
 *
 * <p>root {@code PaymentEventConsumer.handleOrderCreated} 가 {@code order.created} 를 소비해 {@code PENDING}
 * Payment 를 생성하는 경로의 멱등성(동일 eventId 재소비 시 1회만 처리·consumer group 단위 processed_events 기록)을 검증한다.
 * order.created 발행자는 order-service 로 peel 되었으므로, 본 테스트는 {@link KafkaTemplate} 로 envelope 을
 * 직접 produce 해 root consumer 만 독립 검증한다(cross-service 의존 제거).</p>
 */
@SpringBootTest
// ADR-0029: 리스너는 테스트에서 기본 off 다. 실제 Kafka 왕복으로 PaymentEventConsumer 소비·멱등성을 확인하는 것이 검증 대상이다.
@TestPropertySource(properties = {"spring.task.scheduling.pool.size=1", "spring.flyway.enabled=true", "spring.flyway.locations=classpath:db/migration", "app.kafka.listener.enabled=true"})
@Import({IntegrationTestConfig.class, SharedContainers.class})
// 켠 자율 writer 의 수명을 자기 클래스에 가둔다 (ADR-0029 D3) — context 가 캐시된 채 남으면
// 리스너가 이후 클래스의 공유 브로커·DB 를 계속 고친다.
@DirtiesContext(classMode = DirtiesContext.ClassMode.AFTER_CLASS)
@DisplayName("Consumer 멱등성 통합 테스트")
class IdempotencyIntegrationTest extends AbstractIntegrationTest {

    @Autowired KafkaListenerEndpointRegistry listenerRegistry;
    @Autowired PaymentRepository paymentRepository;
    @Autowired ProcessedEventJpaRepository processedEventJpaRepository;
    @Autowired KafkaTemplate<String, String> kafkaTemplate;
    @Autowired ObjectMapper objectMapper;
    @Autowired MeterRegistry meterRegistry;

    // DB-per-service: payment 스키마엔 users/orders 테이블이 없고 교차 FK 도 제거됨 →
    // 실제 행을 시드하지 않고 임의 ID 참조만 쓴다(payments.user_id·order_id 는 plain ID).
    private final Long userId = 42L;
    private final java.util.concurrent.atomic.AtomicLong orderIdSeq = new java.util.concurrent.atomic.AtomicLong(1000);

    @BeforeEach
    void setUp() {
        awaitListenerAssignment(listenerRegistry);
        cleanDatabase();
    }

    @Test
    @DisplayName("동일 이벤트를 같은 consumer group에서 2회 소비하면 1회만 처리된다")
    void duplicateEvent_sameConsumerGroup_processedOnce() {
        // given: order.created 를 KafkaTemplate 로 produce → root PaymentEventConsumer 소비 대기
        Long orderId = seedOrder();
        String eventId = UUID.randomUUID().toString();
        String payload = orderCreatedEnvelope(eventId, orderId);
        kafkaTemplate.send("order.created", orderId.toString(), payload).orTimeout(10, TimeUnit.SECONDS).join();

        await().atMost(10, TimeUnit.SECONDS).untilAsserted(() ->
                assertThat(paymentRepository.findByOrderId(orderId)).isPresent());

        long paymentCountBefore = countPaymentsByOrderId(orderId);

        // when: 동일 eventId 메시지를 직접 재전송
        kafkaTemplate.send("order.created", orderId.toString(), payload).orTimeout(10, TimeUnit.SECONDS).join();

        // then: 충분히 대기 후에도 Payment 수 변화 없음 (consumer 멱등성)
        await().during(3, TimeUnit.SECONDS).atMost(5, TimeUnit.SECONDS).untilAsserted(() ->
                assertThat(countPaymentsByOrderId(orderId)).isEqualTo(paymentCountBefore));
    }

    @Test
    @DisplayName("order.created 소비 시 consumer group 단위로 processed_events 에 기록한다 (notification 그룹은 notification-service 검증)")
    void event_recordedPerConsumerGroup() {
        // given: order.created → 루트 PaymentEventConsumer 소비 (NotificationConsumer 는 notification-service 로 peel)
        Long orderId = seedOrder();
        String eventId = UUID.randomUUID().toString();
        kafkaTemplate.send("order.created", orderId.toString(), orderCreatedEnvelope(eventId, orderId)).orTimeout(10, TimeUnit.SECONDS).join();

        // then: payment consumer group 처리 완료
        await().atMost(10, TimeUnit.SECONDS).untilAsserted(() ->
                assertThat(paymentRepository.findByOrderId(orderId)).isPresent());

        // processed_events 에 payment consumer group 으로 기록 (consumer group 단위 멱등성 키)
        List<ProcessedEvent> processedEvents = processedEventJpaRepository.findAll().stream()
                .filter(pe -> pe.getEventId().equals(eventId))
                .toList();
        assertThat(processedEvents)
                .extracting(ProcessedEvent::getConsumerGroup)
                .contains("payment-svc-order-created-group");
    }

    @Test
    @DisplayName("리스너 처리 시간이 group 이름의 타이머로 남는다 — 하네스가 group 별 레코드당 시간을 읽는다 (D-128)")
    void listenerTimerIsNamedAfterGroup() {
        Long orderId = seedOrder();
        kafkaTemplate.send("order.created", orderId.toString(), orderCreatedEnvelope(UUID.randomUUID().toString(), orderId))
                .orTimeout(10, TimeUnit.SECONDS).join();

        // 타이머 name 은 <group>-<동시성 자식 번호> 다. 동시성 6(ADR-0052 D2)이라 파티션을 받은 자식이 몇 번인지 정해져 있지 않다.
        // 하네스(d128-judge.py)도 숫자 꼬리를 가진 이름을 자식마다 읽어 더한다.
        await().atMost(10, TimeUnit.SECONDS).untilAsserted(() -> {
            List<Timer> timers = meterRegistry.find("spring.kafka.listener").tag("result", "success").timers().stream()
                    .filter(timer -> timer.getId().getTag("name").matches("payment-svc-order-created-group-\\d+"))
                    .toList();
            assertThat(timers).as("group 이름(id)에 자식 번호를 붙인 리스너 타이머").isNotEmpty();
            assertThat(timers.stream().mapToLong(Timer::count).sum()).isPositive();
        });
    }

    // ── 헬퍼 메서드 ──

    /** DB-per-service: orders 테이블이 payment 스키마에 없으므로(FK 제거) 고유 합성 orderId 만 발급한다. */
    private Long seedOrder() {
        return orderIdSeq.incrementAndGet();
    }

    /** order.created envelope(JSON) 직렬화 — consumer 는 eventId/payload.orderId/userId/totalAmount 만 읽는다. */
    private String orderCreatedEnvelope(String eventId, Long orderId) {
        OrderCreatedPayload payload = new OrderCreatedPayload(
                orderId, "ORD-" + orderId, userId, 100_000L, List.of(), "홍길동", "서울시 강남구");
        try {
            return objectMapper.writeValueAsString(
                    new KafkaEventEnvelope(eventId, "order.created", LocalDateTime.now(), payload));
        } catch (Exception e) {
            throw new IllegalStateException("envelope 직렬화 실패", e);
        }
    }

    private long countPaymentsByOrderId(Long orderId) {
        EntityManager em = emf.createEntityManager();
        try {
            return em.createQuery(
                            "SELECT COUNT(p) FROM Payment p WHERE p.orderId = :orderId", Long.class)
                    .setParameter("orderId", orderId)
                    .getSingleResult();
        } finally {
            em.close();
        }
    }
}
