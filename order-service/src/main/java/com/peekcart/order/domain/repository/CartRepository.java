package com.peekcart.order.domain.repository;

import com.peekcart.order.domain.model.Cart;

import java.util.Optional;

/**
 * 장바구니 도메인 리포지터리 인터페이스.
 */
public interface CartRepository {
    Cart save(Cart cart);
    /** 변경을 바로 내보낸다. 새 품목의 id 를 응답에 싣기 위해 쓴다. */
    Cart saveAndFlush(Cart cart);
    Optional<Cart> findByUserId(Long userId);
}
