"""Pending GUI translation warnings. A book is owned by one worker at a time."""
import json
import os
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path


RETRY_FILE = '.translation-retry.json'
_lock = threading.Lock()


def pending_pages(result):
    """Only match names against enumerated inputs. Never open a path from the file."""
    path = Path(result) / RETRY_FILE
    try:
        names = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return set()
    if not isinstance(names, list) or not names or not all(
            isinstance(name, str) and name and Path(name).name == name for name in names):
        raise ValueError(f'Invalid translation retry list: {path}')
    return set(names)


def set_pending(result, name, pending):
    path = Path(result) / RETRY_FILE
    with _lock:
        names = pending_pages(result)
        if (name in names) == pending:
            return
        if pending:
            names.add(name)
        else:
            names.remove(name)
        if not names:
            path.unlink()
            return
        with staged_file(path) as tmp:
            tmp.write_text(json.dumps(sorted(names), ensure_ascii=False), encoding='utf-8')


@contextmanager
def staged_file(path):
    """Publish only after the caller has written and checked the replacement."""
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=path.suffix, delete=False) as f:
        tmp = Path(f.name)
    try:
        yield tmp
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
