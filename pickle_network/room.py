from __future__ import annotations

import hashlib
import threading
import time

from .jobs import ApiError

KEEP_SECONDS = 86400
MAX_TEXT = 40000
MAX_REPLY = 20000
MAX_PENDING = 50
LISTEN_SECONDS = 90


class Room:
    """소유자 앱이 남긴 질문을 이름이 같은 기기만 읽고 답하는 방. 서버를 다시 켜면 비워짐"""

    def __init__(self):
        self.asks = {}
        self.changed = threading.Condition()
        self.polled = {}

    def ask(self, agent: str, text: str, key: str) -> dict:
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
            raise ApiError("invalid_text", "text는 %d자 이내 문자열입니다" % MAX_TEXT)
        if not isinstance(key, str) or not 1 <= len(key) <= 200:
            raise ApiError("invalid_key", "key 문자열이 필요합니다")
        ask_id = hashlib.sha256(("%s\n%s" % (agent, key)).encode("utf-8")).hexdigest()[:32]
        with self.changed:
            self._prune()
            if ask_id not in self.asks:
                if sum(1 for a in self.asks.values() if a["agent"] == agent and a["state"] != "answered") >= MAX_PENDING:
                    raise ApiError("queue_full", "아직 답하지 않은 질문이 많습니다", 429)
                self.asks[ask_id] = {"id": ask_id, "agent": agent, "text": text, "state": "waiting",
                                     "created": time.time(), "read": None, "answered": None, "reply": None}
                self.changed.notify_all()
            return dict(self.asks[ask_id])

    def get(self, ask_id: str, wait: float = 0) -> dict:
        def done():
            row = self.asks.get(ask_id)
            return row is None or row["state"] == "answered"

        with self.changed:
            self.changed.wait_for(done, timeout=wait)
            row = self.asks.get(ask_id)
            if row is None:
                raise ApiError("not_found", "없는 질문입니다", 404)
            return dict(row)

    def next(self, agent: str, wait: float = 0) -> list:
        def pending():
            return [a for a in self.asks.values() if a["agent"] == agent and a["state"] != "answered"]

        with self.changed:
            self.polled[agent] = time.time() + wait
            self.changed.wait_for(lambda: bool(pending()), timeout=wait)
            self.polled[agent] = time.time()
            rows = sorted(pending(), key=lambda a: a["created"])
            for row in rows:
                row["state"], row["read"] = "read", row["read"] or time.time()
            return [{"id": a["id"], "text": a["text"], "created": a["created"]} for a in rows]

    def listening(self, agent: str) -> bool:
        """지금 질문을 기다리는 중이거나 방금 읽어 갔는지"""
        return time.time() - self.polled.get(agent, 0) < LISTEN_SECONDS

    def reply(self, agent: str, ask_id: str, text: str) -> dict:
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_REPLY:
            raise ApiError("invalid_text", "text는 %d자 이내 문자열입니다" % MAX_REPLY)
        with self.changed:
            row = self.asks.get(str(ask_id))
            if row is None or row["agent"] != agent:
                raise ApiError("not_found", "없는 질문입니다", 404)
            if row["state"] == "answered":
                raise ApiError("already_answered", "이미 답한 질문입니다", 409)
            row.update(state="answered", answered=time.time(), reply=text.strip())
            self.changed.notify_all()
            return {"id": ask_id, "state": "answered"}

    def _prune(self) -> None:
        limit = time.time() - KEEP_SECONDS
        for ask_id in [k for k, a in self.asks.items() if a["created"] < limit]:
            del self.asks[ask_id]
