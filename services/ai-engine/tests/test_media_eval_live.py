"""Questions answerable only from scanned pages, tables or images, with REAL models (CI's llm-e2e job):
real Tesseract OCR, real `all-minilm` embeddings, a real small vision model describing images, and the
real small chat model answering.

Two knowledge bases are compared: "multimodal" (OCR on, vision model set) and "text only" (OCR off, no
vision model: what v0.9 could do with the same files; v0.9 could not even upload images). Printed per
question: whether the right document was retrieved in the top 3, and whether the answer contains the
expected value. Assertions are loose floors; the printed numbers are the measurement.
"""

import io
import json
import os
import uuid
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from pydantic import SecretStr

from ai_engine.config import Settings
from ai_engine.main import create_app
from ai_engine.media import ocr
from tests.docgen import make_docx, make_pdf_table, scanned_pdf, text_image

OLLAMA = os.getenv("RAGZ_TEST_OLLAMA_URL")
DB_URL = os.getenv("RAGZ_TEST_DATABASE_URL")
EMBED = os.getenv("RAGZ_TEST_EMBED_MODEL", "all-minilm")
CHAT = os.getenv("RAGZ_TEST_CHAT_MODEL", "qwen3:0.6b")
VISION = os.getenv("RAGZ_TEST_VISION_MODEL", "moondream")
BENCH = Path(__file__).resolve().parents[3] / "benchmarks" / "media"

pytestmark = [
    pytest.mark.ollama,
    pytest.mark.skipif(
        not (OLLAMA and DB_URL), reason="needs RAGZ_TEST_OLLAMA_URL and RAGZ_TEST_DATABASE_URL"
    ),
    pytest.mark.skipif(not (ocr.available() and ocr.can_render_pdf()), reason="tesseract/pdftoppm missing"),
]


def shapes_png() -> bytes:
    im = Image.new("RGB", (800, 500), "white")
    d = ImageDraw.Draw(im)
    d.ellipse((80, 120, 330, 370), fill="red")
    d.rectangle((460, 120, 710, 370), fill="blue")
    out = io.BytesIO()
    im.save(out, format="PNG")
    return out.getvalue()


def corpus() -> list[tuple[str, bytes]]:
    parts = [
        ["Part", "Material", "Price"],
        ["Hex nut", "steel", "0.12"],
        ["Hexagon bolt", "steel", "0.85"],
        ["Washer", "zinc", "0.05"],
        ["Wing nut", "brass", "0.40"],
        ["Rivet", "aluminium", "0.07"],
    ]
    zones = [
        ["Zone", "Days", "Rate"],
        ["1", "1", "5.90"],
        ["2", "2", "8.20"],
        ["3", "3", "12.75"],
        ["4", "4", "17.40"],
        ["5", "6", "23.10"],
    ]
    return [
        (
            "invoice-scan.pdf",
            scanned_pdf(
                [
                    [
                        "Invoice 4471",
                        "Supplier Northwind Traders",
                        "Total due 980 dollars",
                        "Payment due 30 June",
                    ]
                ]
            ),
        ),
        (
            "memo-scan.pdf",
            scanned_pdf([["Facilities memo", "The server room door code", "changes to 5172 on Monday"]]),
        ),
        (
            "parts.docx",
            make_docx([("Heading1", "Parts catalogue"), (None, "Prices per piece in dollars.")], table=parts),
        ),
        ("shipping.pdf", make_pdf_table("Shipping rates by zone (dollars)", zones)),
        ("parking-sign.png", text_image(["Visitor parking", "is on level B2"])),
        ("shapes.png", shapes_png()),
        ("handbook.md", "# Handbook\n\nWelcome to the company. Lunch is served at noon in the cafeteria.\n"),
    ]


def test_live_multimodal_questions(tmp_path: Path) -> None:
    assert OLLAMA and DB_URL
    org = uuid.uuid4()
    with psycopg.connect(DB_URL, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO organizations (id, name, slug) VALUES (%s, 'live', %s)", (org, f"m-{org.hex[:20]}")
        )
    h = {"X-Organization-ID": str(org)}
    settings = Settings(
        environment="test",
        database_url=SecretStr(DB_URL),
        ollama_base_url=OLLAMA,
        storage_dir=str(tmp_path),
        ingestion_workers=0,
        llm_first_token_timeout_seconds=300,
    )
    questions = json.loads((BENCH / "questions.json").read_text())["questions"]

    with TestClient(create_app(settings, checks=[])) as c:
        worker = c.app.state.ingestion.worker  # type: ignore[attr-defined]

        def make_kb(name: str, **extra: Any) -> str:
            r = c.post(
                "/v1/knowledge-bases",
                headers=h,
                json={
                    "name": name,
                    "embedding_model": f"ollama/{EMBED}",
                    "chunk_size": 600,
                    "chunk_overlap": 60,
                    **extra,
                },
            )
            assert r.status_code == 201, r.text
            for filename, data in corpus():
                up = c.post(
                    f"/v1/knowledge-bases/{r.json()['id']}/documents",
                    params={"filename": filename},
                    content=data,
                    headers={**h, "Content-Type": "application/octet-stream"},
                )
                assert up.status_code == 202, up.text
            while c.portal.call(worker.run_once):  # type: ignore[union-attr]
                pass
            return str(r.json()["id"])

        kbs = {
            "multimodal": make_kb("multimodal", vision_model=f"ollama/{VISION}"),
            "text only": make_kb("text only", ocr="off"),
        }
        for name, kb in kbs.items():
            docs = c.get(f"/v1/knowledge-bases/{kb}/documents", headers=h).json()["data"]
            print(
                f"\n[{name}] documents:",
                {d["title"]: (d["status"], d.get("error_code"), d["media"]) for d in docs},
            )
            if name == "multimodal":
                for d in docs:
                    for chunk in c.get(f"/v1/documents/{d['id']}/chunks", headers=h).json()["data"]:
                        kind = chunk["metadata"].get("kind", "text")
                        if kind != "text":
                            print(f"  {d['title']} [{kind}] {chunk['content'][:160]!r}")

        score = {name: {"retrieved": 0, "answered": 0} for name in kbs}
        for q in questions:
            line = []
            for name, kb in kbs.items():
                hits = c.post(
                    f"/v1/knowledge-bases/{kb}/search", headers=h, json={"query": q["question"], "k": 3}
                ).json()["data"]
                retrieved = any(x["title"] == q["source"] for x in hits)
                r = c.post(
                    f"/v1/knowledge-bases/{kb}/chat",
                    headers=h,
                    json={
                        "message": q["question"],
                        "model": f"ollama/{CHAT}",
                        "stream": False,
                        "max_tokens": 200,
                        "corrective": "off",
                    },
                )
                answer = str(r.json().get("answer", ""))
                answered = q["answer"].lower() in answer.lower()
                score[name]["retrieved"] += retrieved
                score[name]["answered"] += answered
                line.append(
                    f"{name}: retrieved={'Y' if retrieved else '-'} answered={'Y' if answered else '-'}"
                )
                if name == "multimodal":
                    line.append(f"answer={answer[:100]!r}")
            print(f"{q['id']:11} {q['modality']:17} " + " | ".join(line))
        n = len(questions)
        print("score:", {k: {m: f"{v}/{n}" for m, v in s.items()} for k, s in score.items()})
        assert score["multimodal"]["retrieved"] >= 4  # OCR and tables must work end to end
        assert score["multimodal"]["retrieved"] > score["text only"]["retrieved"]
