# Ollama

Ollama is an open-source tool for running large language models locally on Windows, macOS and Linux. After installing it, you download a model with `ollama pull <model>` and it serves an HTTP API on port 11434.

The Python SDK is installed with `pip install ollama`. The main functions are `ollama.chat()` for conversations, `ollama.generate()` for single prompts, and `ollama.embed()` for turning text into embedding vectors.

Ollama tool calling works by passing a `tools` list to `ollama.chat()`. In Python you can pass ordinary functions; the SDK reads their type hints and docstrings to build a JSON schema. When the model wants a tool, the response contains `message.tool_calls`. Your code runs the function and sends the result back as a message with role `tool`, then calls the model again.

Structured outputs are requested with the `format` parameter. Passing a JSON schema, for example from a Pydantic model's `model_json_schema()`, constrains the model so it can only produce JSON matching that schema.

Ollama also exposes an OpenAI-compatible endpoint at `http://localhost:11434/v1`, so many tools built for the OpenAI API can be pointed at a local model by changing the base URL.
