import assert from 'node:assert/strict';
import { test } from 'node:test';
import worker from './worker.mjs';

const request = (path, method = 'GET') => new Request('https://catalog.example' + path, {
    method, headers: { 'CF-Connecting-IP': '192.0.2.1' },
});

test('only allowlisted catalog requests reach CurseForge', async () => {
    const originalFetch = globalThis.fetch;
    const env = {
        CURSEFORGE_API_KEY: 'test-key',
        BROWSER_RATE_LIMIT: { limit: async () => ({ success: true }) },
    };
    let calls = 0;
    globalThis.fetch = async (url, options) => {
        calls++;
        assert.equal(options.headers['x-api-key'], 'test-key');
        assert.equal(options.redirect, 'manual');
        const path = new URL(url);
        assert.equal(path.origin, 'https://api.curseforge.com');
        if (calls === 1) {
            assert.equal(path.pathname, '/v1/mods/search');
            assert.equal(path.searchParams.get('gameId'), '432');
            assert.equal(path.searchParams.get('classId'), '4471');
            assert.equal(path.searchParams.get('searchFilter'), 'A & B');
        } else {
            assert.equal(path.pathname, '/v1/mods/123/files');
            assert.equal(path.searchParams.get('modLoaderType'), '4');
        }
        return Response.json({ data: [{ id: 123 }], pagination: { index: 0 } });
    };
    try {
        for (const path of ['/v1/search?type=modpack&query=A%20%26%20B', '/v1/projects/123/files?loader=fabric']) {
            const result = await worker.fetch(request(path), env);
            assert.equal(result.status, 200);
            assert.deepEqual((await result.json()).data, [{ id: 123 }]);
        }
        assert.equal((await worker.fetch(request('/anything'), env)).status, 400);
        assert.equal((await worker.fetch(request('/v1/search?type=__proto__'), env)).status, 400);
        assert.equal((await worker.fetch(request('/v1/search', 'POST'), env)).status, 405);
        assert.equal((await worker.fetch(request('/v1/search'), {})).status, 503);
        env.BROWSER_RATE_LIMIT.limit = async () => ({ success: false });
        assert.equal((await worker.fetch(request('/v1/search'), env)).status, 429);
        assert.equal(calls, 2);
    } finally {
        globalThis.fetch = originalFetch;
    }
});
