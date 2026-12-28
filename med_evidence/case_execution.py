"""Request-scoped measurements and bounded reuse of local multiple-choice inference."""
from collections import OrderedDict
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor, wait
from hashlib import sha256
import json
from threading import Lock
from time import perf_counter

from . import vision, case_reliability

# Timed-out reads must not accumulate a new pool per case. Jobs are pure, finite
# text operations on bounded input, never model calls or writes to the case.
READERS = ThreadPoolExecutor(max_workers=4,thread_name_prefix="review")


def elapsed(start):
    return round((perf_counter()-start)*1000,2)


class Execution:
    """One run, optionally seeded only from its authenticated in-memory parent."""
    LIMIT = 64

    def __init__(self, parent=(), *, limits=None):
        self.policy = None
        self.limits = limits
        self.started = perf_counter()
        self.cache = OrderedDict(parent)
        # Extraction results last one generation and never enter saved case files.
        self.parent_fields = self.cache.pop("fields",{})
        self.fields = {}
        self.events = []
        self.lock = Lock()

    def timed(self, role, label, run):
        start = perf_counter()
        state = "失败"
        try:
            value = run()
            state = "完成"
            return value
        finally:
            with self.lock:
                self.events.append(dict(role=role,label=label,ms=elapsed(start),state=state))

    def remember(self):
        return [*self.cache.items(),("fields",self.fields)]

    def original_fields(self, role, rows, extract, allow_reuse):
        # Extraction is independent of the question and the ranking of the excerpts.
        # A different source ID or a changed duplicate marker invalidates the entry.
        sources=[{k:v for k,v in row.items() if k!="rank"} for row in rows if row["tool"] in ("document","note")]
        if not sources:
            return extract(role,rows)
        raw=json.dumps(sources,ensure_ascii=False,sort_keys=True,separators=(",",":"))
        key=sha256(raw.encode("utf8")).digest()
        prior=self.parent_fields.get(role)
        if allow_reuse and prior and prior[0]==key:
            value=deepcopy(prior[1])
            with self.lock:
                self.events.append(dict(role=role,label="原文字段",ms=0,state="复用"))
        else:
            value=self.timed(role,"原文字段",lambda:extract(role,rows))
        with self.lock:
            self.fields[role]=(key,deepcopy(value))
        return value

    def choose(self, role, prompt, data, choices, model, *, label="模型选项"):
        # The caller serializes access to the local model. Preserve input order in the key.
        packet = json.dumps([vision.MODEL,role,prompt,data,choices],ensure_ascii=False,
                            allow_nan=False,separators=(",",":"))
        key = sha256(packet.encode("utf8")).digest()
        start = perf_counter()
        if key in self.cache and self.cache[key] in choices:
            self.cache.move_to_end(key)
            with self.lock:
                self.events.append(dict(role=role,label="模型选项",ms=elapsed(start),state="复用"))
            return self.cache[key]

        def invoke():
            answer = model(prompt,data,choices)
            if not isinstance(answer,str) or answer not in choices:
                raise ValueError("invalid choice")
            return answer

        def attempt():
            return self.timed(role,"模型选项",invoke)

        value = self.policy.model(role,label,attempt) if self.policy else attempt()
        self.cache[key] = value
        if len(self.cache)>self.LIMIT:
            self.cache.popitem(last=False)
        return value

    def summary(self, actions):
        choices = [e for e in self.events if e["label"]=="模型选项"]
        hits = sum(e["state"]=="复用" for e in choices)
        return dict(elapsed_ms=elapsed(self.started),choice_calls=len(choices)-hits,choice_hits=hits,
                    batches=len({a["batch"] for a in actions if a.get("batch")}),
                    events=list(self.events),
                    **({"reliability":self.policy.summary()} if self.policy else {}))


def execute(keys, actions, owners, guard, policy=None, labels=None):
    """Run independent reads concurrently, then commit results in the requested order."""
    def read(key):
        try:
            rows = actions[key]()
            if not isinstance(rows,list) or any(not isinstance(row,dict) or
                   not isinstance(row["refs"],list) or not row["refs"] or
                   not isinstance(row["text"],str) or not row["text"].strip() or
                   (key=="linkage" and row.get("status") not in ("match","review","conflict")) or
                   any(ref not in owners for ref in row["refs"])
                   for row in rows):
                raise ValueError("unsupported reference")
            return rows,"ok" if rows else "empty",perf_counter()
        except InterruptedError:
            raise
        except Exception as exc:
            return [],case_reliability.classify(exc),perf_counter()

    def start(key, prior=None):
        denied = policy.reserve(key,prior is not None) if policy else ""
        if denied:
            return None,denied
        if prior:
            policy.note("qc",labels[key],prior,"重试一次")
        return READERS.submit(read,key),""

    guard()
    started = perf_counter()
    seconds = policy.limits.read_seconds if policy else 5
    results = {}
    pending = {key:start(key) for key in keys}
    try:
        for key in keys:
            future,reason = pending[key]
            rows = []
            finished = perf_counter()
            for attempt in range(2):
                if not future:
                    break
                while not future.done() and perf_counter()<started+seconds:
                    if policy and policy.stopped.is_set():
                        raise InterruptedError
                    wait([future],timeout=min(.1,max(0,started+seconds-perf_counter())))
                if not future.done():
                    finished = perf_counter()
                    future.cancel()
                    rows,reason = [],"timeout"
                    break
                rows,reason,finished = future.result()
                if finished-started>seconds:
                    rows,reason = [],"timeout"
                    break
                if not policy or attempt or reason not in ("timeout","unavailable"):
                    break
                # Only a completed transient failure may be repeated, never a live worker.
                guard()
                if perf_counter()-started>=seconds:
                    break
                future,reason = pending[key] = start(key,reason)
            state = reason if reason in ("ok","empty") else "failed"
            if policy:
                policy.note("qc",labels[key],reason,{"ok":"完成","empty":"没有命中"}.get(state,"舍弃结果，核对替代依据"))
            results[key] = rows,state,round((finished-started)*1000,2)
    finally:
        for future,_ in pending.values():
            if future:
                future.cancel()
    return results
