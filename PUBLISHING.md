# Публикация проекта

Инструкция для автора (пользователю она не нужна — ему хватает `INSTALL.md`).
Всё, о чём здесь речь, лежит в корне этого репозитория.

## 1. Собрать пакет после правок

```bash
npm i -g @vscode/vsce      # однократно
vsce package               # в корне репозитория, создаёт korvet-basics-<версия>.vsix
```

Версия берётся из `package.json` → `version`. Правили код или инструкции —
поднимите версию (например `0.4.1` → `0.4.2`) и пересоберите, иначе у людей,
кто уже ставил старую версию, обновление не подхватится.

`vsce package` сам переписывает относительные ссылки в `readme.md` на
абсолютные (`https://github.com/pantyushkin/korvet-basics/blob/HEAD/...`),
поэтому в исходнике их можно оставлять относительными.

## 2. Опубликовать на GitHub (один раз)

Репозитория `github.com/pantyushkin/korvet-basics` пока нет — создаётся так:

```bash
git init -b main
git add .
git commit -m "korvet-basics 0.4.1"
git remote add origin https://github.com/pantyushkin/korvet-basics.git
git push -u origin main
```

Ссылка, которую вы даёте людям: `https://github.com/pantyushkin/korvet-basics`

> Пока репозиторий не опубликован, ссылки на `INSTALL.md` / `EMU80_SETUP.md`
> внутри `readme.md` ведут в никуда (404). После пуша они станут рабочими.

## 3. Релиз — чтобы ссылка вела сразу на скачивание

На странице репозитория: **Releases → Create a new release** →
тег `v0.4.1`, заголовок, в **Assets** прикрепите `korvet-basics-0.4.1.vsix`.
Прямая ссылка для установки получится вида:

```
https://github.com/pantyushkin/korvet-basics/releases/download/v0.4.1/korvet-basics-0.4.1.vsix
```

Человек скачивает файл и ставит: `Ctrl+Shift+P` → `Extensions: Install from VSIX...`.

## 4. (необязательно) VS Code Marketplace

Чтобы расширение находилось поиском внутри VS Code, нужен публикаторский
токен Azure DevOps (Personal Access Token, Scope: Marketplace → Manage):

```bash
vsce login panty                       # однократно, попросит токен
vsce publish                          # текущую версию
# или сразу с нового тега:
vsce publish 0.4.2 --targetPath .
```

Без этого шага всё работает просто по ссылке на GitHub — это нормальный
вариант для личного/командного использования.

## Чек-лист перед публикацией

- [ ] `vsce package` прошёл без ошибок
- [ ] в `korvet-basics-<версия>.vsix` лежит обновлённый `readme.md`
- [ ] версия в `package.json` поднята
- [ ] `INSTALL.md` и `EMU80_SETUP.md` не содержат путей вида `C:\dev\...`
- [ ] `git add . && git commit && git push`
