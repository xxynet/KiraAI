"""Shared WebChat upload validation and archived media responses."""

import asyncio
import base64
import mimetypes
import os
import re
import shutil
import tempfile
from pathlib import Path, PureWindowsPath

from fastapi import HTTPException, UploadFile
from fastapi.responses import FileResponse

from core.chat.message_elements import (
    File,
    Image,
    _infer_mime_from_bytes,
    _move_no_clobber,
)
from core.utils.media_refs import _validate_image
from core.utils.path_utils import is_within_directory

MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024
MAX_ATTACHMENTS = 10


async def save_attachment_in_workspace(
    attachment, archived_path: Path, workspace: Path, agent_id: str
):
    """Publish a working copy using the existing media filename collision rules."""

    def save():
        if workspace.resolve() != workspace.absolute():
            raise ValueError("Attachment workspace is redirected")
        directory = workspace / "attachments" / agent_id
        if not is_within_directory(workspace, directory):
            raise ValueError("Attachment directory points outside the workspace")
        directory.mkdir(parents=True, exist_ok=True)
        name = PureWindowsPath(attachment.name or archived_path.name).name
        if not Path(name).suffix and attachment.mime:
            name += mimetypes.guess_extension(attachment.mime) or ""
        target = directory / name
        if not is_within_directory(directory, target):
            raise ValueError("Attachment path points outside its directory")
        descriptor, temporary = tempfile.mkstemp(dir=directory, suffix=".upload")
        try:
            with (
                os.fdopen(descriptor, "wb") as output,
                archived_path.open("rb") as source,
            ):
                shutil.copyfileobj(source, output)
            saved = _move_no_clobber(temporary, str(target))
            if saved is None:
                raise OSError(f"Unable to save attachment in workspace: {target}")
            return Path(saved)
        finally:
            Path(temporary).unlink(missing_ok=True)

    return await asyncio.to_thread(save)


async def read_attachments(
    files: list[UploadFile], kinds: list[str], *, validate_images: bool = False
):
    if not 1 <= len(files) <= MAX_ATTACHMENTS or len(files) != len(kinds):
        raise HTTPException(400, detail="attachment_count")
    total = 0
    attachments = []
    for upload, kind in zip(files, kinds, strict=True):
        content = await upload.read(MAX_ATTACHMENT_BYTES - total + 1)
        total += len(content)
        if total > MAX_ATTACHMENT_BYTES:
            raise HTTPException(413, detail="attachments_too_large")
        name = PureWindowsPath(upload.filename or "attachment").name
        if (
            kind not in {"image", "file"}
            or not name
            or name in {".", ".."}
            or len(name) > 255
            or any(ord(char) < 32 for char in name)
        ):
            raise HTTPException(400, detail="invalid_attachment")

        def make_element(content, kind, name):
            mime = (
                _infer_mime_from_bytes(content)
                if kind == "image"
                else "application/octet-stream"
            )
            if not mime:
                raise ValueError("invalid_image")
            if kind == "image" and validate_images:
                try:
                    _validate_image(content)
                except ValueError as exc:
                    raise ValueError("invalid_image") from exc
            encoded = base64.b64encode(content).decode("ascii")
            element = (Image if kind == "image" else File)(
                f"data:{mime};base64,{encoded}", name=name, mime=mime
            )
            element.size = len(content)
            return element

        attachments.append(await asyncio.to_thread(make_element, content, kind, name))
    return attachments


async def archived_media_response(element: dict, root, target):
    def resolve():
        resolved = target.resolve()
        if not is_within_directory(root, resolved) or not resolved.is_file():
            raise HTTPException(404, detail="Media not found")
        with resolved.open("rb") as source:
            mime = _infer_mime_from_bytes(source.read(16))
        return resolved, mime

    try:
        target, mime = await asyncio.to_thread(resolve)
    except (OSError, ValueError) as exc:
        raise HTTPException(404, detail="Media not found") from exc
    name = PureWindowsPath(element.get("name") or target.name).name
    mime = mime or mimetypes.guess_type(name)[0] or "application/octet-stream"
    if not re.fullmatch(r"(?:image|audio|video)/[a-zA-Z0-9.+-]+", mime):
        mime = "application/octet-stream"
    return FileResponse(
        target,
        media_type=mime,
        filename=name,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )
