"""Contract for a plugin-provided launcher panel."""

from pathlib import Path
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from familiar.config import AppConfig


class PanelError(Exception):
    """An action error whose message is safe to return to the launcher."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


class GuiPanel(Protocol):
    """A launcher view. Panels may also implement an optional async close() hook."""

    name: str
    title: str
    api_version: str

    def __init__(self, config: "AppConfig") -> None: ...

    async def handle(self, action: str, payload: dict) -> dict: ...

    def static_dir(self) -> Path: ...
