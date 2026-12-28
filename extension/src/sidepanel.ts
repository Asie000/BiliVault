import { SubtitleSegment, TaskItem, buildSseUrl, extractVideoRef, getConfig, saveConfig } from './shared';

const $ = <T extends HTMLElement = HTMLElement>(id: string) => document.getElementById(id) as T;

function sendMsg<T = any>(msg: unknown): Promise<T> {
  return chrome.runtime.sendMessage(msg) as Promise<T>;
}

let currentRef: { bvid: string | null; page: number | null; title: string; uploaderMid: string | null } = {
  bvid: null,
  page: null,
  title: '',
  uploaderMid: null,
};
let tasks: TaskItem[] = [];
let previewBvid: string | null = null;

function escapeHtml(s: string): string {
  return (s || '').replace(/[&<>"']/g, (c) =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c] as string,
  );
}

function formatMmSs(sec: number): string {
  const t = Math.max(0, Math.floor(sec));
  const m = Math.floor(t / 60);
  const s = t % 60;
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

let toastTimer: number | undefined;
function toast(text: string, ms = 3200) {
  const el = $('toast');
  el.textContent = text;
  el.classList.remove('hidden');
  clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => el.classList.add('hidden'), ms);
}

const STATUS_LABEL: Record<string, string> = {
  pending: '排队中',
  fetching: '拉取字幕',
  downloading_audio: '下载音频',
  transcribing: 'Whisper 转写',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
};

async function refreshStatus() {
  const badge = $('statusBadge');
  const res = await sendMsg<any>({ type: 'GET_STATUS' });
  if (res?.backendOnline) {
    badge.textContent = '后端在线';
    badge.className = 'badge ok';
    const login = res.login || {};
    $('loginInfo').textContent = login.logged_in
      ? `B站账号：${login.uname || login.mid || '已登录'}`
      : 'B站未登录（官方字幕部分受限，可点下方同步 Cookie）';
  } else {
    badge.textContent = '后端离线';
    badge.className = 'badge err';
    const cfg = await getConfig();
    $('loginInfo').textContent = `无法连接 ${cfg.apiBase}（若返回 401 请在「连接设置」中填写 Token）`;
  }
}

async function updateCurrentTab() {
  const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  const tab = tabs[0];
  const url = tab?.url || '';
  const ref = extractVideoRef(url);
  const midMatch = /space\.bilibili\.com\/(\d+)/.exec(url);
  currentRef = { bvid: ref.bvid, page: ref.page, title: tab?.title || '', uploaderMid: midMatch ? midMatch[1] : null };
  const el = $('currentVideo');
  if (ref.bvid) {
    el.textContent = `${(tab?.title || ref.bvid).replace(/_哔哩哔哩_bilibili$/, '')} · ${ref.bvid}${ref.page ? ` (P${ref.page})` : ''}`;
    $('btnExtractPage').classList.remove('hidden');
    $('btnExtractAll').textContent = '当前视频 / 主页…';
  } else if (currentRef.uploaderMid) {
    el.textContent = `UP 主主页 · MID ${currentRef.uploaderMid}（可提取该 UP 主最新投稿）`;
    $('btnExtractPage').classList.add('hidden');
    $('btnExtractAll').textContent = '提取该 UP 主…';
  } else {
    el.textContent = '当前页面不是视频或 UP 主主页（可用上方「获取当前链接并识别」）';
    $('btnExtractPage').classList.remove('hidden');
    $('btnExtractAll').textContent = '当前视频 / 主页…';
  }
}

async function refreshTasks() {
  const res = await sendMsg<any>({ type: 'GET_TASKS' });
  if (res?.ok && res.items) {
    tasks = res.items;
    renderTasks();
  }
}

function renderTasks() {
  const box = $('taskList');
  if (!tasks.length) {
    box.textContent = '暂无任务，提交一个视频试试吧';
    box.className = 'task-list small muted';
    return;
  }
  box.className = 'task-list';
  box.innerHTML = '';
  for (const t of tasks.slice(0, 25)) {
    const item = document.createElement('div');
    item.className = 'task-item';
    const isActive = ['pending', 'fetching', 'downloading_audio', 'transcribing'].includes(t.status);
    const statusCls = t.status === 'completed' ? 'status-completed' : t.status === 'failed' ? 'status-failed' : '';
    const barCls = t.status === 'completed' ? 'done' : t.status === 'failed' ? 'fail' : '';
    item.innerHTML = `
      <div class="task-title">${escapeHtml(t.video_title || t.bvid)}</div>
      <div class="task-meta">
        <span class="${statusCls}">${STATUS_LABEL[t.status] || t.status}</span>
        <span>${t.progress}% · ${t.bvid} ${isActive ? `<a href="#" data-cancel="${t.id}" style="color:#d03050;margin-left:6px;">取消</a>` : ''}</span>
      </div>
      <div class="progress-track"><div class="progress-bar ${barCls}" style="width:${t.progress}%"></div></div>
      ${t.error_msg ? `<div class="small" style="color:#d03050;margin-top:4px;">${escapeHtml(t.error_msg.slice(0, 80))}</div>` : ''}
    `;
    const cancelLink = item.querySelector('a[data-cancel]');
    if (cancelLink) {
      cancelLink.addEventListener('click', async (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        await sendMsg({ type: 'CANCEL_TASK', id: Number((cancelLink as HTMLElement).dataset.cancel) });
        refreshTasks();
      });
    }
    item.onclick = () => loadPreview(t.bvid);
    box.appendChild(item);
  }
}

async function loadPreview(bvid: string) {
  previewBvid = bvid;
  const res = await sendMsg<any>({ type: 'GET_VIDEO', bvid });
  if (!res?.ok || !res.data) {
    $('previewMeta').textContent = '该视频尚未入库或正在抓取中…';
    return;
  }
  const v = res.data;
  const episodes = (v.episodes || []) as any[];
  const withSub = episodes.filter((e) => e.subtitles && e.subtitles.length);
  $('previewMeta').textContent = `${v.title} · UP主：${v.uploader_name || ''}（${episodes.length} 个分P）`;
  const srcLabel = $('previewSource');
  const transcript = $('transcript');
  transcript.innerHTML = '';
  if (!withSub.length) {
    transcript.textContent = '字幕尚未就绪，可稍后再点击任务刷新。';
    srcLabel.classList.add('hidden');
    return;
  }
  const ep = withSub[0];
  srcLabel.textContent = ep.subtitle_source || '';
  srcLabel.classList.remove('hidden');

  // Group segments into natural paragraphs on the client side for reading.
  let groupStart = 0;
  const segs: SubtitleSegment[] = ep.subtitles;
  const paras: { start: number; text: string }[] =
    Array.isArray(ep.paragraphs) && ep.paragraphs.length
      ? ep.paragraphs
      : (() => {
          const out: { start: number; text: string }[] = [];
          let start = segs[0].from;
          let buf = '';
          for (let i = 0; i < segs.length; i++) {
            if (!buf) start = segs[i].from;
            buf += segs[i].content;
            const isLast = i === segs.length - 1;
            const endSentence = /[。！？!?；;\n]$/.test(segs[i].content);
            const gap = !isLast ? segs[i + 1].from - segs[i].to : 0;
            if (isLast || endSentence || gap > 1.5 || buf.length > 160) {
              out.push({ start, text: buf });
              buf = '';
            }
          }
          return out;
        })();

  for (const para of paras) {
    const url = `https://www.bilibili.com/video/${bvid}?p=${ep.page_num}&t=${Math.floor(para.start)}`;
    const p = document.createElement('div');
    p.className = 'para';
    p.innerHTML = `<a class="ts-link" href="${url}" target="_blank" rel="noopener">[${formatMmSs(para.start)}]</a>${escapeHtml(para.text)}`;
    transcript.appendChild(p);
  }
}


// ---------------- 识别当前链接 -> 用户确认后再入队 ----------------

interface PendingLink {
  url: string;
  kind: 'video' | 'uploader' | 'favlist' | 'season' | 'short' | 'bilibili' | 'other';
  bvid?: string | null;
  page?: number | null;
  mid?: string | null;
}

let pendingLink: PendingLink | null = null;

function classifyUrl(url: string): PendingLink {
  const ref = extractVideoRef(url);
  if (ref.bvid) {
    return { url, kind: 'video', bvid: ref.bvid, page: ref.page };
  }
  const mid = /space\.bilibili\.com\/(\d+)/.exec(url);
  if (mid) return { url, kind: 'uploader', mid: mid[1] };
  if (/favlist|medialist/.test(url) || /[?&](?:fid|media_id)=/.test(url)) return { url, kind: 'favlist' };
  if (/season_id=|\/lists\//.test(url)) return { url, kind: 'season' };
  if (/b23\.tv\//.test(url)) return { url, kind: 'short' };
  if (/bilibili\.com/.test(url)) return { url, kind: 'bilibili' };
  return { url, kind: 'other' };
}

const KIND_LABEL: Record<PendingLink['kind'], string> = {
  video: 'B站视频',
  uploader: 'UP 主主页',
  favlist: '收藏夹',
  season: '视频合集',
  short: 'B站短链',
  bilibili: 'B站页面',
  other: '外部/其他链接',
};

function describePending(p: PendingLink): string {
  switch (p.kind) {
    case 'video':
      return `视频号：${p.bvid}${p.page ? ` · 当前为 P${p.page}` : ' · 第 1 集（未指定分P参数）'}`;
    case 'uploader':
      return `UP 主 MID：${p.mid}\n主页地址：${p.url}`;
    default:
      return p.url;
  }
}

function renderRecogOptions(p: PendingLink, preselect?: 'page' | 'all') {
  const box = $('recogOptions');
  if (p.kind === 'video') {
    const checkPage = preselect ? preselect === 'page' : !!p.page;
    box.innerHTML = `
      <label class="recog-row"><input type="radio" name="recogScope" value="page" ${checkPage ? 'checked' : ''} /> 仅提取当前分 P（P${p.page || 1}）</label>
      <label class="recog-row"><input type="radio" name="recogScope" value="all" ${checkPage ? '' : 'checked'} /> 提取整个视频的全部有内容分 P</label>
    `;
  } else if (p.kind === 'uploader') {
    box.innerHTML = `
      <div class="recog-row">
        <span>抓取最新投稿数量：</span>
        <input id="recogLimit" type="number" min="1" max="200" value="20" /> 个
      </div>
    `;
  } else {
    box.innerHTML = `<div class="small muted">确认后后台将解析该链接并提取对应视频字幕。</div>`;
  }
}

function openRecogCard(url: string, preselect?: 'page' | 'all') {
  pendingLink = classifyUrl(url);
  $('recogTypeBadge').textContent = KIND_LABEL[pendingLink.kind];
  $('recogDetail').textContent = describePending(pendingLink);
  ($('chkRecogAsr') as HTMLInputElement).checked = ($('chkAsr') as HTMLInputElement).checked;
  renderRecogOptions(pendingLink, preselect);
  $('recogCard').classList.remove('hidden');
  $('recogCard').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

$('btnRecognizeCurrent').onclick = async () => {
  const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  const url = tabs[0]?.url || '';
  if (!url || !/^https?:\/\//.test(url)) {
    toast('当前标签页没有可识别的网页链接（浏览器内部页面不支持）');
    return;
  }
  openRecogCard(url);
};

$('btnCancelRecog').onclick = () => {
  pendingLink = null;
  $('recogCard').classList.add('hidden');
};

$('btnConfirmEnQueue').onclick = async () => {
  if (!pendingLink) return;
  const p = pendingLink;
  if (p.kind === 'other') {
    toast('该链接不属于 B 站，无法提交');
    return;
  }
  const asr = ($('chkRecogAsr') as HTMLInputElement).checked;
  const payload: Record<string, unknown> = { items: [p.url], enable_asr_fallback: asr };

  if (p.kind === 'video') {
    const scope = (document.querySelector('input[name="recogScope"]:checked') as HTMLInputElement)?.value || 'all';
    if (scope === 'page') payload.page = p.page || 1;
  } else if (p.kind === 'uploader') {
    const limitVal = parseInt(($('recogLimit') as HTMLInputElement)?.value || '20', 10);
    payload.limit_per_uploader = Math.max(1, Math.min(200, limitVal || 20));
  }

  const btn = $('btnConfirmEnQueue') as HTMLButtonElement;
  btn.disabled = true;
  try {
    const res = await sendMsg<any>({ type: 'SUBMIT_TASKS', payload });
    if (res?.ok) {
      const nb = res.data?.batches?.length || 0;
      const n = res.data?.created?.length || 0;
      toast(nb ? '已加入队列：正在后台展开 UP 主投稿' : `已确认加入队列：新增 ${n} 个任务`);
      pendingLink = null;
      $('recogCard').classList.add('hidden');
      refreshTasks();
    } else {
      toast(res?.message || '加入队列失败，请检查后端是否启动', 4000);
    }
  } finally {
    btn.disabled = false;
  }
};

$('btnSyncCookie').onclick = async () => {
  const res = await sendMsg<any>({ type: 'SYNC_COOKIES' });
  toast(res?.message || (res?.ok ? '同步成功' : '同步失败'));
  refreshStatus();
};
$('btnOpenWeb').onclick = async () => {
  const cfg = await getConfig();
  chrome.tabs.create({ url: cfg.webUrl });
};

// Connection settings (API base, Web URL, API token)
async function openSettings() {
  const cfg = await getConfig();
  ($('cfgApiBase') as HTMLInputElement).value = cfg.apiBase;
  ($('cfgWebUrl') as HTMLInputElement).value = cfg.webUrl;
  ($('cfgApiToken') as HTMLInputElement).value = cfg.apiToken;
}
$('btnToggleSettings').onclick = () => {
  const card = $('settingsCard');
  if (card.classList.contains('hidden')) {
    openSettings();
    card.classList.remove('hidden');
  } else {
    card.classList.add('hidden');
  }
};
$('btnSaveSettings').onclick = async () => {
  await saveConfig({
    apiBase: ($('cfgApiBase') as HTMLInputElement).value,
    webUrl: ($('cfgWebUrl') as HTMLInputElement).value,
    apiToken: ($('cfgApiToken') as HTMLInputElement).value,
  });
  $('settingsCard').classList.add('hidden');
  toast('连接设置已保存');
  refreshStatus();
  refreshTasks();
  connectSse();
};

// Open settings automatically when backend is unreachable or token missing
(async () => {
  const cfg = await getConfig();
  if (!cfg.apiToken) {
    await openSettings();
    $('settingsCard').classList.remove('hidden');
  }
})();
$('btnExtractAll').onclick = () => {
  if (currentRef.uploaderMid && !currentRef.bvid) {
    openRecogCard(`https://space.bilibili.com/${currentRef.uploaderMid}`);
  } else if (currentRef.bvid) {
    openRecogCard(`https://www.bilibili.com/video/${currentRef.bvid}`, 'all');
  } else {
    toast('当前标签页未识别到视频或 UP 主主页');
  }
};
$('btnExtractPage').onclick = () => {
  if (currentRef.bvid) openRecogCard(`https://www.bilibili.com/video/${currentRef.bvid}`, 'page');
  else toast('当前标签页未识别到视频 BV 号');
};
$('btnRefreshTasks').onclick = () => {
  refreshTasks();
  if (previewBvid) loadPreview(previewBvid);
};
$('btnSubmitBatch').onclick = async () => {
  const raw = ($('batchInput') as HTMLTextAreaElement).value.trim();
  if (!raw) return;
  const items = raw.split(/[\n,，]+/).map((s) => s.trim()).filter(Boolean);
  const res = await sendMsg<any>({
    type: 'SUBMIT_TASKS',
    payload: { items, enable_asr_fallback: ($('chkAsr') as HTMLInputElement).checked },
  });
  if (res?.ok) {
    const nb = res.data?.batches?.length || 0;
    const n = res.data?.created?.length || 0;
    toast(nb ? `已创建 ${nb} 个 UP 主展开批次，同时提交 ${n} 个视频任务` : `已提交 ${n} 个任务`);
    ($('batchInput') as HTMLTextAreaElement).value = '';
    refreshTasks();
  } else {
    toast(res?.message || '提交失败');
  }
};

// Live SSE updates from backend (single connection, clean reconnect on settings change)
let activeEs: EventSource | null = null;
let sseRetryTimer: number | undefined;

function connectSse() {
  if (activeEs) {
    activeEs.close();
    activeEs = null;
  }
  if (sseRetryTimer !== undefined) {
    clearTimeout(sseRetryTimer);
    sseRetryTimer = undefined;
  }
  buildSseUrl()
    .then((url) => {
      const es = new EventSource(url);
      activeEs = es;
      es.addEventListener('connected', () => {
        refreshTasks();
        refreshStatus();
      });
      es.addEventListener('task', (ev) => {
        const data = JSON.parse((ev as MessageEvent).data) as TaskItem;
        const idx = tasks.findIndex((t) => t.id === data.id);
        if (idx >= 0) tasks[idx] = { ...tasks[idx], ...data };
        else tasks.unshift(data);
        tasks.sort((a, b) => b.id - a.id);
        renderTasks();
      });
      es.addEventListener('episode', (ev) => {
        const data = JSON.parse((ev as MessageEvent).data);
        if (data.bvid && data.bvid === previewBvid) loadPreview(data.bvid);
      });
      es.onerror = () => {
        if (activeEs === es) {
          es.close();
          activeEs = null;
          sseRetryTimer = window.setTimeout(connectSse, 5000);
        }
      };
    })
    .catch(() => {
      sseRetryTimer = window.setTimeout(connectSse, 5000);
    });
}

chrome.tabs.onActivated.addListener(updateCurrentTab);
chrome.tabs.onUpdated.addListener((_id, info, tab) => {
  if (tab.active && info.url) updateCurrentTab();
});
chrome.storage.onChanged.addListener((changes, area) => {
  if (area === 'local' && (changes.apiBase || changes.apiToken || changes.webUrl)) {
    refreshStatus();
    refreshTasks();
    connectSse();
  }
});

refreshStatus();
updateCurrentTab();
refreshTasks();
connectSse();
