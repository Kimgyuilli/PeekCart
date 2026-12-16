package com.peekcart.order.infrastructure;

import com.peekcart.order.application.CartCommandService;
import com.peekcart.order.application.OrderCommandService;
import com.peekcart.order.application.dto.AddCartItemCommand;
import com.peekcart.order.application.dto.CartDetailDto;
import com.peekcart.order.application.dto.CreateOrderCommand;
import com.peekcart.support.AbstractIntegrationTest;
import com.peekcart.support.FixtureJdbc;
import com.peekcart.support.SharedContainers;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import org.springframework.transaction.support.TransactionTemplate;

import javax.sql.DataSource;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.Statement;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * order-service 동기 경로의 요청당 문장 수 (D-132 P2).
 *
 * <p>요청당 커넥션 점유는 커밋과 왕복 수로 정해지고, MySQL 응답이 느려지면 왕복 수만큼 커진다. 그래서 같은 결과를 내는 데 드는 문장
 * 수를 고정한다. 새 물리 연결의 초기화 문장({@code SET} · {@code SELECT @@})은 풀의 일이라 세지 않는다.
 */
@SpringBootTest
@Import(SharedContainers.class)
@DisplayName("order 동기 경로의 요청당 문장 수")
class OrderRequestStatementCountIntegrationTest extends AbstractIntegrationTest {

    private static final long PRODUCT = 1L;
    private static final long OTHER_PRODUCT = 2L;
    private static final int REQUESTS = 5;
    private static final CreateOrderCommand ORDER =
            new CreateOrderCommand("수령인", "010-0000-0000", "00000", "서울");

    @Autowired CartCommandService carts;
    @Autowired OrderCommandService orders;
    @Autowired DataSource dataSource;
    @Autowired TransactionTemplate transactions;

    @BeforeEach
    void setUp() {
        cleanDatabase();
        FixtureJdbc.committing(dataSource, transactions).update("INSERT INTO product_price_cache (product_id, unit_price, "
                + "source_version, updated_at, product_name, product_status) VALUES (?, 1000, 1, NOW(6), 'a', 'ACTIVE'), "
                + "(?, 2000, 1, NOW(6), 'b', 'ACTIVE')", PRODUCT, OTHER_PRODUCT);
    }

    @Test
    @DisplayName("장바구니 추가: 새 장바구니 5문장, 기존 장바구니 4문장이고 응답에 새 품목 id 가 있다")
    void addItemStatements() throws Exception {
        long newCart = statementsPerRequest(user -> carts.addItem(user, new AddCartItemCommand(PRODUCT, 1)));
        long existingCart = statementsPerRequest(user -> {
            CartDetailDto cart = carts.addItem(user, new AddCartItemCommand(OTHER_PRODUCT, 1));
            assertThat(cart.items()).hasSize(2).allSatisfy(item -> assertThat(item.id()).isNotNull());
        });

        assertThat(newCart).as("장바구니 · 가격 캐시 SELECT, 장바구니 · 품목 INSERT, COMMIT").isEqualTo(5);
        assertThat(existingCart).as("장바구니+품목 · 가격 캐시 SELECT, 품목 INSERT, COMMIT").isEqualTo(4);
    }

    @Test
    @DisplayName("주문 생성: 7문장")
    void createOrderStatements() throws Exception {
        for (long user = 1; user <= REQUESTS; user++) {
            carts.addItem(user, new AddCartItemCommand(PRODUCT, 1));
        }

        long createOrder = statementsPerRequest(user -> orders.createOrder(user, ORDER));

        assertThat(createOrder).as("장바구니+품목 · 단가 SELECT, 주문 · 품목 · outbox INSERT, 품목 DELETE, COMMIT")
                .isEqualTo(7);
    }

    /** 사용자 1..REQUESTS 에 한 번씩 요청하고 요청당 문장 수를 낸다. */
    private long statementsPerRequest(UserRequest request) throws Exception {
        try (Connection root = DriverManager.getConnection(SharedContainers.MYSQL.getJdbcUrl(), "root",
                SharedContainers.MYSQL.getPassword()); Statement statement = root.createStatement()) {
            statement.execute("USE " + SharedContainers.MYSQL.getDatabaseName());
            statement.execute("TRUNCATE TABLE performance_schema.events_statements_summary_by_digest");
            for (long user = 1; user <= REQUESTS; user++) {
                request.run(user);
            }
            try (ResultSet rows = statement.executeQuery("SELECT COALESCE(SUM(COUNT_STAR), 0) "
                    + "FROM performance_schema.events_statements_summary_by_digest WHERE SCHEMA_NAME = DATABASE() "
                    + "AND DIGEST_TEXT NOT LIKE '%performance_schema%' AND DIGEST_TEXT NOT LIKE 'SET %' "
                    + "AND DIGEST_TEXT NOT LIKE 'SELECT @@%' AND DIGEST_TEXT NOT LIKE 'SHOW %'")) {
                rows.next();
                long total = rows.getLong(1);
                assertThat(total % REQUESTS).as("요청마다 같은 수여야 한다: 합 %d", total).isZero();
                return total / REQUESTS;
            }
        }
    }

    @FunctionalInterface
    private interface UserRequest {
        void run(long user) throws Exception;
    }
}
