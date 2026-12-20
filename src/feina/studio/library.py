import json
from pathlib import Path
from uuid import uuid4


class Library:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.index = root / "index.json"
        self.tracks = (
            json.loads(self.index.read_text(encoding="utf8")) if self.index.exists() else {}
        )

    def list(self):
        return [dict(id=k, name=v["name"]) for k, v in self.tracks.items()]

    def _save(self):
        tmp = self.index.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.tracks, ensure_ascii=False), encoding="utf8")
        tmp.replace(self.index)

    def add(self, name, data, mime):
        key = uuid4().hex
        name = Path(name).stem[:90].strip() or key
        if any(t["name"] == name for t in self.tracks.values()):
            raise ValueError("已有同名素材")
        (self.root / key).write_bytes(data)
        self.tracks[key] = dict(name=name, mime=mime)
        self._save()
        return key

    def delete(self, key):
        if key in self.tracks:
            self.tracks.pop(key)
            self._save()
            (self.root / key).unlink(missing_ok=True)
