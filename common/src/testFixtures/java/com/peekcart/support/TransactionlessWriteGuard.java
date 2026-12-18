package com.peekcart.support;

import org.junit.jupiter.api.extension.AfterEachCallback;
import org.junit.jupiter.api.extension.ExtensionContext;
import org.springframework.beans.factory.config.BeanPostProcessor;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;

import javax.sql.DataSource;
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.sql.CallableStatement;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.Statement;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.regex.Pattern;
import java.util.stream.Collectors;

/**
 * 커밋하지 않은 쓰기를 남긴 채 반납된 커넥션을 시험에서 실패시킨다 (D-128 PR-B3, P9).
 *
 * <p>order · payment · product 풀은 autocommit 을 끈다(각 base {@code application.yml}). 그 풀에서 트랜잭션 없이 나간 쓰기는 오류 없이
 * 실행되고, 커넥션이 풀로 돌아갈 때 롤백된다 — 운영에서는 조용한 유실이다. 그래서 그 서비스 시험 컨텍스트의 {@link DataSource} 를
 * 감싸, autocommit 이 꺼진 연결에서 DML 을 실행한 뒤 commit · rollback 없이 반납되면 그 문장과 실행 위치를 기록한다.
 * {@link Check} 가 시험마다 기록을 비우며 실패시킨다.
 *
 * <p>판정이 반납 시점인 이유: 커밋의 주체는 Spring 트랜잭션, JPA 리소스 로컬 트랜잭션, Flyway 처럼 스스로 commit 하는 코드로
 * 여럿이다. 실행 시점에는 누가 커밋할지 알 수 없고, 반납 시점에는 커밋됐는지가 확정돼 있다. DDL 은 MySQL 이 암묵 커밋하므로
 * 보지 않는다.
 *
 * <p>풀의 autocommit 을 끈 서비스에서만 켠다. 켜진 풀은 쓰기마다 드라이버가 커밋하므로 볼 것이 없다.
 */
@Component
@ConditionalOnProperty(name = "spring.datasource.hikari.auto-commit", havingValue = "false")
public class TransactionlessWriteGuard implements BeanPostProcessor {

    private static final Pattern DML = Pattern.compile("^\\s*(insert|update|delete|replace)\\b");
    private static final ConcurrentLinkedQueue<String> VIOLATIONS = new ConcurrentLinkedQueue<>();

    /** 쌓인 위반을 꺼내고 비운다. 위반을 일부러 만드는 시험만 직접 부른다. */
    public static List<String> drainViolations() {
        List<String> drained = new ArrayList<>();
        for (String violation; (violation = VIOLATIONS.poll()) != null; ) {
            drained.add(violation);
        }
        return drained;
    }

    @Override
    public Object postProcessAfterInitialization(Object bean, String beanName) {
        if (bean instanceof DataSource dataSource && !Proxy.isProxyClass(bean.getClass())) {
            return proxy(DataSource.class, (p, method, args) -> {
                Object result = invoke(dataSource, method, args);
                return result instanceof Connection connection ? guard(connection) : result;
            });
        }
        return bean;
    }

    private static Connection guard(Connection connection) {
        List<String> pending = new ArrayList<>();
        return proxy(Connection.class, (p, method, args) -> {
            switch (method.getName()) {
                case "commit", "rollback" -> {
                    // rollback(Savepoint) 는 트랜잭션을 끝내지 않는다.
                    if (args == null || args.length == 0) pending.clear();
                }
                case "setAutoCommit" -> {
                    // JDBC: autocommit 을 켜면 진행 중인 트랜잭션이 커밋된다.
                    if (Boolean.TRUE.equals(args[0])) pending.clear();
                }
                case "close" -> {
                    if (!pending.isEmpty()) {
                        VIOLATIONS.add("커밋하지 않은 쓰기를 남긴 채 반납했다. autocommit 을 끈 풀에서는 롤백된다"
                                + "(운영 코드는 트랜잭션 안에서, 시험 fixture 는 FixtureJdbc 로 쓴다): "
                                + String.join(" / ", pending));
                        pending.clear();
                    }
                }
                default -> {
                }
            }
            Object result = invoke(connection, method, args);
            if (result instanceof Statement statement && !method.getName().equals("unwrap")) {
                String preparedSql = args != null && args.length > 0 && args[0] instanceof String sql ? sql : null;
                return guard(connection, pending, statement, preparedSql);
            }
            return result;
        });
    }

    private static Statement guard(Connection connection, List<String> pending, Statement statement,
                                   String preparedSql) {
        Class<? extends Statement> type = statement instanceof CallableStatement ? CallableStatement.class
                : statement instanceof PreparedStatement ? PreparedStatement.class : Statement.class;
        return proxy(type, (p, method, args) -> {
            Object result = invoke(statement, method, args);
            if (method.getName().startsWith("execute")) {
                String sql = args != null && args.length > 0 && args[0] instanceof String given ? given : preparedSql;
                if (sql != null && DML.matcher(sql.toLowerCase(Locale.ROOT)).find() && !connection.getAutoCommit()) {
                    pending.add(sql.strip().replaceAll("\\s+", " ") + " @ " + caller());
                }
            }
            return result;
        });
    }

    private static String caller() {
        return Arrays.stream(Thread.currentThread().getStackTrace())
                .map(StackTraceElement::toString)
                .filter(frame -> frame.startsWith("com.peekcart") && !frame.contains("TransactionlessWriteGuard"))
                .limit(3)
                .collect(Collectors.joining(" <- "));
    }

    @SuppressWarnings("unchecked")
    private static <T> T proxy(Class<T> type, InvocationHandler handler) {
        return (T) Proxy.newProxyInstance(TransactionlessWriteGuard.class.getClassLoader(), new Class<?>[]{type}, handler);
    }

    private static Object invoke(Object target, Method method, Object[] args) throws Throwable {
        try {
            return method.invoke(target, args);
        } catch (InvocationTargetException e) {
            throw e.getCause();
        }
    }

    /**
     * 시험마다 위반 기록을 비우며 실패시킨다. autocommit 을 끈 서비스의 {@code test} 태스크가 JUnit 확장 자동 등록으로 모든 시험에
     * 건다({@code META-INF/services}). 다른 스레드(리스너 등)의 위반은 그 뒤에 끝나는 시험에서 드러날 수 있다.
     */
    public static class Check implements AfterEachCallback {
        @Override
        public void afterEach(ExtensionContext context) {
            List<String> violations = drainViolations();
            if (!violations.isEmpty()) {
                throw new AssertionError(String.join("\n", violations));
            }
        }
    }
}
