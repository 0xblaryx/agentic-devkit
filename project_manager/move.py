import contextlib
import fcntl
import hashlib
import json
import os
import tempfile
from pathlib import Path

from . import core


@contextlib.contextmanager
def journal(source, pane):
    key = hashlib.sha256(json.dumps([source, pane]).encode()).hexdigest()
    folder = core.STATE_PATH / "moves"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / (key + ".json")
    with path.with_suffix(".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise core.ProjectError("A handoff is already in progress for this pane.") from None

        def save(state):
            if state is None:
                path.unlink()
                return
            with tempfile.NamedTemporaryFile(dir=folder, mode="w", delete=False) as tmp:
                try:
                    json.dump(state, tmp)
                    tmp.flush()
                    os.fsync(tmp.fileno())
                    os.replace(tmp.name, path)
                finally:
                    Path(tmp.name).unlink(missing_ok=True)

        yield json.loads(path.read_bytes()) if path.exists() else None, save
