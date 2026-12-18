package com.peekcart.global.idempotency;

import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Modifying;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;

/**
 * {@link ProcessedEvent} JPA Repository.
 */
public interface ProcessedEventJpaRepository extends JpaRepository<ProcessedEvent, Long> {

    /**
     * UK {@code (event_id, consumer_group)} 가 없을 때만 넣는다. 바뀐 행 수가 1 이면 새 기록, 0 이면 중복이다.
     * {@code IGNORE} 는 UK 충돌 말고도 길이 초과 같은 오류를 경고로 낮추므로 값은 {@link ProcessedEvent#create} 가 먼저 검사한다.
     * {@code ON DUPLICATE KEY UPDATE} 는 Connector/J 기본값({@code useAffectedRows=false})에서 중복도 1행으로 세어 쓰지 않는다.
     */
    @Modifying
    @Query(value = "INSERT IGNORE INTO processed_events (event_id, consumer_group, processed_at) "
            + "VALUES (:eventId, :consumerGroup, :processedAt)", nativeQuery = true)
    int insertIgnore(@Param("eventId") String eventId,
                     @Param("consumerGroup") String consumerGroup,
                     @Param("processedAt") LocalDateTime processedAt);

    /**
     * retention cleanup 배치 삭제 (ADR-0012 D5).
     * {@code processed_at} 이 {@code cutoff} 이전인 행을 최대 {@code limit} 건 삭제한다.
     * 자기 트랜잭션으로 실행돼(스케줄러 메서드는 비-트랜잭션) 각 batch 가 독립 커밋된다.
     *
     * @return 삭제된 행 수
     */
    @Transactional
    @Modifying
    @Query(value = "DELETE FROM processed_events WHERE processed_at < :cutoff LIMIT :limit",
            nativeQuery = true)
    int deleteBatchOlderThan(@Param("cutoff") LocalDateTime cutoff, @Param("limit") int limit);
}
