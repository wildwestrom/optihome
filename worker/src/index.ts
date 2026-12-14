export interface Env {
  ASSETS: Fetcher;
  PROXY_ENABLED?: string;
  GEMINI_API_KEY?: string;
  ANTHROPIC_API_KEY?: string;
  TRAVELTIME_APP_ID?: string;
  TRAVELTIME_API_KEY?: string;
  NAVER_NCP_API_KEY_ID?: string;
  NAVER_NCP_API_KEY?: string;
  LIQUID_API_KEY?: string;
  TYPESAFE_API_KEY?: string;
}

const CLIENT_HEADER = 'x-optihome-client';
const CLIENT_VALUE = 'optihome-mv3';
const MAX_POST_BYTES = 128 * 1024;
const ANTHROPIC_API_VERSION = '2023-06-01';

const ALLOWED_GEMINI_MODELS = new Set([
  'gemini-4-hydrogen',
  'gemini-2.5-flash',
  'gemini-2.5-pro',
  'gemini-2.0-flash',
]);

const ALLOWED_ANTHROPIC_MODELS = new Set([
  'claude-haiku-5-5',
  'claude-3-5-haiku-latest',
  'claude-3-5-sonnet-latest',
]);

const ALLOWED_LIQUID_MODELS = new Set(['d1.3-ultra']);

const ALLOWED_JEV_MODELS = new Set(['jev-latest']);

function corsHeaders(request: Request): Record<string, string> {
  const origin = request.headers.get('Origin') ?? '';
  const allowOrigin = origin.startsWith('chrome-extension://') ? origin : '*';
  return {
    'Access-Control-Allow-Origin': allowOrigin,
    'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
    'Access-Control-Allow-Headers': 'Content-Type, Accept, X-OptiHome-Client',
    'Access-Control-Max-Age': '86400',
    Vary: 'Origin',
  };
}

function jsonResponse(
  request: Request,
  body: Record<string, unknown>,
  status = 200,
): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      'Content-Type': 'application/json; charset=utf-8',
      ...corsHeaders(request),
    },
  });
}

function isAuthorizedClient(request: Request): boolean {
  if (request.headers.get(CLIENT_HEADER) !== CLIENT_VALUE) {
    return false;
  }
  const origin = request.headers.get('Origin');
  if (origin && !origin.startsWith('chrome-extension://')) {
    return false;
  }
  return true;
}

async function readBoundedText(request: Request): Promise<string | null> {
  const contentLength = Number(request.headers.get('Content-Length') ?? '0');
  if (Number.isFinite(contentLength) && contentLength > MAX_POST_BYTES) {
    return null;
  }
  const buf = await request.arrayBuffer();
  if (buf.byteLength > MAX_POST_BYTES) {
    return null;
  }
  return new TextDecoder().decode(buf);
}

async function relayUpstream(request: Request, upstream: Response): Promise<Response> {
  const headers = new Headers(corsHeaders(request));
  const contentType = upstream.headers.get('Content-Type');
  if (contentType) {
    headers.set('Content-Type', contentType);
  }
  return new Response(upstream.body, {
    status: upstream.status,
    statusText: upstream.statusText,
    headers,
  });
}

async function handleSystemOneProxy(
  request: Request,
  config: {
    readonly apiKey: string | undefined;
    readonly keyName: string;
    readonly allowedModels: ReadonlySet<string>;
    readonly upstreamUrl: string;
  },
): Promise<Response> {
  const apiKey = config.apiKey?.trim();
  if (!apiKey) {
    return jsonResponse(request, { error: { message: `Proxy missing ${config.keyName}.` } }, 503);
  }
  const rawBody = await readBoundedText(request);
  if (rawBody === null) {
    return jsonResponse(request, { error: { message: 'Request body too large.' } }, 413);
  }
  let parsed: Record<string, unknown>;
  try {
    parsed = JSON.parse(rawBody) as Record<string, unknown>;
  } catch {
    return jsonResponse(request, { error: { message: 'Invalid JSON body.' } }, 400);
  }
  const model = typeof parsed.model === 'string' ? parsed.model : '';
  if (!config.allowedModels.has(model)) {
    return jsonResponse(request, { error: { message: `Model "${model}" is not allowed.` } }, 400);
  }
  const upstream = await fetch(config.upstreamUrl, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'application/json',
      Authorization: `Bearer ${apiKey}`,
    },
    body: rawBody,
  });
  return relayUpstream(request, upstream);
}

async function handleApiRequest(request: Request, env: Env, url: URL): Promise<Response> {
  if (request.method === 'OPTIONS') {
    return new Response(null, { status: 204, headers: corsHeaders(request) });
  }

  if (env.PROXY_ENABLED === 'false') {
    return jsonResponse(
      request,
      { error: { message: 'OptiHome demo proxy is disabled. Configure your own API keys in Settings.' } },
      503,
    );
  }

  if (!isAuthorizedClient(request)) {
    return jsonResponse(request, { error: { message: 'Unauthorized client.' } }, 403);
  }

  // 1. Gemini: POST /api/gemini/:model
  if (url.pathname.startsWith('/api/gemini/') && request.method === 'POST') {
    let model: string;
    try {
      model = decodeURIComponent(url.pathname.slice('/api/gemini/'.length));
    } catch {
      return jsonResponse(request, { error: { message: 'Malformed model path.' } }, 400);
    }
    if (!ALLOWED_GEMINI_MODELS.has(model)) {
      return jsonResponse(request, { error: { message: `Model "${model}" is not allowed.` } }, 400);
    }
    const apiKey = env.GEMINI_API_KEY?.trim();
    if (!apiKey) {
      return jsonResponse(request, { error: { message: 'Proxy missing GEMINI_API_KEY.' } }, 503);
    }
    const rawBody = await readBoundedText(request);
    if (rawBody === null) {
      return jsonResponse(request, { error: { message: 'Request body too large.' } }, 413);
    }
    const upstream = await fetch(
      `https://generativelanguage.googleapis.com/v1beta/models/${encodeURIComponent(model)}:generateContent`,
      {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'x-goog-api-key': apiKey,
        },
        body: rawBody,
      },
    );
    return relayUpstream(request, upstream);
  }

  // 2. Anthropic: POST /api/anthropic
  if (url.pathname === '/api/anthropic' && request.method === 'POST') {
    const apiKey = env.ANTHROPIC_API_KEY?.trim();
    if (!apiKey) {
      return jsonResponse(request, { error: { message: 'Proxy missing ANTHROPIC_API_KEY.' } }, 503);
    }
    const rawBody = await readBoundedText(request);
    if (rawBody === null) {
      return jsonResponse(request, { error: { message: 'Request body too large.' } }, 413);
    }
    let parsed: Record<string, unknown>;
    try {
      parsed = JSON.parse(rawBody) as Record<string, unknown>;
    } catch {
      return jsonResponse(request, { error: { message: 'Invalid JSON body.' } }, 400);
    }
    const model = typeof parsed.model === 'string' ? parsed.model : '';
    if (!ALLOWED_ANTHROPIC_MODELS.has(model)) {
      return jsonResponse(request, { error: { message: `Model "${model}" is not allowed.` } }, 400);
    }
    const requestedMax = typeof parsed.max_tokens === 'number' ? parsed.max_tokens : 1024;
    const safeBody = JSON.stringify({
      ...parsed,
      max_tokens: Math.min(Math.max(1, Math.floor(requestedMax)), 2048),
    });
    const upstream = await fetch('https://api.anthropic.com/v1/messages', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'x-api-key': apiKey,
        'anthropic-version': ANTHROPIC_API_VERSION,
      },
      body: safeBody,
    });
    return relayUpstream(request, upstream);
  }

  // 3. TravelTime: POST /api/traveltime
  if (url.pathname === '/api/traveltime' && request.method === 'POST') {
    const appId = env.TRAVELTIME_APP_ID?.trim();
    const apiKey = env.TRAVELTIME_API_KEY?.trim();
    if (!appId || !apiKey) {
      return jsonResponse(request, { error: { message: 'Proxy missing TravelTime credentials.' } }, 503);
    }
    const rawBody = await readBoundedText(request);
    if (rawBody === null) {
      return jsonResponse(request, { error: { message: 'Request body too large.' } }, 413);
    }
    const upstream = await fetch('https://api.traveltimeapp.com/v4/time-map', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'application/geo+json',
        'X-Application-Id': appId,
        'X-Api-Key': apiKey,
      },
      body: rawBody,
    });
    return relayUpstream(request, upstream);
  }

  // 4. Naver Geocoding: GET /api/naver-geocode?query=...
  if (url.pathname === '/api/naver-geocode' && request.method === 'GET') {
    const clientId = env.NAVER_NCP_API_KEY_ID?.trim();
    const clientSecret = env.NAVER_NCP_API_KEY?.trim();
    if (!clientId || !clientSecret) {
      return jsonResponse(request, { error: { message: 'Proxy missing Naver Geocoding credentials.' } }, 503);
    }
    const query = (url.searchParams.get('query') ?? '').trim();
    if (!query || query.length > 200) {
      return jsonResponse(request, { error: { message: 'Invalid geocode query.' } }, 400);
    }
    const upstreamUrl = `https://maps.apigw.ntruss.com/map-geocode/v2/geocode?${new URLSearchParams({ query }).toString()}`;
    const upstream = await fetch(upstreamUrl, {
      method: 'GET',
      headers: {
        'X-NCP-APIGW-API-KEY-ID': clientId,
        'X-NCP-APIGW-API-KEY': clientSecret,
        Accept: 'application/json',
      },
    });
    return relayUpstream(request, upstream);
  }

  // 5. Liquid System One: POST /api/liquid
  if (url.pathname === '/api/liquid' && request.method === 'POST') {
    return handleSystemOneProxy(request, {
      apiKey: env.LIQUID_API_KEY,
      keyName: 'LIQUID_API_KEY',
      allowedModels: ALLOWED_LIQUID_MODELS,
      upstreamUrl: 'https://api.liquid.ai/decisions/v1/systemone',
    });
  }

  // 6. TypeSafe Jev System One: POST /api/jev
  if (url.pathname === '/api/jev' && request.method === 'POST') {
    return handleSystemOneProxy(request, {
      apiKey: env.TYPESAFE_API_KEY,
      keyName: 'TYPESAFE_API_KEY',
      allowedModels: ALLOWED_JEV_MODELS,
      upstreamUrl: 'https://api.typesafe.ai/v1/systemone',
    });
  }

  return jsonResponse(request, { error: { message: 'Not found.' } }, 404);
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);

    if (url.pathname === '/health') {
      return jsonResponse(request, {
        ok: true,
        proxyEnabled: env.PROXY_ENABLED !== 'false',
        configured: {
          gemini: Boolean(env.GEMINI_API_KEY?.trim()),
          anthropic: Boolean(env.ANTHROPIC_API_KEY?.trim()),
          travelTime: Boolean(env.TRAVELTIME_APP_ID?.trim() && env.TRAVELTIME_API_KEY?.trim()),
          naverGeocode: Boolean(
            env.NAVER_NCP_API_KEY_ID?.trim() && env.NAVER_NCP_API_KEY?.trim(),
          ),
          liquid: Boolean(env.LIQUID_API_KEY?.trim()),
          jev: Boolean(env.TYPESAFE_API_KEY?.trim()),
        },
      });
    }

    if (url.pathname.startsWith('/api/')) {
      return handleApiRequest(request, env, url);
    }

    return env.ASSETS.fetch(request);
  },
};
