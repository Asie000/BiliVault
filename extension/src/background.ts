import { apiFetch, getConfig } from './shared';

async function configureSidePanel() {
  try {
    await chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true });
  } catch (e) {
    console.warn('setPanelBehavior failed', e);
  }
}

chrome.runtime.onInstalled.addListener(() => {
  configureSidePanel();
  syncCookiesToBackend().catch(() => undefined);
});

chrome.runtime.onStartup.addListener(() => {
  configureSidePanel();
  syncCookiesToBackend().catch(() => undefined);
});

configureSidePanel();

async function syncCookiesToBackend() {
  const all = await chrome.cookies.getAll({ domain: 'bilibili.com' });
  const allowed = new Set(['SESSDATA', 'bili_jct', 'buvid3', 'buvid4', 'b_nut', 'DedeUserID']);
  const map: Record<string, string> = {};
  const cookieDetails: any[] = [];
  for (const c of all) {
    if (allowed.has(c.name)) {
      map[c.name] = c.value;
      cookieDetails.push({
        name: c.name,
        value: c.value,
        domain: c.domain,
        path: c.path,
        secure: c.secure,
        expirationDate: c.expirationDate,
      });
    }
  }
  if (!map.SESSDATA) {
    return {
      ok: false,
      message: '未检测到 SESSDATA：请先在 Chrome 中登录 bilibili.com 后再同步。',
    };
  }
  const res = await apiFetch('/api/auth/cookies', {
    method: 'POST',
    body: JSON.stringify({
      sessdata: map.SESSDATA,
      bili_jct: map.bili_jct || '',
      buvid3: map.buvid3 || '',
      cookie: Object.entries(map)
        .map(([k, v]) => `${k}=${v}`)
        .join('; '),
      cookie_details: cookieDetails,
    }),
  });
  await chrome.storage.local.set({ lastCookieSync: Date.now() });
  return { ok: true, message: 'Cookie 同步成功', login: res.login };
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  (async () => {
    try {
      switch (msg?.type) {
        case 'SYNC_COOKIES': {
          sendResponse(await syncCookiesToBackend());
          break;
        }
        case 'GET_STATUS': {
          const status = await apiFetch('/api/auth/status');
          sendResponse({ backendOnline: true, ...status });
          break;
        }
        case 'SUBMIT_TASKS': {
          const res = await apiFetch('/api/tasks', {
            method: 'POST',
            body: JSON.stringify(msg.payload || {}),
          });
          sendResponse({ ok: true, data: res });
          break;
        }
        case 'GET_TASKS': {
          const res = await apiFetch('/api/tasks?limit=50');
          sendResponse({ ok: true, items: res.items });
          break;
        }
        case 'GET_VIDEO': {
          try {
            const res = await apiFetch(`/api/videos/${encodeURIComponent(msg.bvid)}`);
            sendResponse({ ok: true, data: res });
          } catch (e: any) {
            sendResponse({ ok: false, message: e.message });
          }
          break;
        }
        case 'RETRY_TASK': {
          const res = await apiFetch(`/api/tasks/${msg.id}/retry`, {
            method: 'POST',
            body: JSON.stringify({ force: !!msg.force }),
          });
          sendResponse({ ok: true, data: res });
          break;
        }
        case 'CANCEL_TASK': {
          const res = await apiFetch(`/api/tasks/${msg.id}/cancel`, { method: 'POST' });
          sendResponse({ ok: true, data: res });
          break;
        }
        case 'OPEN_WEB': {
          const cfg = await getConfig();
          await chrome.tabs.create({ url: msg.url || cfg.webUrl });
          sendResponse({ ok: true });
          break;
        }
        default:
          sendResponse({ ok: false, message: '未知消息类型' });
      }
    } catch (e: any) {
      sendResponse({
        ok: false,
        backendOnline: false,
        message: e?.message || '无法连接本地后端 (127.0.0.1:8765)，请确认已启动后端服务。',
      });
    }
  })();
  return true;
});
