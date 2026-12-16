package com.peekcart.order.application;

import com.peekcart.order.application.dto.CartDetailDto;
import com.peekcart.order.application.dto.CartItemDto;
import com.peekcart.order.domain.model.Cart;
import com.peekcart.order.domain.model.ProductPriceCache;
import com.peekcart.order.domain.repository.ProductPriceCacheRepository;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

import java.util.Map;
import java.util.function.Function;
import java.util.stream.Collectors;

/** Composes all cart responses from a single local read-model query (ADR-0036). */
@Component
@RequiredArgsConstructor
public class CartDetailReader {
    private final ProductPriceCacheRepository priceCacheRepository;

    public CartDetailDto read(Cart cart) {
        if (cart.getItems().isEmpty()) {
            return new CartDetailDto(cart.getId(), java.util.List.of());
        }
        return read(cart, products(cart.getItems().stream().map(item -> item.getProductId()).toList()));
    }

    /** 이미 읽은 가격 캐시로 응답을 조립한다. {@code products} 는 장바구니의 모든 상품을 담아야 한다. */
    public CartDetailDto read(Cart cart, Map<Long, ProductPriceCache> products) {
        return new CartDetailDto(cart.getId(), cart.getItems().stream()
                .map(item -> CartItemDto.from(item, products.get(item.getProductId()))).toList());
    }

    /** 상품들의 가격 캐시를 IN 질의 한 번으로 읽는다. 캐시에 없는 상품은 결과에 없다. */
    public Map<Long, ProductPriceCache> products(java.util.Collection<Long> productIds) {
        return priceCacheRepository.findAllByProductIdIn(productIds.stream().distinct().toList()).stream()
                .collect(Collectors.toMap(ProductPriceCache::getProductId, Function.identity()));
    }
}
