from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import hashlib
import json
import mimetypes
import os
import re
import uuid
from abc import ABC, abstractmethod
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Literal
from urllib.parse import unquote, urlparse

from core.logging_manager import get_logger
from core.utils.async_utils import run_sync
from core.utils.network import download_file, get_file_content
from core.utils.path_utils import get_data_path


def _infer_mime_from_bytes(data: bytes) -> str | None:
    if len(data) < 4:
        return None
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"GIF":
        return "image/gif"
    if data[:4] == b"RIFF" and len(data) >= 12 and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:2] == b"\xff\xd8":
        return "image/jpeg"
    if data[:2] == b"BM":
        return "image/bmp"
    return None


if TYPE_CHECKING:
    from .message_utils import MessageChain

logger = get_logger("message", "cyan")


def _build_temp_file_path(name: str | None, mime: str | None) -> str:
    base_dir = os.path.join(str(get_data_path()), "temp")
    base_name = os.path.basename(name) if name else uuid.uuid4().hex[:8]
    root, ext = os.path.splitext(base_name)
    if mime and not ext:
        guessed = mimetypes.guess_extension(mime)
        if guessed:
            base_name = base_name + guessed
            root, ext = os.path.splitext(base_name)
    candidate = os.path.join(base_dir, base_name)
    if not os.path.exists(candidate):
        return candidate
    counter = 1
    while True:
        candidate = os.path.join(base_dir, f"{root}_{counter}{ext}")
        if not os.path.exists(candidate):
            return candidate
        counter += 1


def _move_no_clobber(source: str, candidate: str) -> str | None:
    """Move source to candidate without ever overwriting an existing file.

    The publish step is an exclusive hard link, so a path already referenced
    by another element is never replaced; a taken name falls back to a unique
    numbered candidate. Returns the final path, or None when the move was not
    possible (e.g. filesystems without hard link support).
    """
    root, ext = os.path.splitext(candidate)
    counter = 1
    while True:
        try:
            os.link(source, candidate)
            break
        except FileExistsError:
            candidate = f"{root}_{counter}{ext}"
            counter += 1
        except OSError:
            return None
    try:
        os.unlink(source)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(candidate)
        return None
    return candidate


def _read_base64_file(path: str) -> str:
    return base64.b64encode(Path(path).read_bytes()).decode()


def _write_base64_file(path: str, b64: str) -> None:
    Path(path).write_bytes(base64.b64decode(b64))


def _file_md5(path: str) -> str:
    h = hashlib.new("md5")
    h.update(Path(path).read_bytes())
    return h.hexdigest()


class ElementType(Enum):
    Text = "text"
    Image = "image"
    At = "at"
    Reply = "reply"
    Forward = "forward"
    Emoji = "emoji"
    Sticker = "sticker"
    Record = "record"
    Notice = "notice"
    Poke = "poke"
    File = "file"
    Video = "video"
    Json = "json"


def check_base64(s: str) -> bool:
    try:
        import base64

        base64.b64decode(s, validate=True)
        return True
    except Exception:
        return False


class BaseMessageElement(ABC):
    type: ElementType

    @property
    @abstractmethod
    def repr(self) -> str:
        """Returns a string to display in logs"""

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}({self.repr})"


class Text(BaseMessageElement):
    type = ElementType.Text

    def __init__(self, text: str) -> None:
        self.text = text

    @property
    def repr(self) -> str:
        return self.text


class At(BaseMessageElement):
    """set pid to 'all' to at all group members"""

    type = ElementType.At

    def __init__(self, pid: str | int, nickname: str | None = None) -> None:
        self.pid = str(pid)
        self.nickname = nickname

    @property
    def repr(self) -> str:
        if self.nickname:
            return f"[At {self.nickname}({self.pid})]"
        return f"[At {self.pid}]"


class Reply(BaseMessageElement):
    type = ElementType.Reply

    def __init__(
        self,
        message_id: str | int,
        message_content: str | None = None,
        chain: MessageChain | None = None,
    ) -> None:
        self.message_id = str(message_id)
        self.message_content: str = message_content
        self.chain: MessageChain = chain

    @property
    def repr(self) -> str:
        return f"[Reply {self.message_id}]"


class Forward(BaseMessageElement):
    type = ElementType.Forward

    def __init__(
        self,
        chains: list[MessageChain] | None = None,
        message_id: str | list | None = None,
        merge: bool = True,
    ) -> None:
        self.chains: list[MessageChain] = chains or []
        self.message_id = message_id
        self.merge: bool = merge

    @property
    def repr(self) -> str:
        if self.message_id:
            return f"[Forward] ID: {self.message_id}"
        return "[Forward]"


class Emoji(BaseMessageElement):
    type = ElementType.Emoji

    def __init__(self, emoji_id: str | int, emoji_desc: str | None = None) -> None:
        self.emoji_id = str(emoji_id)
        self.emoji_desc = emoji_desc

    @property
    def repr(self) -> str:
        if self.emoji_desc:
            return f"[Emoji {self.emoji_desc}(ID: {self.emoji_id})]"
        return f"[Emoji {self.emoji_id}]"


class BaseMediaElement(BaseMessageElement, ABC):
    def __init__(
        self,
        file: str,
        name: str | None = None,
        size: str | None = None,
        mime: str | None = None,
    ) -> None:
        self.name: str = name
        self.size: str = size  # Bytes
        self.file = file
        self._temp_path: str | None = None
        self._path_lock = asyncio.Lock()
        self.file_type: Literal["url", "path", "base64", "data_url"] = (
            self.check_file_type()
        )
        self.mime: str | None = mime or self._guess_mime()
        # Track whether the caller supplied the MIME explicitly: values merely
        # guessed from a URL or filename may be replaced by stronger evidence
        # (response Content-Type, magic bytes) at the point of use.
        self._mime_from_caller = bool(mime)

    def __getstate__(self) -> dict:
        # asyncio.Lock binds to the running loop once contended; a deep copy or
        # pickle of it fails. Message history snapshots chains, so never carry
        # the lock across copies. A copy taken mid-conversion must not inherit
        # the half-written temp path either.
        state = self.__dict__.copy()
        lock = state.pop("_path_lock", None)
        if lock is not None and lock.locked():
            state["_temp_path"] = None
        return state

    def __setstate__(self, state: dict) -> None:
        self.__dict__.update(state)
        self._path_lock = asyncio.Lock()
        if "_temp_path" not in self.__dict__:
            self._temp_path = None

    def check_file_type(self) -> Literal["url", "path", "base64", "data_url"]:
        if not isinstance(self.file, str) or not self.file.strip():
            raise ValueError("Media source is empty")

        # 1 http(s) URL
        if self.file.startswith(("http://", "https://")):
            return "url"

        # 2 Data URL
        if self.file.startswith("data:"):
            return "data_url"

        # 3 file:// URL
        if self.file.startswith("file:///"):
            self.file = self.file.removeprefix("file:///")
            return "path"

        # 4 Local path
        if os.path.exists(self.file):
            return "path"

        # 5 base64
        if self.file.startswith("base64://"):
            self.file = self.file.removeprefix("base64://")
            if not self.file.strip():
                raise ValueError("Media source is empty")
            return "base64"

        if check_base64(self.file):
            return "base64"

        raise ValueError(f"Unknown file type: {self.file!r}")

    def _guess_mime(self) -> str | None:
        if self.file_type == "data_url" and self.file.startswith("data:"):
            header = self.file[5:]
            type_part = header.split(";", 1)[0]
            if "/" in type_part:
                return type_part
        if self.name:
            mime, _ = mimetypes.guess_type(self.name)
            if mime:
                return mime
        if self.file_type == "path":
            mime, _ = mimetypes.guess_type(self.file)
            if mime:
                return mime
        if self.file_type == "url":
            parsed = urlparse(self.file)
            mime, _ = mimetypes.guess_type(parsed.path)
            if mime:
                return mime
        return None

    def guess_name(self) -> str | None:
        if self.name:
            return self.name
        if self.file_type == "path" and self.file:
            return os.path.basename(self.file)
        if self.file_type == "url" and self.file:
            parsed = urlparse(self.file)
            return os.path.basename(parsed.path)
        return None

    async def to_path(self) -> str:
        # Serialize conversions so a concurrent caller never observes the
        # reserved placeholder before its content has been written.
        async with self._path_lock:
            return await self._to_path()

    def _discard_temp(self, file_path: str) -> None:
        with contextlib.suppress(OSError):
            os.unlink(file_path)
        self._temp_path = None

    async def _to_path(self) -> str:
        if self.file_type == "path" and self.file:
            return os.path.abspath(self.file)
        if self._temp_path:
            return self._temp_path
        if not self.name:
            guessed_name = self.guess_name()
            if guessed_name:
                self.name = guessed_name
        file_path = ""
        reserved = False
        try:
            for _ in range(10):
                file_path = _build_temp_file_path(self.name, self.mime)
                os.makedirs(os.path.dirname(file_path), exist_ok=True)
                # Reserve the path right away: the allocator only avoids
                # existing names, so a concurrent element could otherwise pick
                # the same path before this one is created.
                try:
                    os.close(os.open(file_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                except FileExistsError:
                    # Another element reserved this candidate first; pick the
                    # next free name instead of sharing the path.
                    continue
                reserved = True
                break
            else:
                raise OSError(f"Unable to reserve a temp file for {self.name!r}")
        except BaseException:
            # Only remove a path this element actually created; the last
            # candidate may still belong to another element.
            if reserved:
                self._discard_temp(file_path)
            raise
        self._temp_path = file_path
        if self.file_type in ("base64", "data_url"):
            try:
                b64 = await self.to_base64()
                await run_sync(_write_base64_file, file_path, b64, settle_timeout=10.0)
            except BaseException:
                self._discard_temp(file_path)
                raise
            return file_path
        if self.file_type == "url" and self.file:
            try:
                resp = await download_file(self.file, file_path)
            except BaseException:
                # CancelledError is not an Exception; drop the reserved
                # placeholder and the cached path for every failure so a retry
                # starts clean.
                self._discard_temp(file_path)
                raise
            # Record the server-declared Content-Type before any rename so the
            # stored file name can be built with the correct extension. A MIME
            # merely guessed from the URL or filename may be replaced here; an
            # explicitly supplied one is kept.
            if not self._mime_from_caller:
                content_type = resp.headers.get("Content-Type") or resp.headers.get(
                    "content-type"
                )
                if content_type:
                    self.mime = content_type.split(";", 1)[0].strip()
            if self.name is None:
                filename = None
                content_disposition = resp.headers.get(
                    "Content-Disposition"
                ) or resp.headers.get("content-disposition")
                if content_disposition:
                    match_ext = re.search(
                        r"filename\*=([^;]+)", content_disposition, re.IGNORECASE
                    )
                    if match_ext:
                        value = match_ext.group(1).strip()
                        if "''" in value:
                            value = value.split("''", 1)[1]
                        filename = unquote(value.strip(' "'))
                    else:
                        match = re.search(
                            r"filename=([^;]+)", content_disposition, re.IGNORECASE
                        )
                        if match:
                            value = match.group(1).strip()
                            if (value.startswith('"') and value.endswith('"')) or (
                                value.startswith("'") and value.endswith("'")
                            ):
                                value = value[1:-1]
                            filename = value
                if not filename:
                    value = self.file
                    if value:
                        parsed = urlparse(value)
                        filename = os.path.basename(parsed.path)
                if filename and filename != os.path.basename(file_path):
                    desired_path = _build_temp_file_path(filename, self.mime)
                    moved = _move_no_clobber(file_path, desired_path)
                    if moved:
                        file_path = moved
                        self._temp_path = moved
                    self.name = filename
            if self.mime and not os.path.splitext(file_path)[1]:
                # Give the downloaded temp file a type-correct extension
                # without clobbering a typed path another element may use.
                ext = mimetypes.guess_extension(self.mime)
                if ext:
                    moved = _move_no_clobber(file_path, file_path + ext)
                    if moved:
                        file_path = moved
                        self._temp_path = moved
                        if self.name and not os.path.splitext(self.name)[1]:
                            self.name = self.name + ext
            return file_path
        return file_path

    async def to_base64(self) -> str:
        """Better use to_path for large File or Video objects"""

        if self.file_type == "base64" and self.file is not None:
            if not self._mime_from_caller:
                try:
                    detected = _infer_mime_from_bytes(base64.b64decode(self.file[:32]))
                    if detected:
                        self.mime = detected
                except (binascii.Error, ValueError, TypeError) as e:
                    logger.debug(
                        f"MIME inference from base64 failed (sample len={len(self.file[:32])}): {e}"
                    )
            return self.file
        if self.file_type == "data_url" and self.file is not None:
            try:
                return self.file.split(",", 1)[1]
            except IndexError as err:
                raise ValueError("Invalid data URL") from err
        if self.file_type == "path" and self.file is not None:
            return await asyncio.to_thread(_read_base64_file, self.file)
        if self.file_type == "url" and self.file is not None:
            data = await get_file_content(self.file)
            if not self._mime_from_caller:
                detected = _infer_mime_from_bytes(data[:16])
                if detected:
                    self.mime = detected
            return base64.b64encode(data).decode()
        if self.file:
            return self.file
        return ""

    async def to_data_url(self) -> str:
        """Convert media elements to Data URL

        Data URL format：data:[<mime>][;base64],<data>

        Returns:
            str: Data URL

        Raises:
            ValueError:
        """
        # If it's originally Data UR
        if self.file_type == "data_url" and self.file is not None:
            return self.file

        # Fetch base64 data
        base64_str = await self.to_base64()
        if not base64_str:
            raise ValueError("Failed to fetch base64 data")

        # Get MIME type: magic bytes outrank a value merely guessed from a URL
        # or filename extension; an explicitly supplied MIME is kept as-is.
        mime = self.mime
        if not self._mime_from_caller:
            # Try to detect from actual content via magic bytes
            try:
                sample = base64.b64decode(base64_str[:32])
                detected = _infer_mime_from_bytes(sample)
                if detected:
                    mime = detected
                    self.mime = detected
            except (binascii.Error, ValueError, TypeError) as e:
                logger.debug(
                    f"MIME inference from bytes failed (sample len={len(base64_str[:32])}): {e}"
                )
        if not mime:
            # Judge default type by class name
            class_name = self.__class__.__name__.lower()
            if "image" in class_name:
                mime = "image/jpeg"  # Default image type
            elif "video" in class_name:
                mime = "video/mp4"  # Default video type
            elif "record" in class_name:
                mime = "audio/mpeg"  # Default audio type
            else:
                mime = "application/octet-stream"

        # Build Data URL
        data_url = f"data:{mime};base64,{base64_str}"

        return data_url

    def del_cache(self):
        if not self._temp_path:
            return
        try:
            os.remove(self._temp_path)
            self._temp_path = None
        except Exception as e:
            logger.warning(
                f"Failed to delete temp {self.__class__.__name__.lower()} {self._temp_path}: {e}"
            )


class Image(BaseMediaElement):
    type = ElementType.Image

    def __init__(
        self,
        image: str,
        mime: str | None = None,
        name: str | None = None,
        caption: str | None = None,
    ) -> None:
        """
        :param image: image data in "url", "path", "base64", "data_url"
        """
        super().__init__(file=image, name=name, mime=mime)
        self.image: str = self.file
        self.caption: str | None = caption
        self.md5: str | None = None
        self.image_type: Literal["url", "path", "base64", "data_url", "unknown"] = (
            self.file_type
        )
        # mime is left unresolved when unknown so that to_path() can record the
        # server Content-Type and to_base64()/to_data_url() can sniff magic bytes;
        # to_data_url() falls back to image/jpeg for images at the point of use.

    async def hash_image(self) -> str:
        if self.md5:
            return self.md5
        if self.image and self.image_type == "base64":
            md5 = await self._hash_image_from_base64()
            self.md5 = md5
            return md5
        if self.image and self.image_type == "url":
            return await self._hash_image_from_url()
        if self.image and self.image_type == "path" and os.path.exists(self.image):
            md5 = await asyncio.to_thread(_file_md5, self.image)
            self.md5 = md5
            return md5
        raise ValueError("No image data available to hash")

    async def _hash_image_from_url(self) -> str:
        image_data = await get_file_content(self.image)
        h = hashlib.new("md5")
        h.update(image_data)
        md5 = h.hexdigest()
        self.md5 = md5
        return md5

    async def _hash_image_from_base64(self) -> str:
        if not self.image:
            raise ValueError("No base64 data for image")
        b64_str = self.image
        b64_str = b64_str.removeprefix("base64://")
        if "," in b64_str:
            b64_str = b64_str.split(",")[1]
        self.image = b64_str
        image_bytes = base64.b64decode(b64_str)
        h = hashlib.new("md5")
        h.update(image_bytes)
        md5 = h.hexdigest()
        self.md5 = md5
        return md5

    @property
    def repr(self) -> str:
        return "[Image]"


class Sticker(BaseMediaElement):
    type = ElementType.Sticker

    def __init__(
        self,
        sticker_id: str | int | None = None,
        sticker: str | None = None,
        mime: str | None = None,
        caption: str | None = None,
    ) -> None:
        super().__init__(file=sticker, mime=mime)
        self.sticker_id = str(sticker_id) if sticker_id is not None else None
        self.md5: str | None = None
        self.caption: str = caption

    async def hash_image(self) -> str:
        if self.md5:
            return self.md5
        if self.file and self.file_type == "base64":
            md5 = await self._hash_image_from_base64()
            self.md5 = md5
            return md5
        if self.file and self.file_type == "url":
            return await self._hash_image_from_url()
        if self.file and self.file_type == "path" and os.path.exists(self.file):
            md5 = await asyncio.to_thread(_file_md5, self.file)
            self.md5 = md5
            return md5
        raise ValueError("No image data available to hash")

    async def _hash_image_from_url(self) -> str:
        image_data = await get_file_content(self.file)
        h = hashlib.new("md5")
        h.update(image_data)
        md5 = h.hexdigest()
        self.md5 = md5
        return md5

    async def _hash_image_from_base64(self) -> str:
        if not self.file:
            raise ValueError("No base64 data for image")
        b64_str = self.file
        b64_str = b64_str.removeprefix("base64://")
        if "," in b64_str:
            b64_str = b64_str.split(",")[1]
        self.file = b64_str
        image_bytes = base64.b64decode(b64_str)
        h = hashlib.new("md5")
        h.update(image_bytes)
        md5 = h.hexdigest()
        self.md5 = md5
        return md5

    @property
    def sticker(self) -> str:
        return self.file

    @property
    def sticker_type(self):
        return self.file_type

    @property
    def repr(self) -> str:
        if not self.sticker_id:
            return "[Sticker]"
        return f"[Sticker {self.sticker_id}]"


class Record(BaseMediaElement):
    type = ElementType.Record

    def __init__(
        self,
        record: str | None,
        mime: str | None = None,
        name: str | None = None,
        transcript: str | None = None,
    ) -> None:
        super().__init__(file=record, name=name, mime=mime)
        self.transcript: str | None = transcript

    @property
    def record(self) -> str:
        return self.file

    @property
    def record_type(self):
        return self.file_type

    @property
    def repr(self) -> str:
        return "[Record]"


class Notice(BaseMessageElement):
    type = ElementType.Notice

    def __init__(self, text: str) -> None:
        self.text = text

    @property
    def repr(self) -> str:
        return f"[Notice {self.text}]"


class Poke(BaseMessageElement):
    type = ElementType.Poke

    def __init__(self, pid: str | int) -> None:
        self.pid = str(pid)

    @property
    def repr(self) -> str:
        return f"[Poke {self.pid}]"


class Json(BaseMessageElement):
    type = ElementType.Json

    def __init__(self, data: dict) -> None:
        if not isinstance(data, dict):
            raise TypeError(f"Json expects a dict, got {type(data).__name__}")
        self.data = data

    @property
    def repr(self) -> str:
        try:
            return json.dumps(self.data, ensure_ascii=False)
        except (TypeError, ValueError):
            return json.dumps(str(self.data), ensure_ascii=False)


class File(BaseMediaElement):
    """File object, could be url, local or base64"""

    type = ElementType.File

    def __init__(
        self,
        file: str,
        name: str | None = None,
        size: str | None = None,
        mime: str | None = None,
    ) -> None:
        super().__init__(file=file, name=name, size=size, mime=mime)
        self.description: str | None = ""

    @property
    def repr(self) -> str:
        if self.name:
            return f"[File {self.name}]"
        return "[File]"


class Video(BaseMediaElement):
    """Video object, could be url, local or base64"""

    type = ElementType.Video

    def __init__(
        self,
        file: str,
        name: str | None = None,
        size: str | None = None,
        mime: str | None = None,
    ) -> None:
        super().__init__(file=file, name=name, size=size, mime=mime)

    @property
    def repr(self) -> str:
        if self.name:
            return f"[Video {self.name}]"
        return "[Video]"
