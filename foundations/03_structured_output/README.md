# 03 · Structured output

Turns free text (a job posting) into a validated, typed Python object.

```bash
pip install -r requirements.txt
python main.py                 # sample posting
python main.py my_posting.txt  # your own
```

## How it works
1. A **Pydantic model** (`JobPosting`) describes the shape you want. It plays the same role as a Java DTO with validation annotations.
2. `JobPosting.model_json_schema()` is passed as `format=` to `ollama.chat`. Ollama then constrains generation so that only JSON matching the schema can come out.
3. `model_validate_json()` checks the result. If it fails, the error goes back to the model to fix (a **self-correction retry**).
4. `temperature=0` makes extraction deterministic.

## Try it yourself
- Add a `benefits: list[str]` field.
- Point it at 10 real job postings and save the results to a CSV, so you get a quick job-market dataset.
- Remove `format=` and rely only on the prompt. How often does it break?
