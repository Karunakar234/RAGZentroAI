package ai.ragzentro.gateway.ai;

import org.springframework.http.HttpStatus;
import org.springframework.http.ProblemDetail;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;

/** Problem-detail responses shared by the controllers that proxy to the ai-engine. */
@RestControllerAdvice(assignableTypes = {AiController.class, KnowledgeController.class, ChatController.class,
    AgentController.class, GraphController.class, DataController.class, McpController.class,
    ConnectorController.class, MemoryController.class, OrchestrationController.class, PromptController.class,
    WorkflowController.class, EvaluationController.class})
class AiExceptionHandler {

    @ExceptionHandler(AiController.BadRequest.class)
    ResponseEntity<ProblemDetail> badRequest(AiController.BadRequest e) {
        return ResponseEntity.status(e.status).body(ProblemDetail.forStatusAndDetail(e.status, e.getMessage()));
    }

    @ExceptionHandler(AiEngineProxy.EngineUnavailableException.class)
    ResponseEntity<ProblemDetail> engineDown() {
        ProblemDetail p = ProblemDetail.forStatusAndDetail(HttpStatus.BAD_GATEWAY,
            "The AI engine is not reachable. Try again shortly.");
        p.setTitle("AI engine unavailable");
        return ResponseEntity.status(HttpStatus.BAD_GATEWAY).body(p);
    }
}
