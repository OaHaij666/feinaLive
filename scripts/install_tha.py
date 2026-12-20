import urllib.request
import zlib
from hashlib import sha256
from pathlib import Path

# Fixed byte ranges into the upstream release. Only these two deflated entries are needed.
URL = "https://github.com/zpeng11/ezvtuber-rt/releases/download/0.0.1/20241220.zip"
FILES = {
    "decomposer.onnx": (
        114292658,
        7928849,
        "4dbac746ce643ce9c0aa55f2a9f4d7f2db8ca6747c7713aab27daf78c7499be3",
    ),
    "merge.onnx": (
        125909536,
        23214194,
        "285eea9657352f90b716ca9e9163455424f95c622c714c3f4e7610dd2058967f",
    ),
}


def install(target):
    target.mkdir(parents=True, exist_ok=True)
    for name, (offset, length, digest) in FILES.items():
        path = target / name
        if not path.exists() or sha256(path.read_bytes()).hexdigest() != digest:
            start = offset + 30 + len("20241220/tha3/seperable/fp16/" + name)
            request = urllib.request.Request(
                URL, headers={"Range": f"bytes={start}-{start + length - 1}"}
            )
            with urllib.request.urlopen(request, timeout=120) as response:
                if response.status != 206:
                    raise RuntimeError("需要支持分段下载的网络")
                data = zlib.decompress(response.read(length), -15)
            if sha256(data).hexdigest() != digest:
                raise RuntimeError("模型校验失败")
            temp = path.with_suffix(".part")
            temp.write_bytes(data)
            temp.replace(path)
        print("Verified", name)


if __name__ == "__main__":
    install(Path(__file__).resolve().parents[1] / "var" / "tha")
