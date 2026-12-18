package com.peekcart.global.idempotency;

/**
 * Consumer 멱등성 처리 이력 저장소 인터페이스.
 */
public interface ProcessedEventRepository {

    /**
     * 처리 이력이 없을 때만 기록한다. 한 문장({@code INSERT IGNORE})이라 존재 확인 조회가 따로 없다.
     * <p>
     * 같은 키를 다른 트랜잭션이 기록하고 아직 커밋하지 않았으면 그 트랜잭션이 끝날 때까지 기다린다. 그쪽이 커밋하면
     * {@code false}, 롤백하면 이번 기록이 들어가 {@code true} 다. 호출자의 트랜잭션 안에서만 부른다.
     *
     * @param event 처리 이력
     * @return 이번에 기록했으면 {@code true}, 이미 있으면 {@code false}
     */
    boolean saveIfAbsent(ProcessedEvent event);
}
