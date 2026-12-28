"""Exercise the published loopback port with synthetic inputs only."""
import argparse
import json
import os
from pathlib import Path
import uuid

import httpx


def check(client, *, model=False, session=None, resume=False, agent=False):
    health = client.get("/health").raise_for_status().json()
    assert health["index_present"] and health["model_present"] == model, health
    ready = client.get("/health/ready").raise_for_status().json()
    assert ready["ready"] and ready["managed"]==agent and ready["generator"]==model, ready
    if agent:
        assert client.get("/documents").raise_for_status().json()["documents"]
        assert "/assistant/mdt" in client.get("/openapi.json").raise_for_status().json()["paths"]
        sample_case = dict(team=["clinical","qc"],question="核对日期",
                           sources=[dict(role="clinical",tool="note",text="模拟记录，检查日期 2026-01-02。")])
        response = client.post("/assistant/mdt",json=sample_case,headers={"X-Med-Evidence":"local"})
        case = json.loads(response.raise_for_status().text.splitlines()[-1])["result"]
        assert case["evidence"] and case["case"]["revision"]==1
        print("OK: managed library and local case workflow")
    html = client.get("/").raise_for_status().text
    assert 'id="root"' in html and "/assets/" in html
    sample = client.get("/sample-mask.png").raise_for_status().content
    assert sample.startswith(b"\x89PNG")
    payload = dict(question="像素间距缺失时保留什么？", k=1)
    hit = client.post("/search", json=payload).raise_for_status().json()["hits"][0]
    quote = client.get("/evidence/" + hit["evidence_id"]).raise_for_status().json()
    assert quote["page"] == 2 and "保留前景像素数" in quote["text"]
    mask = Path(__file__).resolve().parents[1] / "examples/mask.png"
    files = {"mask": ("mask.png", mask.read_bytes(), "image/png")}
    for size, spacing, rule in [(32, {}, "missing_spacing"),
                                (64, {"row_mm": 0.5, "col_mm": 0.5}, "size_mismatch")]:
        response = client.post("/measure", files=files, data=dict(height=size, width=size, **spacing))
        facts = response.raise_for_status().json()["measurement"]
        assert facts["rule"] == rule and facts["area_mm2"] is None, facts
        assert facts["foreground_pixels"] == 100, facts

    response = client.post("/measure", files=files,
                           data=dict(height=32, width=32, row_mm=0.5, col_mm=0.5, explain=str(model)))
    result = response.raise_for_status().json()
    facts = result["measurement"]
    assert facts["rule"] == "area" and facts["area_mm2"] == 25 and facts["foreground_pixels"] == 100, facts
    print("OK: health, React, search, page 2, missing spacing, size mismatch, 100 px / 25 mm²")

    if model:
        assert result["status"] == "answered" and result["citations"][0]["page"] == 1, result
        answer = client.post("/ask", json=payload).raise_for_status().json()
        assert answer["status"] == "answered" and answer["citations"][0]["page"] == 2
    else:
        missing = client.post("/ask", json=payload)
        assert missing.status_code == 503, missing.text
        # An empty candidate set can be recorded without loading a model.
        payload = dict(question="费用报销流程", k=1)

    if session is None:
        session = "check-" + uuid.uuid4().hex[:12]
    path = f"/sessions/{session}/history?answers=true"
    expected = "answered" if model else "abstained"
    if resume:
        saved = client.get(path).raise_for_status().json()["turns"]
        assert saved and saved[-1]["question"] == payload["question"] and saved[-1]["status"] == expected
        print("OK: restored session", session, "turn", saved[-1]["turn"])
    else:
        turn = client.post("/agent", json=dict(payload, session=session)).raise_for_status().json()
        assert turn["status"] == expected, turn
        saved = client.get(path).raise_for_status().json()["turns"]
        assert saved[-1]["turn"] == turn["turn"] and saved[-1]["answer"] == turn["answer"]
        print("OK: agent and history", session, "turn", turn["turn"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", action="store_true", help="expect a mounted local GGUF model")
    parser.add_argument("--agent", action="store_true", help="expect the managed workbench")
    parser.add_argument("--session", help="session for the persistence check")
    parser.add_argument("--resume", action="store_true", help="check a prior turn without writing a new one")
    args = parser.parse_args()
    if args.resume and not args.session:
        parser.error("--resume requires --session")
    port = int(os.environ.get("MED_PORT", "8023"))
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=180, trust_env=False) as client:
        check(client, **vars(args))
