"""Runs the Python SDK against a REAL running stack (CI Docker job):
RAGZ_API_URL=http://localhost:8080 RAGZ_API_KEY=<bootstrap key> RAGZ_KB=<kb id> python tests/integration.py"""

import os
import re
import time

from ragzentro import Client, RagzentroError

base = os.environ["RAGZ_API_URL"]
admin = Client(base, os.environ["RAGZ_API_KEY"])
kb = os.environ["RAGZ_KB"]

created = admin.api_keys.create({"name": "py-sdk-integration", "expires_in_days": 1})
assert re.fullmatch(r"rgz_[0-9a-f]{32}_[0-9A-Za-z]{40}", created["key"])
client = Client(base, created["key"])

assert any(k["id"] == kb for k in client.knowledge.list()["data"])
prompt = client.prompts.create({"name": f"py-sdk-{time.time_ns()}", "template": "How long do I have to ask for a {{thing}}?"})
assert prompt["variables"] == ["thing"]
text = client.prompts.render(prompt["id"], {"variables": {"thing": "refund"}})["text"]
assert text == "How long do I have to ask for a refund?"
hits = client.request("POST", f"/api/v1/knowledge-bases/{kb}/search", {"query": text, "k": 2})
assert hits["data"] and isinstance(hits["data"][0]["content"], str)  # the smoke test deleted its refund guide earlier

events = [e.event for e in client.stream("POST", f"/api/v1/knowledge-bases/{kb}/chat", {"message": text, "model": "ollama/not-installed:1b"})]
assert events and events[-1] == "done", events

client.prompts.delete(prompt["id"])
try:
    client.prompts.get(prompt["id"])
    raise AssertionError("deleted prompt still readable")
except RagzentroError as exc:
    assert exc.status == 404
admin.api_keys.revoke(created["id"])
try:
    client.knowledge.list()
    raise AssertionError("revoked key still works")
except RagzentroError as exc:
    assert exc.status == 401
print(f"Python SDK integration passed ({len(events)} stream events: {','.join(events)}).")
