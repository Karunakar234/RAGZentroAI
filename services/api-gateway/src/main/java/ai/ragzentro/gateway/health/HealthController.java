package ai.ragzentro.gateway.health;

import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;

import org.springframework.http.CacheControl;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/v1")
@Tag(name = "System")
public class HealthController {

    private final SystemHealthService health;

    public HealthController(SystemHealthService health) {
        this.health = health;
    }

    @GetMapping("/health")
    @Operation(summary = "Platform health",
        description = "Aggregated health of the gateway and its dependencies. 503 when a required dependency is down.")
    public ResponseEntity<SystemHealthService.SystemHealth> health() {
        SystemHealthService.SystemHealth result = health.check();
        HttpStatus code = result.status() == ComponentHealth.Status.DOWN ? HttpStatus.SERVICE_UNAVAILABLE : HttpStatus.OK;
        return ResponseEntity.status(code).cacheControl(CacheControl.noStore()).body(result);
    }
}
