"""서버와 터널이 떠 있기만 하고 응답하지 않는 상태를 찾아 다시 시작하는 점검"""
from __future__ import annotations

import fcntl
import socket
import time

from . import client as pn
from . import launchd
from .paths import home, read_json, write_json

RESTART_GAP = 300  # 같은 서비스를 거듭 다시 시작하지 않는 간격, 초
INTERNET = (("1.1.1.1", 443), ("8.8.8.8", 443))


def reach(config: dict, timeout: float, tries: int = 2) -> dict:
    """주소 하나의 /v1/health 를 확인한 구간 결과"""
    started, reason = time.monotonic(), ""
    for attempt in range(tries):
        if attempt:
            time.sleep(1)
        try:
            status, value = pn.Client(config).request("GET", "/v1/health", timeout=timeout)
            if status == 200 and value.get("status") == "ok":
                return {"ok": True, "ms": round((time.monotonic() - started) * 1000), "reason": None}
            reason = "http_%s" % status if status != 200 else str(value.get("status"))
        except (OSError, ValueError) as exc:
            reason = type(exc).__name__
    return {"ok": False, "ms": round((time.monotonic() - started) * 1000), "reason": reason}


def online() -> bool:
    """맥 자체의 인터넷 연결. 끊겨 있으면 터널을 다시 시작해도 소용없음"""
    for address in INTERNET:
        try:
            socket.create_connection(address, timeout=3).close()
            return True
        except OSError:
            continue
    return False


def _restart(label: str) -> str:
    """다시 시작한 결과. stopped 는 사용자가 stop 으로 끈 상태라 켜지 않음"""
    if launchd.disabled(label):
        return "stopped"
    path = home() / "watch.json"
    seen = read_json(path, {}) or {}
    if time.time() - seen.get(label, 0) < RESTART_GAP:
        return "too_soon"
    write_json(path, dict(seen, **{label: time.time()}))
    if launchd.status(label)["loaded"]:
        return "restarted" if launchd.kickstart(label) else "failed"
    if not launchd.plist_path(label).exists():
        return "missing"
    return "restarted" if launchd.load(label)[0] else "failed"


def _segment(name: str, label: str, probe, heal: bool, wait: float) -> dict:
    row = {"name": name, **probe()}
    if row["ok"] or not heal:
        return row
    row["healed"] = _restart(label)
    if row["healed"] != "restarted":
        return row
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        time.sleep(1)
        again = probe()
        if again["ok"]:
            return dict(row, ok=True, ms=again["ms"])
    return row


def check(local: dict, remote: dict, heal: bool = False) -> dict:
    """구간별 결과. 앞 구간이 막히면 뒤 구간은 재지 않아 원인이 하나로 보임"""
    home().mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(home() / "watch.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        rows = [_segment("server", launchd.SERVER_LABEL, lambda: reach(local, 4), heal, 20)]
        if remote and rows[0]["ok"]:
            row = {"name": "tunnel", **reach(remote, 10)}
            if not row["ok"] and not online():
                row["reason"] = "mac_offline"
            elif not row["ok"]:
                row = _segment("tunnel", launchd.TUNNEL_LABEL, lambda: reach(remote, 10, 1), heal, 40)
            rows.append(row)
    return {"ok": all(r["ok"] for r in rows), "at": round(time.time(), 1), "segments": rows}
