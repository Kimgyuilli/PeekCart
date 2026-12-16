package com.peekcart.order.infrastructure;

import com.peekcart.order.domain.model.Cart;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.util.Optional;

public interface CartJpaRepository extends JpaRepository<Cart, Long> {

    /** 장바구니와 품목을 한 질의로 읽는다. 호출처는 모두 품목을 읽는다(D-132, 요청당 왕복 수). */
    @Query("SELECT c FROM Cart c LEFT JOIN FETCH c.items WHERE c.userId = :userId")
    Optional<Cart> findByUserId(@Param("userId") Long userId);
}
