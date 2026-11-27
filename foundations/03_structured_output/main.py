"""
03 - Structured output
======================
LLMs produce text, but your code needs data. Ollama can constrain the model's
output to match a JSON schema, and Pydantic both generates that schema and
validates the result.

This example turns a messy job posting into a typed `JobPosting` object.

Run:  python main.py            (uses the sample posting)
      python main.py posting.txt
"""
import json
import os
import sys
from typing import Literal

import ollama
from pydantic import BaseModel, Field, ValidationError

MODEL = os.getenv("OLLAMA_MODEL", "qwen3:8b")


class Salary(BaseModel):
    minimum: int | None = Field(None, description="Lowest yearly salary in USD")
    maximum: int | None = Field(None, description="Highest yearly salary in USD")


class JobPosting(BaseModel):
    title: str
    company: str
    location: str
    work_mode: Literal["remote", "hybrid", "onsite", "unknown"]
    seniority: Literal["junior", "mid", "senior", "lead", "unknown"]
    required_skills: list[str] = Field(description="Must-have technologies/skills")
    nice_to_have_skills: list[str] = Field(default_factory=list)
    years_experience: int | None = None
    salary: Salary | None = None


SAMPLE = """
We're hiring!! Sr. Java Full Stack Engineer @ Acme Payments — Tampa FL (3 days in office).
You'll build Spring Boot microservices and React UIs. Need 8+ yrs Java, Spring Boot,
Kafka, REST, SQL. Angular or React required. AWS a plus, Kubernetes a bonus.
Comp: $145k - $175k + bonus.
"""


def extract(text: str, retries: int = 2) -> JobPosting:
    """Ask the model for JSON matching the schema, then validate it with Pydantic."""
    messages = [
        {"role": "system", "content": "Extract the job posting into JSON. Use 'unknown' or null when information is missing. Do not invent facts."},
        {"role": "user", "content": text},
    ]
    for attempt in range(retries + 1):
        response = ollama.chat(
            model=MODEL,
            messages=messages,
            format=JobPosting.model_json_schema(),  # <- constrains the output
            options={"temperature": 0},             # deterministic = better for extraction
        )
        try:
            return JobPosting.model_validate_json(response.message.content)
        except ValidationError as err:
            # Feed the validation error back. Models are good at fixing their own mistakes.
            if attempt == retries:
                raise
            messages.append({"role": "assistant", "content": response.message.content})
            messages.append({"role": "user", "content": f"That JSON was invalid: {err}. Return corrected JSON only."})
    raise RuntimeError("unreachable")


def main() -> None:
    text = open(sys.argv[1], encoding="utf-8").read() if len(sys.argv) > 1 else SAMPLE
    job = extract(text)
    print(json.dumps(job.model_dump(), indent=2))
    # Now it's a normal Python object you can use in code:
    print(f"\n→ {job.seniority} {job.title} at {job.company}, {len(job.required_skills)} required skills")


if __name__ == "__main__":
    main()
