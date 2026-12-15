package com.peekcart.product.application;

import com.peekcart.global.exception.ErrorCode;
import com.peekcart.product.domain.exception.ProductException;
import com.peekcart.product.domain.repository.InventoryRepository;
import com.peekcart.support.ServiceTest;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.mockito.InjectMocks;
import org.mockito.Mock;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.BDDMockito.given;
import static org.mockito.BDDMockito.then;
import static org.mockito.Mockito.never;

/**
 * 조건부 UPDATE 의 바뀐 행 수를 서비스 결과로 옮기는 규칙만 본다. 문장 자체(조건 · 잠금 · flush · clear)는
 * 실제 MySQL 에서 {@code InventoryConcurrencyTest} 가 본다.
 */
@ServiceTest
@DisplayName("InventoryService 단위 테스트")
class InventoryServiceTest {

    @InjectMocks InventoryService inventoryService;

    @Mock InventoryRepository inventoryRepository;

    @Test
    @DisplayName("decreaseStockIfSufficient: 1행이 바뀌면 차감 성공이다")
    void decrease_oneRow_succeeds() {
        given(inventoryRepository.decreaseStockIfSufficient(1L, 10)).willReturn(1);

        assertThat(inventoryService.decreaseStockIfSufficient(1L, 10)).isTrue();
    }

    @Test
    @DisplayName("decreaseStockIfSufficient: 0행이면 재고 부족(또는 재고 행 없음)이라 false 이고 예외가 아니다")
    void decrease_zeroRows_isShortageNotException() {
        given(inventoryRepository.decreaseStockIfSufficient(1L, 10)).willReturn(0);

        assertThat(inventoryService.decreaseStockIfSufficient(1L, 10)).isFalse();
    }

    @Test
    @DisplayName("restoreStock: 1행이 바뀌면 복구 성공이다")
    void restore_oneRow_succeeds() {
        given(inventoryRepository.increaseStock(1L, 20)).willReturn(1);

        inventoryService.restoreStock(1L, 20);

        then(inventoryRepository).should().increaseStock(1L, 20);
    }

    @Test
    @DisplayName("restoreStock: 0행이면 재고 행이 없는 것이라 PRD-001 예외다")
    void restore_zeroRows_throwsPRD001() {
        given(inventoryRepository.increaseStock(99L, 5)).willReturn(0);

        assertThatThrownBy(() -> inventoryService.restoreStock(99L, 5))
                .isInstanceOf(ProductException.class)
                .extracting(e -> ((ProductException) e).getErrorCode())
                .isEqualTo(ErrorCode.PRD_001);
    }

    @ParameterizedTest
    @ValueSource(ints = {0, -1})
    @DisplayName("restoreStock: 복구 수량이 1 미만이면 문장을 보내지 않고 IllegalArgumentException 이다")
    void restore_nonPositiveQuantity_throwsIAE(int quantity) {
        assertThatThrownBy(() -> inventoryService.restoreStock(1L, quantity))
                .isInstanceOf(IllegalArgumentException.class);
        then(inventoryRepository).should(never()).increaseStock(anyLong(), anyInt());
    }
}
