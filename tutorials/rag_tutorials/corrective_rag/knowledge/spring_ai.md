# Spring AI

Spring AI is a Spring project that brings AI integration to Java applications. It provides a portable `ChatClient` API that works across providers such as OpenAI, Anthropic, Google and Ollama.

Spring AI supports Ollama through a Spring Boot starter. With the starter on the classpath and Ollama running locally, a `ChatClient` can be injected and used to call local models from a Spring Boot service.

Spring AI includes tool calling: Java methods annotated as tools can be exposed to the model, which can then request that they be invoked, the same agent loop used in Python frameworks.

For RAG, Spring AI provides a `VectorStore` abstraction with implementations for PGVector, Redis, Chroma, Qdrant and others, plus document readers and a text splitter for chunking.
