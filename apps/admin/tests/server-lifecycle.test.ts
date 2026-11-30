import assert from 'node:assert/strict';
import { once } from 'node:events';
import { createServer, request } from 'node:http';
import { setTimeout as delay } from 'node:timers/promises';
import { test } from 'node:test';
import { attachIdleShutdown } from '../util/server-lifecycle.ts';

test('an idle server closes and runs cleanup after serving its final request', async t => {
    let cleaned = false, busy = true;
    const server = createServer((_req, res) => res.end('ok'));
    t.after(() => { server.closeAllConnections(); server.close(); });
    attachIdleShutdown(server, { idleMs: 60, checkMs: 10, busy: () => busy, onIdle: () => { cleaned = true; } });
    server.listen(0, '127.0.0.1'); await once(server, 'listening');
    const closed = once(server, 'close');
    assert.equal(await (await fetch(`http://127.0.0.1:${(server.address() as { port: number }).port}`)).text(), 'ok');
    busy = false;
    await Promise.race([closed, delay(2000).then(() => { throw new Error('idle close timed out'); })]);
    await delay(0);
    assert.equal(cleaned, true);
});

test('background tasks and open responses prevent shutdown, then receive a full idle grace', async t => {
    let busy = true;
    const server = createServer((_req, res) => { res.writeHead(200); res.write('start'); });
    t.after(() => { server.closeAllConnections(); server.close(); });
    attachIdleShutdown(server, { idleMs: 60, checkMs: 10, busy: () => busy });
    server.listen(0, '127.0.0.1'); await once(server, 'listening');
    await delay(160);
    assert.equal(server.listening, true, 'a background download/import cannot be interrupted');
    const client = request({ host: '127.0.0.1', port: (server.address() as { port: number }).port, agent: false });
    client.on('error', () => {});
    const response = once(client, 'response'); client.end(); await response;
    busy = false;
    await delay(160);
    assert.equal(server.listening, true, 'a streaming response cannot be interrupted');
    client.destroy();
    await delay(20);
    assert.equal(server.listening, true, 'idle grace starts after the request closes');
    const closed = once(server, 'close');
    await Promise.race([closed, delay(2000).then(() => { throw new Error('idle close timed out'); })]);
});

test('manual servers stay resident unless an idle timeout is configured', async t => {
    const server = createServer((_req, res) => res.end());
    t.after(() => server.close());
    attachIdleShutdown(server, { idleMs: 0, busy: () => false });
    assert.throws(() => attachIdleShutdown(server, { idleMs: NaN, busy: () => false }), /IDLE_MS/);
    server.listen(0, '127.0.0.1'); await once(server, 'listening');
    await delay(100);
    assert.equal(server.listening, true);
});
