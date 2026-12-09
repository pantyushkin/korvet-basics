#!/usr/bin/env python3
import argparse, base64, json, re, socket, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

DEFAULT_MCP_URL = "http://127.0.0.1:19781/mcp"
EMU_PATH = Path.home() / "emu80" / "Emu80qt-mcp"
EMU_CWD = Path.home() / "emu80"
EMU_LOG = Path("/tmp/emu80.log")
DEFAULT_STATE = Path.home() / ".korvet" / "state.json"
CHUNK = 1200
ERROR_PATTERNS = [
    re.compile(r"НЕТ ОПЕРАНДА В \d+"),
    re.compile(r"НЕОПРЕДЕЛЕННЫЙ НОМЕР СТРОКИ В \d+"),
    re.compile(r"ИНДЕКС ВНЕ ДИАПАЗОНА В \d+"),
    re.compile(r"ВНЕ DATA В \d+"),
    re.compile(r"ДЕЛЕНИЕ НА 0 В \d+"),
    re.compile(r"НЕВЕРНЫЙ ТИП В \d+"),
    re.compile(r"NEXT БЕЗ FOR В \d+"),
    re.compile(r"RETURN БЕЗ GOSUB В \d+"),
    re.compile(r"ПЕРЕПОЛНЕНИЕ В \d+"),
    re.compile(r"ДЛИННАЯ СТРОКА В \d+"),
    re.compile(r"СИНТАКС", re.I),
    re.compile(r"ОШИБ", re.I),
    re.compile(r"ERROR IN \d+", re.I),
    re.compile(r"SYNTAX ERROR", re.I),
    re.compile(r"UNDEF'D", re.I),
    re.compile(r"REDIM'D", re.I),
    re.compile(r"BAD SUBSCRIPT", re.I),
    re.compile(r"TYPE MISMATCH", re.I),
    re.compile(r"RETURN WITHOUT", re.I),
    re.compile(r"OUT OF DATA", re.I),
    re.compile(r"DIVISION BY ZERO", re.I),
]


def to_wsl_path(p):
    s = str(p)
    m = re.match(r"^([A-Za-z]):[\\/](.*)$", s)
    if m:
        return "/mnt/" + m.group(1).lower() + "/" + m.group(2).replace("\\", "/")
    return s


class Mcp:
    def __init__(self, url):
        self.url = url
        self.session = None
        self._id = 0

    def _post(self, payload, timeout=600):
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self.url, data=data, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json, text/event-stream")
        if self.session:
            req.add_header("Mcp-Session-Id", self.session)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            sid = resp.headers.get("Mcp-Session-Id")
            if sid:
                self.session = sid
            body = resp.read().decode("utf-8", "replace")
        if not body.strip():
            return None
        if body.lstrip().startswith("event:") or body.lstrip().startswith("data:"):
            for line in body.splitlines():
                if line.startswith("data:"):
                    body = line[5:].strip()
                    break
        return json.loads(body)

    def _next_id(self):
        self._id += 1
        return self._id

    def initialize(self):
        r = self._post({
            "jsonrpc": "2.0", "id": self._next_id(), "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                       "clientInfo": {"name": "run_bas", "version": "1.0"}},
        }, timeout=15)
        if r is None or "error" in r:
            raise RuntimeError("MCP initialize failed: " + json.dumps(r, ensure_ascii=False))
        try:
            self._post({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}, timeout=5)
        except Exception:
            pass
        return r["result"]

    def call(self, name, arguments=None, timeout=600):
        r = self._post({
            "jsonrpc": "2.0", "id": self._next_id(), "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        }, timeout=timeout)
        if r is None:
            raise RuntimeError("empty response from MCP for " + name)
        if "error" in r:
            raise RuntimeError(name + ": " + json.dumps(r["error"], ensure_ascii=False))
        res = r["result"]
        if res.get("isError"):
            raise RuntimeError(name + ": " + res["content"][0].get("text", "tool error"))
        items = res.get("content", [])
        if items and items[0].get("type") == "text":
            t = items[0]["text"]
            try:
                return json.loads(t)
            except Exception:
                return t
        return res


def port_open(host, port):
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


def spawn_emulator():
    log = open(EMU_LOG, "a")
    subprocess.Popen(
        [str(EMU_PATH), "-k"],
        cwd=str(EMU_CWD),
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    log.close()


def wait_port(host, port, timeout):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if port_open(host, port):
            return True
        time.sleep(0.3)
    return False


def connect(url, spawn, timeout):
    u = urllib.parse.urlparse(url)
    host, port = u.hostname or "127.0.0.1", u.port or 19781
    if not port_open(host, port):
        if not spawn:
            raise RuntimeError("MCP server is not reachable at " + url)
        print("emu80-mcp not found, starting " + str(EMU_PATH), flush=True)
        spawn_emulator()
        if not wait_port(host, port, timeout):
            raise RuntimeError("emulator did not start, see " + str(EMU_LOG))
    m = Mcp(url)
    for _ in range(int(timeout / 0.5)):
        try:
            m.initialize()
            return m
        except Exception:
            time.sleep(0.5)
    raise RuntimeError("could not initialize MCP session at " + url)


def screen_text(mcp):
    d = mcp.call("text_screen", timeout=20)
    if isinstance(d, dict):
        return d.get("text", "")
    return str(d)


def at_prompt(screen):
    lines = [l.strip() for l in screen.split("\n") if l.strip()]
    return bool(lines) and lines[-1] == "Ok"


def wait_ok(mcp, timeout):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            if at_prompt(screen_text(mcp)):
                return True
        except Exception:
            pass
        time.sleep(0.3)
    return False


def ensure_ok(mcp, wait_after_reset):
    if at_prompt(screen_text(mcp)):
        return "prompt"
    try:
        mcp.call("kbd_send", {"keys": ["enter"], "action": "tap"}, timeout=10)
        if wait_ok(mcp, 2):
            return "enter"
    except Exception:
        pass
    try:
        mcp.call("kbd_send", {"keys": ["stop"], "action": "tap"}, timeout=10)
        print("отправлена клавиша СТОП", flush=True)
        if wait_ok(mcp, 5):
            return "stop"
    except Exception:
        pass
    print("промпт не готов, сброс", flush=True)
    mcp.call("emu_reset", {"mode": "fast"}, timeout=60)
    if wait_ok(mcp, wait_after_reset):
        return "reset"
    return None


def read_source(path):
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "utf-8", "koi8-r", "cp1251"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def parse_program(text):
    raw = [ln.rstrip("\r") for ln in text.split("\n")]
    while raw and not raw[-1].strip():
        raw.pop()
    lines = []
    numbered = True
    for t in raw:
        # Закомментированная строка ('): BASIC её игнорирует, в память не попадает.
        # Номер (если есть) распознаём, чтобы файл оставался "нумерованным"
        # и работала инкрементальная загрузка. Строки с ' не ломают numbered.
        if t.lstrip().startswith("'"):
            # Номер может идти сразу за ' или через пробел (' 10 ...).
            mc = re.match(r"^\s*'\s*(\d+)", t)
            lines.append({
                "n": int(mc.group(1)) if mc else None,
                "text": t,
                "commented": True,
            })
            continue
        m = re.match(r"^(\d+)", t)
        if m:
            lines.append({"n": int(m.group(1)), "text": t, "commented": False})
        else:
            if t.strip():
                numbered = False
            lines.append({"n": None, "text": t, "commented": False})
    if not lines:
        numbered = False
    return {"lines": lines, "numbered": numbered}


def effective_lines(lines):
    """Строки, которые реально попадают в память BASIC (без закомментированных ').

    Кэш, verify и дельта оперируют только ими: закомментированная строка
    не хранится в памяти, поэтому сверять/удалять её нечего.
    """
    return [l for l in lines if not l.get("commented")]


def diff_program(cached, current):
    cmap = {l["n"]: l["text"] for l in cached}
    cur = {l["n"]: l["text"] for l in current}
    removed = [l["n"] for l in cached if l["n"] not in cur]
    changed = [l for l in current if cmap.get(l["n"]) != l["text"]]
    return removed, changed, len(current) - len(changed)


# Символы, которые kbd_text не набирает в ПЗУ Корвета достоверно
# (эмулятор emu80, те же ограничения, что у плагина VS Code, см. readme):
#   _       -> приходит 0x7F: emu80 ставит SHIFT для этой клавиши
#   { } ~   -> клавиша не нажимается, символ теряется
#   Ё ё     -> то же (нет в раскладке)
#   Ъ ъ     -> превращаются в Backspace, стирают предыдущий символ
# Список непечатаемых: _ { } ~ Ё ё Ъ ъ
UNTYPABLE_RE = re.compile(r"[_{}~ЁёЪъ]")


def is_typable(text):
    return not UNTYPABLE_RE.search(text)


def pick_spot(lines):
    """Три контрольные строки (первая/средняя/последняя) из набираемых.

    Строки с непечатаемыми символами kbd_text исказит — verify на них
    всегда падал, и любая загрузка уходила в полную.
    """
    typable = [i for i, l in enumerate(lines) if is_typable(l["text"])]
    if not typable:
        return []
    idx = sorted({typable[0], typable[(len(typable) - 1) // 2], typable[-1]})
    return [lines[i] for i in idx]


def list_output_matches(screen, n, expected):
    rows = screen.split("\n")
    echo_idx = -1
    for i in range(len(rows) - 1, -1, -1):
        if rows[i].strip() == "LIST %d" % n:
            echo_idx = i
            break
    if echo_idx == -1:
        return False
    out = []
    for row in rows[echo_idx + 1:]:
        t = row.strip()
        if t == "Ok":
            break
        if t:
            out.append(row.rstrip())
    # BASIC приводит ключевые слова к верхнему регистру, а текст в REM
    # и строках в кавычках оставляет как есть — сравниваем без учёта регистра.
    return "".join(out).upper() == expected.strip().upper()


def verify_cache(mcp, cached_lines):
    spots = pick_spot(cached_lines)
    for sp in spots:
        mcp.call("kbd_text", {"text": "LIST %d\n" % sp["n"]}, timeout=30)
        time.sleep(0.4)
        if not wait_ok(mcp, 4):
            print("verify: LIST %d не выполнился" % sp["n"], flush=True)
            screen = screen_text(mcp)
            for row in screen.split("\n")[-6:]:
                print("  экран: " + repr(row), flush=True)
            return False
        screen = screen_text(mcp)
        if not list_output_matches(screen, sp["n"], sp["text"]):
            print("verify: строка %d не найдена в памяти" % sp["n"], flush=True)
            print("  ожидалось: " + repr(sp["text"].strip()), flush=True)
            for row in screen.split("\n")[-8:]:
                print("  экран: " + repr(row), flush=True)
            return False
    return bool(spots)


def load_state(path):
    try:
        s = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(s, dict) and s.get("version") == 1 and isinstance(s.get("files"), dict):
            return s
    except Exception:
        pass
    return {"version": 1, "files": {}}


def save_state(path, state):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def type_lines(mcp, texts, chunk, progress=None):
    text = "".join(t + "\n" for t in texts)
    n = len(text)
    pos = 0
    while pos < n:
        part = text[pos:pos + chunk]
        if not part.endswith("\n"):
            cut = part.rfind("\n")
            if cut != -1 and len(part) - cut < 40:
                part = part[:cut + 1]
        mcp.call("kbd_text", {"text": part}, timeout=600)
        pos += len(part)
        if progress:
            progress(pos, n)
    return n


def detect_error(text):
    for pat in ERROR_PATTERNS:
        m = pat.search(text)
        if m:
            return m.group(0)
    return None


def save_screenshot(mcp, out):
    r = mcp.call("screen", timeout=30)
    for item in r.get("content", []):
        if item.get("type") == "image":
            Path(out).write_bytes(base64.b64decode(item["data"]))
            return True
    return False


def main():
    ap = argparse.ArgumentParser(description="Run a Korvet BASIC .bas file in emu80 via MCP")
    ap.add_argument("file", nargs="?", help=".bas file (WSL or Windows path)")
    ap.add_argument("--mcp", default=urllib.parse.urlparse(DEFAULT_MCP_URL).geturl(),
                    help="MCP url (env KORVET_MCP_URL)")
    ap.add_argument("--platform", default="korvet", help="target platform (default korvet)")
    ap.add_argument("--full", action="store_true", help="force full reload (ignore cache)")
    ap.add_argument("--state", default=str(DEFAULT_STATE), help="state file path")
    ap.add_argument("--no-run", action="store_true", help="type program but do not RUN")
    ap.add_argument("--no-spawn", action="store_true", help="never start the emulator")
    ap.add_argument("--screenshot", nargs="?", const="", metavar="PNG",
                    help="save screen PNG after run (default: alongside .bas)")
    ap.add_argument("--wait-ok", type=float, default=8.0, help="seconds to wait for Ok after reset")
    ap.add_argument("--settle", type=float, default=1.0, help="seconds to wait after RUN")
    args = ap.parse_args()

    if not args.file:
        ap.error("no .bas file given")
    src_path = Path(to_wsl_path(args.file))
    if not src_path.is_file():
        print("file not found: " + str(src_path), file=sys.stderr)
        return 1

    t_start = time.time()
    mcp = connect(args.mcp, not args.no_spawn, 20)
    t_conn = time.time() - t_start

    muted = False
    try:
        mcp.call("emu_set_property",
                 {"object": "soundMixer", "property": "muted", "value": "yes"}, timeout=10)
        muted = True
    except Exception:
        pass

    info = mcp.call("sys_info", timeout=20)
    cur = info.get("platform")
    if cur != args.platform:
        print("switching platform %s -> %s" % (cur, args.platform), flush=True)
        mcp.call("switch_platform", {"platform": args.platform}, timeout=30)
        cur = args.platform

    if ensure_ok(mcp, args.wait_ok) is None:
        print("warning: BASIC prompt not ready", file=sys.stderr)
    try:
        mcp.call("kbd_reset", timeout=10)
    except Exception:
        pass

    source = read_source(src_path)
    parsed = parse_program(source)
    # Эффективные строки — только они попадают в память BASIC (без комментариев ').
    # Кэш, verify и дельта оперируют только ими.
    eff = effective_lines(parsed["lines"])
    key = to_wsl_path(src_path)
    state = load_state(args.state) if not args.full else {"version": 1, "files": {}}
    cached = state["files"].get(key)

    mode = "full"
    plan = None
    if cached and cached.get("lines") and parsed["numbered"] and parsed["lines"]:
        if verify_cache(mcp, cached["lines"]):
            mode = "incremental"
            plan = diff_program(cached["lines"], eff)

    nfile = len(parsed["lines"])
    nlines = len(eff)
    nchars = sum(len(l["text"]) + 1 for l in eff)
    msg = "%s: %d lines, %d chars" % (src_path.name, nlines, nchars)
    if nfile != nlines:
        msg += " (%d commented)" % (nfile - nlines)
    print(msg, flush=True)

    def progress(pos, total):
        print("  typed %d/%d chars (%.0f%%)" % (pos, total, 100.0 * pos / total), flush=True)

    t0 = time.time()
    if mode == "full":
        type_lines(mcp, ["NEW"], CHUNK)
        typed = type_lines(mcp, [l["text"] for l in eff], CHUNK, progress)
        print("full load: %d lines" % nlines, flush=True)
    else:
        parts = []
        if plan[0]:
            type_lines(mcp, ["DELETE %d" % n for n in plan[0]], CHUNK)
            parts.append("deleted %d" % len(plan[0]))
        typed = 0
        if plan[1]:
            typed = type_lines(mcp, [l["text"] for l in plan[1]], CHUNK, progress)
            parts.append("changed %d (%d chars)" % (len(plan[1]), typed))
            bad = [l["n"] for l in plan[1] if not is_typable(l["text"])]
            if bad:
                parts.append("distorted lines: " + ",".join(str(n) for n in bad))
                print("warning: kbd_text cannot type _ { } ~ Ё ё Ъ ъ; "
                      "lines %s are corrupted in memory (remove those chars "
                      "or load via upload.py --mem)" % ",".join(str(n) for n in bad),
                      flush=True)
        print("incremental: %s, unchanged %d" % (", ".join(parts) or "no changes", plan[2]), flush=True)

    state["files"][key] = {"lines": eff}
    try:
        save_state(args.state, state)
    except Exception as e:
        print("state save failed: %s" % e, file=sys.stderr)

    t_type = time.time() - t0
    speed = typed / t_type if t_type > 0 else 0

    screen = ""
    if not args.no_run:
        mcp.call("kbd_text", {"text": "RUN\n"}, timeout=60)
        time.sleep(args.settle)
        try:
            screen = screen_text(mcp)
        except Exception:
            screen = ""
    else:
        try:
            screen = screen_text(mcp)
        except Exception:
            screen = ""

    if args.screenshot is not None:
        out = args.screenshot or str(src_path.with_suffix(".png"))
        try:
            if save_screenshot(mcp, out):
                print("screenshot: " + out, flush=True)
        except Exception as e:
            print("screenshot failed: %s" % e, file=sys.stderr)

    t_total = time.time() - t_start
    tail = "\n".join(screen.splitlines()[-24:])
    if tail.strip():
        print("---- screen ----")
        print(tail)
        print("----------------")

    err = detect_error(screen) if screen else None
    print("connect %.1fs | sound %s | type %.1fs (%.0f chars/s) | total %.1fs"
          % (t_conn, "muted" if muted else "?", t_type, speed, t_total), flush=True)
    if err:
        print("BASIC error detected: " + err, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        sys.exit(130)
    except Exception as e:
        print("error: %s" % e, file=sys.stderr)
        sys.exit(1)
