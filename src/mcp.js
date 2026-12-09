'use strict';

class McpClient {
    constructor(url) {
        this.url = url;
        this.session = null;
        this.id = 0;
    }

    async post(payload, timeoutMs) {
        const headers = {
            'Content-Type': 'application/json',
            'Accept': 'application/json, text/event-stream',
        };
        if (this.session) {
            headers['Mcp-Session-Id'] = this.session;
        }
        const resp = await fetch(this.url, {
            method: 'POST',
            headers,
            body: JSON.stringify(payload),
            signal: AbortSignal.timeout(timeoutMs || 600000),
        });
        const sid = resp.headers.get('mcp-session-id');
        if (sid) {
            this.session = sid;
        }
        let body = await resp.text();
        if (!body.trim()) {
            return null;
        }
        const head = body.trimStart();
        if (head.startsWith('event:') || head.startsWith('data:')) {
            for (const line of body.split(/\r?\n/)) {
                if (line.startsWith('data:')) {
                    body = line.slice(5).trim();
                    break;
                }
            }
        }
        return JSON.parse(body);
    }

    async initialize() {
        const r = await this.post({
            jsonrpc: '2.0',
            id: ++this.id,
            method: 'initialize',
            params: {
                protocolVersion: '2024-11-05',
                capabilities: {},
                    clientInfo: { name: 'vscode-korvet', version: '0.4.1' },
            },
        }, 15000);
        if (!r || r.error) {
            throw new Error('MCP initialize failed: ' + JSON.stringify(r));
        }
        try {
            await this.post({ jsonrpc: '2.0', method: 'notifications/initialized', params: {} }, 5000);
        } catch (e) {
        }
        return r.result;
    }

    async call(name, args, timeoutMs) {
        const r = await this.post({
            jsonrpc: '2.0',
            id: ++this.id,
            method: 'tools/call',
            params: { name, arguments: args || {} },
        }, timeoutMs || 600000);
        if (!r) {
            throw new Error('empty MCP response for ' + name);
        }
        if (r.error) {
            throw new Error(name + ': ' + JSON.stringify(r.error));
        }
        const res = r.result;
        if (res.isError) {
            const text = res.content && res.content[0] && res.content[0].text;
            throw new Error(name + ': ' + (text || 'tool error'));
        }
        const items = res.content || [];
        if (items[0] && items[0].type === 'text') {
            try {
                return JSON.parse(items[0].text);
            } catch (e) {
                return items[0].text;
            }
        }
        return res;
    }
}

module.exports = { McpClient };
