#!/usr/bin/env python3
"""Resolve phone exit IPs from WPS and control 192.168.8.3 OpenClash manual exit."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOC_URL = "https://www.kdocs.cn/l/clamq7avCGB4"
PHONE_SHEET_ID = 12
IPV4_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")
IPV4_FIND_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")
RULE_IP_RE = re.compile(r"SRC-IP-CIDR,[^,]+,\s*([0-9.]+)")

_PHONE_CACHE = {"key": None, "at": 0.0, "rows": {}}
_PHONE_CACHE_LOCK = threading.Lock()
_SWITCH_LOCK = threading.Lock()


class RouterError(Exception):
    pass


class RouterInputError(RouterError):
    pass


class RouterConnectError(RouterError):
    pass


def attr_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        for key in ("text", "name", "value"):
            item = value.get(key)
            if item is not None and not isinstance(item, (dict, list)):
                return str(item).strip()
        return ""
    if isinstance(value, list):
        parts = [attr_text(item) for item in value]
        return ",".join(part for part in parts if part).strip()
    return str(value).strip()


def normalize_phone_id(value) -> str:
    return attr_text(value).upper()


def valid_ipv4(value) -> bool:
    text = str(value or "").strip()
    if not IPV4_RE.fullmatch(text):
        return False
    try:
        ipaddress.IPv4Address(text)
        return True
    except ValueError:
        return False


def extract_exit_ip_candidates(new_ip_value, rule_value="") -> set[str]:
    found = set()
    for match in IPV4_FIND_RE.findall(attr_text(new_ip_value)):
        if valid_ipv4(match):
            found.add(match)
    if found:
        return found
    for match in RULE_IP_RE.findall(attr_text(rule_value)):
        if valid_ipv4(match):
            found.add(match)
    return found


def resolve_cli(config: dict) -> str:
    configured = str(config.get("kdocs_cli") or "").strip()
    if configured:
        return configured
    env_cli = os.environ.get("KDOCS_CLI")
    if env_cli:
        return env_cli
    bundled = ROOT / "bin" / "kdocs-cli"
    if bundled.exists():
        return str(bundled)
    return "kdocs-cli"


def _json_from_stdout(stdout: str) -> dict:
    index = stdout.find("{")
    if index < 0:
        raise RouterConnectError("WPS CLI 输出异常")
    try:
        data = json.loads(stdout[index:])
    except json.JSONDecodeError as exc:
        raise RouterConnectError("WPS CLI 输出无法解析") from exc
    if not isinstance(data, dict):
        raise RouterConnectError("WPS CLI 返回结构异常")
    return data


def fetch_phone_rows(config: dict) -> list[dict]:
    cli = resolve_cli(config)
    env = os.environ.copy()
    if not env.get("HOME"):
        env["HOME"] = str(Path.home())
    records: list[dict] = []
    offset = ""
    for _ in range(30):
        payload = {
            "url": str(config.get("wps_url") or DOC_URL),
            "sheet_id": int(config.get("wps_phone_sheet_id") or PHONE_SHEET_ID),
            "fields": ["手机编号", "新 ip 表", "openclash 规则"],
            "page_size": 1000,
            "text_value": "text",
        }
        if offset:
            payload["offset"] = offset
        try:
            proc = subprocess.run(
                [
                    cli,
                    "dbsheet",
                    "list-records",
                    "--args",
                    json.dumps(payload, ensure_ascii=False),
                ],
                capture_output=True,
                text=True,
                timeout=120,
                env=env,
            )
        except FileNotFoundError as exc:
            raise RouterConnectError("找不到 kdocs-cli，请检查 WPS 授权与配置") from exc
        except subprocess.TimeoutExpired as exc:
            raise RouterConnectError("WPS 查询超时") from exc
        if proc.returncode != 0:
            raise RouterConnectError("WPS 查询失败，请确认 kdocs-cli 已登录并可访问表格")
        data = _json_from_stdout(proc.stdout or "")
        detail = data.get("detail") or (data.get("data") or {}).get("detail") or {}
        batch = detail.get("records") or []
        records.extend(batch)
        offset = str(detail.get("offset") or "")
        if not offset or not batch:
            break
    return records


def load_phone_map(config: dict, force: bool = False) -> dict[str, list[dict]]:
    key = f"{resolve_cli(config)}|{config.get('wps_url') or DOC_URL}|{config.get('wps_phone_sheet_id') or PHONE_SHEET_ID}"
    ttl = max(0, int(config.get("router_wps_cache_seconds", 60)))
    now = time.time()
    with _PHONE_CACHE_LOCK:
        if (
            not force
            and _PHONE_CACHE["key"] == key
            and now - float(_PHONE_CACHE["at"] or 0) < ttl
        ):
            return _PHONE_CACHE["rows"]
    records = fetch_phone_rows(config)
    result: dict[str, list[dict]] = {}
    for record in records:
        fields = record.get("fields") or {}
        phone_id = normalize_phone_id(fields.get("手机编号"))
        if not phone_id:
            continue
        result.setdefault(phone_id, []).append(
            {
                "new_ip": attr_text(fields.get("新 ip 表")),
                "rule": attr_text(fields.get("openclash 规则")),
            }
        )
    with _PHONE_CACHE_LOCK:
        _PHONE_CACHE.update({"key": key, "at": now, "rows": result})
    return result


def clear_cache() -> None:
    with _PHONE_CACHE_LOCK:
        _PHONE_CACHE.update({"key": None, "at": 0.0, "rows": {}})


def is_enabled(config: dict) -> bool:
    return bool(config.get("router_control_enabled", False))


def resolve_target_ip(phone_id, config: dict, force: bool = False) -> str:
    normalized = normalize_phone_id(phone_id)
    if not normalized:
        raise RouterInputError("请输入手机编号")
    phone_map = load_phone_map(config, force=force)
    rows = phone_map.get(normalized) or []
    if not rows:
        raise RouterInputError(f"WPS 中未找到手机编号 {normalized}")
    candidates: set[str] = set()
    for row in rows:
        ips = extract_exit_ip_candidates(row.get("new_ip"), row.get("rule"))
        if not ips:
            raise RouterInputError(f"手机编号 {normalized} 在 WPS 中没有有效出口 IP")
        candidates |= ips
    if len(candidates) > 1:
        raise RouterInputError(
            f"手机编号 {normalized} 在 WPS 中匹配到多个出口 IP，请先在表格中确认"
        )
    return next(iter(candidates))


class OpenClashRouter:
    """Read and switch only the manual exit group on the configured router."""

    def __init__(self, config: dict, ssh_runner=None, opener=None, sleep_fn=None):
        self.host = str(config.get("router_host") or "192.168.8.3").strip()
        self.user = str(config.get("router_ssh_user") or "root").strip()
        self.ssh_port = int(config.get("router_ssh_port") or 22)
        self.port = int(config.get("router_api_port") or 9090)
        self.group = str(config.get("router_manual_group") or "手动选择出口").strip()
        self.ssh_key = str(config.get("router_ssh_key") or "").strip()
        self.proxy_jump = str(config.get("router_ssh_proxy_jump") or "").strip()
        self.poll_timeout = float(config.get("router_poll_timeout") or 5.0)
        self.poll_interval = float(config.get("router_poll_interval") or 0.3)
        self._ssh_runner = ssh_runner or self._default_ssh
        self._opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._sleep = sleep_fn or time.sleep

    def _default_ssh(self, remote_command: str, timeout: int = 15) -> str:
        command = [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=8",
            "-o",
            "StrictHostKeyChecking=accept-new",
        ]
        if self.ssh_port != 22:
            command += ["-p", str(self.ssh_port)]
        if self.ssh_key:
            command += ["-i", os.path.expanduser(self.ssh_key), "-o", "IdentitiesOnly=yes"]
        if self.proxy_jump:
            command += ["-J", self.proxy_jump]
        command += [f"{self.user}@{self.host}", remote_command]
        try:
            proc = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
        except FileNotFoundError as exc:
            raise RouterConnectError("找不到 ssh 命令") from exc
        except subprocess.TimeoutExpired as exc:
            raise RouterConnectError("SSH 连接路由器超时") from exc
        if proc.returncode != 0:
            raise RouterConnectError("无法通过 SSH 读取 OpenClash 配置")
        return (proc.stdout or "").strip()

    def _get_secret(self) -> str:
        secret = self._ssh_runner("uci -q get openclash.config.dashboard_password")
        secret = str(secret or "").strip()
        if not secret:
            raise RouterConnectError("未获取到 OpenClash API secret")
        return secret

    def _group_path(self) -> str:
        return "/proxies/" + urllib.parse.quote(self.group, safe="")

    def _request(self, method: str, path: str, secret: str, body=None):
        headers = {"Authorization": f"Bearer {secret}"}
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            f"http://{self.host}:{self.port}{path}",
            data=data,
            headers=headers,
            method=method,
        )
        try:
            with self._opener.open(request, timeout=10) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            raise RouterConnectError(f"OpenClash API 返回 HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise RouterConnectError(
                "无法连接 OpenClash API（请检查路由器网络或 Tailscale 路由）"
            ) from exc
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None

    def _get_group(self) -> tuple[str, list[str], str]:
        secret = self._get_secret()
        data = self._request("GET", self._group_path(), secret) or {}
        if not isinstance(data, dict):
            raise RouterConnectError("OpenClash API 返回结构异常")
        current = str(data.get("now") or "")
        nodes = [str(item) for item in (data.get("all") or [])]
        if not nodes:
            raise RouterConnectError("未找到手动选择出口节点列表")
        return current, nodes, secret

    @staticmethod
    def _validate_target(target: str, nodes: list[str]) -> None:
        if not valid_ipv4(target):
            raise RouterInputError("目标出口 IP 格式无效")
        if target not in nodes:
            raise RouterInputError("目标 IP 不在当前手动选择出口节点中")

    def get_status(self) -> dict:
        current, nodes, _secret = self._get_group()
        return {
            "host": self.host,
            "group": self.group,
            "current": current,
            "node_count": len(nodes),
        }

    def preview(self, target_ip: str) -> dict:
        target = str(target_ip or "").strip()
        if not valid_ipv4(target):
            raise RouterInputError("目标出口 IP 格式无效")
        current, nodes, _secret = self._get_group()
        self._validate_target(target, nodes)
        return {
            "target": target,
            "previous": current,
            "current": current,
            "changed": current != target,
        }

    def set_manual_exit(self, target_ip: str) -> dict:
        target = str(target_ip or "").strip()
        if not valid_ipv4(target):
            raise RouterInputError("目标出口 IP 格式无效")
        with _SWITCH_LOCK:
            current, nodes, secret = self._get_group()
            self._validate_target(target, nodes)
            previous = current
            if previous == target:
                return {"previous": previous, "current": target, "changed": False}
            self._request("PUT", self._group_path(), secret, {"name": target})
            deadline = time.monotonic() + max(0.0, self.poll_timeout)
            while time.monotonic() < deadline:
                self._sleep(self.poll_interval)
                data = self._request("GET", self._group_path(), secret) or {}
                current = str(data.get("now") or "") if isinstance(data, dict) else ""
                if current == target:
                    return {"previous": previous, "current": current, "changed": True}
            raise RouterConnectError("已发送切换请求，但路由器当前出口尚未确认生效")
