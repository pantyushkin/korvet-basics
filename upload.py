#!/usr/bin/env python3
"""upload.py — заливка .bas в эмулятор.

Два способа:
  python3 upload.py demo.bas --mem            # прямая запись в ОЗУ (секунды)
  python3 upload.py verify.bas --reset        # построчный набор (kbd_text, минуты)

--mem кодирует программу в байты ПЗУ (basload.py) и кладёт mem_write'ом
сразу в ОЗУ — после этого в эмуляторе работают обычные LIST и RUN.
По умолчанию делается сброс + NEW; --no-reset — только NEW (эмулятор
должен сам стоять на приглашении). Построчный набор нужен только для
проверки самого токенизатора.
"""
import sys
import time

import mcpemu as m


def upload_mem(path, do_reset=True):
    """Прямая запись в ОЗУ: reset + warmup + new + mem_write делает basload."""
    import basload as B
    return B.load(path, do_reset=do_reset)


def upload_keys(path, do_reset=True):
    if do_reset:
        m.reset()
        time.sleep(1)
        # первый kbd_text после сброса теряет первый символ — «прогрев»
        m.type_line("rem warmup")
    lines = [l.rstrip("\n") for l in open(path, encoding="utf-8")]
    n = 0
    for line in lines:
        if not line.strip():
            continue
        m.type_line(line)
        n += 1
        if n % 20 == 0:
            print(f"{n}/{len(lines)}", flush=True)
    print("ok", n)
    return True


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        sys.exit(2)
    path = args[0]
    if "--mem" in sys.argv:
        # без сброса эмулятор должен сам стоять на приглашении Бейсика
        ok = upload_mem(path, "--no-reset" not in sys.argv)
    else:
        ok = upload_keys(path, "--reset" in sys.argv)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
