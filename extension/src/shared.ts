export const DEFAULT_API_BASE = 'http://127.0.0.1:8765';
export const DEFAULT_WEB_URL = 'http://localhost:5173';

export interface ExtConfig {
  apiBase: string;
  webUrl: string;
  apiToken: string;
}

function normalizeBase(v: unknown, fallback: string): string {
  const s = (typeof v === 'string' ? v : '').trim().replace(/\/+$/, '');
  return s || fallback;
}

export async function getConfig(): Promise<ExtConfig> {
  const stored = await chrome.storage.local.get(['apiBase', 'webUrl', 'apiToken']);
  return {
    apiBase: normalizeBase(stored.apiBase, DEFAULT_API_BASE),
    webUrl: normalizeBase(stored.webUrl, DEFAULT_WEB_URL),
    apiToken: (typeof stored.apiToken === 'string' ? stored.apiToken : '').trim(),
  };
}

export async function saveConfig(patch: Partial<ExtConfig>): Promise<ExtConfig> {
  const cur = await getConfig();
  const next: ExtConfig = {
    apiBase: normalizeBase(patch.apiBase ?? cur.apiBase, DEFAULT_API_BASE),
    webUrl: normalizeBase(patch.webUrl ?? cur.webUrl, DEFAULT_WEB_URL),
    apiToken: (patch.apiToken ?? cur.apiToken).trim(),
  };
  await chrome.storage.local.set(next);
  return next;
}

export async function apiFetch<T = any>(path: string, init?: RequestInit): Promise<T> {
  const cfg = await getConfig();
  const resp = await fetch(`${cfg.apiBase}${path}`, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(cfg.apiToken ? { 'X-BiliVault-Token': cfg.apiToken } : {}),
      ...(init?.headers || {}),
    },
  });
  if (!resp.ok) {
    let detail = resp.statusText;
    try {
      const data = await resp.json();
      detail = data.detail || detail;
    } catch {
      /* ignore */
    }
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return resp.json() as Promise<T>;
}

export async function buildSseUrl(): Promise<string> {
  const cfg = await getConfig();
  const q = cfg.apiToken ? `?token=${encodeURIComponent(cfg.apiToken)}` : '';
  return `${cfg.apiBase}/api/events${q}`;
}

export const BV_RE = /BV[0-9A-Za-z]{10}/;

export function extractVideoRef(url: string): { bvid: string | null; page: number | null } {
  const m = BV_RE.exec(url || '');
  const pMatch = /[?&]p=(\d+)/.exec(url || '');
  return {
    bvid: m ? m[0] : null,
    page: pMatch ? parseInt(pMatch[1], 10) : null,
  };
}

export interface TaskItem {
  id: number;
  bvid: string;
  status: string;
  progress: number;
  error_msg?: string | null;
  video_title?: string | null;
  created_at?: string | null;
}

export interface SubtitleSegment {
  from: number;
  to: number;
  content: string;
}
