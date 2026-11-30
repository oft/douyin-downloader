import type { Server } from 'node:http';

/** Only idle HTTP servers may exit; detached library work keeps the host alive. */
export function attachIdleShutdown(server: Server, { idleMs, busy, onIdle = () => {}, checkMs = Math.min(idleMs, 30_000) }: {
    idleMs: number; busy: () => boolean; onIdle?: () => void | Promise<void>; checkMs?: number;
}) {
    if (!Number.isFinite(idleMs) || idleMs < 0) throw new Error('IDLE_MS 必须是非负毫秒数');
    if (idleMs === 0) return;
    if (!Number.isFinite(checkMs) || checkMs <= 0) throw new Error('空闲检查间隔无效');
    let lastActivity = performance.now(), activeRequests = 0, closing = false;
    server.prependListener('request', (_request, response) => {
        activeRequests++;
        lastActivity = performance.now();
        response.once('close', () => { activeRequests--; lastActivity = performance.now(); });
    });
    const timer = setInterval(() => {
        if (closing) return;
        if (activeRequests || busy()) { lastActivity = performance.now(); return; }
        if (performance.now() - lastActivity < idleMs) return;
        closing = true;
        clearInterval(timer);
        server.close(() => {
            Promise.resolve().then(onIdle).catch(error => console.error('空闲退出清理失败', error));
        });
        server.closeIdleConnections();
    }, checkMs);
    timer.unref();
    server.once('close', () => clearInterval(timer));
}
