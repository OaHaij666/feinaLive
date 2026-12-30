import json
import logging
import re
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4


class Library:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.index = root / "index.json"
        self._readers: Counter[str] = Counter()
        self._tracks = (
            json.loads(self.index.read_text(encoding="utf8")) if self.index.exists() else {}
        )
        for item in root.iterdir():
            if re.fullmatch(r"[a-f0-9]{32}", item.name) and item.name not in self._tracks:
                self._discard(item)

    def list(self):
        return [dict(id=key, name=track["name"]) for key, track in self._tracks.items()]

    @contextmanager
    def asset(self, key):
        track = self._tracks.get(key)
        if track is None or not re.fullmatch(r"[a-f0-9]{32}", key):
            raise KeyError(key)
        path = self.root / key
        if not path.is_file():
            raise KeyError(key)
        self._readers[key] += 1
        try:
            yield path, track["mime"]
        finally:
            self._readers[key] -= 1
            if not self._readers[key]:
                del self._readers[key]
                if key not in self._tracks:
                    self._discard(path)

    def _discard(self, path):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logging.getLogger(__name__).warning("library_asset_cleanup_deferred")

    def _save(self, tracks):
        tmp = self.index.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(tracks, ensure_ascii=False), encoding="utf8")
            tmp.replace(self.index)
        finally:
            self._discard(tmp)
        self._tracks = tracks

    def add(self, name, data, mime):
        key = uuid4().hex
        name = Path(name).stem[:90].strip() or key
        if any(t["name"] == name for t in self._tracks.values()):
            raise ValueError("已有同名素材")
        path = self.root / key
        try:
            path.write_bytes(data)
            self._save({**self._tracks, key: dict(name=name, mime=mime)})
        except OSError:
            self._discard(path)
            raise ValueError("曲库素材或索引保存失败") from None
        return key

    def delete(self, key):
        if key not in self._tracks or not re.fullmatch(r"[a-f0-9]{32}", key):
            return
        tracks = self._tracks.copy()
        del tracks[key]
        try:
            self._save(tracks)
        except OSError:
            raise ValueError("曲库索引保存失败") from None
        # Once absent from the index, the asset can be collected even if a reader holds it open.
        if not self._readers[key]:
            self._discard(self.root / key)
