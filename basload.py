#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""basload.py — токенизация .bas по формату ПЗУ Корвета и заливка сразу в ОЗУ.

Зачем: набор строк через kbd_text — медленный (минуты) и теряет символы.
Программа кодируется в байты и кладётся mem_write'ом в ОЗУ, после чего
в эмуляторе работает обычный LIST/RUN.

Использование:
  python3 basload.py demo.bas               # загрузить в ОЗУ (emu80 работает)
  python3 basload.py demo.bas --no-reset    # без сброса эмулятора (только NEW)
  python3 basload.py demo.bas --out p.bin   # только закодировать в файл
  python3 basload.py demo.bas --check dump.bin   # сверить с дампом ОЗУ

Формат строки программы в ОЗУ:
  [link lo][link hi][номер lo][номер hi][тело ...][00]
link указывает на начало следующей строки; после последней строки лежит
терминатор [00 00], а указатели «конец программы / начало переменных»
(6663, 6665, 6667) равны адресу терминатора + 2.

Правила токенизации (сняты с ПЗУ, сверены с дампами calib*.bin):
  * ключевое слово ищется на каждой букве, без границ слов: xline -> X LINE,
    a=1and b -> 1 AND. Регистр не важен; в идентификаторе буквы переводятся
    в ВЕРХНИЙ регистр, строки/REM/DATA — остаются как есть.
  * токены 01..1F хранятся двумя байтами FF (t|80) — так их отличают от
    констант 11..1A; токены 81..FF — одним байтом.
  * числа: 0..9 -> 11+n, 10..255 -> 0F nn, 256..32767 -> 1C word;
    дробные, целые >32767 и любые с показателем -> 1D + 4 байта
    (мантисса 23 бита LE, затем экспонента со сдвигом 129, значение
    (1+m/2^23)*2^(exp-129)); если в мантиссе БОЛЬШЕ 7 значащих цифр
    (ведущие нули не считаются) либо показатель записан через D,
    ПЗУ берёт двойную точность 1F + 7 байт мантиссы + экспонента.
    Дробные СРЕЗАЮТСЯ, не округляются: 3.14159 -> CF 0F 49.
    Показатель — ТОЛЬКО заглавные E/D: 1E5 и 1D5 работают, 1e5 и 1d5
    остаются буквами; «2E»/«2E+» = показатель 0; «1.» = 1.0, «.5» = 0.5;
    ноль -> 1D 00 00 20 00; больше 1.7e38 ПЗУ строку не принимает.
    &H -> 0C word (только ЗАГЛАВНАЯ H, значение <= FFFF),
    &h/&O/&B -> 0B word.
  * '-' -> F3, '+' -> F2, '*' -> F4, '/' -> F5, '^' -> F6, '\\' -> FD,
    '=' -> F0, '<' -> F1, '>' -> EF, '?' -> токен PRINT;
    ( ) , ; : # $ % и прочее -- как есть.
  * после THEN/ELSE/GOTO/GOSUB/RESTORE/RESUME/DELETE/AUTO/RENUM целое
    число -- это номер строки: 0E word. Флаг сбрасывается идентификатором,
    нетерминированным ключевым словом и ':'; пробелы и операторы -- нет.
  * ELSE хранится как ':' + A2 (ПЗУ вставляет двоеточие всегда).
  * ' превращается в ':' + REM(8F); REM -- до конца строки, DATA -- до ':'.
  * символы, которых нет в KOI8-R (например тире U+2014), отбрасываются --
    ровно то же делает kbd_text.
"""
import argparse
import json
import re
import sys
import time
from fractions import Fraction

import mcpemu as m

# ---------------------------------------------------------------- таблица слов
KEYWORDS = {
    'ABS': 6, 'AND': 247, 'ASC': 21, 'ATN': 14, 'AUTO': 171, 'BEEP': 188,
    'BIN$': 16, 'CDBL': 30, 'CHR$': 22, 'CINT': 28, 'CIRCLE': 209, 'CLEAR': 146,
    'CLS': 206, 'COLOR': 208, 'COM': 151, 'CONT': 154, 'COS': 12, 'CSNG': 29,
    'CSRLIN': 235, 'DATA': 132, 'DEF': 152, 'DEFDBL': 176, 'DEFINT': 174, 'DEFSNG': 175,
    'DEFSTR': 173, 'DELETE': 170, 'DIM': 134, 'EDIT': 167, 'ELSE': 162, 'END': 129,
    'EQV': 250, 'ERASE': 166, 'ERL': 228, 'ERR': 229, 'ERROR': 168, 'EXP': 11,
    'FIX': 31, 'FN': 225, 'FOR': 130, 'FRE': 15, 'GOSUB': 141, 'GOTO': 137,
    'HEX$': 26, 'IF': 139, 'IMP': 251, 'INKEY$': 237, 'INPUT': 133, 'INSTR': 232,
    'INT': 5, 'LEFT$': 1, 'LEN': 18, 'LET': 136, 'LINE': 177, 'LIST': 147,
    'LOAD': 196, 'LOCATE': 214, 'LOG': 10, 'LUT': 217, 'MERGE': 197, 'MID$': 3,
    'MOD': 252, 'MOTOR': 157, 'NEW': 148, 'NEXT': 131, 'NOT': 227, 'OCT$': 25,
    'OFF': 236, 'ON': 149, 'OR': 248, 'PAINT': 211, 'PCLS': 207, 'PEEK': 23,
    'POINT': 238, 'POKE': 153, 'POS': 17, 'PRESET': 213, 'PRINT': 145, 'PSET': 212,
    'READ': 135, 'RELOC': 218, 'REM': 143, 'RENUM': 172, 'RESTORE': 140, 'RESUME': 169,
    'RETURN': 142, 'RIGHT$': 2, 'RND': 8, 'RUN': 138, 'SAVE': 203, 'SCREEN': 215,
    'SGN': 4, 'SIN': 9, 'SPACE$': 24, 'SPC(': 226, 'SPEED': 178, 'SQR': 7,
    'STEP': 223, 'STOP': 144, 'STR$': 19, 'STRING$': 230, 'SWAP': 165, 'TAB(': 222,
    'TAN': 13, 'THEN': 221, 'TO': 220, 'TROFF': 164, 'TRON': 163, 'USING': 231,
    'USR': 224, 'VAL': 20, 'VARPTR': 234, 'WIDTH': 161, 'XOR': 249,
}
# слова, после которых целое число = номер строки
LINE_REF_TOKS = frozenset(KEYWORDS[k] for k in
                          ('THEN', 'ELSE', 'GOTO', 'GOSUB', 'RESTORE',
                           'RESUME', 'DELETE', 'AUTO', 'RENUM'))

# операторы, кодируемые одним токеном
OPS = {'+': 0xF2, '-': 0xF3, '*': 0xF4, '/': 0xF5, '^': 0xF6, '\\': 0xFD,
       '=': 0xF0, '<': 0xF1, '>': 0xEF}

# поиск по первой букве, от длинных слов к коротким
_BY_FIRST = {}
for _n, _t in sorted(KEYWORDS.items(), key=lambda kv: -len(kv[0])):
    _BY_FIRST.setdefault(_n[0], []).append((_n, _t))

P_START = 0x650A                       # указатель начала программы
P_CUR = (0x665D, 0x665F, 0x6661)       # текущая строка (0 = не запускалась)
P_END = (0x6663, 0x6665, 0x6667)       # конец программы = начало переменных
RAM_BASE = 0x6000
ENC = 'koi8-r'


def enc(s):
    """UTF-8 -> KOI8-R, несовместимые символы отбрасываются (как kbd_text)."""
    return s.encode(ENC, errors='ignore')


def emit_token(tok):
    if 1 <= tok <= 0x1F:
        return bytes((0xFF, tok | 0x80))
    return bytes((tok,))


def match_kw(text, i):
    """Самое длинное ключевое слово, совпадающее в позиции i."""
    c = text[i]
    if not ('A' <= c <= 'Z' or 'a' <= c <= 'z'):
        return None
    for name, tok in _BY_FIRST.get(c.upper(), ()):
        n = len(name)
        if i + n <= len(text) and text[i:i + n].upper() == name:
            return name, tok
    return None


def enc_int(n):
    if 0 <= n <= 9:
        return bytes((0x11 + n,))
    if 10 <= n <= 255:
        return bytes((0x0F, n))
    if 256 <= n <= 32767:
        return bytes((0x1C, n & 0xFF, n >> 8))
    raise ValueError('целое вне формата: %d' % n)


# «Ноль» и переполнение по величине: байты, которые кладёт ПЗУ
# (снято на эмуляторе: 0.0 / 1E-50 -> 1D 00 00 20 00, 0D0 -> 1F ... 16 00)
ZERO_SINGLE = bytes((0x1D, 0x00, 0x00, 0x20, 0x00))
ZERO_DOUBLE = bytes((0x1F, 0, 0, 0, 0, 0, 0, 0x16, 0x00))


def sig_digits(ds):
    """Сколько значащих цифр в мантиссе (ведущие нули не считаются).

    ПЗУ: больше 7 -> двойная точность (1F), иначе одинарная (1D).
    Проверено: 1.234567 -> 1D, 1.2345678 -> 1F, 1.1000000 -> 1F,
    0.0000001 -> 1D (после ведущих нулей остаётся одна цифра).
    """
    d = ds.lstrip('0')
    return len(d) if d else 1


def enc_float_fr(v, bits, tok):
    """Точная дробная -> байты ПЗУ. 1D = 23-битная мантисса, 1F = 55-битная.

    Формула: (1 + m/2**bits) * 2**(exp-129), exp = e+129.
    Мантисса — СРЕЗ вниз (ПЗУ не округляет: 3.14159 -> CF 0F 49, не D0).
    """
    if v == 0:
        return ZERO_SINGLE if tok == 0x1D else ZERO_DOUBLE
    e, x = 0, v
    while x >= 2:
        x /= 2
        e += 1
    while x < 1:
        x *= 2
        e -= 1
    if e > 126:
        # ПЗУ такую строку вообще не принимает (1E40 -> ОШИБКА, строки нет)
        raise ValueError('константа слишком велика — ПЗУ отклонит строку')
    if e < -129:                       # переполнение по малому -> ноль
        return ZERO_SINGLE if tok == 0x1D else ZERO_DOUBLE
    m = int((x - 1) * (1 << bits))     # дробная часть, срез вниз
    exp = e + 129
    if tok == 0x1D:
        return bytes((0x1D, m & 255, (m >> 8) & 255, (m >> 16) & 255, exp))
    return bytes((0x1F,)) + bytes((m >> (8 * k)) & 255
                                  for k in range(7)) + bytes((exp,))


def scan_line_ref(text, i, n):
    """Номер строки после THEN/GOTO/... -> (байты, индекс) | None.

    Ось ПЗУ: цифры номера могут быть разделены пробелами и СЛИПАЮТСЯ —
    «if a then 20 30» хранится как 0E 1E 07 00 (номер 2030).
    Пробел перед словом («then 10 print») не съедается.
    """
    j, d = i, ''
    while j < n:
        if '0' <= text[j] <= '9':
            d += text[j]
            j += 1
        elif text[j] == ' ':
            k = j
            while k < n and text[k] == ' ':
                k += 1
            if k < n and '0' <= text[k] <= '9':
                j = k                  # пробел внутри номера съедается
            else:
                break
        else:
            break
    if not d:
        return None
    v = int(d)
    if v > 65535:
        raise ValueError('номер строки > 65535: %s' % d)
    return bytes((0x0E, v & 255, v >> 8)), j


def scan_number(text, i, n):
    """Число в позиции i -> (байты, индекс после числа) | None.

    Тонкости ПЗУ (сняты на эмуляторе):
      * точка съедается и без цифр после неё: «1.» -> 1.0 (1D ... 81);
      * '.5' в начале — тоже число;
      * показатель — ТОЛЬКО заглавные E и D! 1E5 и 1D5 работают,
        1e5 и 1d5 остаются буквами (12 45 35);
      * D всегда даёт двойную точность (1F), E — одинарную, кроме случая
        >7 значащих цифр в мантиссе (тогда 1F);
      * показатель без цифр («2E+», «1E») = 0;
      * значение больше 1.7e38 ПЗУ не принимает, меньше 1e-39 -> ноль.
    """
    j, whole, frac, dot = i, '', '', False
    while j < n and '0' <= text[j] <= '9':
        whole += text[j]
        j += 1
    if j < n and text[j] == '.':
        dot = True
        j += 1
        while j < n and '0' <= text[j] <= '9':
            frac += text[j]
            j += 1
    if not whole and not frac:
        return None
    expo, kind = 0, None
    if j < n and text[j] in 'ED':
        kind = text[j]
        j += 1
        sign = 1
        if j < n and text[j] in '+-':
            if text[j] == '-':
                sign = -1
            j += 1
        d = ''
        while j < n and '0' <= text[j] <= '9':
            d += text[j]
            j += 1
        expo = sign * int(d) if d else 0
    mant = whole + frac
    if kind is None and not dot and int(mant) <= 32767:
        return enc_int(int(mant)), j        # обычное целое
    val = Fraction(int(mant))
    sh = expo - len(frac)
    if sh > 0:
        val *= Fraction(10) ** sh
    elif sh < 0:
        val /= Fraction(10) ** (-sh)
    if kind == 'D' or sig_digits(mant) > 7:
        return enc_float_fr(val, 55, 0x1F), j
    return enc_float_fr(val, 23, 0x1D), j


def tokenize(text):
    """Строка программы (без номера) -> тело записи без завершающего 00."""
    out = bytearray()
    i, n = 0, len(text)
    ident = False       # предыдущий выдан байт — буква/цифра идентификатора
    lineref = False     # ожидается номер строки
    while i < n:
        c = text[i]

        if c == '"':                                   # литерал — как есть
            j = i + 1
            while j < n and text[j] != '"':
                j += 1
            if j < n:
                j += 1
            out += enc(text[i:j])
            i, ident = j, False
            continue

        if c == "'":                # ' -> ':' + REM, дальше до конца сырое
            out += b'\x3a\x8f'
            out += enc(text[i + 1:])
            break

        if 'A' <= c <= 'Z' or 'a' <= c <= 'z':
            hit = match_kw(text, i)
            if hit:
                name, tok = hit
                if name == 'ELSE':
                    out += b'\x3a'      # ПЗУ всегда вставляет ':'
                out += emit_token(tok)
                i += len(name)
                ident = False
                lineref = tok in LINE_REF_TOKS
                if name == 'REM':       # тело — до конца строки
                    out += enc(text[i:])
                    break
                if name == 'DATA':      # тело — до ':' ВНЕ кавычек
                    j = i
                    while j < n:
                        if text[j] == '"':       # кавычки глотают и ':'
                            j += 1
                            while j < n and text[j] != '"':
                                j += 1
                            if j < n:
                                j += 1
                            continue
                        if text[j] == ':':
                            break
                        j += 1
                    out += enc(text[i:j])
                    i = j
                continue
            out += c.upper().encode(ENC, errors='ignore')
            i, ident = i + 1, True
            lineref = False            # буква идентификатора сбрасывает номер
            continue

        if ('0' <= c <= '9' or (c == '.' and not ident and i + 1 < n
                                and '0' <= text[i + 1] <= '9')):
            if ident:                   # цифра внутри идентификатора — raw
                out += c.encode('ascii')
                i += 1
                continue
            if lineref and '0' <= c <= '9':
                res = scan_line_ref(text, i, n)
                if res:
                    out += res[0]
                    i = res[1]
                    ident = False       # флаг номера строки число не трогает
                    continue
            res = scan_number(text, i, n)
            if res is None:             # одиночная точка — просто символ
                out += enc(c)
                i += 1
                ident = False
                continue
            out += res[0]
            i = res[1]
            ident = False               # число флаг номера строки не трогает
            continue

        if c == '&':                    # &H / &h / &O / &B
            if i + 1 < n and text[i + 1] in 'HhOoBb':
                letter = text[i + 1]
                base = {'H': 16, 'h': 16, 'O': 8, 'o': 8, 'B': 2, 'b': 2}[letter]
                digs = ('01' if base == 2 else
                        '01234567' if base == 8 else '0123456789abcdefABCDEF')
                j = i + 2
                while j < n and text[j] in digs:
                    j += 1
                if j > i + 2:
                    v = int(text[i + 2:j], base)
                    if v > 0xFFFF:
                        raise ValueError('константа &%s > 16 бит' % letter)
                    out += bytes((0x0C if letter == 'H' else 0x0B,
                                  v & 0xFF, v >> 8))
                    i, ident = j, False
                    continue
            out += b'\x26'
            i, ident = i + 1, False
            continue

        if c == '?':                    # ? = PRINT
            out += emit_token(KEYWORDS['PRINT'])
            i, ident = i + 1, False
            lineref = False
            continue

        if c in OPS:
            out += bytes((OPS[c],))
            i, ident = i + 1, False      # операторы флаг номера строки не трогают
            continue

        if c == ':':
            out += b'\x3a'
            i, ident = i + 1, False
            lineref = False
            continue

        out += enc(c)
        i += 1
        if not c.isspace():
            ident = False                # пробел состояние сохраняет
    return bytes(out)


def parse_source(path):
    """[(номер, текст)] — только строки, начинающиеся с цифр."""
    lines = []
    for raw in open(path, encoding='utf-8'):
        raw = raw.rstrip('\n').rstrip('\r')
        if not raw.strip():
            continue
        mm = re.match(r'^(\d+)[ \t]?(.*)$', raw)
        if not mm:
            continue                     # шапка-комментарий файла
        lines.append((int(mm.group(1)), mm.group(2)))
    lines.sort(key=lambda p: p[0])
    return lines


def want_lines(path):
    bodies, skipped = tokenize_lines(parse_source(path))
    report(skipped, path)
    return bodies


def tokenize_lines(lines):
    """[(номер, текст)] -> ([(номер, тело)], [(номер, ошибка)]).

    Строку, которую ПЗУ не принимает (константа > 16 бит, переполнение
    1.7e38), ПЗУ при наборе просто отбрасывает — здесь то же самое,
    только с предупреждением (так сделано и в calib4.bas: строки 170 нет
    в дампе).
    """
    bodies, skipped = [], []
    for num, text in lines:
        if not 0 <= num <= 65535:
            raise SystemExit('номер строки вне диапазона: %d' % num)
        try:
            bodies.append((num, tokenize(text)))
        except ValueError as e:
            skipped.append((num, str(e)))
    return bodies, skipped


def report(skipped, path=''):
    for num, err in skipped:
        print('ВНИМАНИЕ: строка %d не принята ПЗУ (%s): %s'
              % (num, path, err), file=sys.stderr)


def encode(lines, base=0):
    """[(номер, текст)] -> (байты образа, смещение конца программы).

    base — адрес, по которому образ ляжет в ОЗУ: ссылки в записях —
    это абсолютные адреса (ПЗУ их так и хранит), поэтому при загрузке
    base = start (обычно 6D7E после NEW).
    Непринятые ПЗУ строки просто не попадают в образ (как при наборе);
    предупреждение выдаёт want_lines()/report().
    """
    bodies, _skipped = tokenize_lines(lines)
    img, off = bytearray(), 0
    for num, body in bodies:
        size = 4 + len(body) + 1
        link = base + off + size
        img += bytes((link & 0xFF, link >> 8, num & 0xFF, num >> 8))
        img += body + b'\x00'
        off += size
    img += b'\x00\x00'
    return bytes(img), off + 2           # указатель конца = терминатор + 2


def walk(mem, start, base=RAM_BASE):
    """Пройти по цепочке ссылок в куске памяти -> [(номер, тело)].

    base — адрес первого байта mem (0x6000 для дампа целиком, start —
    если прочитан только кусок программы).
    """
    out, addr = [], start
    for _ in range(100000):
        link = mem[addr - base] | mem[addr + 1 - base] << 8
        if link == 0:
            break
        num = mem[addr + 2 - base] | mem[addr + 3 - base] << 8
        blen = link - addr - 5
        out.append((num, bytes(mem[addr + 4 - base:
                                   addr + 4 - base + blen])))
        addr = link
    return out


def rd(addr, n):
    """Читать n байт из ОЗУ (mem_read ограничен 4096 за вызов)."""
    out = bytearray()
    while n > 0:
        k = min(n, 4096)
        r = m.tool('mem_read', {'addr': '%X' % addr, 'len': k})
        out += bytes.fromhex(json.loads(r)['hex'])
        addr += k
        n -= k
    return bytes(out)


def wr(addr, data):
    for off in range(0, len(data), 1024):
        m.tool('mem_write', {'addr': '%X' % (addr + off),
                             'data': data[off:off + 1024].hex()})


def compare(got, want):
    for k in range(max(len(got), len(want))):
        a = got[k] if k < len(got) else None
        b = want[k] if k < len(want) else None
        if a != b:
            print('РАСХОЖДЕНИЕ строки %s:' %
                  (b[0] if b else (a[0] if a else '?')))
            print('  есть :', a[1].hex(' ') if a else '-')
            print('  ждали:', b[1].hex(' ') if b else '-')
            return False
    return True


def load(path, do_reset=True):
    if do_reset:
        m.reset()
        time.sleep(1.0)
        # первый kbd_text после сброса теряет первый символ — «прогрев»
        m.type_line('rem warmup')
    m.type_line('new')
    time.sleep(0.4)

    start = rd(P_START, 2)
    start = start[0] | start[1] << 8
    img, end_off = encode(parse_source(path), base=start)
    want = want_lines(path)                # заодно печатает о пропусках
    end = start + end_off

    src = open(path, encoding='utf-8').read()
    cc = re.search(r'clear\s+&[hH]([0-9A-Fa-f]+)', src)
    if cc:
        top = 0xF4F7 - int(cc.group(1), 16)
        if end > top:
            print('ПРЕДУПРЕЖДЕНИЕ: конец программы %04X выше границы clear '
                  '%04X — переменные лягут на программу' % (end, top))
        else:
            print('граница clear = %04X, запас %d Б' % (top, top - end))

    wr(start, img)
    for p in P_END:
        wr(p, bytes((end & 0xFF, end >> 8)))
    for p in P_CUR:                       # «программа не запускалась»
        wr(p, b'\x00\x00')

    got = walk(rd(start, end + 2 - start), start, base=start)
    if not compare(got, want):
        return False
    print('ok: %d строк, образ %d Б, программа %04X..%04X'
          % (len(want), len(img), start, end))
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('path')
    ap.add_argument('--out', help='записать образ в файл вместо загрузки')
    ap.add_argument('--check', help='сверить с дампом ОЗУ (файл начинается с 6000)')
    ap.add_argument('--no-reset', action='store_true')
    a = ap.parse_args()

    if a.out:
        lines = parse_source(a.path)
        report(tokenize_lines(lines)[1], a.path)
        # ссылки считаются от 6D7E — типичный адрес начала после NEW
        img, end_off = encode(lines, base=0x6D7E)
        open(a.out, 'wb').write(img)
        print('образ %d Б (ссылки от 6D7E), end_off %d' % (len(img), end_off))
        return
    if a.check:
        mem = open(a.check, 'rb').read()
        start = mem[P_START - RAM_BASE] | mem[P_START - RAM_BASE + 1] << 8
        got = walk(mem, start)
        print('start %04X, строк %d' % (start, len(got)))
        sys.exit(0 if compare(got, want_lines(a.path)) else 1)
    sys.exit(0 if load(a.path, do_reset=not a.no_reset) else 1)


if __name__ == '__main__':
    main()
