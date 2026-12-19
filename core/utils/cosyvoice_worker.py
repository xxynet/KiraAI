"""Keep the spawn target outside core.provider to avoid loading unrelated clients."""

import threading
from multiprocessing.connection import Connection


def synthesize_cosyvoice(payload: dict, sender: Connection) -> None:
    """Run one DashScope WebSocket task with a process-local API key.

    Send audio as bytes, a failure as a string, or None on explicit completion.
    The parent owns the overall deadline, including SDK import and connection.
    """
    try:
        import dashscope
        from dashscope.audio.tts_v2 import (
            AudioFormat,
            ResultCallback,
            SpeechSynthesizer,
        )

        finished = threading.Event()

        class Callback(ResultCallback):
            error: str | None = None

            def on_data(self, data: bytes) -> None:
                if finished.is_set():
                    return
                if not isinstance(data, (bytes, bytearray)) or not data:
                    self.on_error("CosyVoice returned an invalid audio chunk")
                    return
                sender.send(bytes(data))

            def on_error(self, message) -> None:
                self.error = str(message) or "CosyVoice synthesis failed"
                finished.set()

            def on_complete(self) -> None:
                finished.set()

            def on_close(self) -> None:
                if not finished.is_set():
                    self.on_error("CosyVoice connection closed before completion")

        formats = {
            "mp3": AudioFormat.MP3_22050HZ_MONO_256KBPS,
            "wav": AudioFormat.WAV_22050HZ_MONO_16BIT,
            "pcm": AudioFormat.PCM_22050HZ_MONO_16BIT,
        }
        dashscope.api_key = payload["api_key"]
        callback = Callback()
        synthesizer = SpeechSynthesizer(
            **payload["options"],
            format=formats.get(payload["audio_format"], formats["mp3"]),
            callback=callback,
        )
        # With a callback, call() returns before the WebSocket task finishes.
        synthesizer.call(payload["text"], timeout_millis=payload["timeout"] * 1000)
        if not finished.wait(payload["timeout"]):
            raise TimeoutError("CosyVoice synthesis timed out")
        sender.send(callback.error)
    except Exception as e:
        sender.send(f"{type(e).__name__}: {e}")
    finally:
        sender.close()
