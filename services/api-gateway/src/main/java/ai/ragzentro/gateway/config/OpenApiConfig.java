package ai.ragzentro.gateway.config;

import io.swagger.v3.oas.models.OpenAPI;
import io.swagger.v3.oas.models.info.Info;
import io.swagger.v3.oas.models.info.License;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class OpenApiConfig {

    @Bean
    OpenAPI ragzentroOpenApi(RagzProperties props) {
        return new OpenAPI().info(new Info()
            .title("RAGZentro AI API")
            .version(props.version())
            .description("One Platform. Unlimited AI Intelligence. Public REST API of RAGZentro AI.")
            .license(new License().name("Apache-2.0").url("https://www.apache.org/licenses/LICENSE-2.0")));
    }
}
