package com.peekcart.order.infrastructure.kafka;

import com.peekcart.global.kafka.JitteredSequenceBackOff;
import com.peekcart.global.kafka.KafkaTopicConfigs;
import com.peekcart.global.kafka.KafkaTopicReconciler;
import com.peekcart.global.replay.OriginalRecordReader;
import com.peekcart.global.kafka.MdcPayloadExtractor;
import com.peekcart.global.kafka.MdcRecordInterceptor;
import com.peekcart.global.port.SlackPort;
import com.peekcart.global.retention.IdempotencyRetentionProperties;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.apache.kafka.clients.admin.NewTopic;
import org.apache.kafka.common.TopicPartition;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.kafka.config.ConcurrentKafkaListenerContainerFactory;
import org.springframework.kafka.config.TopicBuilder;
import org.springframework.kafka.core.ConsumerFactory;
import org.springframework.kafka.core.KafkaAdmin;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.listener.CommonErrorHandler;
import org.springframework.kafka.listener.ContainerProperties;
import org.springframework.kafka.listener.DeadLetterPublishingRecoverer;
import org.springframework.kafka.listener.DefaultErrorHandler;

/**
 * Order 서비스의 Kafka 배선 (ADR-0011 §D2 · ADR-0012 D4).
 * <p><b>NewTopic(producer-owns-topic)</b>: Order 는 자기가 발행하는 토픽 {@code order.created}·{@code order.cancelled}·{@code order.compensation.requested}
 * (각 {@code .dlq} 포함)의 {@link NewTopic} 만 소유한다. {@code payment.*}·{@code product.*}·{@code stock.reservation.result}
 * 는 각 발행 서비스가 소유(ADR-0011 §토픽=발행 서비스 전속).
 * <p>consumer 측: 소비 실패 시 {@code topic.dlq} 로 발행 + {@link SlackPort}(:common) 알림.
 */
@Slf4j
@Configuration
@RequiredArgsConstructor
public class OrderKafkaConfig {

    private final SlackPort slackPort;

    /**
     * 토픽 config 의 값 출처 (ADR-0020 §D4-1).
     * {@code retention.ms} 는 멱등 창 계산의 입력({@code floor.kafka-topic-retention})과
     * <b>같은 출처</b>에서 유도한다 — 두 곳에 따로 적으면 갈라진다.
     */
    private final IdempotencyRetentionProperties retentionProperties;

    private java.util.Map<String, String> businessConfigs() {
        return KafkaTopicConfigs.business(retentionProperties.getFloor().getKafkaTopicRetention(),
                retentionProperties.topicMessageTimestampBeforeMax());
    }

    private java.util.Map<String, String> dlqConfigs() {
        return KafkaTopicConfigs.dlq(retentionProperties.getFloor().getKafkaTopicRetention(),
                retentionProperties.topicMessageTimestampBeforeMax());
    }

    // --- 발행 토픽(producer-owns-topic) ---

    /**
     * 주문 생성. 6파티션이다(ADR-0052 D1). product(Pod 당 2 × replica 3)와 payment(6)의 소비 스레드가 파티션 수에 맞춰져 있다.
     * 이미 있는 브로커에서는 늘리기만 한다. KafkaAdmin 은 선언보다 적은 토픽을 늘리고 많은 토픽은 줄이지 않는다.
     */
    @Bean
    public NewTopic orderCreatedTopic() {
        return TopicBuilder.name("order.created").partitions(6).replicas(1).configs(businessConfigs()).build();
    }

    @Bean
    public NewTopic orderCancelledTopic() {
        return TopicBuilder.name("order.cancelled").partitions(3).replicas(1).configs(businessConfigs()).build();
    }

    /**
     * 환불 보상 요청 (ADR-0018 D1). Order 가 PAID_BUT_CANCELLED 를 감지하고 Payment 가 소비한다.
     */
    @Bean
    public NewTopic orderCompensationRequestedTopic() {
        return TopicBuilder.name("order.compensation.requested").partitions(3).replicas(1).configs(businessConfigs()).build();
    }

    // --- 발행 토픽 DLQ ---
    @Bean
    public NewTopic orderCreatedDlqTopic() {
        return TopicBuilder.name("order.created.dlq").partitions(1).replicas(1).configs(dlqConfigs()).build();
    }

    @Bean
    public NewTopic orderCancelledDlqTopic() {
        return TopicBuilder.name("order.cancelled.dlq").partitions(1).replicas(1).configs(dlqConfigs()).build();
    }

    @Bean
    public NewTopic orderCompensationRequestedDlqTopic() {
        return TopicBuilder.name("order.compensation.requested.dlq").partitions(1).replicas(1).configs(dlqConfigs()).build();
    }

    // --- Error Handler + DLQ ---
    @Bean
    public CommonErrorHandler kafkaErrorHandler(KafkaTemplate<String, String> kafkaTemplate) {
        DeadLetterPublishingRecoverer dlqRecoverer = new DeadLetterPublishingRecoverer(
                kafkaTemplate,
                (record, ex) -> new TopicPartition(record.topic() + ".dlq", -1)
        );
        dlqRecoverer.setFailIfSendResultIsError(true);

        return new DefaultErrorHandler((record, exception) -> {
            String message = String.format(
                    "[DLQ] topic=%s, partition=%d, offset=%d, exception=%s",
                    record.topic(), record.partition(), record.offset(),
                    exception.getMessage()
            );
            log.error(message, exception);
            dlqRecoverer.accept(record, exception);
            try {
                slackPort.send(message);
            } catch (Exception e) {
                log.warn("DLQ Slack 알림 발송 실패", e);
            }
        }, new JitteredSequenceBackOff(0.5, 1_000, 5_000, 30_000));
    }

    @Bean
    public ConcurrentKafkaListenerContainerFactory<String, String> kafkaListenerContainerFactory(
            ConsumerFactory<String, String> consumerFactory,
            CommonErrorHandler kafkaErrorHandler,
            MdcPayloadExtractor mdcPayloadExtractor) {
        ConcurrentKafkaListenerContainerFactory<String, String> factory =
                new ConcurrentKafkaListenerContainerFactory<>();
        factory.setConsumerFactory(consumerFactory);
        factory.getContainerProperties().setAckMode(ContainerProperties.AckMode.RECORD);
        factory.setCommonErrorHandler(kafkaErrorHandler);
        factory.setRecordInterceptor(new MdcRecordInterceptor(mdcPayloadExtractor));
        return factory;
    }

    /**
     * DLQ replay 좌표 reader.
     *
     * <p><b>공통 모듈에서 자동 등록하지 않는다</b> — {@code @Component} 로 두면 Kafka 가 없는 서비스
     * (user-service)의 컨텍스트가 {@code KafkaAdmin} 부재로 깨진다. 원장을 가진 서비스만 등록한다.
     */
    @Bean
    public OriginalRecordReader originalRecordReader(KafkaAdmin kafkaAdmin,
                                                     ConsumerFactory<String, String> consumerFactory,
                                                     IdempotencyRetentionProperties retentionProperties) {
        return new OriginalRecordReader(kafkaAdmin, consumerFactory, retentionProperties);
    }

    /**
     * 기동 뒤 토픽 재적용. 생성 경합을 겪은 토픽은 기동 중 적용에서 config 갱신을 받지 못한다(D-106).
     *
     * <p><b>공통 모듈에서 자동 등록하지 않는다</b> — {@code KafkaAdmin} 이 없는 user-service 의 컨텍스트가 깨진다.
     * 토픽을 선언하는 서비스만 등록한다.
     */
    @Bean
    public KafkaTopicReconciler kafkaTopicReconciler(KafkaAdmin kafkaAdmin) {
        return new KafkaTopicReconciler(kafkaAdmin);
    }
}
