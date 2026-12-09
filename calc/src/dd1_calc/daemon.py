"""Long-lived JSON-Lines daemon worker with strict fd 1 isolation and hot-reload cache."""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from typing import Any, TextIO

from dd1_calc.econ_models import WhatIfConflictError
from dd1_calc.engine import run_calculation
from dd1_calc.gamedata import GameData, load_gamedata
from dd1_calc.models import SCHEMA_VERSION, CalcRequest

_LOGGER = logging.getLogger("dd1_calc.daemon")


def _stat_cache_key(path_str: str) -> tuple[str, int, int, int] | None:
    clean = (path_str or "").strip()
    if not clean:
        return None
    abs_path = os.path.normcase(os.path.abspath(clean))
    try:
        st = os.stat(abs_path)
    except OSError:
        return None
    return (abs_path, st.st_mtime_ns, st.st_size, st.st_ino)


class _GamedataCache:
    """Read-only GameData cache keyed by `(normalized_path, mtime_ns, size, ino)`."""

    def __init__(self, initial_path: str = "") -> None:
        self._key: tuple[str, int, int, int] | None = None
        self._gamedata: GameData | None = None
        self._warnings: tuple[str, ...] = ()
        clean_init = (initial_path or "").strip()
        self._initial_path: str = os.path.normcase(os.path.abspath(clean_init)) if clean_init else ""

    def _clear(self) -> None:
        self._key = None
        self._gamedata = None
        self._warnings = ()

    def _resolve_request_path(self, path_str: str) -> str:
        clean = (path_str or "").strip()
        if not clean:
            return self._initial_path
        if _stat_cache_key(clean) is not None or os.path.isabs(clean) or not self._initial_path:
            return clean
        if os.path.basename(clean).lower() == os.path.basename(self._initial_path).lower():
            return self._initial_path
        return clean

    def get_or_load(self, path_str: str) -> tuple[GameData, list[str]]:
        resolved = self._resolve_request_path(path_str)
        key = _stat_cache_key(resolved)
        if key is not None and key == self._key and self._gamedata is not None:
            return self._gamedata, list(self._warnings)
        gd, warns = load_gamedata(resolved)
        key_after = _stat_cache_key(resolved)
        loaded_ok = key is not None and key_after == key and not warns and bool(gd.heroes)
        if loaded_ok:
            self._key = key
            self._gamedata = gd
            self._warnings = tuple(warns)
            _LOGGER.info(
                "已加载静态真值库（fp=%s, size=%d, path=%s）",
                gd.game_fingerprint or "none",
                key[2],
                path_str,
            )
        else:
            self._clear()
            _LOGGER.warning(
                "静态真值库加载未通过健康检查或文件在读取期间已变更，已跳过写入缓存（path=%s, heroes=%d, warnings=%s）",
                path_str,
                len(gd.heroes),
                warns,
            )
        return gd, warns


def _isolate_protocol_stdout() -> TextIO:
    """Duplicate fd 1 for exclusive JSON-Lines frames and redirect fd 1 -> fd 2 (stderr)."""
    sys.stdout.flush()
    sys.stderr.flush()
    proto_fd = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    return os.fdopen(proto_fd, "w", encoding="utf-8", buffering=1, newline="\n")


def _send_frame(proto_out: TextIO, payload: dict[str, Any]) -> None:
    line = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    proto_out.write(line)
    proto_out.write("\n")
    proto_out.flush()


def _elapsed_ms(start_counter: float) -> int:
    return max(0, int(round((time.perf_counter() - start_counter) * 1000.0)))


def _handle_calc_frame(
    req_id: str,
    frame: dict[str, Any],
    cache: _GamedataCache,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    try:
        raw_req = frame.get("request")
        if not isinstance(raw_req, dict):
            raise ValueError("calc 请求缺少有效的 request 对象")
        request = CalcRequest.model_validate(raw_req)
        if request.constraints is not None:
            request.constraints.validate_static()
        gd, gd_warns = cache.get_or_load(request.gamedata_path)
        response = run_calculation(request, gamedata=gd, gamedata_warnings=gd_warns)
        return {
            "id": req_id,
            "ok": True,
            "elapsed_ms": _elapsed_ms(t0),
            "response": response.model_dump(mode="json"),
        }
    except (WhatIfConflictError, ValueError) as exc:
        _LOGGER.warning("calc 请求 %s 业务冲突：%s", req_id, exc)
        return {
            "id": req_id,
            "ok": False,
            "error_kind": "conflict",
            "error": str(exc),
            "elapsed_ms": _elapsed_ms(t0),
        }
    except Exception as exc:  # noqa: BLE001
        _LOGGER.exception("calc 请求 %s 内部异常：%s", req_id, exc)
        return {
            "id": req_id,
            "ok": False,
            "error_kind": "internal",
            "error": f"{type(exc).__name__}: {exc}",
            "elapsed_ms": _elapsed_ms(t0),
        }


def _dispatch_line(line: str, cache: _GamedataCache) -> tuple[dict[str, Any], bool]:
    try:
        frame = json.loads(line)
    except json.JSONDecodeError as exc:
        return {
            "id": "",
            "ok": False,
            "error_kind": "internal",
            "error": f"无效的 JSON 请求帧：{exc}",
            "elapsed_ms": 0,
        }, False
    if not isinstance(frame, dict):
        return {
            "id": "",
            "ok": False,
            "error_kind": "internal",
            "error": "请求帧必须是 JSON 对象",
            "elapsed_ms": 0,
        }, False

    req_id = str(frame.get("id", ""))
    op = str(frame.get("op", "")).strip()
    if op == "shutdown":
        return {"id": req_id, "ok": True}, True
    if op == "calc":
        return _handle_calc_frame(req_id, frame, cache), False
    return {
        "id": req_id,
        "ok": False,
        "error_kind": "internal",
        "error": f"不支持的操作类型：{op}",
        "elapsed_ms": 0,
    }, False


def run_daemon(initial_gamedata_path: str = "") -> int:
    """Run JSON-Lines daemon loop until explicit shutdown or stdin EOF."""
    proto_out = _isolate_protocol_stdout()
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.INFO,
        format="[dd1_calc] %(levelname)s %(message)s",
        force=True,
    )
    try:
        cache = _GamedataCache(initial_gamedata_path)
        t_boot = time.perf_counter()
        fingerprint = ""
        if initial_gamedata_path.strip():
            gd, preload_warns = cache.get_or_load(initial_gamedata_path)
            if preload_warns:
                _LOGGER.warning("启动预加载静态真值库产生告警：%s", "；".join(preload_warns))
            fingerprint = gd.game_fingerprint

        _send_frame(
            proto_out,
            {
                "type": "ready",
                "schema_version": SCHEMA_VERSION,
                "game_fingerprint": fingerprint,
                "pid": os.getpid(),
                "load_ms": _elapsed_ms(t_boot),
            },
        )

        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            reply, should_exit = _dispatch_line(line, cache)
            _send_frame(proto_out, reply)
            if should_exit:
                return 0
        return 0
    finally:
        proto_out.close()
