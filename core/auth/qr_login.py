from dataclasses import dataclass

from .base import BaseLoginHandler, LoginStartResult


@dataclass(frozen=True)
class QRCodeLoginStartResult(LoginStartResult):
    qr_content: str

    def __post_init__(self) -> None:
        if not self.qr_content:
            raise ValueError("QR-code login did not return QR content")


class QRCodeLoginHandler(BaseLoginHandler[QRCodeLoginStartResult]):
    """Handle a QR-code login without creating an adapter instance."""
