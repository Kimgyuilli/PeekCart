package com.peekcart.product.infrastructure;

import com.peekcart.product.domain.model.Inventory;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Modifying;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.time.LocalDateTime;
import java.util.Optional;

/**
 * {@link Inventory} 엔티티에 대한 Spring Data JPA 리포지터리.
 *
 * <p>두 UPDATE 모두 {@code flushAutomatically} 와 {@code clearAutomatically} 를 둔다 (ADR-0051 D6).
 * JPQL bulk UPDATE 는 다른 테이블의 대기 변경을 내보내지 않으므로 flush 가 없으면 clear 가 앞선 변경(예: 승인 복구의 원장
 * 해제)을 버린다(PR #267 전례). clear 가 없으면 같은 트랜잭션이 다시 읽는 {@link Inventory} 가 UPDATE 전 값이다.
 */
public interface InventoryJpaRepository extends JpaRepository<Inventory, Long> {
    Optional<Inventory> findByProductId(Long productId);

    @Modifying(flushAutomatically = true, clearAutomatically = true)
    @Query("UPDATE Inventory i SET i.stock = i.stock - :quantity, i.version = i.version + 1, i.updatedAt = :now "
            + "WHERE i.product.id = :productId AND i.stock >= :quantity")
    int decreaseStockIfSufficient(@Param("productId") Long productId, @Param("quantity") int quantity,
                                  @Param("now") LocalDateTime now);

    @Modifying(flushAutomatically = true, clearAutomatically = true)
    @Query("UPDATE Inventory i SET i.stock = i.stock + :quantity, i.version = i.version + 1, i.updatedAt = :now "
            + "WHERE i.product.id = :productId")
    int increaseStock(@Param("productId") Long productId, @Param("quantity") int quantity,
                      @Param("now") LocalDateTime now);
}
