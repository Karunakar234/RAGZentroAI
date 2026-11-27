# Retrieval-Augmented Generation

Retrieval-Augmented Generation (RAG) improves answers by retrieving relevant documents and adding them to the prompt before the model generates a response. It lets a model answer questions about private or recent data it was never trained on.

A standard RAG pipeline has two phases. Indexing loads documents, splits them into chunks, converts each chunk to an embedding vector and stores the vectors in a vector database. Querying embeds the user's question, finds the nearest chunks and passes them to the model as context.

Chunk size is a key tuning parameter. Small chunks are precise but can lose surrounding context; large chunks keep context but dilute the embedding and use more of the context window. A common starting point is 500 to 1000 characters with some overlap.

Corrective RAG adds a grading step after retrieval. A model judges whether each retrieved chunk is relevant to the question. If no relevant chunks remain, the system rewrites the query and falls back to another source such as web search, instead of answering from bad context.

Common vector databases include ChromaDB, Qdrant, Weaviate, Milvus and PostgreSQL with the pgvector extension.
