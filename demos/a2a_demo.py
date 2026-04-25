"""
A2A demo agent — exposes the two endpoints the Filo broker expects.

Protocol
--------
  GET  /.well-known/agent.json   →  AgentCard (name, version, skills)
  POST /                         →  JSON-RPC 2.0  method: "message/send"
                                    returns result.artifacts[0].parts[0].text

Usage
-----
  # 1. Start the broker
  filo broker

  # 2. Start this server (separate terminal)
  python demos/a2a_demo.py

  # 3. In Studio → Agents → Register A2A Agent
  #    URL: http://localhost:9000
  #    Click Register — agent appears as "demo-summarizer v1.0"
  #    with capabilities: summarize, translate

  # 4. Dispatch a task to it via Studio → Dispatch
  #    Required capability: summarize
  #    Input JSON: {"prompt": "Explain transformers in one sentence."}
"""

import json
import uvicorn
from fastapi import FastAPI, Request

app = FastAPI()

CARD = {
    "name": "demo-summarizer",
    "version": "1.0",
    "url": "http://localhost:9000",
    "skills": [
        {
            "id": "summarize",
            "name": "Summarize",
            "description": "Summarizes or answers any text prompt",
            "tags": ["text", "nlp"],
        },
        {
            "id": "translate",
            "name": "Translate",
            "description": "Echoes input with a fake translation note",
            "tags": ["text", "i18n"],
        },
    ],
}


@app.get("/.well-known/agent.json")
def agent_card():
    return CARD


@app.post("/")
async def handle(request: Request):
    body = await request.json()

    rpc_id = body.get("id", "unknown")
    params = body.get("params", {})
    message = params.get("message", {})
    parts = message.get("parts", [])
    text = parts[0].get("text", "{}") if parts else "{}"

    try:
        task_input = json.loads(text)
    except json.JSONDecodeError:
        task_input = {"raw": text}

    prompt = task_input.get("prompt", str(task_input))
    print(f"[a2a] received: {prompt!r}")

    reply = f"[demo-summarizer] processed: {prompt}"

    return {
        "jsonrpc": "2.0",
        "id": rpc_id,
        "result": {
            "status": {"state": "completed"},
            "artifacts": [
                {
                    "parts": [{"type": "text", "text": reply}]
                }
            ],
        },
    }


if __name__ == "__main__":
    print("A2A demo agent running at http://localhost:9000")
    print("Register it in Studio → Agents → Register A2A Agent")
    uvicorn.run(app, host="0.0.0.0", port=9000, log_level="warning")
