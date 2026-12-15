package com.peekcart.product.domain.repository;

import com.peekcart.product.domain.model.Inventory;

import java.util.Optional;

/**
 * 재고 도메인 리포지터리 인터페이스.
 *
 * <p>재고 수량은 엔티티를 바꾸지 않고 아래 두 조건부 UPDATE 로만 바꾼다 (ADR-0051).
 * 음수 재고 불가라는 불변식은 차감 문장의 조건과 DB 행 잠금이 지킨다.
 */
public interface InventoryRepository {
    Inventory save(Inventory inventory);
    Optional<Inventory> findByProductId(Long productId);

    /**
     * 재고가 {@code quantity} 이상일 때만 한 문장으로 차감한다 (ADR-0051 D1).
     *
     * @return 바뀐 행 수. 0 이면 재고 부족이거나 재고 행이 없다
     */
    int decreaseStockIfSufficient(Long productId, int quantity);

    /**
     * 재고를 한 문장으로 더한다 (ADR-0051 D2).
     *
     * @return 바뀐 행 수. 0 이면 재고 행이 없다
     */
    int increaseStock(Long productId, int quantity);
}
