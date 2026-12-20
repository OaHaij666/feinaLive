import io
import math
import sys
import wave
from array import array


def wav(pcm, rate=24000):
    stream = io.BytesIO()
    with wave.open(stream, "wb") as f:
        f.setparams((1, 2, rate, 0, "NONE", "NONE"))
        f.writeframes(pcm)
    return stream.getvalue()


def tone():
    return wav(
        array(
            "h",
            (
                int(8200 * math.sin(i * math.tau * 330 / 24000) * (i % 12000 < 8200))
                for i in range(72000)
            ),
        ).tobytes()
    )


def sapi(text=None, voice=""):
    if sys.platform != "win32":
        if text is None:
            return []
        raise ValueError("当前平台无 Windows 语音")
    import pythoncom

    pythoncom.CoInitialize()
    try:
        return _synthesize(text, voice)
    finally:
        pythoncom.CoUninitialize()


def _synthesize(text, voice):
    # Release all COM proxies before the caller uninitializes this thread.
    from win32com.client import Dispatch

    speaker = Dispatch("SAPI.SpVoice")
    voices = {v.GetDescription(): v for v in speaker.GetVoices()}
    if text is None:
        return list(voices)
    if voice:
        if voice not in voices:
            raise ValueError("所选系统音色不可用")
        speaker.Voice = voices[voice]
    stream = Dispatch("SAPI.SpMemoryStream")
    fmt = Dispatch("SAPI.SpAudioFormat")
    fmt.Type = 22
    stream.Format = fmt
    speaker.AudioOutputStream = stream
    speaker.Speak(text, 16)
    return wav(bytes(stream.GetData()), 22050)
