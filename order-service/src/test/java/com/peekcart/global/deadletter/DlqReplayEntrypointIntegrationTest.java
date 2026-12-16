package com.peekcart.global.deadletter;

import com.peekcart.support.FixtureJdbc;
import com.peekcart.global.kafka.DlqOrigin;
import com.peekcart.global.kafka.DlqOriginKind;
import com.peekcart.global.kafka.PayloadDigest;
import com.peekcart.global.kafka.ReplayHeaders;
import com.peekcart.order.domain.model.Order;
import com.peekcart.order.domain.model.OrderItemData;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.clients.consumer.KafkaConsumer;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.kafka.common.TopicPartition;
import org.springframework.kafka.support.KafkaHeaders;
import com.peekcart.global.outbox.OutboxEventJpaRepository;
import com.peekcart.support.AbstractIntegrationTest;
import com.peekcart.support.IntegrationTestConfig;
import com.peekcart.support.SharedContainers;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.test.annotation.DirtiesContext;
import org.springframework.test.context.TestPropertySource;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Properties;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.Optional;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;

/**
 * replay 개시 진입점.
 *
 * <p><b>여기서 지키는 것</b>:
 * <ul>
 *   <li>kill-switch 가 닫혀 있으면 개시되지 않고 <b>outbox 행이 생기지 않는다</b>(V-38)</li>
 *   <li>금지축은 <b>독립 조건</b>이라 사유가 전부 모여 나온다(V-8)</li>
 *   <li>정책 deny 는 거부되고 <b>거부 이력이 원장에 남는다</b>(V-9·V-28c)</li>
 *   <li>claim 은 조건부라 두 번째 요청이 선점에 실패한다(V-22)</li>
 *   <li>I-1 은 resolve/discard 만 막고 <b>acknowledge 는 막지 않는다</b>(V-13)</li>
 * </ul>
 */
@SpringBootTest
@TestPropertySource(properties = {
        "spring.flyway.enabled=true",
        "spring.flyway.locations=classpath:db/migration"
})
@Import({IntegrationTestConfig.class, SharedContainers.class})
// 이 클래스는 DLQ 리스너를 손으로 켠다. 켠 자율 writer 의 수명을 자기 클래스에 가둔다
// (ADR-0029 D3) — context 가 캐시된 채 남으면 이후 클래스의 공유 원장을 계속 고친다.
@DirtiesContext(classMode = DirtiesContext.ClassMode.AFTER_CLASS)
@DisplayName("DLQ replay 개시 진입점")
class DlqReplayEntrypointIntegrationTest extends AbstractIntegrationTest {

    @Autowired DeadLetterReplayService replayService;
    @Autowired DeadLetterTransitionService transitionService;
    @Autowired DeadLetterRecordJpaRepository ledgerRepository;
    @Autowired OutboxEventJpaRepository outboxEventJpaRepository;
    @Autowired DeadLetterRecorder recorder;
    @Autowired DeadLetterPublicationReconciler reconciler;
    @Autowired DeadLetterPublicationOverrideService overrideService;
    @Autowired com.peekcart.global.outbox.OutboxPollingService pollingService;
    @Autowired com.peekcart.order.infrastructure.OrderJpaRepository orderJpaRepository;
    @Autowired DeadLetterProperties properties;
    @Autowired KafkaTemplate<String, String> kafkaTemplate;
    /** fixture 쓰기는 커밋한다. 풀이 autocommit 을 꺼서 트랜잭션 밖 쓰기는 반납 때 롤백된다(D-128 PR-B3). */
    JdbcTemplate jdbcTemplate;

    @Autowired
    void fixtureJdbc(javax.sql.DataSource dataSource,
                     org.springframework.transaction.support.TransactionTemplate transactions) {
        jdbcTemplate = FixtureJdbc.committing(dataSource, transactions);
    }
    @Autowired org.springframework.kafka.config.KafkaListenerEndpointRegistry listenerRegistry;
    @Autowired org.springframework.transaction.support.TransactionTemplate transactionTemplate;

    /** order 가 소비하고 정책이 allow 인 토픽. */
    private static final String ALLOWED_TOPIC = "payment.completed";
    private static final String ALLOWED_GROUP = "order-svc-payment-completed-group";
    /** order 가 소비하지만 정책이 **deny** 인 토픽 — 늦은 재적용이 이중 과금 경로다. */
    private static final String DENIED_TOPIC = "payment.requested";
    private static final String DENIED_GROUP = "order-svc-payment-requested-group";
    /** 사전조건(도메인 상태 조회)을 요구하는 유일한 토픽. */
    private static final String STOCK_TOPIC = "stock.reservation.result";
    private static final String STOCK_GROUP = "order-svc-stock-result-group";

    @BeforeEach
    void setUp() {
        cleanDatabase();
        // 공유 브로커라 앞 클래스가 남긴 레코드가 seekToBeginning 에 읽힌다 (D-032).
        cleanKafkaTopics(SharedContainers.KAFKA.getBootstrapServers(), "order.created", "order.created.dlq", "order.cancelled", "order.cancelled.dlq");
        ledgerRepository.deleteAll();
        outboxEventJpaRepository.deleteAll();
        // 기본값은 false 다. 여는 것은 각 테스트가 명시적으로 한다 — 기본값이 뒤집히면 V-38 이 red 가 된다.
        properties.getReplay().setEnabled(false);
        // **DLQ 소비자(`dlq-*`)만 세운다.** 리스너는 전역 off 이고(ADR-0029), V-35 가 재실패분을
        // 실제 `.dlq` 로 흘려 DlqHeaders.parse → DeadLetterConsumer → recorder 를 관통시키므로
        // 그 계열만 명시적으로 켠다(ADR-0029 D4).
        //
        // **업무 리스너는 켜지 않는다.** 살아 있는 @KafkaListener 는 fixture 레코드를 실제로 소비해
        // 도메인 상태를 바꾼다 — 실측: stock.reservation.result 를 심자 consumer 가 먼저
        // confirmReservation 을 적용해 "사전조건 allow" 케이스가 deny 로 뒤집혔다.
        //
        // 종전에는 여기서 업무 컨테이너를 stop() 했으나 **그것으로는 막히지 않았다**. groupId 가
        // 상수라 캐시된 다른 context 의 consumer 가 같은 그룹으로 파티션을 넘겨받는다(ADR-0029
        // §Context). 막는 지점은 per-context stop 이 아니라 factory 의 autoStartup 이다.
        var dlqContainers = listenerRegistry.getListenerContainers().stream()
                .filter(container -> container.getListenerId() != null
                        && container.getListenerId().startsWith(DeadLetterContainerGuard.LISTENER_ID_PREFIX))
                .toList();
        dlqContainers.forEach(org.springframework.kafka.listener.MessageListenerContainer::start);
        awaitListenerAssignment(dlqContainers);
        // lockAtLeastFor(PT4S) 가 남아 있으면 두 번째 이후의 reconcile() 호출이 통째로 건너뛰어지고,
        // 그 테스트는 "아무 일도 안 일어났다" 를 관측하며 green 이 된다.
        jdbcTemplate.update("UPDATE shedlock SET lock_until = NOW() - INTERVAL 1 DAY WHERE name = ?",
                "deadLetterPublicationReconcileJob");
    }

    // ---------- V-38: kill-switch ----------

    @Test
    @DisplayName("kill-switch 가 닫혀 있으면 거부되고 outbox 행이 생기지 않는다")
    void killSwitchClosed() {
        Long ledgerId = ledgerRow(ALLOWED_TOPIC, ALLOWED_GROUP, 0L, UUID.randomUUID().toString());

        DeadLetterReplayService.Result result = replay(ledgerId);

        assertThat(result.accepted()).isFalse();
        assertThat(result.rejections()).anyMatch(r -> r.contains("replay 진입점이 꺼져 있다"));
        // 상태로 확인한다 — "거부했다" 는 응답만 보면 outbox 를 만들고 거부해도 통과한다.
        assertThat(outboxEventJpaRepository.count()).isZero();
        assertThat(ledgerRepository.findById(ledgerId).orElseThrow().getPublicationStatus()).isNull();
    }

    @Test
    @DisplayName("kill-switch 를 열면 같은 요청이 통과한다 — 거부 사유가 kill-switch 하나뿐이었음을 보인다")
    void killSwitchOpened() {
        Published published = publish(ALLOWED_TOPIC, "order-1");
        Long ledgerId = ledgerRow(ALLOWED_TOPIC, ALLOWED_GROUP, published.offset(), published.eventId());
        properties.getReplay().setEnabled(true);

        DeadLetterReplayService.Result result = replay(ledgerId);

        assertThat(result.rejections()).isEmpty();
        assertThat(result.accepted()).isTrue();
        assertThat(result.attemptId()).isNotBlank();
        // 발행 축과 상관 앵커가 실제로 기록됐는지 DB 로 확인한다.
        DeadLetterRecord root = ledgerRepository.findById(ledgerId).orElseThrow();
        assertThat(root.getPublicationStatus()).isEqualTo(PublicationStatus.REQUESTED);
        assertThat(root.getLastReplayAttemptId()).isEqualTo(result.attemptId());
        assertThat(root.getLastReplayTargetGroup()).isEqualTo(ALLOWED_GROUP);
        assertThat(root.getLastReplayPayloadDigest()).isNotBlank();
        assertThat(root.getReplayDeadline()).isNotNull();
        assertThat(root.getOutboxEventId()).isNotNull();
        assertThat(outboxEventJpaRepository.count()).isEqualTo(1);
        // **감사 주체가 원장에 영속된다** — 로그에만 남기면 로그가 사라진 뒤 누가 승인했는지 복원 불가다.
        assertThat(root.getLastReplayBy()).isEqualTo("operator");
    }

    // ---------- V-9 · V-28c: 정책 deny 와 거부 이력 ----------

    @Test
    @DisplayName("정책이 금지한 토픽은 거부되고, 거부 이력이 원장에 남는다")
    void deniedPolicyLeavesAuditTrail() {
        Published published = publish(DENIED_TOPIC, "order-2");
        Long ledgerId = ledgerRow(DENIED_TOPIC, DENIED_GROUP, published.offset(), published.eventId());
        properties.getReplay().setEnabled(true);

        DeadLetterReplayService.Result result = replay(ledgerId);

        assertThat(result.accepted()).isFalse();
        assertThat(result.rejections()).anyMatch(r -> r.contains("[축5] 정책이 금지한다"));
        // **거부 이력이 남아야 한다.** claim 에만 기록하면 deny 는 claim 에 도달하지 않아 아무 기록도 없다.
        String audit = jdbcTemplate.queryForObject(
                "SELECT replay_policy FROM dead_letter_records WHERE id = ?", String.class, ledgerId);
        assertThat(audit).isEqualTo("order/payment.requested:v1:DENY");
        // **거부도 주체가 남는다** — "시도했으나 막혔다" 가 사라지면 안 된다.
        assertThat(ledgerRepository.findById(ledgerId).orElseThrow().getLastReplayBy()).isEqualTo("operator");
        assertThat(outboxEventJpaRepository.count()).isZero();
    }

    // ---------- V-8: 금지축은 독립 조건이다 ----------

    @Test
    @DisplayName("여러 축을 동시에 위반하면 사유가 전부 모여 나온다 (첫 축에서 멈추지 않는다)")
    void allAxesReported() {
        // eventId 없음(축1) + __unknown__ group(축2) + DLQ_ORIGIN(축3) + original_timestamp 없음(축6)
        recorder.record(new DlqOrigin(DlqOriginKind.DLQ_ORIGIN, ALLOWED_TOPIC + ".dlq", 0, 7L,
                DlqOrigin.UNKNOWN_CONSUMER_GROUP, "k", null, "java.lang.IllegalStateException", "boom", "{}",
                null, null, null, null));
        Long ledgerId = ledgerRepository.findAll().get(0).getId();
        properties.getReplay().setEnabled(true);

        DeadLetterReplayService.Result result = replay(ledgerId);

        assertThat(result.rejections())
                .anyMatch(r -> r.startsWith("[축1]"))
                .anyMatch(r -> r.startsWith("[축2]"))
                .anyMatch(r -> r.startsWith("[축3]"))
                .anyMatch(r -> r.startsWith("[축6]"));
        assertThat(outboxEventJpaRepository.count()).isZero();
    }

    @Test
    @DisplayName("topic_generation 이 어긋나면 좌표 무효로 거부한다 (축4)")
    void generationMismatch() {
        Published published = publish(ALLOWED_TOPIC, "order-3");
        Long ledgerId = ledgerRow(ALLOWED_TOPIC, ALLOWED_GROUP, published.offset(), published.eventId());
        jdbcTemplate.update("UPDATE dead_letter_records SET topic_generation = 99 WHERE id = ?", ledgerId);
        properties.getReplay().setEnabled(true);

        assertThat(replay(ledgerId).rejections()).anyMatch(r -> r.startsWith("[축4] topic_generation"));
        assertThat(outboxEventJpaRepository.count()).isZero();
    }

    @Test
    @DisplayName("원장 event_id 가 원본 payload 의 eventId 와 다르면 fence 가 거부한다")
    void fenceRejectsEventIdMismatch() {
        Published published = publish(ALLOWED_TOPIC, "order-4");
        // 원장의 event_id 를 원본과 다르게 둔다 — fence 가 잡아야 한다.
        Long ledgerId = ledgerRow(ALLOWED_TOPIC, ALLOWED_GROUP, published.offset(), UUID.randomUUID().toString());
        properties.getReplay().setEnabled(true);

        assertThat(replay(ledgerId).rejections()).anyMatch(r -> r.startsWith("[fence]"));
        assertThat(outboxEventJpaRepository.count()).isZero();
    }

    // ---------- V-22: 조건부 claim ----------

    @Test
    @DisplayName("이미 REQUESTED 인 사건에 다시 요청하면 선점에 실패하고 outbox 가 늘지 않는다")
    void claimIsConditional() {
        Published published = publish(ALLOWED_TOPIC, "order-5");
        Long ledgerId = ledgerRow(ALLOWED_TOPIC, ALLOWED_GROUP, published.offset(), published.eventId());
        properties.getReplay().setEnabled(true);

        assertThat(replay(ledgerId).accepted()).isTrue();
        long afterFirst = outboxEventJpaRepository.count();

        DeadLetterReplayService.Result second = replay(ledgerId);

        assertThat(second.accepted()).isFalse();
        assertThat(second.rejections()).anyMatch(r -> r.contains("발행 축을 선점할 수 없다"));
        // orphan outbox 0 — 거부가 outbox 를 만든 뒤에 일어나면 여기서 드러난다.
        assertThat(outboxEventJpaRepository.count()).isEqualTo(afterFirst);
    }

    // ---------- V-13: I-1 가드 ----------

    @Test
    @DisplayName("REQUESTED 인 사건은 종결할 수 없지만 acknowledge 는 된다")
    void i1BlocksResolutionButNotAcknowledge() {
        Published published = publish(ALLOWED_TOPIC, "order-6");
        Long ledgerId = ledgerRow(ALLOWED_TOPIC, ALLOWED_GROUP, published.offset(), published.eventId());
        properties.getReplay().setEnabled(true);
        assertThat(replay(ledgerId).accepted()).isTrue();

        DeadLetterTransitionService.Result resolved =
                transitionService.resolve(ledgerId, "operator", "확인했다").orElseThrow();
        assertThat(resolved.changed()).isFalse();
        assertThat(resolved.rejectedReason()).contains("발행 결과가 미확정");

        // **acknowledge 는 면제된다** — I-1 이 금지하는 것은 terminal resolution 이다.
        DeadLetterTransitionService.Result acked =
                transitionService.acknowledge(ledgerId, "operator").orElseThrow();
        assertThat(acked.changed()).isTrue();
        assertThat(acked.rejectedReason()).isNull();

        // 상태로 확인한다 — 거부된 종결이 부분적으로라도 반영되면 안 된다.
        DeadLetterRecord after = ledgerRepository.findById(ledgerId).orElseThrow();
        assertThat(after.getStatus()).isEqualTo(DeadLetterStatus.ACKED.name());
        assertThat(after.getResolvedAt()).isNull();
    }

    @Test
    @DisplayName("publication_status 가 NULL 인 절대다수는 종결된다 — NULL 은 금지 상태가 아니다")
    void nullPublicationStatusCanBeResolved() {
        Long ledgerId = ledgerRow(ALLOWED_TOPIC, ALLOWED_GROUP, 0L, UUID.randomUUID().toString());

        DeadLetterTransitionService.Result resolved =
                transitionService.resolve(ledgerId, "operator", "상류에서 재발행함").orElseThrow();

        assertThat(resolved.changed()).isTrue();
        assertThat(resolved.rejectedReason()).isNull();
    }

    // ---------- drain 앵커 ----------

    @Test
    @DisplayName("발행 축이 PUBLISHED 로 종착하면 drain 앵커가 DB 시각으로 찍힌다")
    void anchorStampedOnPublished() {
        Long ledgerId = replayedIncident("order-8");
        assertThat(ledgerRepository.findById(ledgerId).orElseThrow().getLastReplaySettledAt()).isNull();

        settleOutboxAs("PUBLISHED", ledgerId);
        reconciler.reconcile();

        DeadLetterRecord after = ledgerRepository.findById(ledgerId).orElseThrow();
        assertThat(after.getPublicationStatus()).isEqualTo(PublicationStatus.PUBLISHED);
        assertThat(after.getLastReplaySettledAt()).isNotNull();
    }

    @Test
    @DisplayName("PUBLISH_FAILED 로 종착해도 앵커를 찍는다 — '발행되지 않았다' 의 증명이 아니기 때문")
    void anchorStampedOnPublishFailed() {
        Long ledgerId = replayedIncident("order-9");

        settleOutboxAs("FAILED", ledgerId);
        reconciler.reconcile();

        DeadLetterRecord after = ledgerRepository.findById(ledgerId).orElseThrow();
        assertThat(after.getPublicationStatus()).isEqualTo(PublicationStatus.PUBLISH_FAILED);
        // FAILED 분기에서만 앵커를 빼면 drain 이 재시도 중에 통과한다 — 그 변이가 여기서 red 가 된다.
        assertThat(after.getLastReplaySettledAt()).isNotNull();
    }

    @Test
    @DisplayName("PENDING 이면 종착도 앵커도 없다 — 발행 중인 건을 조기 종결하지 않는다")
    void pendingIsNotSettled() {
        Long ledgerId = replayedIncident("order-10");

        reconciler.reconcile();

        DeadLetterRecord after = ledgerRepository.findById(ledgerId).orElseThrow();
        assertThat(after.getPublicationStatus()).isEqualTo(PublicationStatus.REQUESTED);
        assertThat(after.getLastReplaySettledAt()).isNull();
    }

    // ---------- V-39: 교착 REQUESTED 의 단방향 해제 (ADR-0022 §D4) ----------

    @Test
    @DisplayName("outbox 행이 사라져 고착한 REQUESTED 를 해제하면 PUBLISH_UNKNOWN + 앵커 + 감사가 남는다")
    void releaseStuckPublication() {
        Long ledgerId = replayedIncident("order-20");
        deleteOutboxRowOf(ledgerId);

        // 먼저 **교착임을 관측한다** — reconciler 는 부재를 강등하지 않는다(부재는 실패의 증거가 아니다).
        reconciler.reconcile();
        assertThat(ledgerRepository.findById(ledgerId).orElseThrow().getPublicationStatus())
                .isEqualTo(PublicationStatus.REQUESTED);

        DeadLetterPublicationOverrideService.Result result = overrideService
                .releaseStuckPublication(ledgerId, "admin(operator)", "broker offset 확인 — 소비 흔적 없음")
                .orElseThrow();

        assertThat(result.released()).isEqualTo(1);
        assertThat(result.rejections()).isEmpty();
        DeadLetterRecord after = ledgerRepository.findById(ledgerId).orElseThrow();
        assertThat(after.getPublicationStatus()).isEqualTo(PublicationStatus.PUBLISH_UNKNOWN);
        // 발행 여부를 모르므로 drain ⓓ 앵커도 찍는다 — 소비 재시도가 끝났다고 가정할 수 없다.
        assertThat(after.getLastReplaySettledAt()).isNotNull();
        // 감사가 **원장에** 남는다. 로그에만 남기면 이 action 은 존재 이유를 잃는다.
        assertThat(after.getPublicationOverrideBy()).isEqualTo("admin(operator)");
        assertThat(after.getPublicationOverrideReason()).isEqualTo("broker offset 확인 — 소비 흔적 없음");
    }

    @Test
    @DisplayName("outbox 행이 아직 있으면 해제를 거부한다 — reconciler 와 경쟁하는 두 번째 종착 경로를 막는다")
    void refusesWhenOutboxRowStillExists() {
        Long ledgerId = replayedIncident("order-21");

        DeadLetterPublicationOverrideService.Result result = overrideService
                .releaseStuckPublication(ledgerId, "admin(operator)", "성급한 해제 시도")
                .orElseThrow();

        assertThat(result.released()).isZero();
        assertThat(result.rejections()).anyMatch(r -> r.contains("outbox 행이 아직 있다"));
        DeadLetterRecord after = ledgerRepository.findById(ledgerId).orElseThrow();
        // 상태로 확인한다 — 거부 응답만 보면 옮기고 나서 거부해도 통과한다.
        assertThat(after.getPublicationStatus()).isEqualTo(PublicationStatus.REQUESTED);
        assertThat(after.getPublicationOverrideBy()).isNull();
        assertThat(after.getLastReplaySettledAt()).isNull();
    }

    @Test
    @DisplayName("PUBLISH_UNKNOWN 은 재발행을 열지 않는다 — claim allow-list 의 default-deny 가 우연이 아님")
    void publishUnknownIsNotReclaimable() {
        Long ledgerId = replayedIncident("order-22");
        deleteOutboxRowOf(ledgerId);
        overrideService.releaseStuckPublication(ledgerId, "admin(operator)", "확인함").orElseThrow();
        long outboxBefore = outboxEventJpaRepository.count();

        DeadLetterReplayService.Result result = replay(ledgerId);

        assertThat(result.accepted()).isFalse();
        // claim allow-list 에 PUBLISH_UNKNOWN 을 더하면 이 단언이 red 가 된다.
        assertThat(outboxEventJpaRepository.count()).isEqualTo(outboxBefore);
        assertThat(ledgerRepository.findById(ledgerId).orElseThrow().getPublicationStatus())
                .isEqualTo(PublicationStatus.PUBLISH_UNKNOWN);
    }

    @Test
    @DisplayName("PUBLISH_UNKNOWN 에서 사건 종결은 허용된다 — I-1 이 막는 것은 REQUESTED 뿐이다")
    void publishUnknownAllowsResolution() {
        Long ledgerId = replayedIncident("order-23");
        deleteOutboxRowOf(ledgerId);
        overrideService.releaseStuckPublication(ledgerId, "admin(operator)", "확인함").orElseThrow();

        DeadLetterTransitionService.Result result =
                transitionService.resolve(ledgerId, "operator", "수동 재처리 완료").orElseThrow();

        // 막으면 교착이 상태만 바꿔 유지된다 — 그 변이가 여기서 red 가 된다.
        assertThat(result.rejectedReason()).isNull();
        assertThat(result.changed()).isTrue();
        assertThat(ledgerRepository.findById(ledgerId).orElseThrow().getStatus()).isEqualTo("RESOLVED");
    }

    @Test
    @DisplayName("REQUESTED 가 없는 incident 에 해제를 걸면 사유와 함께 아무 것도 옮기지 않는다")
    void noRequestedRowToRelease() {
        Published published = publish(ALLOWED_TOPIC, "order-24");
        Long ledgerId = ledgerRow(ALLOWED_TOPIC, ALLOWED_GROUP, published.offset(), published.eventId());

        DeadLetterPublicationOverrideService.Result result = overrideService
                .releaseStuckPublication(ledgerId, "admin(operator)", "확인함").orElseThrow();

        assertThat(result.released()).isZero();
        assertThat(result.rejections()).anyMatch(r -> r.contains("REQUESTED 인 행이 없다"));
        assertThat(ledgerRepository.findById(ledgerId).orElseThrow().getPublicationStatus()).isNull();
    }

    // ---------- V-35: 진입점 → 발행 → 재실패 → 상관 관통 ----------

    @Test
    @DisplayName("진입점이 만든 앵커로 재발행분이 실제 발행되고, 그 재실패가 같은 root 에 상관된다")
    void entrypointToCorrelation() throws Exception {
        Published published = publish(ALLOWED_TOPIC, "order-11");
        Long rootId = ledgerRow(ALLOWED_TOPIC, ALLOWED_GROUP, published);
        properties.getReplay().setEnabled(true);
        DeadLetterReplayService.Result accepted = replay(rootId);
        assertThat(accepted.accepted()).isTrue();

        // 1) poller 가 replay 행을 실제로 발행한다.
        pollingService.pollAndPublish();

        ConsumerRecord<String, String> republished = lastRecordWithHeader(ALLOWED_TOPIC,
                ReplayHeaders.ATTEMPT_ID, accepted.attemptId());
        assertThat(republished).as("재발행 레코드를 찾지 못했다").isNotNull();
        // 2) 진입점이 만든 헤더가 그대로 실린다 — fixture 가 아니라 실제 값이다.
        assertThat(header(republished, ReplayHeaders.LEDGER_OWNER)).isEqualTo("order");
        assertThat(header(republished, ReplayHeaders.TARGET_GROUP)).isEqualTo(ALLOWED_GROUP);
        assertThat(header(republished, ReplayHeaders.ROOT_ID)).isEqualTo(String.valueOf(rootId));
        // 3) 원본 좌표·payload 가 보존된다(§D8-3 fence 가 주장하는 것).
        assertThat(republished.value()).isEqualTo(originalValue(ALLOWED_TOPIC, published.offset()));
        assertThat(republished.timestamp()).isEqualTo(originalTimestamp(ALLOWED_TOPIC, published.offset()));
        // 4) root 의 digest 가 **재발행된 payload** 의 digest 와 같다 — 상관 대조 축 9의 정본이다.
        assertThat(ledgerRepository.findById(rootId).orElseThrow().getLastReplayPayloadDigest())
                .isEqualTo(PayloadDigest.sha256Hex(republished.value()));

        // 5) 그 재발행분이 표적 group 에서 다시 실패했다고 보고 **실제 DLT 를 `.dlq` 에 흘린다**.
        //    recorder 를 직접 부르지 않는다 — DlqHeaders 판독과 DeadLetterConsumer 진입까지 관통시켜야
        //    "진입점이 만든 헤더가 실제 소비 경로에서 읽힌다" 가 관측된다.
        sendAsDeadLetter(republished);

        // 6) **독립 incident 로 갈라지지 않고** 같은 root 에 자식으로 붙는다.
        await().atMost(Duration.ofSeconds(30)).until(() -> ledgerRepository.count() == 2);
        List<DeadLetterRecord> all = ledgerRepository.findAll();
        assertThat(all).hasSize(2);
        DeadLetterRecord child = all.stream().filter(r -> !r.getId().equals(rootId)).findFirst().orElseThrow();
        assertThat(child.getRootRecordId()).isEqualTo(rootId);
        // 사건은 여전히 1건이다 — 재실패가 backlog 를 늘리면 운영자가 같은 사건을 두 번 센다.
        assertThat(ledgerRepository.countUnresolved()).isEqualTo(1);
    }

    // ---------- V-28d 배선: 실제 adapter 를 거친다 ----------

    @Test
    @DisplayName("stock.reservation.result 는 실제 Order 를 조회해 갈린다 — adapter 가 배선돼 있어야 한다")
    void preconditionUsesRealOrderAdapter() {
        properties.getReplay().setEnabled(true);

        Order pending = orderJpaRepository.save(Order.create(1L, "ORD-" + UUID.randomUUID(), "받는이",
                "010-0000-0000", "12345", "주소", List.of(new OrderItemData(1L, 1, 1000L))));
        Published allowed = publishReservationResult(pending.getId(), true);
        Long allowedLedger = ledgerRow(STOCK_TOPIC, STOCK_GROUP, allowed);

        assertThat(replay(allowedLedger).rejections())
                .as("PENDING·미확정 주문은 통과해야 한다 — adapter 가 없으면 fail-closed 로 거부된다")
                .isEmpty();

        // 같은 토픽이라도 주문 상태가 다르면 갈린다 — 상태 검사를 지우면 이 단언이 red 가 된다.
        Order cancelled = orderJpaRepository.save(Order.create(1L, "ORD-" + UUID.randomUUID(), "받는이",
                "010-0000-0000", "12345", "주소", List.of(new OrderItemData(1L, 1, 1000L))));
        cancelled.cancel();
        orderJpaRepository.save(cancelled);
        Published denied = publishReservationResult(cancelled.getId(), true);
        Long deniedLedger = ledgerRow(STOCK_TOPIC, STOCK_GROUP, denied);

        assertThat(replay(deniedLedger).rejections())
                .anyMatch(r -> r.contains("사전조건 불충족"));
    }

    // ---------- V-28e: 정책 감사 write 의 동시성 ----------

    @Test
    @DisplayName("같은 root 에 allow 와 deny 가 동시에 와도 root 판정과 발행 결과가 어긋나지 않는다")
    void concurrentAllowAndDenyStaySerialized() throws Exception {
        // allow 대상(정상 좌표)과 deny 대상(정책 금지 토픽)을 **같은 root** 에 겹치게 만들 수는 없다 —
        // 좌표가 곧 사건이기 때문이다. 대신 같은 root 에 **동시 replay 요청 2건**을 넣어
        // claim 과 감사 write 가 root 잠금에서 직렬화되는지 본다.
        Published published = publish(ALLOWED_TOPIC, "order-12");
        Long rootId = ledgerRow(ALLOWED_TOPIC, ALLOWED_GROUP, published);
        properties.getReplay().setEnabled(true);

        ExecutorService executor = Executors.newFixedThreadPool(2);
        try {
            CountDownLatch start = new CountDownLatch(1);
            List<Future<DeadLetterReplayService.Result>> futures = List.of(
                    executor.submit(() -> { start.await(); return replay(rootId); }),
                    executor.submit(() -> { start.await(); return replay(rootId); }));
            start.countDown();

            List<DeadLetterReplayService.Result> results = List.of(
                    futures.get(0).get(30, TimeUnit.SECONDS), futures.get(1).get(30, TimeUnit.SECONDS));

            // **정확히 하나만 승인된다.** 둘 다 승인되면 같은 메시지가 두 번 발행된다.
            assertThat(results).filteredOn(DeadLetterReplayService.Result::accepted).hasSize(1);
            assertThat(outboxEventJpaRepository.count()).isEqualTo(1);

            // root 의 감사 기록과 발행 축이 **서로 모순되지 않는다** — 승인된 판정은 ALLOW 여야 한다.
            DeadLetterRecord root = ledgerRepository.findById(rootId).orElseThrow();
            assertThat(root.getPublicationStatus()).isEqualTo(PublicationStatus.REQUESTED);
            assertThat(root.getReplayPolicy()).endsWith(":ALLOW");
            assertThat(root.getLastReplayAttemptId()).isNotBlank();
        } finally {
            executor.shutdownNow();
        }
    }

    @Test
    @DisplayName("deny 요청이 동시에 두 번 와도 감사 기록은 deny 로 수렴하고 outbox 는 생기지 않는다")
    void concurrentDenyConverges() throws Exception {
        Published published = publish(DENIED_TOPIC, "order-13");
        Long rootId = ledgerRow(DENIED_TOPIC, DENIED_GROUP, published);
        properties.getReplay().setEnabled(true);

        ExecutorService executor = Executors.newFixedThreadPool(2);
        try {
            CountDownLatch start = new CountDownLatch(1);
            List<Future<DeadLetterReplayService.Result>> futures = List.of(
                    executor.submit(() -> { start.await(); return replay(rootId); }),
                    executor.submit(() -> { start.await(); return replay(rootId); }));
            start.countDown();
            futures.get(0).get(30, TimeUnit.SECONDS);
            futures.get(1).get(30, TimeUnit.SECONDS);
        } finally {
            executor.shutdownNow();
        }

        DeadLetterRecord root = ledgerRepository.findById(rootId).orElseThrow();
        assertThat(root.getReplayPolicy()).isEqualTo("order/payment.requested:v1:DENY");
        assertThat(root.getPublicationStatus()).isNull();
        assertThat(outboxEventJpaRepository.count()).isZero();
    }

    // ---------- V-14: 잠금이 I-1 원자성의 근거다 ----------

    @Test
    @DisplayName("claim 을 쥔 트랜잭션이 커밋할 때까지 종결이 대기하고, 깨어나 REQUESTED 를 보고 거부한다")
    void resolutionWaitsForClaimLock() throws Exception {
        Published published = publish(ALLOWED_TOPIC, "order-7");
        Long ledgerId = ledgerRow(ALLOWED_TOPIC, ALLOWED_GROUP, published.offset(), published.eventId());

        CountDownLatch locked = new CountDownLatch(1);
        ExecutorService executor = Executors.newSingleThreadExecutor();
        try {
            // A: root 를 FOR UPDATE 로 잠근 채 잠시 들고 있다가 **그 다음에** REQUESTED 를 쓴다.
            //    (진입점 claim 이 하는 일을 그대로, 다만 잠금 보유 구간을 관측 가능하게 늘려서)
            Future<?> holder = executor.submit(() -> transactionTemplate.execute(status -> {
                ledgerRepository.findByIdForUpdate(ledgerId);
                locked.countDown();
                sleepQuietly(1500);
                ledgerRepository.claimPublication(ledgerId);
                return null;
            }));
            assertThat(locked.await(10, TimeUnit.SECONDS)).isTrue();

            // B: 이 시점의 DB 에는 아직 publication_status 가 NULL 이다. 잠금을 기다리지 않으면
            //    NULL 을 읽고 종결해버린다 — 그것이 정확히 I-1 이 막아야 하는 것이다.
            DeadLetterTransitionService.Result resolved =
                    transitionService.resolve(ledgerId, "operator", "확인했다").orElseThrow();
            holder.get(30, TimeUnit.SECONDS);

            // **잠금 선행을 지우는 변이(findByIdForUpdate → findById)에서 이 단언이 red 가 된다.**
            // 조건부 UPDATE 없이 평범한 Java 검사로 I-1 을 세운 근거가 여기서 관측된다.
            assertThat(resolved.changed()).isFalse();
            assertThat(resolved.rejectedReason()).contains("발행 결과가 미확정");
        } finally {
            executor.shutdownNow();
        }

        DeadLetterRecord after = ledgerRepository.findById(ledgerId).orElseThrow();
        assertThat(after.getStatus()).isEqualTo(DeadLetterStatus.OPEN.name());
        assertThat(after.getResolvedAt()).isNull();
        assertThat(after.getPublicationStatus()).isEqualTo(PublicationStatus.REQUESTED);
    }

    private static void sleepQuietly(long millis) {
        try {
            Thread.sleep(millis);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    // ---------- helper ----------

    /** replay 를 개시해 REQUESTED 상태의 incident 를 만든다. */
    private Long replayedIncident(String key) {
        Published published = publish(ALLOWED_TOPIC, key);
        Long ledgerId = ledgerRow(ALLOWED_TOPIC, ALLOWED_GROUP, published.offset(), published.eventId());
        properties.getReplay().setEnabled(true);
        assertThat(replay(ledgerId).accepted()).isTrue();
        return ledgerId;
    }

    /** 연결된 outbox 행을 **강제로 삭제**한다 — cleanup 제외 조건을 뚫린 상태(계약 위반 신호)를 만든다. */
    private void deleteOutboxRowOf(Long ledgerId) {
        Long outboxEventId = jdbcTemplate.queryForObject(
                "SELECT outbox_event_id FROM dead_letter_records WHERE id = ?", Long.class, ledgerId);
        jdbcTemplate.update("DELETE FROM outbox_events WHERE id = ?", outboxEventId);
    }

    /** 해당 incident 에 연결된 replay outbox 행을 지정 상태로 종착시킨다(발행 결과를 흉내낸다). */
    private void settleOutboxAs(String outboxStatus, Long ledgerId) {
        Long outboxEventId = jdbcTemplate.queryForObject(
                "SELECT outbox_event_id FROM dead_letter_records WHERE id = ?", Long.class, ledgerId);
        jdbcTemplate.update("UPDATE outbox_events SET status = ?, published_at = NOW(6) WHERE id = ?",
                outboxStatus, outboxEventId);
    }

    private Published publishReservationResult(Long orderId, boolean reserved) {
        String eventId = UUID.randomUUID().toString();
        String value = "{\"eventId\":\"" + eventId + "\",\"eventType\":\"" + STOCK_TOPIC
                + "\",\"payload\":{\"orderId\":" + orderId + ",\"reserved\":" + reserved + "}}";
        try {
            var metadata = kafkaTemplate.send(STOCK_TOPIC, 0, "order-" + orderId, value)
                    .get().getRecordMetadata();
            return new Published(metadata.offset(), eventId, metadata.timestamp(), "order-" + orderId);
        } catch (Exception e) {
            throw new IllegalStateException("테스트 레코드 발행 실패", e);
        }
    }

    /**
     * {@code DeadLetterPublishingRecoverer} 가 만드는 것과 같은 모양의 DLT 레코드를 `.dlq` 에 싣는다.
     * 원본 좌표는 표준 {@code DLT_*} 헤더로, 상관 축은 재발행 레코드가 실어온 {@code pc-replay-*} 를
     * 그대로 옮긴다 — 실제 recoverer 도 application 헤더를 보존한다.
     */
    private void sendAsDeadLetter(ConsumerRecord<String, String> republished) {
        ProducerRecord<String, String> dlt = new ProducerRecord<>(
                ALLOWED_TOPIC + ".dlq", null, republished.key(), republished.value());
        addHeader(dlt, KafkaHeaders.DLT_ORIGINAL_TOPIC, ALLOWED_TOPIC);
        addHeader(dlt, KafkaHeaders.DLT_ORIGINAL_PARTITION, intBytes(republished.partition()));
        addHeader(dlt, KafkaHeaders.DLT_ORIGINAL_OFFSET, longBytes(republished.offset()));
        addHeader(dlt, KafkaHeaders.DLT_ORIGINAL_TIMESTAMP, longBytes(republished.timestamp()));
        addHeader(dlt, KafkaHeaders.DLT_ORIGINAL_CONSUMER_GROUP, ALLOWED_GROUP);
        addHeader(dlt, KafkaHeaders.DLT_EXCEPTION_FQCN, "java.lang.IllegalStateException");
        addHeader(dlt, KafkaHeaders.DLT_EXCEPTION_MESSAGE, "재실패");
        for (String key : ReplayHeaders.ALLOWED) {
            addHeader(dlt, key, header(republished, key));
        }
        try {
            kafkaTemplate.send(dlt).get();
        } catch (Exception e) {
            throw new IllegalStateException("DLT 발행 실패", e);
        }
    }

    private void addHeader(ProducerRecord<String, String> record, String key, String value) {
        record.headers().add(key, value.getBytes(StandardCharsets.UTF_8));
    }

    private void addHeader(ProducerRecord<String, String> record, String key, byte[] value) {
        record.headers().add(key, value);
    }

    private byte[] intBytes(int value) {
        return java.nio.ByteBuffer.allocate(Integer.BYTES).putInt(value).array();
    }

    private byte[] longBytes(long value) {
        return java.nio.ByteBuffer.allocate(Long.BYTES).putLong(value).array();
    }

    private String header(ConsumerRecord<String, String> record, String key) {
        var header = record.headers().lastHeader(key);
        return header == null ? null : new String(header.value(), StandardCharsets.UTF_8);
    }

    /** 지정 헤더 값을 가진 마지막 레코드를 찾는다. */
    private ConsumerRecord<String, String> lastRecordWithHeader(String topic, String headerKey, String expected) {
        ConsumerRecord<String, String> found = null;
        for (ConsumerRecord<String, String> record : readAll(topic)) {
            if (expected.equals(header(record, headerKey))) {
                found = record;
            }
        }
        return found;
    }

    private String originalValue(String topic, long offset) {
        return readAll(topic).stream().filter(r -> r.offset() == offset).findFirst().orElseThrow().value();
    }

    private long originalTimestamp(String topic, long offset) {
        return readAll(topic).stream().filter(r -> r.offset() == offset).findFirst().orElseThrow().timestamp();
    }

    private List<ConsumerRecord<String, String>> readAll(String topic) {
        Properties props = new Properties();
        props.put("bootstrap.servers", SharedContainers.KAFKA.getBootstrapServers());
        props.put("group.id", "test-read-" + UUID.randomUUID());
        props.put("key.deserializer", "org.apache.kafka.common.serialization.StringDeserializer");
        props.put("value.deserializer", "org.apache.kafka.common.serialization.StringDeserializer");
        try (KafkaConsumer<String, String> consumer = new KafkaConsumer<>(props)) {
            // assign 전용 — group 조율 지연이라는 변수를 없앤다(기존 테스트와 같은 이유).
            List<TopicPartition> partitions = consumer.partitionsFor(topic).stream()
                    .map(info -> new TopicPartition(topic, info.partition()))
                    .toList();
            consumer.assign(partitions);
            consumer.seekToBeginning(partitions);
            List<ConsumerRecord<String, String>> collected = new ArrayList<>();
            long deadline = System.currentTimeMillis() + 15_000;
            // **beginning 을 뺀 상대값이다.** cleanKafkaTopics 의 deleteRecords 는 low watermark 만
            // 올리고 end offset 은 그대로 둔다. 절대값을 목표로 삼으면 seekToBeginning 이 닿을 수
            // 없는 수를 기다리다 15초를 통째로 태운다(D-032).
            var endOff = consumer.endOffsets(partitions);
            var beginOff = consumer.beginningOffsets(partitions);
            long end = partitions.stream().mapToLong(tp -> endOff.get(tp) - beginOff.get(tp)).sum();
            while (collected.size() < end && System.currentTimeMillis() < deadline) {
                consumer.poll(Duration.ofMillis(500)).records(topic).forEach(collected::add);
            }
            return collected;
        }
    }


    private DeadLetterReplayService.Result replay(Long ledgerId) {
        Optional<DeadLetterReplayService.Result> outcome = replayService.replay(ledgerId, "operator");
        return outcome.orElseThrow(() -> new AssertionError("원장에 행이 없다 — id=" + ledgerId));
    }

    /** 브로커에 실린 원본 레코드의 좌표와 eventId. replay 원본은 원장 사본이 아니라 이 레코드다. */
    private record Published(long offset, String eventId, long timestamp, String key) {
    }

    private Published publish(String topic, String key) {
        String eventId = UUID.randomUUID().toString();
        String value = "{\"eventId\":\"" + eventId + "\",\"eventType\":\"" + topic
                + "\",\"payload\":{\"orderId\":1}}";
        try {
            var metadata = kafkaTemplate.send(topic, 0, key, value).get().getRecordMetadata();
            return new Published(metadata.offset(), eventId, metadata.timestamp(), key);
        } catch (Exception e) {
            throw new IllegalStateException("테스트 레코드 발행 실패", e);
        }
    }

    private Long ledgerRow(String topic, String group, Published published) {
        return ledgerRow(topic, group, published.offset(), published.eventId(),
                published.timestamp(), published.key());
    }

    private Long ledgerRow(String topic, String group, long offset, String eventId) {
        return ledgerRow(topic, group, offset, eventId, System.currentTimeMillis(), "order-1");
    }

    /**
     * original_timestamp 는 **실제 원본 레코드의 timestamp** 여야 한다 — 재실패 상관이
     * 그 값을 대조 축으로 쓰므로, 임의 값을 넣으면 정상 attempt 가 독립 root 로 갈라진다.
     * 과거 값(예: 고정 상수)을 쓰면 멱등 안전창(7d)이 이미 만료돼 모든 케이스가 [안전창] 으로 거부된다.
     */
    private Long ledgerRow(String topic, String group, long offset, String eventId,
                           long originalTimestamp, String originalKey) {
        recorder.record(new DlqOrigin(DlqOriginKind.RESOLVED_ORIGIN, topic, 0, offset,
                group, originalKey, originalTimestamp, "java.lang.IllegalStateException", "boom",
                "{\"eventId\":\"" + eventId + "\"}", null, null, null, null));
        List<DeadLetterRecord> rows = ledgerRepository.findAll();
        DeadLetterRecord row = rows.stream()
                .filter(r -> r.getOriginOffset() == offset && topic.equals(r.getOriginTopic()))
                .findFirst().orElseThrow();
        jdbcTemplate.update("UPDATE dead_letter_records SET event_id = ? WHERE id = ?", eventId, row.getId());
        return row.getId();
    }
}
