"""Record and replay model calls.

Free-tier quotas are small, so no identical call should ever be paid for twice. Recordings
also make tests, CI and the judging demo run without any network access.
"""

from __future__ import annotations

import json
from enum import StrEnum
from pathlib import Path

from proviso.core.errors import CassetteMiss
from proviso.llm.types import ChatRequest, ChatResponse


class CassetteMode(StrEnum):
    OFF = "off"
    AUTO = "auto"
    REPLAY = "replay"
    RECORD = "record"


class CassetteStore:
    def __init__(self, root: Path, mode: CassetteMode = CassetteMode.AUTO) -> None:
        self._root = root
        self._mode = mode

    @property
    def mode(self) -> CassetteMode:
        return self._mode

    def path_for(self, request: ChatRequest) -> Path:
        key = request.cache_key()
        return self._root / key[:2] / f"{key}.json"

    def find(self, request: ChatRequest) -> ChatResponse | None:
        """The recorded response if there is one and this mode replays; never raises."""
        if self._mode in (CassetteMode.OFF, CassetteMode.RECORD):
            return None
        path = self.path_for(request)
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        recorded = ChatResponse.model_validate(data["response"])
        return recorded.model_copy(update={"replayed": True})

    def lookup(self, request: ChatRequest) -> ChatResponse | None:
        """The recorded response, ``None`` if we should call the model, or ``CassetteMiss``."""
        if self._mode in (CassetteMode.OFF, CassetteMode.RECORD):
            return None
        path = self.path_for(request)
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            recorded = ChatResponse.model_validate(data["response"])
            return recorded.model_copy(update={"replayed": True})
        if self._mode is CassetteMode.REPLAY:
            raise CassetteMiss(f"no recording {path.stem[:12]} for model {request.model}")
        return None

    def save(self, request: ChatRequest, response: ChatResponse) -> None:
        if self._mode in (CassetteMode.OFF, CassetteMode.REPLAY):
            return
        path = self.path_for(request)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "request": request.model_dump(mode="json"),
            "response": response.model_dump(mode="json"),
        }
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
