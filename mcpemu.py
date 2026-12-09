#!/usr/bin/env python3
"""Хелпер для MCP-сервера emu80 (127.0.0.1:19781).

Использование:
  python3 mcpemu.py sys_info
  python3 mcpemu.py mem_read 6000 256
  python3 mcpemu.py kbd_text 'PRINT 6*7'
  python3 mcpemu.py kbd_send enter
  python3 mcpemu.py text_screen
  python3 mcpemu.py screen out.png
  python3 mcpemu.py run '10 A$="HI"' 'RUN'   # набрать строки + Enter
"""
import base64
import json
import sys
import time
import urllib.request

URL = "http://127.0.0.1:19781/mcp"
_id = 0


def call(method, params=None, notify=False):
    global _id
    body = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        body["params"] = params
    if not notify:
        _id += 1
        body["id"] = _id
    req = urllib.request.Request(
        URL,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.loads(r.read())
    if notify:
        return None
    if "error" in data:
        raise SystemExit("RPC error: %s" % data["error"])
    return data["result"]


def tool(name, args=None):
    res = call("tools/call", {"name": name, "arguments": args or {}})
    if res.get("isError"):
        raise SystemExit("tool error: %s" % res)
    out = []
    for c in res.get("content", []):
        if c.get("type") == "image":
            return c  # image — всегда отдельно
        out.append(c.get("text", ""))
    return out[0] if len(out) == 1 else out


def type_line(text, delay=0.12):
    """Набрать строку и нажать Enter."""
    tool("kbd_text", {"text": text})
    tool("kbd_send", {"keys": ["enter"], "action": "tap", "duration_ms": 80})
    time.sleep(delay)


def reset():
    """Сброс эмулятора + возобновление выполнения + ожидание Бейсик."""
    tool("emu_reset", {})
    tool("emu_run", {})
    time.sleep(7)


def main(argv):
    if not argv:
        raise SystemExit(__doc__)
    cmd, args = argv[0], argv[1:]
    if cmd == "reset":
        reset()
        print(tool("text_screen"))
        return
    if cmd == "run":
        for line in args:
            type_line(line)
        print(tool("text_screen"))
    elif cmd == "runfile":
        with open(args[0]) as f:
            for line in f:
                line = line.rstrip("\n")
                if line:
                    type_line(line)
        print(tool("text_screen"))
    elif cmd == "type":
        for line in args:
            type_line(line)
    elif cmd == "screen":
        img = tool("screen")
        path = args[0] if args else "screen.png"
        with open(path, "wb") as f:
            f.write(base64.b64decode(img["data"]))
        print("saved", path)
    elif cmd == "text_screen":
        print(tool("text_screen"))
    elif cmd == "kbd_text":
        tool("kbd_text", {"text": args[0]})
    elif cmd == "kbd_send":
        tool("kbd_send", {"keys": args, "action": "tap", "duration_ms": 80})
    elif cmd == "mem_read":
        print(tool("mem_read", {"addr": args[0], "len": int(args[1])}))
    elif cmd == "mem_write":
        print(tool("mem_write", {"addr": args[0], "data": args[1]}))
    else:
        print(tool(cmd, json.loads(args[0]) if args else {}))


if __name__ == "__main__":
    main(sys.argv[1:])
