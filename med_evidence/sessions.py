"""Optional local dialogue memory. Only user questions can supply a follow-up topic."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3

from . import agent, library, planning, qa
from .index import validate_query

KEEP_TURNS = 20
_MISSING = re.compile(r"缺失|缺少|未提供|未设置|未填写|未给出")
_FOLLOW = re.compile(r"^(?:这种情况下|在这种情况下|那种情况下|上述情况下|此时|这时|那(?:么)?(?=怎么办)|那还|那么还|那它|它的|它还)")
_SCHEMA = """CREATE TABLE IF NOT EXISTS dialogue_v1(
    session TEXT NOT NULL, turn INTEGER NOT NULL, version TEXT NOT NULL,
    record TEXT NOT NULL, PRIMARY KEY(session, turn))"""


class SessionConflict(ValueError):
    """A newer turn or a changed index invalidated this request."""


def _version(path):
    """Invalidate earlier topics when sources, document digests or chunk settings change."""
    data = json.dumps(library.documents(path), sort_keys=True).encode()
    return sha256(data).hexdigest()


def _store(path, session):
    if not isinstance(session, str) or not re.fullmatch(r"[\w-]{1,64}", session):
        raise ValueError("会话名须为 1 至 64 个文字、数字、下划线或短横线")
    path = path.resolve()
    return path.with_name(path.name + ".sessions.sqlite3")


def _load(store, session, version):
    if not store.exists():
        return 0, []
    with closing(sqlite3.connect(store.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='dialogue_v1'").fetchone():
            return 0, []
        rows = db.execute("""SELECT turn, version, record FROM dialogue_v1
                             WHERE session=? ORDER BY turn DESC LIMIT ?""",
                          (session, KEEP_TURNS)).fetchall()
    recent = []
    for _, saved, record in rows:
        if saved != version:
            break
        recent.append(json.loads(record))
    return rows[0][0] if rows else 0, recent[::-1]


def _append(store, session, version, previous, record):
    # Keep inference outside the transaction. Reject concurrent changes to this session.
    with closing(sqlite3.connect(store)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(_SCHEMA)
        latest, = db.execute("SELECT COALESCE(MAX(turn), 0) FROM dialogue_v1 WHERE session=?",
                             (session,)).fetchone()
        if latest != previous:
            raise SessionConflict("会话已有新消息，请先查看 history 后重试")
        db.execute("INSERT INTO dialogue_v1 VALUES (?,?,?,?)",
                   (session, previous + 1, version, json.dumps(record, ensure_ascii=False)))
        db.execute("DELETE FROM dialogue_v1 WHERE session=? AND (turn<=? OR version<>?)",
                   (session, previous + 1 - KEEP_TURNS, version))


def history(path: Path, session: str, limit=KEEP_TURNS, *, answers=False):
    if type(limit) is not int or not 1 <= limit <= KEEP_TURNS:
        raise ValueError(f"历史条数须在 1 到 {KEEP_TURNS} 之间")
    version = _version(path)
    _, recent = _load(_store(path, session), session, version)
    turns = recent[-limit:]
    if answers and turns:
        with library._snapshot(path) as db:
            for row in turns:
                citations = [dict(id=i, **library._quote(db, ref))
                             for i, ref in zip(row["citation_ids"], row["evidence_ids"])]
                for citation in citations:
                    span = row.get("extracts", {}).get(str(citation["id"]))
                    if span:
                        citation["text"] = " ".join(citation["text"].split())[slice(*span)]
                row["answer"] = qa._render(citations)["answer"] if citations else qa.REFUSAL
        if version != _version(path):
            raise SessionConflict("读取期间索引发生变化，请重新查看历史")
    return dict(session=session, turns=turns)


def _clarify(session, reason):
    return dict(session=session, status="clarify", reason=reason,
                answer="请在当前问题中说明具体对象和条件。", citations=[], steps=0, trace=[])


def _topic(text):
    """Keep a leading condition intact, or reuse the whole standalone question."""
    text = text.strip().rstrip("？?。")
    match = re.match(r"^(.{2,}?时)(?=，|,|保留|能否|是否|还|应该|如何|怎么|可以|需要)", text)
    return match[1] if match else text


def _check_follow_up(result, topic, question):
    """A retained passage must match the previous condition and the new request."""
    policy = result["policy"]
    context = qa._tokens(topic, policy)
    focus = qa._tokens(_FOLLOW.sub("", question, count=1), policy)
    required = max(1, min(2, len(context)))
    # Generic output rules can share both the field name and the requested
    # quantity without saying what happens when the field is missing.
    needs_missing = _MISSING.search(topic)
    keep = []
    for citation in result["citations"]:
        if needs_missing and not _MISSING.search(citation["text"]):
            continue
        words = qa._tokens(citation["text"], policy)
        if words & focus and len(words & context) >= required:
            keep.append(citation)
    parts = planning.split(question)
    if not keep:
        result.update(qa._abstain("weak_follow_up"))
    elif parts and (missing := planning.missing_parts(parts, keep, policy)):
        result["trace"][-1]["missing_parts"] = missing
        result.update(qa._abstain("partial_evidence"))
    else:
        result.update(qa.review(topic + "，" + question, qa._render(keep)))
    result["trace"][-1]["accepted"] = [c["id"] for c in result["citations"]]


def prepare(path, session, question, *, from_turn=None, memory_chars=160, standalone=False, k=3):
    """Resolve a bounded topic without opening a write transaction."""
    validate_query(question, k)
    if type(memory_chars) is not int or not 1 <= memory_chars <= 400:
        raise ValueError("历史主题预算须在 1 到 400 个字符之间")
    if from_turn is not None and (type(from_turn) is not int or from_turn < 1 or standalone):
        raise ValueError("请指定正整数轮次，不能与 --standalone 同用")
    store = _store(path, session)
    version = _version(path)
    previous, recent = _load(store, session, version)
    question = question.strip()
    effective = question
    parent = None
    topic = None
    if not standalone and (from_turn is not None or _FOLLOW.match(question)):
        wanted = previous if from_turn is None else from_turn
        prior = next((r for r in recent if r["turn"] == wanted), None)
        if prior is None or prior["status"] != "answered":
            return _clarify(session, "missing_context")
        topic = prior["topic"]
        if not topic:
            return _clarify(session, "ambiguous_context")
        effective = topic + "，" + question
        if len(topic) > memory_chars or len(effective) > 400:
            return _clarify(session, "memory_limit")
        parent = wanted

    return dict(path=path, session=session, question=question, effective=effective,
                topic=topic, parent=parent, version=version, previous=previous)


def finish(result, *, path, session, question, effective, topic, parent, version, previous):
    """Commit one completed answer if its index and previous turn are still current."""
    store = _store(path, session)
    if result["status"] == "failed":
        return dict(**result, session=session, turn=None, from_turn=parent,
                    effective_question=effective, memory_chars=len(topic or ""))
    if parent and result["status"] == "answered":
        _check_follow_up(result, topic, question)
    if parent and result.get("reason") == "missing_focus":
        result.update(qa._abstain("weak_follow_up"))
    if _version(path) != version:
        raise SessionConflict("对话期间索引发生变化，请重新提问")
    record = dict(turn=previous + 1, question=question, from_turn=parent,
                  topic=None if planning.split(question) else topic or _topic(question),
                  status=result["status"],
                  reason=result.get("reason"),
                  citation_ids=[c["id"] for c in result["citations"]],
                  evidence_ids=[c["evidence_id"] for c in result["citations"]])
    if result.get("extracts"):
        record["extracts"] = {str(i): span for i, span in result["extracts"].items()
                              if i in record["citation_ids"]}
    _append(store, session, version, previous, record)
    return dict(**result, session=session, turn=record["turn"], from_turn=parent,
                effective_question=effective, memory_chars=len(topic or ""))


def chat(path: Path, session: str, question: str, complete, *, from_turn=None,
         memory_chars=160, standalone=False, **options):
    """Run one turn. Follow-ups reuse a bounded topic, never previous assistant text."""
    state = prepare(path, session, question, from_turn=from_turn, memory_chars=memory_chars,
                    standalone=standalone, k=options.get("k", 3))
    if "status" in state:
        return state
    return finish(agent.run(path, state["effective"], complete, **options), **state)
