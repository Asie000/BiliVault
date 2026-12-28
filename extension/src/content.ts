import { extractVideoRef } from './shared';

// Avoid double injection on SPA navigation
const GLOBAL_FLAG = '__bilivault_injected__';
if (!(window as any)[GLOBAL_FLAG]) {
  (window as any)[GLOBAL_FLAG] = true;
  initWidget();
}

function sendMsg<T = any>(msg: unknown): Promise<T> {
  return chrome.runtime.sendMessage(msg) as Promise<T>;
}

function initWidget() {
  const host = document.createElement('div');
  host.id = '__bilivault_widget_host';
  const shadow = host.attachShadow({ mode: 'open' });

  const style = document.createElement('style');
  style.textContent = `
    .wrap {
      position: fixed; right: 20px; bottom: 96px; z-index: 2147483000;
      font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif;
      display: flex; flex-direction: column; align-items: flex-end; gap: 8px;
    }
    .panel {
      background: rgba(24, 25, 28, 0.96); color: #fff; border: 1px solid rgba(255,255,255,0.12);
      border-radius: 14px; padding: 12px; width: 248px; box-shadow: 0 10px 30px rgba(0,0,0,0.35);
      backdrop-filter: blur(10px);
    }
    .head { font-size: 13px; font-weight: 700; display: flex; align-items: center; justify-content: space-between; margin-bottom: 8px; }
    .badge { font-size: 10px; font-weight: 500; color: #fb7299; background: rgba(251,114,153,0.15); padding: 2px 6px; border-radius: 6px; }
    .btns { display: flex; flex-direction: column; gap: 6px; }
    button {
      cursor: pointer; border: 1px solid rgba(255,255,255,0.14); background: rgba(255,255,255,0.06);
      color: #fff; border-radius: 8px; padding: 7px 10px; font-size: 12px; text-align: left;
      transition: background .15s ease; font-family: inherit;
    }
    button:hover { background: rgba(251,114,153,0.22); border-color: rgba(251,114,153,0.5); }
    button.primary { background: #fb7299; border-color: #fb7299; color: #fff; font-weight: 600; text-align: center; }
    button.primary:hover { background: #e95d85; }
    .fab {
      cursor: pointer; border: none; background: #fb7299; color: #fff; font-weight: 600;
      padding: 9px 14px; border-radius: 999px; font-size: 13px;
      box-shadow: 0 6px 18px rgba(251,114,153,0.4); font-family: inherit;
    }
    .toast {
      background: rgba(24,25,28,0.95); color: #fff; font-size: 12px; padding: 8px 12px;
      border-radius: 8px; max-width: 300px; box-shadow: 0 4px 14px rgba(0,0,0,0.3);
    }
    .toast.err { border-left: 3px solid #ff4d4f; }
    .toast.ok { border-left: 3px solid #23d5ab; }
    textarea {
      width: 100%; min-height: 68px; resize: vertical; background: rgba(255,255,255,0.08);
      color: #fff; border: 1px solid rgba(255,255,255,0.2); border-radius: 8px; padding: 6px 8px;
      font-size: 11px; font-family: inherit; outline: none; margin: 4px 0;
    }
  `;

  const wrap = document.createElement('div');
  wrap.className = 'wrap';
  shadow.append(style, wrap);

  function isSupportedPage(): boolean {
    const p = location.pathname;
    if (location.hostname === 'space.bilibili.com') return true;
    if (p.startsWith('/video/') || p.startsWith('/favlist') || p.startsWith('/medialist')) return true;
    if (/[?&](season_id|fid|media_id)=/.test(location.search)) return true;
    return false;
  }

  let lastHref = '';
  function mount() {
    const supported = isSupportedPage();
    if (!supported) {
      stopPolling();
      if (document.body.contains(host)) document.body.removeChild(host);
      lastHref = '';
      return;
    }
    if (!document.body.contains(host)) {
      document.body.appendChild(host);
    }
    // Only re-render when (re)attached or SPA route actually changed.
    if (location.href !== lastHref) {
      lastHref = location.href;
      toastEl = null;
      render();
    }
    startPollingIfNeeded();
  }

  let expanded = true;
  let toastEl: HTMLDivElement | null = null;

  function showToast(text: string, kind: 'ok' | 'err' = 'ok') {
    if (toastEl) toastEl.remove();
    toastEl = document.createElement('div');
    toastEl.className = `toast ${kind}`;
    toastEl.textContent = text;
    wrap.appendChild(toastEl);
    setTimeout(() => toastEl?.remove(), 4500);
  }

  async function submit(items: string[], page?: number) {
    showToast('正在提交提取任务…', 'ok');
    const payload: Record<string, unknown> = { items, enable_asr_fallback: true };
    if (page) payload.page = page;
    const res = await sendMsg<any>({ type: 'SUBMIT_TASKS', payload });
    if (res?.ok && res.data) {
      const created = res.data.created?.length || 0;
      const skipped = res.data.skipped_existing?.length || 0;
      const errs = res.data.resolve_errors?.length || 0;
      const nb = res.data.batches?.length || 0;
      if (nb) {
        showToast(`已识别 UP 主主页并开始后台展开最新投稿（展开后自动入队，默认每个最多 20 个，可在 Web 后台改上限）`, 'ok');
      } else {
        showToast(`已提交 ${created} 个任务` + (skipped ? `，${skipped} 个已在队列中` : '') + (errs ? `，${errs} 条解析失败` : ''), 'ok');
      }
    } else {
      showToast(res?.message || '提交失败，请检查本地后端是否已启动', 'err');
    }
  }

  function recognizeLocal(url: string) {
    const { bvid, page } = extractVideoRef(url);
    if (bvid) return { kind: 'video' as const, label: `B站视频 · ${bvid}${page ? ` (P${page})` : ''}`, bvid, page };
    const mid = /space\.bilibili\.com\/(\d+)/.exec(url);
    if (mid) return { kind: 'uploader' as const, label: `UP 主主页 · MID ${mid[1]}` };
    if (/favlist|medialist|[?&](fid|media_id)=/.test(url)) return { kind: 'favlist' as const, label: 'B站收藏夹' };
    if (/season_id=|\/lists\//.test(url)) return { kind: 'season' as const, label: 'B站合集' };
    return { kind: 'url' as const, label: url };
  }

  function showConfirmForCurrentUrl() {
    const old = shadow.getElementById('__bv_confirm__');
    if (old) old.remove();

    const url = location.href;
    const info = recognizeLocal(url);
    const box = document.createElement('div');
    box.id = '__bv_confirm__';
    box.className = 'toast';
    box.style.cssText = 'width:248px;padding:10px;border:1px solid #fb7299;border-left:3px solid #fb7299;';
    box.style.borderLeft = '3px solid #fb7299';
    box.style.lineHeight = '1.5';
    box.innerHTML = `<div style="color:#fb7299;font-weight:700;margin-bottom:4px;">识别结果：${escapeHtml(info.label)}</div>`;

    if (info.kind === 'video') {
      const wrapR = document.createElement('div');
      wrapR.style.cssText = 'font-size:11px;margin:4px 0;';
      wrapR.innerHTML = `<label style="margin-right:8px;cursor:pointer;"><input type="radio" name="bv_scope" value="all" ${info.page ? '' : 'checked'} /> 全部分P</label><label style="cursor:pointer;"><input type="radio" name="bv_scope" value="page" ${info.page ? 'checked' : ''} /> 仅当前P</label>`;
      box.appendChild(wrapR);
    }

    const row = document.createElement('div');
    row.style.cssText = 'display:flex;gap:6px;margin-top:8px;';
    const yes = document.createElement('button');
    yes.textContent = '加入队列';
    yes.className = 'primary';
    yes.style.cssText = 'flex:1;text-align:center;padding:5px;';
    yes.onclick = async () => {
      let page: number | undefined;
      if (info.kind === 'video') {
        const sel = box.querySelector('input[name="bv_scope"]:checked') as HTMLInputElement | null;
        if (sel?.value === 'page') page = info.page || 1;
      }
      await submit([url], page);
      box.remove();
    };
    const no = document.createElement('button');
    no.textContent = '取消';
    no.style.cssText = 'flex:1;text-align:center;padding:5px;';
    no.onclick = () => box.remove();
    row.append(yes, no);
    box.appendChild(row);
    wrap.appendChild(box);
  }

  function escapeHtml(s: string): string {
    return (s || '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c] || c);
  }

  function render() {
    wrap.innerHTML = '';
    if (!expanded) {
      const fab = document.createElement('button');
      fab.className = 'fab';
      fab.textContent = 'BiliVault 字幕提取';
      fab.onclick = () => {
        expanded = true;
        render();
      };
      wrap.appendChild(fab);
      return;
    }

    const panel = document.createElement('div');
    panel.className = 'panel';
    const head = document.createElement('div');
    head.className = 'head';
    head.innerHTML = `<span>BiliVault <span class="badge">本地归档</span></span>`;
    const closeBtn = document.createElement('button');
    closeBtn.textContent = '收起';
    closeBtn.style.cssText = 'padding:2px 6px;font-size:11px;';
    closeBtn.onclick = () => {
      expanded = false;
      render();
    };
    head.appendChild(closeBtn);

    const btns = document.createElement('div');
    btns.className = 'btns';

    const href = location.href;
    const { bvid, page } = extractVideoRef(href);

    // UP 主个人空间主页：直接识别 MID 提取该 UP 主最新投稿
    const midMatch = /space\.bilibili\.com\/(\d+)/.exec(href);
    if (midMatch) {
      const ub = document.createElement('button');
      ub.className = 'primary';
      ub.textContent = `提取该 UP 主最新视频 (MID ${midMatch[1]})`;
      ub.onclick = () => submit([href]);
      btns.appendChild(ub);
    }

    if (bvid) {
      const b1 = document.createElement('button');
      b1.className = 'primary';
      b1.textContent = `提取本P字幕${page ? `（P${page}）` : ''}`;
      b1.onclick = () => submit([bvid], page || 1);
      btns.appendChild(b1);

      const b2 = document.createElement('button');
      b2.textContent = '提取该视频全部分P';
      b2.onclick = () => submit([bvid]);
      btns.appendChild(b2);
    }

    if (/favlist|medialist/.test(href)) {
      const b = document.createElement('button');
      b.className = 'primary';
      b.textContent = '提取此收藏夹全部视频';
      b.onclick = () => submit([href]);
      btns.appendChild(b);
    }

    if (/season_id=|\/lists\//.test(href)) {
      const b = document.createElement('button');
      b.className = 'primary';
      b.textContent = '提取当前合集';
      b.onclick = () => submit([href]);
      btns.appendChild(b);
    }

    // 获取当前链接并识别 -> 确认后才入队
    const recogBtn = document.createElement('button');
    recogBtn.className = 'primary';
    recogBtn.style.marginBottom = '4px';
    recogBtn.textContent = '获取当前链接并识别';
    recogBtn.onclick = () => showConfirmForCurrentUrl();
    btns.appendChild(recogBtn);

    const custom = document.createElement('button');
    custom.textContent = '粘贴链接 / BV / UP主主页…';
    const customForm = document.createElement('div');
    customForm.style.display = 'none';
    customForm.style.cssText = 'margin-top:2px;padding:8px;background:rgba(255,255,255,0.05);border-radius:8px;';
    const ta = document.createElement('textarea');
    ta.placeholder = 'BV 号、视频、UP 主主页、收藏夹或合集链接（可换行多个）';
    ta.value = location.href;
    const formRow = document.createElement('div');
    formRow.style.cssText = 'display:flex;gap:6px;margin-top:4px;';
    const okBtn = document.createElement('button');
    okBtn.textContent = '提交';
    okBtn.className = 'primary';
    okBtn.style.cssText = 'flex:1;text-align:center;padding:5px;';
    okBtn.onclick = () => {
      const items = ta.value.split(/[\n,，\s]+/).map((s) => s.trim()).filter(Boolean);
      if (items.length) {
        customForm.style.display = 'none';
        submit(items);
      } else {
        showToast('请输入至少一个链接或 BV 号', 'err');
      }
    };
    const cancelBtn = document.createElement('button');
    cancelBtn.textContent = '取消';
    cancelBtn.style.cssText = 'flex:1;text-align:center;padding:5px;';
    cancelBtn.onclick = () => {
      customForm.style.display = 'none';
    };
    formRow.append(okBtn, cancelBtn);
    customForm.append(ta, formRow);
    custom.onclick = () => {
      const open = customForm.style.display !== 'none';
      customForm.style.display = open ? 'none' : 'block';
      if (!open) ta.focus();
    };
    btns.append(custom, customForm);

    const openWeb = document.createElement('button');
    openWeb.textContent = '打开 Web 管理后台';
    openWeb.onclick = () => sendMsg({ type: 'OPEN_WEB' });
    btns.appendChild(openWeb);

    panel.append(head, btns);
    wrap.appendChild(panel);
  }

  // ---- Lifecycle-aware mount scheduling (no permanent 3s polling on every B站 page) ----
  let pollTimer: number | null = null;

  function stopPolling() {
    if (pollTimer !== null) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function startPollingIfNeeded() {
    if (pollTimer !== null || !isSupportedPage() || document.hidden) return;
    pollTimer = window.setInterval(() => {
      // Self-clean if extension was reloaded (orphaned content script) or navigated away.
      if (!(chrome.runtime && chrome.runtime.id)) {
        cleanup();
        return;
      }
      mount();
    }, 2500);
  }

  function onRouteChange() {
    mount();
  }

  function onVisibilityChange() {
    if (document.hidden) stopPolling();
    else startPollingIfNeeded();
  }

  const origPush = history.pushState.bind(history);
  const origReplace = history.replaceState.bind(history);
  history.pushState = function (...args) {
    origPush(...args);
    window.setTimeout(onRouteChange, 50);
  };
  history.replaceState = function (...args) {
    origReplace(...args);
    window.setTimeout(onRouteChange, 50);
  };

  function cleanup() {
    stopPolling();
    window.removeEventListener('popstate', onRouteChange);
    window.removeEventListener('hashchange', onRouteChange);
    window.removeEventListener('pagehide', cleanup);
    document.removeEventListener('visibilitychange', onVisibilityChange);
    history.pushState = origPush;
    history.replaceState = origReplace;
    if (document.body.contains(host)) document.body.removeChild(host);
  }

  window.addEventListener('popstate', onRouteChange);
  window.addEventListener('hashchange', onRouteChange);
  window.addEventListener('pagehide', cleanup);
  document.addEventListener('visibilitychange', onVisibilityChange);

  mount();
  startPollingIfNeeded();
}
