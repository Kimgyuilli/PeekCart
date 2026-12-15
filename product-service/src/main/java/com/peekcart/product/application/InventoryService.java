package com.peekcart.product.application;

import com.peekcart.global.exception.ErrorCode;
import com.peekcart.product.domain.exception.ProductException;
import com.peekcart.product.domain.repository.InventoryRepository;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/**
 * 재고 차감/복구를 담당하는 애플리케이션 서비스.
 *
 * <p>차감과 복구는 각각 조건부 원자 UPDATE 한 문장이다 (ADR-0051 D1 · D2). 같은 재고 행의 쓰기는 InnoDB 행 잠금으로
 * 줄을 서므로 낙관락 충돌과 그 재시도가 생기지 않는다. Redis 분산 락은 앞단에 두지 않는다. 호출자(consumer)의
 * 트랜잭션에 REQUIRED 로 참여하는 구조에서는 락 해제가 커밋보다 먼저 일어나 직렬화에 기여하지 못한다(D-025).
 */
@Service
@Transactional
@RequiredArgsConstructor
public class InventoryService {

    private final InventoryRepository inventoryRepository;

    /**
     * 재고가 충분할 때만 차감한다. 판정과 차감이 한 문장이라 읽고 쓰는 사이의 틈이 없다 (ADR-0051 D1).
     *
     * @param productId 상품 PK
     * @param quantity  차감 수량
     * @return 차감했으면 true. 재고가 부족하거나 상품 재고가 없으면 false
     */
    public boolean decreaseStockIfSufficient(Long productId, int quantity) {
        return inventoryRepository.decreaseStockIfSufficient(productId, quantity) == 1;
    }

    /**
     * 재고를 복구한다 (ADR-0051 D2).
     *
     * @param productId 상품 PK
     * @param quantity  복구 수량
     * @throws IllegalArgumentException 복구 수량이 1 미만이면
     * @throws ProductException 상품 재고가 없으면 {@code PRD-001}
     */
    public void restoreStock(Long productId, int quantity) {
        if (quantity <= 0) throw new IllegalArgumentException("복구 수량은 1 이상이어야 합니다.");
        if (inventoryRepository.increaseStock(productId, quantity) == 0) {
            throw new ProductException(ErrorCode.PRD_001);
        }
    }
}
