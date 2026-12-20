"""THA3 Separable FP16 driver. See docs/LICENSE-avatar and docs/LICENSE-ezvtuber."""

from collections import OrderedDict
from io import BytesIO
from math import sin, tau

from . import Pose


def parameters(p: Pose):
    import numpy as np

    v = np.zeros(45, dtype=np.float32)
    w = p.weight
    v[14:16] = p.blink
    v[26] = p.mouth
    if p.mood == "happy":
        v[12:14] = w * 0.8
        v[32:34] = w
    elif p.mood == "shy":
        v[6:8] = w * 0.55
        v[39] = 0.22 * w
        v[37] = 0.35 * w
    elif p.mood == "thinking":
        v[38] = -0.55 * w
        v[37] = -0.25 * w
        v[40] = 0.13 * w
    elif p.mood == "confused":
        v[6] = w
        v[41] = 0.24 * w
    elif p.mood == "surprised":
        v[6:8] = w
        v[20:22] = w
    if p.gesture == "nod":
        v[39] += 0.32 * w * sin(tau * p.progress)
    elif p.gesture == "shake":
        v[40] += 0.38 * w * sin(2 * tau * p.progress)
    elif p.gesture == "tilt":
        v[41] += 0.28 * w
    elif p.gesture == "wink":
        v[14] = max(p.blink, w)
    return v


class THA:
    def __init__(self, folder, image):
        import numpy as np
        import onnxruntime as ort
        from PIL import Image, ImageOps

        options = ort.SessionOptions()
        options.enable_mem_pattern = False
        options.intra_op_num_threads = 2
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        self.device = (
            "DmlExecutionProvider"
            if "DmlExecutionProvider" in ort.get_available_providers()
            else "CPUExecutionProvider"
        )

        def load(name):
            return ort.InferenceSession(
                str(folder / (name + ".onnx")),
                sess_options=options,
                providers=[self.device, "CPUExecutionProvider"]
                if self.device.startswith("Dml")
                else [self.device],
            )

        portrait = ImageOps.pad(
            Image.open(image).convert("RGBA"), (512, 512), method=Image.Resampling.LANCZOS
        )
        raw = (
            np.frombuffer(portrait.tobytes("raw", "BGRA"), dtype=np.uint8)
            .reshape(512, 512, 4)
            .copy()
        )
        bg, brows, prepared = load("decomposer").run(None, {"input_image": raw})[:3]
        self.model = load("merge")
        self.device = self.model.get_providers()[0]
        self.cache = OrderedDict()
        self.static = {
            "combiner_image_prepared": prepared,
            "combiner_eyebrow_background_layer": bg,
            "combiner_eyebrow_layer": brows,
            "morpher_image_prepared": prepared,
        }

    def render(self, pose):
        from PIL import Image

        v = parameters(pose)
        key = v.tobytes()
        if key in self.cache:
            self.cache.move_to_end(key)
            return self.cache[key]
        v = v[None, :]
        rotation = v[:, 39:]
        raw = self.model.run(
            ["editor_cv_result"],
            {
                **self.static,
                "combiner_eyebrow_pose": v[:, :12],
                "morpher_face_pose": v[:, 12:39],
                "rotator_rotation_pose": rotation,
                "editor_rotation_pose": rotation,
            },
        )[0]
        image = Image.frombytes("RGBA", (512, 512), raw.tobytes(), "raw", "BGRA")
        stream = BytesIO()
        image.save(stream, format="PNG", compress_level=1)
        self.cache[key] = stream.getvalue()
        if len(self.cache) > 96:
            self.cache.popitem(last=False)
        return self.cache[key]
