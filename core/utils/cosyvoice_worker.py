"""Keep the spawn target outside core.provider to avoid loading unrelated clients."""

import threading
from multiprocessing.connection import Connection


def synthesize_cosyvoice(payload: dict, sender: Connection) -> None:
    """Run one DashScope WebSocket task with a process-local API key.

    Send audio as bytes, a failure as a string, or None on explicit completion.
    The parent owns the overall deadline, including SDK import and connection.
    """
    finished = threading.Event()
    write_lock = threading.Lock()

    def send(message: bytes | str | None) -> None:
        # SDK callbacks and startup failures can race on the same pipe endpoint.
        with write_lock:
            if finished.is_set():
                return
            sender.send(message)
            if not isinstance(message, bytes):
                finished.set()

    try:
        import dashscope
        from dashscope.audio.tts_v2 import (
            AudioFormat,
            ResultCallback,
            SpeechSynthesizer,
        )

        class Callback(ResultCallback):
            def on_data(self, data: bytes) -> None:
                if not isinstance(data, (bytes, bytearray)) or not data:
                    self.on_error("CosyVoice returned an invalid audio chunk")
                    return
                send(bytes(data))

            def on_error(self, message) -> None:
                send(str(message) or "CosyVoice synthesis failed")

            def on_complete(self) -> None:
                send(None)

            def on_close(self) -> None:
                self.on_error("CosyVoice connection closed before completion")

        class Synthesizer(SpeechSynthesizer):
            # ResultCallback.on_close only follows task events. A dropped socket
            # reaches the synthesizer's transport hooks instead.
            def on_close(self, ws, close_status_code, close_msg) -> None:
                self.callback.on_close()

            def on_error(self, ws, error) -> None:
                self.callback.on_error(
                    f"CosyVoice connection failed before completion: {error}"
                )

        formats = {
            "mp3": AudioFormat.MP3_22050HZ_MONO_256KBPS,
            "wav": AudioFormat.WAV_22050HZ_MONO_16BIT,
            "pcm": AudioFormat.PCM_22050HZ_MONO_16BIT,
        }
        dashscope.api_key = payload["api_key"]
        synthesizer = Synthesizer(
            **payload["options"],
            format=formats.get(payload["audio_format"], formats["mp3"]),
            callback=Callback(),
        )
        # With a callback, call() returns before the WebSocket task finishes.
        synthesizer.call(payload["text"])
        finished.wait()
    except Exception as e:
        send(f"{type(e).__name__}: {e}")
    finally:
        with write_lock:
            sender.close()
