const API = 'https://api.curseforge.com/v1';
const CLASSES = { mod: 6, modpack: 4471, resourcepack: 12, shader: 6552 };
const LOADERS = { forge: 1, fabric: 4, quilt: 5, neoforge: 6 };
const SORT = { relevance: 1, downloads: 6, updated: 3 };
const ID = '[1-9][0-9]{0,9}';
const PROJECT = new RegExp('^/v1/projects/(' + ID + ')(/files)?$');

function response(data, status = 200) {
    return Response.json(data, {
        status,
        headers: { 'Cache-Control': 'no-store' },
    });
}

function upstreamRoute(url) {
    const input = url.searchParams;
    const query = new URLSearchParams({ pageSize: '20' });
    const offset = input.get('offset') ?? '0';
    if (!/^\d{1,4}$/.test(offset)) return null;
    query.set('index', offset);

    const version = input.get('version');
    if (version) {
        if (!/^[a-zA-Z0-9._-]{1,40}$/.test(version)) return null;
        query.set('gameVersion', version);
    }
    const loader = input.get('loader');
    if (loader) {
        if (!Object.hasOwn(LOADERS, loader)) return null;
        query.set('modLoaderType', String(LOADERS[loader]));
    }

    if (url.pathname === '/v1/search') {
        const kind = input.get('type') ?? 'mod';
        const sort = input.get('sort') ?? 'relevance';
        const phrase = input.get('query') ?? '';
        if (!Object.hasOwn(CLASSES, kind) || !Object.hasOwn(SORT, sort) || phrase.length > 120) return null;
        query.set('gameId', '432');
        query.set('classId', String(CLASSES[kind]));
        query.set('searchFilter', phrase);
        query.set('sortField', String(SORT[sort]));
        query.set('sortOrder', 'desc');
        return '/mods/search?' + query;
    }
    const project = PROJECT.exec(url.pathname);
    if (!project) return null;
    return '/mods/' + project[1] + (project[2] ? '/files?' + query : '');
}

export default {
    async fetch(request, env) {
        if (request.method !== 'GET') return response({ error: 'Method not allowed.' }, 405);
        const route = upstreamRoute(new URL(request.url));
        if (!route) return response({ error: 'Invalid CurseForge browser request.' }, 400);
        if (!env.CURSEFORGE_API_KEY || !env.BROWSER_RATE_LIMIT) {
            return response({ error: 'The CurseForge browser service is unavailable.' }, 503);
        }

        const client = request.headers.get('CF-Connecting-IP');
        if (!client || !(await env.BROWSER_RATE_LIMIT.limit({ key: client })).success) {
            return response({ error: 'Too many CurseForge requests. Try again shortly.' }, 429);
        }

        let upstream;
        try {
            upstream = await fetch(API + route, {
                headers: { 'x-api-key': env.CURSEFORGE_API_KEY.trim(), Accept: 'application/json' },
                redirect: 'manual',
                signal: AbortSignal.timeout(12000),
            });
            if (upstream.status === 404) return response({ error: 'CurseForge project not found.' }, 404);
            if (upstream.status === 429) return response({ error: 'CurseForge rate limit reached.' }, 429);
            if (upstream.status === 401 || upstream.status === 403) {
                return response({ error: 'CurseForge rejected the catalog credentials.', code: 'CURSEFORGE_AUTH' }, 502);
            }
            if (upstream.status === 400) {
                return response({ error: 'CurseForge rejected the catalog filters.', code: 'CURSEFORGE_FILTERS' }, 400);
            }
            if (!upstream.ok) return response({
                error: 'CurseForge could not complete the request.',
                upstream_status: upstream.status,
            }, 502);
            const { data, pagination } = await upstream.json();
            return response({ data, pagination });
        } catch (error) {
            const message = String(error?.message ?? '');
            const code = upstream ? 'CURSEFORGE_RESPONSE'
                : /header|byte.?string/i.test(message) ? 'CURSEFORGE_HEADER'
                : /timeout|abort/i.test(message) ? 'CURSEFORGE_TIMEOUT'
                : 'CURSEFORGE_CONNECTION';
            return response({ error: 'CurseForge could not complete the request.', code }, 502);
        }
    },
};
