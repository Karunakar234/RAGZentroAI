package ai.ragzentro.gateway.web;

import static org.assertj.core.api.Assertions.assertThat;

import java.util.concurrent.atomic.AtomicReference;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.slf4j.MDC;
import org.springframework.mock.web.MockFilterChain;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;

class CorrelationIdFilterTest {

    private final CorrelationIdFilter filter = new CorrelationIdFilter();

    @Test
    void reusesWellFormedIncomingIdAndExposesItToMdcDuringTheRequest() throws Exception {
        MockHttpServletRequest req = new MockHttpServletRequest("GET", "/api/v1/health");
        req.addHeader(CorrelationIdFilter.HEADER, "web-req-12345");
        MockHttpServletResponse res = new MockHttpServletResponse();
        AtomicReference<String> seenInMdc = new AtomicReference<>();

        filter.doFilter(req, res, new MockFilterChain() {
            @Override
            public void doFilter(jakarta.servlet.ServletRequest r, jakarta.servlet.ServletResponse s) {
                seenInMdc.set(MDC.get(CorrelationIdFilter.MDC_KEY));
            }
        });

        assertThat(res.getHeader(CorrelationIdFilter.HEADER)).isEqualTo("web-req-12345");
        assertThat(seenInMdc.get()).isEqualTo("web-req-12345");
        assertThat(MDC.get(CorrelationIdFilter.MDC_KEY)).as("MDC cleaned up after request").isNull();
    }

    @Test
    void generatesIdWhenMissing() throws Exception {
        MockHttpServletResponse res = new MockHttpServletResponse();
        filter.doFilter(new MockHttpServletRequest(), res, new MockFilterChain());
        assertThat(res.getHeader(CorrelationIdFilter.HEADER)).matches("[0-9a-f]{32}");
    }

    @ParameterizedTest
    @ValueSource(strings = {"short", "has spaces in it", "inject\r\nSet-Cookie:x=y", "<script>alert(1)</script>"})
    void replacesMalformedIds(String bad) {
        assertThat(CorrelationIdFilter.resolve(bad)).isNotEqualTo(bad).matches("[0-9a-f]{32}");
    }
}
