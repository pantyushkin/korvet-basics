# Установка emu80 с MCP-сервером

emu80 — эмулятор 8080-процессора (версия 4.x, Viktor Pykhonin) с
MCP-интерфейсом. Используется для отладки программ для Корвет ПК8020.

**Важно:** готовых бинариев с MCP нет — сервер включается только при сборке
из исходников с определением `MCP_SERVER=1`. Ниже — установка на Linux/WSL
(так работает плагин VS Code). Установка на чистую систему с нуля
(Windows + WSL + плагин) — в [INSTALL.md](INSTALL.md).

Все файлы, на которые здесь ссылаются, лежат в этом репозитории:
`emu80-mcp.patch` (патч эмулятора), `run_bas.py` (CLI-запуск),
`.vscode/tasks.json` (задача Ctrl+Shift+B).

## Требования

- **Linux** (WSL2 Ubuntu) или **Windows**
- **Git, компилятор, Qt 6** — включая модуль Multimedia (`QT += multimedia`
  в `.pro`, без него сборка падает)
- Профиль **ПК8020 Корвет** входит в дистрибутив emu80 — настраивать ничего
  не нужно

## Установка на Linux (WSL2)

### 1. Зависимости

```bash
sudo apt update
sudo apt install -y git build-essential qt6-base-dev qt6-multimedia-dev qmake6
qmake6 --version   # должен отвечать
```

### 2. Исходники + патч MCP

Патч `emu80-mcp.patch` (лежит в корне этого репозитория, рядом с этим файлом)
добавляет к штатному emu80 свойство `soundMixer.muted` (`SoundMixer.h/cpp`)
и инструменты `emu_set_property` / `emu_get_property` (`mcp/McpServer.cpp`) —
в итоге 29 MCP-инструментов вместо 27.

```bash
# 1. этот репозиторий — в нём лежит патч (см. INSTALL.md, раздел 0):
#    Windows + WSL: распаковать в C:\dev\korvet-basics → в WSL это /mnt/c/dev/korvet-basics
#    чистый Linux:  git clone https://github.com/pantyushkin/korvet-basics.git ~/korvet-basics

# 2. исходники эмулятора:
git clone https://github.com/vpyk/emu80v4.git ~/emu80v4
cd ~/emu80v4
git checkout 46a60d0                          # коммит, на котором сделан патч

# 3. накатить патч из шага 1:
cp /mnt/c/dev/korvet-basics/emu80-mcp.patch .  # Linux: ~/korvet-basics/emu80-mcp.patch
git apply emu80-mcp.patch
```

Путь в `cp` — это папка репозитория (раздел 0 INSTALL.md); на чистом Linux
используйте `~/korvet-basics/emu80-mcp.patch`.

Если `git apply` отказался — патч и коммит не совпадают (патч сделан
от коммита `46a60d0`).

### 3. Сборка и установка

```bash
cd ~/emu80v4
qmake6 MCP_SERVER=1 src/Emu80qt.pro
make -j$(nproc)
make install      # кладёт бинарь + dist/* в ~/emu80 (INSTALLDIR)
ls -la ~/emu80/Emu80qt-mcp   # должен существовать и быть исполняемым
```

`make install` создаёт portable-каталог `~/emu80` (бинарь, `emu80.conf`,
каталоги платформ `korvet/` и пр.). Без этих файлов эмулятор не стартует.

Флаг `MCP_SERVER=1` включает сервер: он **стартует автоматически** при
запуске эмулятора и слушает `http://127.0.0.1:19781/mcp` (только localhost,
константа `MCP_SERVER_PORT` в `src/mcp/McpServer.h`).

### 4. Отключение звука (опционально, но рекомендуется)

```bash
printf 'soundMixer.muted = yes\n' > ~/emu80/emu80.opt
```

Кроме того, плагин и `run_bas.py` при каждом запуске ставят mute через MCP
(`emu_set_property soundMixer.muted=yes`) — `emu80.opt` здесь лишь страховка.

### 5. Запуск

```bash
cd ~/emu80 && ./Emu80qt-mcp -k
```

- **`-k` — это НЕ включение MCP** (сервер и так стартует сам). Это опция
  платформы: `config.addPlatform = "ПК8020 Корвет", ..., "k"` в `emu80.conf`
  — то есть запуск сразу с профилем Корвета. Без `-k` эмулятор может
  стартовать с другой платформой из списка конфига.
- Профиль ПК8020 (КР580ВМ80А = 8080, 512×256 ГЗУ) уже в дистрибутиве.
- Плагин VS Code запускает эмулятор сам (настройка `korvet.autoSpawn`):
  ```
  wsl -d <дистрибутив> -- bash -lc "cd ~/emu80 && setsid ./Emu80qt-mcp -k >>/tmp/emu80.log 2>&1"
  ```

### 6. Проверка

```bash
curl -s http://127.0.0.1:19781/mcp \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"test","version":"1.0"}}}'
```

Должен вернуться JSON с `result` (информация о сервере/платформе).

## Установка на Windows

Готового `Emu80qt-mcp.exe` в репозитории нет — MCP включается только при
сборке. Варианты:

1. **(рекомендуется)** Собрать emu80 с MCP в WSL (секции 1–5 выше) —
   плагин VS Code рассчитан на автозапуск через WSL и на Windows-сборке
   не проверялся.
2. Собрать под Windows самостоятельно: Qt 6 + `qmake MCP_SERVER=1
   src/Emu80qt.pro` (см. `doc/MCP-server.md` в репозитории emu80).

Штатный `Emu80qt.exe` **без MCP** плагином не управляется — на нём
отключите звук вручную клавишей Alt+M.

Если MCP-сборка запущена на Windows вручную (вариант 2), в настройках
VS Code отключите автозапуск:

```json
{
  "korvet.autoSpawn": false,
  "korvet.mcpUrl": "http://127.0.0.1:19781/mcp"
}
```

## Настройки VS Code

| Настройка | Значение | Описание |
|---|---|---|
| `korvet.mcpUrl` | `http://127.0.0.1:19781/mcp` | Адрес MCP-сервера |
| `korvet.autoSpawn` | `true` | Автозапуск эмулятора через WSL |
| `korvet.wslDistro` | `Ubuntu-26.04` | Имя дистрибутива WSL |
| `korvet.emuCwd` | `~/emu80` | Папка с эмулятором |
| `korvet.emuLog` | `/tmp/emu80.log` | Лог-файл эмулятора |

## Решение проблем

### MCP не отвечает

1. Проверьте, что эмулятор запущен:
   ```bash
   ps aux | grep Emu80
   ```

2. Проверьте порт:
   ```bash
   ss -tlnp | grep 19781
   ```

3. Проверьте лог:
   ```bash
   cat /tmp/emu80.log
   ```

### Эмулятор не запускается через WSL

Проверьте, что WSL работает:
```bash
wsl -d Ubuntu-26.04 -- echo OK
```

Проверьте, что эмулятор запускается вручную:
```bash
wsl -d Ubuntu-26.04 -- bash -lc 'cd ~/emu80 && ./Emu80qt-mcp -k'
```

### Сборка падает: `Unknown module(s) in QT: multimedia`

Не установлен `qt6-multimedia-dev` (см. «1. Зависимости»).

### Платформа не Корвет

Эмулятор запущен без `-k` или выбран другой профиль. Перезапустите
с опцией `-k` либо вызовите:
```
switch_platform -> platform: "korvet"
```
