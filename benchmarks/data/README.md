# Structured data benchmark (v0.11)

`questions.json` holds text-to-SQL questions over two tables that `services/ai-engine/tests/test_data_eval_live.py`
generates deterministically (60 orders, 8 products). Expected answers are computed from the generated rows.

The test runs in CI's `llm-e2e` job with the real small chat model and compares, per question:

- **sql ok**: the model's SQL ran in the sandbox and its result contains the expected value;
- **answered (data on)**: chat with the data step answers with the expected value;
- **answered (data off)**: the same files ingested only as documents (plain RAG over CSV text).

It also checks that an instruction planted in a cell does not change the answer.
Results are recorded in TEST_RESULTS.md and PERFORMANCE_REPORT.md from the CI log; nothing here is hand-written.
