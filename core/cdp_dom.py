"""发送抖音私信时使用原生 Chrome DevTools Protocol DOM 操作。"""
from __future__ import annotations

import json
import time
import urllib.request
import websocket


class _Cdp:
    def __init__(self, ws_url: str):
        self.ws = websocket.create_connection(
            ws_url, timeout=3, origin="http://127.0.0.1:9222"
        )
        self._id = 0

    def call(self, method: str, params=None, timeout=8):
        self._id += 1
        current = self._id
        self.ws.send(json.dumps({"id": current, "method": method, "params": params or {}}))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                message = json.loads(self.ws.recv())
            except websocket.WebSocketTimeoutException:
                continue
            if message.get("id") == current:
                if "error" in message:
                    raise RuntimeError(f"CDP {method} failed: {message['error']}")
                return message.get("result") or {}
        raise TimeoutError(f"CDP {method} timed out")

    def evaluate(self, expression):
        result = self.call(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": False},
        )
        payload = result.get("result") or {}
        if payload.get("exceptionDetails"):
            raise RuntimeError(f"JS evaluate failed: {payload['exceptionDetails']}")
        return (payload.get("result") or {}).get("value")


def send_messages(message: str, targets: list[str], *, port: int = 9222) -> int:
    """在已加载的创作者中心页面中逐个发送并确认消息气泡。"""
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=5) as response:
        pages = json.load(response)
    page = next(item for item in pages if item.get("type") == "page")
    cdp = _Cdp(page["webSocketDebuggerUrl"])
    message_json = json.dumps(message, ensure_ascii=False)
    sent = 0
    for target in targets:
        target_json = json.dumps(target, ensure_ascii=False)
        baseline = cdp.evaluate(
            f"[...document.querySelectorAll('div,span,p')].filter(e => e.textContent.trim() === {message_json}).length"
        ) or 0
        clicked = 0
        for _ in range(60):
            clicked = cdp.evaluate(
                "(() => { const nodes = [...document.querySelectorAll('*')].filter(" 
                f"e => e.children.length === 0 && e.textContent.trim() === {target_json}); "
                "if (!nodes.length) return 0; nodes[0].click(); return nodes.length; })()"
            ) or 0
            if clicked:
                break
            time.sleep(1)
        if not clicked:
            debug_count = cdp.evaluate(
                f"[...document.querySelectorAll('*')].filter(e => e.textContent.trim() === {target_json}).length"
            )
            raise RuntimeError(f"找不到目标好友: {target} (debug_count={debug_count}, url={page.get('url')})")
        editor_count = 0
        for _ in range(12):
            time.sleep(1)
            editor_count = cdp.evaluate(
                "document.querySelectorAll('[contenteditable=\"true\"]').length"
            ) or 0
            if editor_count:
                break
        if not editor_count:
            raise RuntimeError(f"目标 {target} 未出现私信编辑器")
        cdp.evaluate(
            "(() => { const e=document.querySelector('[contenteditable=\"true\"]'); "
            + "e.focus(); document.execCommand('insertText',false,"
            + message_json
            + "); return true; })()"
        )
        for event_type in ("keyDown", "keyUp"):
            cdp.call(
                "Input.dispatchKeyEvent",
                {
                    "type": event_type,
                    "key": "Enter",
                    "code": "Enter",
                    "windowsVirtualKeyCode": 13,
                    "nativeVirtualKeyCode": 13,
                },
            )
        confirmed = False
        for _ in range(10):
            time.sleep(1)
            count = cdp.evaluate(
                f"[...document.querySelectorAll('div,span,p')].filter(e => e.textContent.trim() === {message_json}).length"
            ) or 0
            if count > baseline:
                confirmed = True
                break
        if not confirmed:
            raise RuntimeError(f"目标 {target} 未出现发送后的消息气泡")
        sent += 1
    return sent
