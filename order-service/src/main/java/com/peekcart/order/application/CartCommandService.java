package com.peekcart.order.application;

import com.peekcart.global.exception.ErrorCode;
import com.peekcart.order.application.dto.AddCartItemCommand;
import com.peekcart.order.application.dto.CartDetailDto;
import com.peekcart.order.application.dto.UpdateCartItemCommand;
import com.peekcart.order.domain.exception.OrderException;
import com.peekcart.order.domain.model.Cart;
import com.peekcart.order.domain.model.ProductPriceCache;
import com.peekcart.order.domain.repository.CartRepository;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.LinkedHashSet;
import java.util.Map;
import java.util.Optional;
import java.util.Set;

/**
 * 장바구니 수정을 담당하는 애플리케이션 서비스.
 */
@Service
@Transactional
@RequiredArgsConstructor
public class CartCommandService {

    private final CartRepository cartRepository;
    private final CartDetailReader cartDetailReader;

    /**
     * 장바구니에 상품을 추가한다. 장바구니가 없으면 자동으로 생성한다.
     * <p>
     * 상품 존재 검증은 Product 동기 호출 없이 Order 로컬 캐시로 한다. 캐시 미수신
     * 상품(존재하지 않거나 product.updated 전파 전)이면 {@code ORD-009} 로 거절한다 — createOrder 의
     * 가격 캐시 미스(ORD-007)와 동일한 eventual-consistency 재시도 시맨틱.
     *
     * @throws OrderException 상품이 캐시에 없으면 {@code ORD-009}
     */
    public CartDetailDto addItem(Long userId, AddCartItemCommand command) {
        Optional<Cart> existing = cartRepository.findByUserId(userId);
        // 가격 캐시는 한 번만 읽는다(D-132). 추가할 상품의 존재 확인과 응답 조립에 같은 IN 질의 결과를 쓴다.
        Set<Long> productIds = new LinkedHashSet<>();
        existing.ifPresent(cart -> cart.getItems().forEach(item -> productIds.add(item.getProductId())));
        productIds.add(command.productId());
        Map<Long, ProductPriceCache> products = cartDetailReader.products(productIds);
        if (!products.containsKey(command.productId())) {
            throw new OrderException(ErrorCode.ORD_009);
        }

        Cart cart = existing.orElseGet(() -> cartRepository.save(Cart.create(userId)));
        cart.addItem(command.productId(), command.quantity());
        cartRepository.saveAndFlush(cart);
        return cartDetailReader.read(cart, products);
    }

    /**
     * 장바구니 항목의 수량을 변경한다.
     *
     * @throws OrderException 장바구니가 없으면 {@code ORD-006}
     */
    public CartDetailDto updateItem(Long userId, Long cartItemId, UpdateCartItemCommand command) {
        Cart cart = cartRepository.findByUserId(userId)
                .orElseThrow(() -> new OrderException(ErrorCode.ORD_006));
        cart.updateItemQuantity(cartItemId, command.quantity());
        return cartDetailReader.read(cart);
    }

    /**
     * 장바구니 항목을 삭제한다.
     *
     * @throws OrderException 장바구니가 없으면 {@code ORD-006}
     */
    public void removeItem(Long userId, Long cartItemId) {
        Cart cart = cartRepository.findByUserId(userId)
                .orElseThrow(() -> new OrderException(ErrorCode.ORD_006));
        cart.removeItem(cartItemId);
    }
}
