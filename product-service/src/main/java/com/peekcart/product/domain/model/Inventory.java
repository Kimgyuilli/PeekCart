package com.peekcart.product.domain.model;

import jakarta.persistence.*;
import lombok.AccessLevel;
import lombok.Getter;
import lombok.NoArgsConstructor;
import org.hibernate.annotations.UpdateTimestamp;

import java.time.LocalDateTime;

/**
 * 재고 엔티티. 생성과 조회에 쓴다 (ADR-0051 D5).
 *
 * <p>재고 수량은 {@code InventoryRepository} 의 조건부 UPDATE 로만 바꾸고, 음수 재고 불가는 그 조건과 DB 가 지킨다.
 * {@code @Version} 열은 두고 UPDATE 가 올린다 — 엔티티 변경으로 재고를 쓰는 경로가 다시 생겨도 충돌로 드러난다.
 */
@Entity
@Table(name = "inventories")
@Getter
@NoArgsConstructor(access = AccessLevel.PROTECTED)
public class Inventory {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @OneToOne(fetch = FetchType.LAZY)
    @JoinColumn(name = "product_id", nullable = false, unique = true)
    private Product product;

    @Column(nullable = false)
    private int stock;

    @Version
    private int version;

    @UpdateTimestamp
    @Column(name = "updated_at")
    private LocalDateTime updatedAt;

    private Inventory(Product product, int stock) {
        this.product = product;
        this.stock = stock;
    }

    public static Inventory create(Product product, int stock) {
        return new Inventory(product, stock);
    }
}
