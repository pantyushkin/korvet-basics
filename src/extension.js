'use strict';

const vscode = require('vscode');
const fs = require('fs');
const path = require('path');
const net = require('net');
const { spawn } = require('child_process');
const { McpClient } = require('./mcp');
const {
    toWslPath,
    parseProgram,
    effectiveLines,
    toggleCommentText,
    isCommentedText,
    diffProgram,
    pickSpotLines,
    isTypable,
    listOutputMatches,
    atPrompt,
    loadState,
    saveState,
} = require('./program');

const ERROR_PATTERNS = [
    /НЕТ ОПЕРАНДА В \d+/,
    /НЕОПРЕДЕЛЕННЫЙ НОМЕР СТРОКИ В \d+/,
    /ИНДЕКС ВНЕ ДИАПАЗОНА В \d+/,
    /ВНЕ DATA В \d+/,
    /ДЕЛЕНИЕ НА 0 В \d+/,
    /НЕВЕРНЫЙ ТИП В \d+/,
    /NEXT БЕЗ FOR В \d+/,
    /RETURN БЕЗ GOSUB В \d+/,
    /ПЕРЕПОЛНЕНИЕ В \d+/,
    /ДЛИННАЯ СТРОКА В \d+/,
    /СИНТАКС/i,
    /ОШИБ/i,
    /ERROR IN \d+/i,
    /SYNTAX ERROR/i,
    /UNDEF'D/i,
    /REDIM'D/i,
    /BAD SUBSCRIPT/i,
    /TYPE MISMATCH/i,
    /RETURN WITHOUT/i,
    /OUT OF DATA/i,
    /DIVISION BY ZERO/i,
];

let client = null;
let output = null;
let diagnostics = null;
let statusItem = null;
let statePath = null;
let extDir = null;
let running = false;
let lastError = '';

function cfg() {
    return vscode.workspace.getConfiguration('korvet');
}

function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
}

function log(msg) {
    const t = new Date().toTimeString().slice(0, 8);
    output.appendLine('[' + t + '] ' + msg);
}

function setStatus(state) {
    const texts = {
        disconnected: '$(debug-disconnect) Корвет: отключён',
        connecting: '$(sync~spin) Корвет: подключение…',
        ready: '$(check) Корвет: готов',
        running: '$(play) Корвет: выполнение…',
        error: '$(error) Корвет: ошибка',
    };
    statusItem.text = texts[state] || state;
    statusItem.tooltip = lastError || 'emu80 MCP';
    statusItem.color = state === 'error' ? new vscode.ThemeColor('statusBarItem.errorForeground') : undefined;
    statusItem.show();
}

function mcpEndpoint() {
    const url = cfg().get('mcpUrl') || 'http://127.0.0.1:19781/mcp';
    let host = '127.0.0.1';
    let port = 19781;
    try {
        const u = new URL(url);
        host = u.hostname || host;
        port = u.port ? Number(u.port) : port;
    } catch (e) {
    }
    return { url, host, port };
}

function portOpen(host, port, timeout) {
    return new Promise((resolve) => {
        const sock = net.connect({ host, port });
        let settled = false;
        const done = (ok) => {
            if (settled) {
                return;
            }
            settled = true;
            sock.removeAllListeners();
            sock.destroy();
            resolve(ok);
        };
        sock.setTimeout(timeout || 600);
        sock.on('connect', () => done(true));
        sock.on('error', () => done(false));
        sock.on('timeout', () => done(false));
    });
}

function spawnEmulator() {
    const distro = cfg().get('wslDistro') || 'Ubuntu-26.04';
    let cwd = cfg().get('emuCwd') || '~/emu80';
    const logf = cfg().get('emuLog') || '/tmp/emu80.log';
    if (cwd.startsWith('~/')) {
        cwd = '$HOME/' + cwd.slice(2);
    }
    const cd = /\s/.test(cwd) ? '"' + cwd + '"' : cwd;
    const cmd = 'cd ' + cd + ' && setsid ./Emu80qt-mcp -k >>' + logf + ' 2>&1';
    log('spawn: wsl -d ' + distro + ' -- bash -lc ' + cmd);
    const child = spawn('wsl.exe', ['-d', distro, '--', 'bash', '-lc', cmd], {
        detached: true,
        stdio: 'ignore',
    });
    child.unref();
}

async function ensureConnection(allowSpawn) {
    if (allowSpawn === undefined) {
        allowSpawn = cfg().get('autoSpawn') !== false;
    }
    if (client) {
        try {
            await client.call('sys_info', {}, 4000);
            return client;
        } catch (e) {
            client = null;
        }
    }
    setStatus('connecting');
    const ep = mcpEndpoint();
    try {
        if (!(await portOpen(ep.host, ep.port))) {
            if (!allowSpawn) {
                throw new Error('MCP не отвечает: ' + ep.url);
            }
            log('MCP не отвечает, запускаю эмулятор');
            spawnEmulator();
            const t0 = Date.now();
            while (Date.now() - t0 < 20000 && !(await portOpen(ep.host, ep.port))) {
                await sleep(400);
            }
            if (!(await portOpen(ep.host, ep.port))) {
                throw new Error('эмулятор не поднялся, лог: ' + cfg().get('emuLog'));
            }
        }
        const c = new McpClient(ep.url);
        const t1 = Date.now();
        let last = null;
        while (Date.now() - t1 < 15000) {
            try {
                await c.initialize();
                client = c;
                lastError = '';
                setStatus('ready');
                log('MCP подключён');
                return c;
            } catch (e) {
                last = e;
                await sleep(500);
            }
        }
        throw last || new Error('initialize failed');
    } catch (e) {
        lastError = e.message;
        setStatus('error');
        throw e;
    }
}

async function screenText(mcp) {
    const d = await mcp.call('text_screen', {}, 15000);
    if (d && typeof d === 'object' && d.text) {
        return d.text;
    }
    return String(d || '');
}

async function waitOk(mcp, timeoutMs) {
    const t0 = Date.now();
    while (Date.now() - t0 < timeoutMs) {
        try {
            if (atPrompt(await screenText(mcp))) {
                return true;
            }
        } catch (e) {
        }
        await sleep(300);
    }
    return false;
}

async function ensureOk(mcp) {
    if (atPrompt(await screenText(mcp))) {
        return 'prompt';
    }
    try {
        await mcp.call('kbd_send', { keys: ['enter'], action: 'tap' }, 10000);
        if (await waitOk(mcp, 2000)) {
            return 'enter';
        }
    } catch (e) {
    }
    try {
        await mcp.call('kbd_send', { keys: ['stop'], action: 'tap' }, 10000);
        log('отправлена клавиша СТОП');
        if (await waitOk(mcp, 5000)) {
            return 'stop';
        }
    } catch (e) {
    }
    log('промпт не готов, сброс');
    await mcp.call('emu_reset', { mode: 'fast' }, 60000);
    return (await waitOk(mcp, 8000)) ? 'reset' : null;
}

async function typeLines(mcp, texts, size, progress, label) {
    const text = texts.map((t) => t + '\n').join('');
    const n = text.length;
    let pos = 0;
    while (pos < n) {
        let chunk = text.slice(pos, pos + size);
        if (!chunk.endsWith('\n')) {
            const cut = chunk.lastIndexOf('\n');
            if (cut !== -1 && chunk.length - cut < 40) {
                chunk = chunk.slice(0, cut + 1);
            }
        }
        await mcp.call('kbd_text', { text: chunk }, 600000);
        pos += chunk.length;
        if (progress && n > size) {
            progress.report({ message: label + ' ' + Math.round((100 * pos) / n) + '% (' + pos + '/' + n + ')' });
        }
    }
    return n;
}

async function verifyCache(mcp, cachedLines) {
    const spots = pickSpotLines(cachedLines);
    for (const sp of spots) {
        await mcp.call('kbd_text', { text: 'LIST ' + sp.n + '\n' }, 30000);
        await sleep(400);
        if (!(await waitOk(mcp, 4000))) {
            log('verify: LIST ' + sp.n + ' не выполнился');
            return false;
        }
        if (!listOutputMatches(await screenText(mcp), sp.n, sp.text)) {
            log('verify: строка ' + sp.n + ' не найдена в памяти');
            return false;
        }
    }
    return spots.length > 0;
}

function detectError(screen) {
    for (const re of ERROR_PATTERNS) {
        const m = re.exec(screen);
        if (m) {
            return m[0];
        }
    }
    return null;
}

function findErrorLine(doc, errMsg) {
    const m = /ERROR IN (\d+)/i.exec(errMsg) || /\sВ\s+(\d+)\s*$/.exec(errMsg);
    if (m) {
        const num = Number(m[1]);
        for (let i = 0; i < doc.lineCount; i++) {
            const lm = /^\s*(\d+)/.exec(doc.lineAt(i).text);
            if (lm && Number(lm[1]) === num) {
                return i;
            }
        }
    }
    return 0;
}

function readSource(doc) {
    try {
        const buf = fs.readFileSync(doc.uri.fsPath);
        for (const enc of ['utf-8', 'koi8-r', 'windows-1251']) {
            try {
                return new TextDecoder(enc, { fatal: true }).decode(buf);
            } catch (e) {
            }
        }
        return buf.toString('latin1');
    } catch (e) {
        return doc.getText();
    }
}

async function runFile(uri) {
    if (running) {
        vscode.window.showWarningMessage('Korvet: запуск уже выполняется');
        return;
    }
    let doc = null;
    if (uri && uri.fsPath) {
        doc = await vscode.workspace.openTextDocument(uri);
    } else if (vscode.window.activeTextEditor) {
        doc = vscode.window.activeTextEditor.document;
    }
    if (!doc) {
        vscode.window.showErrorMessage('Korvet: нет открытого файла');
        return;
    }
    if (!/\.bas$/i.test(doc.fileName)) {
        vscode.window.showErrorMessage('Korvet: нужен .bas файл');
        return;
    }
    if (doc.isUntitled) {
        vscode.window.showErrorMessage('Korvet: сначала сохраните файл');
        return;
    }
    running = true;
    let errMsg = null;
    const t0 = Date.now();
    try {
        await vscode.window.withProgress(
            {
                location: vscode.ProgressLocation.Notification,
                title: 'Korvet: запуск ' + path.basename(doc.fileName),
                cancellable: false,
            },
            async (progress) => {
                if (doc.isDirty && !(await doc.save())) {
                    throw new Error('не удалось сохранить файл');
                }
                diagnostics.delete(doc.uri);
                progress.report({ message: 'подключение' });
                const mcp = await ensureConnection();
                try {
                    await mcp.call(
                        'emu_set_property',
                        { object: 'soundMixer', property: 'muted', value: 'yes' },
                        10000
                    );
                } catch (e) {
                }
                progress.report({ message: 'проверка платформы' });
                const info = await mcp.call('sys_info', {}, 15000);
                if (info && info.platform && info.platform !== 'korvet') {
                    progress.report({ message: 'переключение платформы' });
                    await mcp.call('switch_platform', { platform: 'korvet' }, 30000);
                }
                progress.report({ message: 'синхронизация' });
                const ensureHow = await ensureOk(mcp);
                if (!ensureHow) {
                    throw new Error('эмулятор не перешёл в промпт BASIC');
                }
                log('промпт: ' + ensureHow);
                try {
                    await mcp.call('kbd_reset', {}, 10000);
                } catch (e) {
                }

                const source = readSource(doc);
                const parsed = parseProgram(source);
                // Эффективные строки — только они попадают в память BASIC (без ').
                const eff = effectiveLines(parsed.lines);
                const size = cfg().get('chunkSize') || 1200;
                const state = statePath ? loadState(statePath) : { version: 1, files: {} };
                const key = toWslPath(doc.uri.fsPath);
                const cached = state.files[key];

                let mode = 'full';
                let plan = null;
                if (cached && cached.lines && cached.lines.length && parsed.numbered && parsed.lines.length) {
                    progress.report({ message: 'проверка памяти' });
                    if (await verifyCache(mcp, cached.lines)) {
                        mode = 'incremental';
                        plan = diffProgram(cached.lines, eff);
                    }
                }

                const tType = Date.now();
                if (mode === 'full') {
                    progress.report({ message: 'полная загрузка' });
                    await typeLines(mcp, ['NEW'], size, progress, 'NEW');
                    const n = await typeLines(mcp, eff.map((l) => l.text), size, progress, 'печать');
                    log('полная загрузка: ' + eff.length + ' строк, ' + n + ' символов' +
                        (eff.length !== parsed.lines.length
                            ? ' (' + (parsed.lines.length - eff.length) + ' закомментировано)'
                            : ''));
                } else {
                    const parts = [];
                    if (plan.removed.length) {
                        progress.report({ message: 'удаление строк' });
                        await typeLines(mcp, plan.removed.map((n) => 'DELETE ' + n), size, progress, 'удаление');
                        parts.push('удалено ' + plan.removed.length);
                    }
                    if (plan.changed.length) {
                        progress.report({ message: 'изменение строк' });
                        const n = await typeLines(mcp, plan.changed.map((l) => l.text), size, progress, 'печать дельты');
                        parts.push('изменено ' + plan.changed.length + ' (' + n + ' симв.)');
                        // kbd_text не умеет _ { } ~ Ё ё Ъ ъ — такие строки
                        // в памяти окажутся искажёнными (см. program.js).
                        const bad = plan.changed.filter((l) => !isTypable(l.text));
                        if (bad.length) {
                            parts.push('искажённые строки: ' + bad.map((l) => l.n).join(', '));
                        }
                    }
                    log('инкрементально: ' + (parts.join(', ') || 'без изменений') +
                        ', без изменений ' + plan.unchanged);
                }

                state.files[key] = { lines: eff };
                if (statePath) {
                    try {
                        saveState(statePath, state);
                    } catch (e) {
                        log('state save failed: ' + e.message);
                    }
                }

                const typeSec = (Date.now() - tType) / 1000;
                progress.report({ message: 'RUN' });
                await mcp.call('kbd_text', { text: 'RUN\n' }, 60000);
                await sleep(1000);
                const screen = await screenText(mcp);
                const tail = screen.split('\n').slice(-24).join('\n');
                if (tail.trim()) {
                    log('---- экран ----');
                    log(tail);
                    log('----------------');
                }
                errMsg = detectError(screen);
                const totalSec = (Date.now() - t0) / 1000;
                log('набор ' + typeSec.toFixed(1) + 'с, всего ' + totalSec.toFixed(1) + 'с');
            }
        );
        setStatus('ready');
        if (errMsg) {
            const line = findErrorLine(doc, errMsg);
            const range = new vscode.Range(line, 0, line, doc.lineAt(line).text.length);
            diagnostics.set(doc.uri, [
                new vscode.Diagnostic(range, errMsg, vscode.DiagnosticSeverity.Error),
            ]);
            vscode.window.showErrorMessage('Korvet: ' + errMsg);
        }
    } catch (e) {
        lastError = e.message;
        setStatus('error');
        log('error: ' + e.message);
        vscode.window.showErrorMessage('Korvet: ' + e.message);
    } finally {
        running = false;
    }
}

async function connectCommand() {
    try {
        const mcp = await ensureConnection();
        const info = await mcp.call('sys_info', {}, 10000);
        vscode.window.showInformationMessage('Korvet: подключён (' + ((info && info.platform) || '?') + ')');
    } catch (e) {
        vscode.window.showErrorMessage('Korvet: ' + e.message);
    }
}

async function showScreen() {
    try {
        const mcp = await ensureConnection();
        const text = await screenText(mcp);
        output.appendLine('---- экран ' + new Date().toTimeString().slice(0, 8) + ' ----');
        output.appendLine(text);
        output.show(true);
    } catch (e) {
        vscode.window.showErrorMessage('Korvet: ' + e.message);
    }
}

async function resetEmulator() {
    try {
        const mcp = await ensureConnection();
        setStatus('running');
        await mcp.call('emu_reset', { mode: 'fast' }, 60000);
        await waitOk(mcp, 8000);
        setStatus('ready');
        log('сброс выполнен');
    } catch (e) {
        lastError = e.message;
        setStatus('error');
        vscode.window.showErrorMessage('Korvet: ' + e.message);
    }
}

/**
 * Toggle комментария ' по Ctrl+/ для выделенных строк (или текущей).
 * Стандартная семантика VS Code: если все непустые выделенные строки уже
 * закомментированы — раскомментировать все, иначе — закомментировать все.
 */
function toggleComment() {
    const editor = vscode.window.activeTextEditor;
    if (!editor) {
        return;
    }
    const doc = editor.document;
    const linesToToggle = new Set();
    for (const sel of editor.selections) {
        const start = sel.start.line;
        const end = sel.end.line;
        for (let i = start; i <= end; i++) {
            linesToToggle.add(i);
        }
    }
    if (!linesToToggle.size) {
        return;
    }

    // Решаем направление: комментировать или раскомментировать.
    const nonEmpty = [...linesToToggle].filter((i) => doc.lineAt(i).text.trim() !== '');
    const allCommented = nonEmpty.length > 0 && nonEmpty.every((i) => isCommentedText(doc.lineAt(i).text));
    const toComment = !allCommented;

    const edits = [];
    for (const i of [...linesToToggle].sort((a, b) => a - b)) {
        const line = doc.lineAt(i);
        const text = line.text;
        if (text.trim() === '') {
            continue; // пустые строки не трогаем
        }
        const isC = isCommentedText(text);
        if (toComment && !isC) {
            edits.push(
                vscode.TextEdit.replace(
                    new vscode.Range(i, 0, i, text.length),
                    toggleCommentText(text)
                )
            );
        } else if (!toComment && isC) {
            edits.push(
                vscode.TextEdit.replace(
                    new vscode.Range(i, 0, i, text.length),
                    toggleCommentText(text)
                )
            );
        }
    }

    if (!edits.length) {
        return;
    }
    editor.edit((editBuilder) => {
        for (const e of edits) {
            editBuilder.replace(e.range, e.newText);
        }
    }, { undoStopBefore: true, undoStopAfter: true });
}

/**
 * Быстрая загрузка .bas в ОЗУ через upload.py --mem.
 */
async function uploadMem(doReset) {
    if (running) {
        vscode.window.showWarningMessage('Korvet: запуск уже выполняется');
        return;
    }
    let doc = null;
    if (vscode.window.activeTextEditor) {
        doc = vscode.window.activeTextEditor.document;
    }
    if (!doc) {
        vscode.window.showErrorMessage('Korvet: нет открытого файла');
        return;
    }
    if (!/\.bas$/i.test(doc.fileName)) {
        vscode.window.showErrorMessage('Korvet: нужен .bas файл');
        return;
    }
    if (doc.isUntitled) {
        vscode.window.showErrorMessage('Korvet: сначала сохраните файл');
        return;
    }
    running = true;
    try {
        if (doc.isDirty && !(await doc.save())) {
            throw new Error('не удалось сохранить файл');
        }
        await vscode.window.withProgress(
            {
                location: vscode.ProgressLocation.Notification,
                title: 'Korvet: загрузка в ОЗУ ' + path.basename(doc.fileName),
                cancellable: false,
            },
            async (progress) => {
                progress.report({ message: 'загрузка через upload.py' });
                const result = await spawnUpload(doc.uri.fsPath, doReset, extDir);
                if (result.code !== 0) {
                    throw new Error('upload.py: ' + result.stderr);
                }
                log('загрузка завершена: ' + result.stdout);
                // uploadMem пишет ОЗУ мимо runFile — без этого кэш отстаёт
                // от эмулятора, и следующий Ctrl+Alt+R уходит в полную
                // загрузку, хотя файл уже в памяти.
                if (statePath) {
                    try {
                        const parsed = parseProgram(readSource(doc));
                        const state = loadState(statePath);
                        state.files[toWslPath(doc.uri.fsPath)] = {
                            lines: effectiveLines(parsed.lines),
                        };
                        saveState(statePath, state);
                        log('state.json обновлён: ' + path.basename(doc.fileName));
                    } catch (e) {
                        log('state save failed: ' + e.message);
                    }
                }
            }
        );
        vscode.window.showInformationMessage('Korvet: загружено в ОЗУ — ' + path.basename(doc.fileName));
    } catch (e) {
        vscode.window.showErrorMessage('Korvet: ' + e.message);
    } finally {
        running = false;
    }
}

function spawnUpload(fsPath, doReset, extDir) {
    return new Promise((resolve) => {
        const distro = cfg().get('wslDistro') || 'Ubuntu-26.04';
        const wslFile = toWslPath(fsPath);
        const args = ['upload.py', wslFile, '--mem'];
        if (!doReset) {
            args.push('--no-reset');
        }
        const cmd = 'cd ' + extDir + ' && python3 ' + args.join(' ');
        log('upload: wsl -d ' + distro + ' -- bash -lc ' + cmd);
        const child = spawn('wsl.exe', ['-d', distro, '--', 'bash', '-lc', cmd], {
            stdio: ['pipe', 'pipe', 'pipe'],
        });
        let stdout = '';
        let stderr = '';
        child.stdout.on('data', (d) => { stdout += d; });
        child.stderr.on('data', (d) => { stderr += d; });
        child.on('close', (code) => {
            resolve({ code: code || 0, stdout, stderr });
        });
    });
}

function activate(context) {
    output = vscode.window.createOutputChannel('Korvet');
    diagnostics = vscode.languages.createDiagnosticCollection('korvet');
    statusItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 100);
    statusItem.command = 'korvet.connect';
    statePath = path.join(context.globalStorageUri.fsPath, 'state.json');
    extDir = context.extensionPath;
    context.subscriptions.push(output, diagnostics, statusItem);
    context.subscriptions.push(vscode.commands.registerCommand('korvet.runFile', (uri) => runFile(uri)));
    context.subscriptions.push(vscode.commands.registerCommand('korvet.connect', connectCommand));
    context.subscriptions.push(vscode.commands.registerCommand('korvet.showScreen', showScreen));
    context.subscriptions.push(vscode.commands.registerCommand('korvet.reset', resetEmulator));
    context.subscriptions.push(vscode.commands.registerCommand('korvet.toggleComment', toggleComment));
    context.subscriptions.push(vscode.commands.registerCommand('korvet.uploadMem', () => uploadMem(true)));
    context.subscriptions.push(vscode.commands.registerCommand('korvet.uploadMemNoReset', () => uploadMem(false)));
    setStatus('disconnected');
    ensureConnection(false).catch(() => {
        lastError = '';
        setStatus('disconnected');
    });
}

function deactivate() {
}

module.exports = { activate, deactivate };
