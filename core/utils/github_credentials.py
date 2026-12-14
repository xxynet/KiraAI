"""Authenticated, local encryption for WebUI GitHub credentials."""

import json
import os
import secrets
import tempfile
from pathlib import Path

from Crypto.Cipher import AES

from core.utils.path_utils import get_data_path


class GitHubCredentials:
    """Store ciphertext separately from a randomly generated local master key."""

    MAGIC = b"KiraAI-GitHub\x00"

    def __init__(self, directory: Path | None = None):
        self.directory = (
            directory if directory is not None else get_data_path() / "github"
        )

    @property
    def path(self) -> Path:
        return self.directory / "github.key"

    @property
    def master_path(self) -> Path:
        return self.directory / ".github_master.key"

    def _key(self, *, create: bool = False) -> bytes:
        path = self.master_path
        if create and not path.exists():
            self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            if self.path.exists():
                raise FileNotFoundError(
                    "GitHub credential master key is missing; existing encrypted credentials were preserved"
                )
            try:
                descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass
            else:
                try:
                    with os.fdopen(descriptor, "wb") as stream:
                        stream.write(secrets.token_bytes(32))
                        stream.flush()
                        os.fsync(stream.fileno())
                except BaseException:
                    path.unlink(missing_ok=True)
                    raise
        key = path.read_bytes()
        if len(key) != 32:
            raise ValueError("Invalid GitHub credential master key")
        return key

    def save(self, payload: dict):
        cipher = AES.new(
            self._key(create=True), AES.MODE_GCM, nonce=secrets.token_bytes(12)
        )
        cipher.update(self.MAGIC)
        encrypted, tag = cipher.encrypt_and_digest(json.dumps(payload).encode())
        descriptor, temporary = tempfile.mkstemp(dir=self.directory, suffix=".tmp")
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(self.MAGIC + cipher.nonce + tag + encrypted)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, 0o600)
            os.replace(temporary, self.path)
        finally:
            Path(temporary).unlink(missing_ok=True)

    def load(self) -> dict | None:
        try:
            blob = self.path.read_bytes()
        except FileNotFoundError:
            return None
        offset = len(self.MAGIC)
        if not blob.startswith(self.MAGIC) or len(blob) <= offset + 28:
            raise ValueError("Invalid GitHub credential file")
        cipher = AES.new(self._key(), AES.MODE_GCM, nonce=blob[offset : offset + 12])
        cipher.update(self.MAGIC)
        result = json.loads(
            cipher.decrypt_and_verify(
                blob[offset + 28 :], blob[offset + 12 : offset + 28]
            )
        )
        if not isinstance(result, dict):
            raise ValueError("Invalid GitHub credential payload")
        return result

    def delete(self):
        self.path.unlink(missing_ok=True)

    def reset(self):
        """Explicitly discard local authorization and its encryption key."""
        self.delete()
        self.master_path.unlink(missing_ok=True)
