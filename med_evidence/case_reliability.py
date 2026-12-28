"""Finite, case-local execution policy. Diagnostics never contain inputs or outputs."""
from dataclasses import dataclass
import logging
from threading import Lock
from time import monotonic
from uuid import uuid4

from fastapi import HTTPException

from . import vision, runtime_config

LOG = logging.getLogger(__name__)
REASONS = {
    "ok":"成功","empty":"无匹配记录","unavailable":"服务暂不可用","invalid":"响应或结果不符合要求",
    "failed":"工具未完成","timeout":"超时","budget":"达到预算","duplicate":"重复调用",
    "skipped":"已停止请求模型","specialist":"专科工具异常","interrupted":"运行异常","deadline":"会诊超时",
}


@dataclass(frozen=True)
class Limits:
    model_calls: int = 32
    model_seconds: float = 90
    read_attempts: int = 12
    read_seconds: float = 5
    backoff: float = .25


def classify(error):
    """Only temporary transport errors justify resending a read-only request."""
    if isinstance(error, HTTPException):
        if error.__cause__ is not None:
            return classify(error.__cause__)
        return "unavailable" if error.status_code in (429,502,503,504) else "invalid"
    if isinstance(error, vision.Unavailable):
        if error.__cause__ is not None:
            return classify(error.__cause__)
        return "unavailable" if error.transient else "invalid"
    if isinstance(error, TimeoutError):
        return "timeout"
    if isinstance(error, OSError):
        return "unavailable"
    return "invalid"


class Policy:
    def __init__(self, stopped, guard, emit, names, limits=None):
        self.stopped, self.guard, self.emit, self.names = stopped, guard, emit, names
        config = runtime_config.current()
        self.limits = limits or Limits(config.model_calls,config.model_seconds,config.read_attempts,config.read_seconds)
        self.trace = uuid4().hex[:16]
        self.lock = Lock()
        self.serial = Lock()
        self.events = []
        self.disabled = ""
        self.calls = self.reads = self.retried = 0
        self.spent = 0
        self.started = monotonic()
        self.seen = {}
        self.retries = []

    def note(self, role, label, code, action):
        # All four fields are internal labels. Never log exception strings or access tickets.
        with self.lock:
            step = len(self.events)+1
            self.events.append(dict(step=step, role=role, label=label, code=code, reason=REASONS[code],action=action,
                                    at_ms=round(1000*(monotonic()-self.started))))
            if action=="重试一次":
                self.retried += 1
        if code not in ("ok","empty","skipped"):
            LOG.warning("case=%s step=%d role=%s op=%s status=%s",self.trace,step,role,label,code)

    def summary(self):
        return dict(trace=self.trace, calls=self.calls, max_calls=self.limits.model_calls,
                    model_ms=round(1000*self.spent), max_seconds=self.limits.model_seconds,
                    reads=self.reads, max_reads=self.limits.read_attempts, retries=self.retried,
                    disabled=self.disabled, events=list(self.events))

    def model(self, role, label, run):
        # All departments share one local service, including scheduling and final ranking.
        with self.serial:
            for attempt in range(2):
                self.guard()
                remaining = self.limits.model_seconds-self.spent
                if not self.disabled and (remaining<=0 or self.calls>=self.limits.model_calls):
                    self.disabled = "模型调用预算已用完"
                    self.emit(dict(stage=self.disabled+"，继续核对已有资料",state="fallback"))
                    self.note(role,label,"budget","本次会诊停止请求模型")
                if self.disabled:
                    self.note(role,label,"skipped","沿用已核实资料或规则")
                    raise HTTPException(503,self.disabled)
                if attempt:
                    message = self.names.get(role,"主智能体")+" · 本机模型未响应，重试一次"
                    self.retries.append(message)
                    self.note(role,label,reason,"重试一次")
                    self.emit(dict(stage=message,state="retry"))
                    self.stopped.wait(self.limits.backoff)
                    self.guard()
                self.calls += 1
                start = monotonic()
                token = vision.request_budget.set(remaining)
                try:
                    result = run()
                    if monotonic()-start>remaining:
                        raise TimeoutError
                except InterruptedError:
                    raise
                except (HTTPException, vision.Unavailable, ConnectionError, TimeoutError, ValueError,
                        KeyError, IndexError, TypeError, AttributeError, RecursionError) as exc:
                    reason = classify(exc)
                else:
                    self.note(role,label,"ok","完成")
                    return result
                finally:
                    vision.request_budget.reset(token)
                    self.spent += monotonic()-start
                if reason=="invalid":
                    self.note(role,label,reason,"舍弃无效响应，按规则处理")
                    break
                if attempt:
                    self.disabled = "本机模型连续两次未响应"
                    self.emit(dict(stage="本次会诊停止请求本机模型，继续核对已有资料",state="fallback"))
                    self.note(role,label,reason,"本次会诊停止请求模型")
            raise HTTPException(503,"本次模型步骤未完成。")

    def reserve(self, key, retry=False):
        with self.lock:
            if self.seen.get(key,0)!=int(retry):
                return "duplicate"
            if self.reads>=self.limits.read_attempts:
                return "budget"
            self.seen[key] = 2 if retry else 1
            self.reads += 1
            return ""
