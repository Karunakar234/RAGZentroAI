package ai.ragzentro.gateway.ai;

import static org.hamcrest.Matchers.containsString;
import static org.hamcrest.Matchers.not;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

/** The ai-engine is unreachable: callers get a 502 problem without internal addresses. */
@SpringBootTest(properties = {
    "spring.flyway.enabled=false",
    "spring.datasource.url=jdbc:postgresql://127.0.0.1:1/unreachable",
    "ragz.security.api-key=" + AiProxyTest.KEY,
    "ragz.ai-engine.base-url=http://127.0.0.1:1",
    "ragz.ai-engine.timeout=500ms",
})
class AiProxyEngineDownTest {

    @Autowired
    private WebApplicationContext context;

    @Test
    void engineDownIsA502WithoutInternalDetails() throws Exception {
        MockMvc mvc = MockMvcBuilders.webAppContextSetup(context)
            .apply(SecurityMockMvcConfigurers.springSecurity()).build();
        mvc.perform(get("/api/v1/providers").header("Authorization", "Bearer " + AiProxyTest.KEY))
            .andExpect(status().isBadGateway())
            .andExpect(content().string(containsString("AI engine")))
            .andExpect(content().string(not(containsString("127.0.0.1"))));
    }
}
