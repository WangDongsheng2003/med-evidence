"""Short-lived, in-memory reconnection to the same MDT worker."""
import asyncio
from collections import deque
import json
from threading import Lock
from time import monotonic

from fastapi import HTTPException
from fastapi.responses import StreamingResponse

from . import case_archive


class Run:
    """A new connection takes over the stream. It never launches another inference."""
    def __init__(self, control, snapshots, reconnect):
        self.control = control
        self.snapshots = snapshots
        self.reconnect = reconnect
        self.lock = Lock()
        self.log = deque(maxlen=128)
        self.seq = self.lease = 0
        self.expires = None
        self.result = self.error = None

    def emit(self, event):
        with self.lock:
            self.seq += 1
            self.log.append((self.seq,event))

    def finish(self, *, result=None, error=None):
        # Retain only the snapshot key, never another copy of a large case.
        with self.lock:
            self.result, self.error = result, error
            self.expires = monotonic()+self.control.timeout

    def attach(self, recovery=False):
        with self.lock:
            if recovery:
                if (not self.reconnect or self.control.stopped.is_set()
                        or self.expires is not None and self.expires<=monotonic()):
                    raise HTTPException(410,"会诊已停止或恢复期限已过，请从已保存的病例继续。")
                if self.result is None and self.error is None:
                    self.control.change("resume")
                    self.expires = None
            self.lease += 1
            lease = self.lease
        return StreamingResponse(self.frames(lease,recovery),media_type="application/x-ndjson",
                                 headers={"Cache-Control":"no-store","X-Accel-Buffering":"no"})

    def detach(self, lease):
        with self.lock:
            if self.lease!=lease or self.result or self.error:
                return
            if self.reconnect:
                self.control.change("pause")
                self.expires = self.control.deadline
            else:
                self.control.change("cancel")

    async def frames(self, lease, recovery):
        def line(event):
            return json.dumps(event,ensure_ascii=False)+"\n"
        cursor = 0
        try:
            yield line(dict(stage="已继续原会诊" if recovery else "会诊已启动",
                            ticket=self.control.ticket,reconnect=self.reconnect))
            while True:
                with self.lock:
                    if lease!=self.lease:
                        return
                    pending = [pair for pair in self.log if pair[0]>cursor]
                    result,error = self.result,self.error
                for cursor,event in pending:
                    yield line(event)
                if error:
                    yield line(dict(error=error))
                    return
                if result:
                    data = self.snapshots.get(result)
                    if not data:
                        yield line(dict(error="临时会诊记录已失效，请恢复已保存的病例。"))
                    else:
                        response = dict(result=case_archive.public(data,result))
                        if recovery:
                            response["inputs"] = data["_resume"]
                        yield line(response)
                    return
                await asyncio.sleep(.1)
        finally:
            self.detach(lease)
