"""Optional, single-owner process for interruptible local inference."""
import multiprocessing
from time import monotonic

from . import qa


def _serve(channel, path):
    with channel:
        model = qa.LocalChat(path)
        while True:
            try:
                request = channel.recv()
            except EOFError:
                return
            try:
                result = model.complete(*request)
            except qa.ModelUnavailable:
                channel.send(("unavailable", None))
            except TimeoutError:
                channel.send(("timeout", None))
            except ConnectionError:
                channel.send(("connection", None))
            except qa.OutputLimit:
                channel.send(("output_limit", None, model.last_usage))
            except qa.GenerationError:
                channel.send(("generation", None))
            else:
                channel.send(("ok", result, model.last_usage))


class TimedChat:
    """Reuse the worker until a timeout or broken connection. Call close() on exit."""

    def __init__(self, path, seconds):
        if type(seconds) not in (int, float) or not 0 < seconds <= 600:
            raise ValueError("单次推理超时须大于 0 秒且不超过 600 秒")
        self.path = path
        self.seconds = seconds
        self.last_usage = None
        self.process = None

    def _start(self):
        ctx = multiprocessing.get_context("spawn")
        parent, child = ctx.Pipe()
        process = ctx.Process(target=_serve, args=(child, self.path), daemon=True)
        try:
            process.start()
        except BaseException:
            parent.close()
            raise
        finally:
            child.close()
        self.channel = parent
        self.process = process

    def close(self, *, abort=False):
        if self.process is None:
            return
        process = self.process
        if not abort:
            self.channel.close()
            process.join(0.5)
        if process.is_alive():
            process.kill()
        process.join()
        self.channel.close()
        process.close()
        self.process = None

    def __call__(self, messages):
        return self.complete(messages, qa.selection_schema(messages))

    def complete(self, messages, schema):
        self.last_usage = None
        deadline = monotonic() + self.seconds
        try:
            if self.process is None:
                self._start()
            self.channel.send((messages, schema))
            if not self.channel.poll(max(0, deadline - monotonic())):
                raise TimeoutError
            status, value, *stats = self.channel.recv()
            if status == "timeout" or monotonic() > deadline:
                raise TimeoutError
        except TimeoutError:
            self.close(abort=True)
            raise
        except (EOFError, OSError) as exc:
            self.close(abort=True)
            raise ConnectionError from exc
        if status == "connection":
            self.close(abort=True)
            raise ConnectionError
        if status == "unavailable":
            raise qa.ModelUnavailable
        if status == "output_limit":
            self.last_usage = stats[0]
            raise qa.OutputLimit
        if status != "ok":
            raise qa.GenerationError
        self.last_usage = stats[0] if stats else None
        return value
