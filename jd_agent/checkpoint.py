import json
import os
import tempfile
import time
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

from .agent import Run


class Checkpoint:
    def __init__(self, directory):
        self.directory = directory
        self.path = directory / "任务续跑.json"

    @contextmanager
    def locked(self):
        with (self.directory / ".run.lock").open("a+b") as handle:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError as error:
                    raise ValueError("任务已在另一处运行。") from error
            else:
                import fcntl

                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as error:
                    raise ValueError("任务已在另一处运行。") from error
            # Closing the handle releases the lock, including after an interrupted run.
            yield

    def write(self, run, goal, messages, result=None):
        state = {"version": 1, "run": asdict(run), "goal": goal, "messages": messages, "result": result}
        temp = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.directory, delete=False) as handle:
                temp = Path(handle.name)
                json.dump(state, handle, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            for attempt in range(6):
                try:
                    os.replace(temp, self.path)
                    break
                except PermissionError:
                    # A Windows reader can briefly hold the destination open during UI polling.
                    if os.name != "nt" or attempt == 5:
                        raise
                    time.sleep(0.02 * (attempt + 1))
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)

    def read(self):
        if not self.path.is_file():
            raise ValueError("该任务没有续跑存档。旧版运行报告仍可查看，可用其 JD 正文重新开始任务。")
        try:
            for attempt in range(6):
                try:
                    state = json.loads(self.path.read_text(encoding="utf-8"))
                    break
                except PermissionError:
                    # Windows can temporarily deny reads while the writer replaces the file.
                    if os.name != "nt" or attempt == 5:
                        raise
                    time.sleep(0.02 * (attempt + 1))
            if state["version"] != 1 or not isinstance(state["messages"], list) or not isinstance(state["goal"], str):
                raise ValueError("invalid checkpoint")
            if state["result"] is not None and not isinstance(state["result"], str):
                raise ValueError("invalid result")
            return Run(**state["run"]), state["goal"], state["messages"], state["result"]
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("任务续跑存档格式不正确。") from error
