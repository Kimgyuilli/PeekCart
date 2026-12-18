package com.peekcart.support;

import org.springframework.aop.framework.ProxyFactory;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.interceptor.MatchAlwaysTransactionAttributeSource;
import org.springframework.transaction.interceptor.TransactionInterceptor;
import org.springframework.transaction.support.TransactionTemplate;

import javax.sql.DataSource;

/**
 * 시험 fixture 가 쓰는 {@link JdbcTemplate} (D-128 PR-B3).
 *
 * <p>공개 메서드마다 트랜잭션(REQUIRED)을 건다. 바깥 트랜잭션이 있으면 거기에 참여하고, 없으면 그 호출이 끝날 때 커밋한다.
 * autocommit 을 끈 풀에서 fixture 가 넣은 행이 반납 때 롤백되지 않게 하는 것이고, 문장마다 커밋하던 이전 동작과 결과가 같다.
 */
public final class FixtureJdbc {

    private FixtureJdbc() {
    }

    public static JdbcTemplate committing(DataSource dataSource, TransactionTemplate transactions) {
        ProxyFactory factory = new ProxyFactory(new JdbcTemplate(dataSource));
        factory.setProxyTargetClass(true);
        factory.addAdvice(new TransactionInterceptor(transactions.getTransactionManager(),
                new MatchAlwaysTransactionAttributeSource()));
        return (JdbcTemplate) factory.getProxy();
    }
}
