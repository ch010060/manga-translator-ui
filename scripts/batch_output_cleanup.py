"""GUI-owned completed-book archiving. No standalone tool or process launcher.

Caller must first verify that the whole batch and its contained processes exited.
Map contents are kept unchanged as historical records, including old source paths.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path, PureWindowsPath

from batch_job_runtime import IMAGE_EXTENSIONS, validate_gui_outputs
from batch_retry import pending_pages


def _check(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
        raise ValueError(f'拒絕連結／junction／reparse point：{path}')
    if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
        raise ValueError(f'不是一般檔案或目錄：{path}')
    return info


def _ancestors(path):
    for item in (*reversed(path.parents), path):
        _check(item)


def _signature(path):
    info = _check(path)
    return (info.st_mode, info.st_dev, info.st_ino, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


def _tree(book, ignore=None):
    _ancestors(book)
    entries = {}

    def visit(directory):
        for path in sorted(directory.iterdir()):
            if path == ignore:
                continue
            entries[path] = _signature(path)
            if path.is_dir():
                if path.name.startswith('.batch-cleanup-') or path.name.startswith('.manga-cleanup-'):
                    raise ValueError(f'發現未完成清理暫存，需人工確認：{path}')
                visit(path)

    visit(book)
    return entries


def has_archive_record(book):
    """Ambiguous/interrupted archives must never become translation inputs."""
    return ((book / 'translation_map.json').exists() or
            any(p.name.startswith(('.batch-cleanup-', '.manga-cleanup-')) for p in book.iterdir()))


def _map_names(path):
    def pairs(items):
        data = {}
        for key, value in items:
            if key in data:
                raise ValueError('映射有重複鍵')
            data[key] = value
        return data

    data = json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=pairs)
    if not isinstance(data, dict) or not data:
        raise ValueError('映射必須是非空物件')
    outputs, sources = set(), set()
    for key, value in data.items():
        if not isinstance(key, str) or not isinstance(value, str) or not key or not value:
            raise ValueError('映射必須包含結果與原圖路徑字串')
        target, source = PureWindowsPath(key), PureWindowsPath(value)
        if ('..' in target.parts or '..' in source.parts or
                target.parent.name.casefold() != 'result' or target.parent.parent != source.parent or
                target.suffix.casefold() not in IMAGE_EXTENSIONS or source.suffix.casefold() not in IMAGE_EXTENSIONS or
                target.stem.casefold() != source.stem.casefold()):
            raise ValueError('映射不是相符的 result／原圖結構')
        out, src = target.name.casefold(), source.name.casefold()
        if out in outputs or src in sources:
            raise ValueError('映射存在重複名稱或大小寫衝突')
        outputs.add(out)
        sources.add(src)
    return outputs, sources


def _images(directory):
    paths = [p for p in directory.iterdir() if p.is_file() and p.suffix.casefold() in IMAGE_EXTENSIONS]
    if len({p.name.casefold() for p in paths}) != len(paths):
        raise ValueError('圖片名稱大小寫衝突')
    return tuple(sorted(paths))


def _validate(outputs):
    _, errors = validate_gui_outputs(outputs)
    if errors:
        raise ValueError('成品不完整：' + '; '.join(errors[:5]))


def archived_outputs(book):
    """Recognize only a fully flattened archive, never guess from image counts."""
    book = Path(os.path.abspath(book))
    entries = _tree(book)
    mapping = book / 'translation_map.json'
    names, _ = _map_names(mapping)
    outputs = _images(book)
    if names != {p.name.casefold() for p in outputs} or set(entries) != {mapping, *outputs}:
        raise ValueError('根目錄映射存在，但成品清理尚未完整完成')
    _validate(outputs)
    if _tree(book) != entries:
        raise ValueError('驗證期間作品目錄改變')
    return outputs


def cleanup_completed_book(book, expected):
    """Flatten one verified successful GUI job, retaining every result byte."""
    book = Path(os.path.abspath(book))
    expected = tuple(Path(os.path.abspath(p)) for p in expected)
    entries = _tree(book)
    if has_archive_record(book):
        raise ValueError('作品已有清理紀錄／暫存，不重複覆蓋')
    result = book / 'result'
    if pending_pages(result):
        raise ValueError('作品仍有待重翻頁面')
    mapping = result / 'translation_map.json'
    names, sources = _map_names(mapping)
    outputs, originals = _images(result), _images(book)
    if (not expected or any(p.parent != result for p in expected) or
            set(expected) != set(outputs) or names != {p.name.casefold() for p in outputs} or
            sources != {p.name.casefold() for p in originals}):
        raise ValueError('本批次預期輸出、映射、原圖及成品不完全一致；整本跳過')
    keep = (*outputs, mapping)
    root_names = {p.name.casefold(): p for p in book.iterdir()}
    for path in keep:
        collision = root_names.get(path.name.casefold())
        if collision is not None and collision not in originals:
            raise ValueError(f'攤平會覆蓋非原圖項目：{collision}')
    _validate(outputs)
    if _tree(book) != entries:
        raise ValueError('驗證期間作品目錄改變')

    def digest(path):
        with path.open('rb') as stream:
            return hashlib.file_digest(stream, 'sha256').digest()

    def stage_copy(source):
        _ancestors(source)
        target = stage / source.name
        shutil.copy2(source, target)
        checksum = digest(source)
        if digest(target) != checksum:
            raise ValueError(f'成品副本雜湊不同：{source.name}')
        return source.name, checksum

    def verify_root(item):
        name, checksum = item
        if digest(book / name) != checksum:
            raise ValueError(f'根目錄成品雜湊不同：{name}')

    stage = Path(tempfile.mkdtemp(prefix='.batch-cleanup-', dir=book))
    try:
        # Fully consume each phase before replacing originals or removing results.
        with (ThreadPoolExecutor(max_workers=4) if len(outputs) >= 4 else nullcontext()) as pool:
            run = pool.map if pool else map
            hashes = dict(run(stage_copy, keep))
            if _tree(book, ignore=stage) != entries:
                raise ValueError('準備清理期間作品目錄改變')
            for source in keep:
                _ancestors(stage)
                os.replace(stage / source.name, book / source.name)
            list(run(verify_root, hashes.items()))
        root_keep = {book / source.name for source in keep}
        # Enumerated, bottom-up removal never follows a link or absorbs new files.
        for path in sorted(entries, key=lambda p: len(p.parts), reverse=True):
            if path in root_keep:
                continue
            _ancestors(path)
            if path.is_dir():
                path.rmdir()
            else:
                if _signature(path) != entries[path]:
                    raise ValueError(f'檔案已變動，停止清理：{path}')
                path.unlink()
        stage.rmdir()
        return archived_outputs(book)
    except Exception as exc:
        raise ValueError(f'{exc}；保留復原現場，請人工確認：{stage}') from exc
