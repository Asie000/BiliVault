const BASE = (import.meta as any).env?.VITE_API_BASE || '';
const TOKEN_KEY = 'bilivault_token';
const ENV_TOKEN = ((import.meta as any).env?.VITE_API_TOKEN || '') as string;

// Allow bootstrapping token via ?token=... (e.g. bookmarkable local URL) and strip it from the URL bar.
if (typeof window !== 'undefined') {
  const params = new URLSearchParams(window.location.search);
  const urlToken = params.get('token');
  if (urlToken) {
    try {
      localStorage.setItem(TOKEN_KEY, urlToken);
    } catch {
      /* ignore */
    }
    params.delete('token');
    const qs = params.toString();
    window.history.replaceState({}, '', `${window.location.pathname}${qs ? `?${qs}` : ''}${window.location.hash}`);
  }
}

export function getToken(): string {
  try {
    return localStorage.getItem(TOKEN_KEY) || ENV_TOKEN;
  } catch {
    return ENV_TOKEN;
  }
}

export function setToken(token: string): void {
  try {
    const clean = token.trim();
    if (clean) localStorage.setItem(TOKEN_KEY, clean);
    else localStorage.removeItem(TOKEN_KEY);
  } catch {
    /* ignore */
  }
}

export function withTokenParam(path: string): string {
  const tok = getToken();
  if (!tok) return `${BASE}${path}`;
  const sep = path.includes('?') ? '&' : '?';
  return `${BASE}${path}${sep}token=${encodeURIComponent(tok)}`;
}

export async function api<T = any>(path: string, init?: RequestInit): Promise<T> {
  const tok = getToken();
  const res = await fetch(`${BASE}${path}`, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(tok ? { 'X-BiliVault-Token': tok } : {}),
      ...(init?.headers || {}),
    },
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const j = await res.json();
      detail = j.detail || detail;
    } catch {
      /* ignore */
    }
    const msg = typeof detail === 'string' ? detail : JSON.stringify(detail);
    if (res.status === 401 && typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('bilivault:auth-required'));
    }
    throw new Error(msg);
  }
  return res.json();
}

export const apiBase = BASE;

export function sourceLabel(src?: string): string {
  switch (src) {
    case 'bilibili_api':
      return 'B站官方字幕';
    case 'ai_subtitle':
      return 'B站 AI 字幕';
    case 'local_asr':
      return '本地 Whisper';
    default:
      return '无字幕';
  }
}
