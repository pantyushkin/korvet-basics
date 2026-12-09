'use strict';

const fs = require('fs');
const path = require('path');

function toWslPath(p) {
    const m = /^([A-Za-z]):[\\/](.*)$/.exec(p);
    if (m) {
        return '/mnt/' + m[1].toLowerCase() + '/' + m[2].replace(/\\/g, '/');
    }
    return p;
}

function parseProgram(text) {
    const raw = text.split('\n').map((l) => l.replace(/\r$/, ''));
    while (raw.length && !raw[raw.length - 1].trim()) {
        raw.pop();
    }
    const lines = raw.map((t) => {
        // Закомментированная строка ('): BASIC её игнорирует, в память не попадает.
        // Номер распознаём, чтобы файл оставался "нумерованным" (иначе — полная
        // загрузка каждый раз); строки с ' не ломают numbered.
        if (t.trimStart().startsWith("'")) {
            // Номер может идти сразу за ' или через пробел (' 10 ...).
            const mc = /^\s*'\s*(\d+)/.exec(t);
            return { n: mc ? Number(mc[1]) : null, text: t, commented: true };
        }
        const m = /^(\d+)/.exec(t);
        return { n: m ? Number(m[1]) : null, text: t, commented: false };
    });
    const numbered = lines.length > 0 && lines.every(
        (l) => l.commented || l.n !== null || !l.text.trim()
    );
    return { lines, numbered };
}

function effectiveLines(lines) {
    // Строки, реально попадающие в память BASIC (без закомментированных ').
    // Кэш, verify и дельта оперируют только ими.
    return lines.filter((l) => !l.commented);
}

/**
 * Toggle комментария ' в начале строки (после отступа).
 * Возвращает новый текст строки.
 */
function toggleCommentText(text) {
    const trimmed = text.trimStart();
    const indent = text.slice(0, text.length - trimmed.length);
    if (trimmed.startsWith("'")) {
        // раскомментировать: убрать ' и один следующий пробел, если есть
        let rest = trimmed.slice(1);
        if (rest.startsWith(' ')) {
            rest = rest.slice(1);
        }
        return indent + rest;
    }
    // закомментировать: вставить ' + пробел сразу после отступа
    return indent + "' " + trimmed;
}

/**
 * Помечает, закомментирована ли строка (с учётом отступа).
 */
function isCommentedText(text) {
    return text.trimStart().startsWith("'");
}

function diffProgram(cached, current) {
    const cachedMap = new Map(cached.map((l) => [l.n, l.text]));
    const currentMap = new Map(current.map((l) => [l.n, l.text]));
    const removed = cached.filter((l) => !currentMap.has(l.n)).map((l) => l.n);
    const changed = current.filter((l) => cachedMap.get(l.n) !== l.text);
    return { removed, changed, unchanged: current.length - changed.length };
}

/**
 * Символы, которые kbd_text не умеет набрать в ПЗУ Корвета достоверно
 * (проверено на эмуляторе, см. rom11.bin 0x0C0F..0x0CAE):
 *   _       -> приходит 0x7F: emu80 (KorvetKbdLayout::translateUnicodeKey)
 *              ставит shift=true, а без SHIFT тот же ключ даёт 0x5F = `_`
 *   { } ~   -> в translateCommonUnicodeKeys нет case -> EK_NONE ->
 *              клавиша просто не нажимается, символ теряется
 *   Ё ё     -> то же (0x401/0x451 вне диапазона А..Я)
 *   Ъ ъ     -> case -> EK_BSP: Backspace, стирает предыдущий символ
 *              (комментарий "Ъъ For Mikrosha only" в общей функции)
 * Список непечатаемых: _ { } ~ Ё ё Ъ ъ
 */
const UNTYPABLE_RE = /[_{}~ЁёЪъ]/;

function isTypable(text) {
    return !UNTYPABLE_RE.test(text);
}

/**
 * Три контрольные строки для verifyCache: первая, средняя, последняя.
 * Строки, которые kbd_text исказит, не берём — иначе verify всегда падает
 * и любое изменение уходит в полную загрузку.
 */
function pickSpotLines(lines) {
    const typable = [];
    for (let i = 0; i < lines.length; i++) {
        if (isTypable(lines[i].text)) {
            typable.push(i);
        }
    }
    if (!typable.length) {
        return [];
    }
    const idx = [...new Set([
        typable[0],
        typable[Math.floor((typable.length - 1) / 2)],
        typable[typable.length - 1],
    ])];
    return idx.map((i) => lines[i]);
}

function listOutputMatches(screen, n, expected) {
    const rows = screen.split('\n');
    let echoIdx = -1;
    for (let i = rows.length - 1; i >= 0; i--) {
        if (rows[i].trim() === 'LIST ' + n) {
            echoIdx = i;
            break;
        }
    }
    if (echoIdx === -1) {
        return false;
    }
    const out = [];
    for (let i = echoIdx + 1; i < rows.length; i++) {
        const t = rows[i].trim();
        if (t === 'Ok') {
            break;
        }
        if (t) {
            out.push(rows[i].replace(/\s+$/, ''));
        }
    }
    // BASIC uppercases keywords but keeps REM text and quoted strings as-is,
    // so compare case-insensitively.
    return out.join('').toUpperCase() === expected.trim().toUpperCase();
}

function atPrompt(screen) {
    const lines = screen.split('\n').map((l) => l.trim()).filter(Boolean);
    return lines.length > 0 && lines[lines.length - 1] === 'Ok';
}

function loadState(file) {
    try {
        const s = JSON.parse(fs.readFileSync(file, 'utf8'));
        if (s && s.version === 1 && s.files && typeof s.files === 'object') {
            return s;
        }
    } catch (e) {
    }
    return { version: 1, files: {} };
}

function saveState(file, state) {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    const tmp = file + '.tmp';
    fs.writeFileSync(tmp, JSON.stringify(state));
    fs.renameSync(tmp, file);
}

module.exports = {
    toWslPath,
    parseProgram,
    effectiveLines,
    toggleCommentText,
    isCommentedText,
    diffProgram,
    pickSpotLines,
    isTypable,
    UNTYPABLE_RE,
    listOutputMatches,
    atPrompt,
    loadState,
    saveState,
};
