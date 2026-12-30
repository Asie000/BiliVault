import React, { useCallback, useEffect, useState } from 'react';
import { ListChecks, BookOpen, Search, FileArchive, ShieldCheck, Cpu, KeyRound } from 'lucide-react';
import TasksPage from '@/pages/TasksPage';
import ReaderPage from '@/pages/ReaderPage';
import SearchPage from '@/pages/SearchPage';
import ExportPage from '@/pages/ExportPage';
import { api, getToken, setToken, withTokenParam } from '@/api';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import type { BatchItem, TaskItem } from '@/types';

type TabKey = 'tasks' | 'reader' | 'search' | 'export';

const NAV: { key: TabKey; label: string; icon: React.ReactNode }[] = [
  { key: 'tasks', label: '任务队列', icon: <ListChecks className="h-4 w-4" /> },
  { key: 'reader', label: '字幕阅读器', icon: <BookOpen className="h-4 w-4" /> },
  { key: 'search', label: '全局搜索', icon: <Search className="h-4 w-4" /> },
  { key: 'export', label: '批量导出 ZIP', icon: <FileArchive className="h-4 w-4" /> },
];

export default function App() {
  const [tab, setTab] = useState<TabKey>('tasks');
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [batches, setBatches] = useState<BatchItem[]>([]);
  const [videosVersion, setVideosVersion] = useState(0);
  const [selectedBvid, setSelectedBvid] = useState<string | null>(null);
  const [sseConnected, setSseConnected] = useState(false);
  const [backendOnline, setBackendOnline] = useState(true);
  const [authInfo, setAuthInfo] = useState<any>(null);
  const [authRequired, setAuthRequired] = useState(false);
  const [tokenInput, setTokenInput] = useState('');
  const [tokenVersion, setTokenVersion] = useState(0);

  const refreshTasks = useCallback(() => {
    api<{ items: TaskItem[] }>('/api/tasks?limit=500')
      .then((res) => {
        setTasks(res.items || []);
        setBackendOnline(true);
        setAuthRequired(false);
      })
      .catch((e) => {
        setBackendOnline(false);
        if (String(e?.message || '').includes('Token') || String(e?.message || '').includes('授权')) {
          setAuthRequired(true);
        }
      });
  }, []);

  const refreshBatches = useCallback(() => {
    api<{ items: BatchItem[] }>('/api/batches?limit=20')
      .then((res) => setBatches(res.items || []))
      .catch(() => {});
  }, []);

  useEffect(() => {
    const onAuth = () => setAuthRequired(true);
    window.addEventListener('bilivault:auth-required', onAuth);
    return () => window.removeEventListener('bilivault:auth-required', onAuth);
  }, []);

  useEffect(() => {
    refreshTasks();
    refreshBatches();
    api('/api/auth/status').then(setAuthInfo).catch(() => {});
    const poll = setInterval(() => {
      refreshTasks();
      refreshBatches();
    }, 5000);

    let es: EventSource | null = null;
    try {
      es = new EventSource(withTokenParam('/api/events'));
      es.addEventListener('connected', () => {
        setSseConnected(true);
        refreshTasks();
        refreshBatches();
      });
      es.onopen = () => setSseConnected(true);
      es.onerror = () => setSseConnected(false);
      es.addEventListener('resync', () => {
        refreshTasks();
        refreshBatches();
        setVideosVersion((v) => v + 1);
      });
      es.addEventListener('task_deleted', (ev) => {
        const data = JSON.parse((ev as MessageEvent).data) as { id: number };
        setTasks((prev) => prev.filter((x) => x.id !== data.id));
      });
      es.addEventListener('task', (ev) => {
        const t = JSON.parse((ev as MessageEvent).data) as TaskItem;
        if (t.status === 'completed') setVideosVersion((v) => v + 1);
        setTasks((prev) => {
          const idx = prev.findIndex((x) => x.id === t.id);
          const next = idx >= 0 ? prev.map((x) => (x.id === t.id ? { ...x, ...t } : x)) : [t, ...prev];
          return next.sort((a, b) => b.id - a.id);
        });
      });
      es.addEventListener('batch_progress', (ev) => {
        const b = JSON.parse((ev as MessageEvent).data) as BatchItem;
        setBatches((prev) => {
          const idx = prev.findIndex((x) => x.id === b.id);
          const next = idx >= 0 ? prev.map((x) => (x.id === b.id ? { ...x, ...b } : x)) : [b, ...prev];
          return next;
        });
        refreshTasks();
      });
    } catch {
      /* SSE unavailable -> polling fallback */
    }

    return () => {
      clearInterval(poll);
      es?.close();
    };
  }, [refreshTasks, refreshBatches, tokenVersion]);

  const saveToken = () => {
    setToken(tokenInput);
    setTokenInput('');
    setAuthRequired(false);
    setTokenVersion((v) => v + 1);
    refreshTasks();
    refreshBatches();
    api('/api/auth/status').then(setAuthInfo).catch(() => {});
  };

  const openInReader = (bvid: string) => {
    setSelectedBvid(bvid);
    setTab('reader');
  };

  return (
    <div className="min-h-screen flex">
      <aside className="w-52 shrink-0 bg-card border-r flex flex-col fixed inset-y-0 left-0 z-20">
        <div className="p-5 border-b">
          <div className="flex items-center gap-2.5">
            <div className="h-9 w-9 rounded-lg bg-primary flex items-center justify-center text-white font-bold text-lg">BV</div>
            <div>
              <div className="font-bold text-base leading-tight">BiliVault</div>
              <div className="text-[11px] text-muted-foreground">B站字幕提取与本地归档</div>
            </div>
          </div>
        </div>
        <nav className="p-3 space-y-1 flex-1">
          {NAV.map((n) => (
            <button
              key={n.key}
              onClick={() => setTab(n.key)}
              className={`w-full flex items-center gap-3 px-3 py-2.5 rounded-lg text-sm font-medium transition-colors ${
                tab === n.key ? 'bg-accent text-primary font-semibold' : 'text-muted-foreground hover:bg-muted hover:text-foreground'
              }`}
            >
              {n.icon}
              {n.label}
            </button>
          ))}
        </nav>
        <div className="p-4 border-t text-xs space-y-2.5 text-muted-foreground">
          <div className="flex items-center justify-between">
            <span className="flex items-center gap-1.5"><ShieldCheck className="h-3.5 w-3.5" /> 后端状态</span>
            <span className={backendOnline ? 'text-emerald-600 font-medium' : 'text-red-500 font-medium'}>
              {backendOnline ? '运行中' : '未连接'}
            </span>
          </div>
          <div className="flex items-center justify-between">
            <span className="flex items-center gap-1.5"><Cpu className="h-3.5 w-3.5" /> Whisper</span>
            <span className="text-foreground">{authInfo?.asr?.cuda_available ? 'GPU (CUDA) 就绪' : 'CPU / 未检测'}</span>
          </div>
          <div className="text-[11px] leading-relaxed pt-1">
            在 Chrome 侧边栏点击「同步 Cookie」可解锁登录态官方/AI 字幕。
          </div>
          <button
            className="text-[11px] text-primary hover:underline flex items-center gap-1 pt-1"
            onClick={() => setAuthRequired(true)}
          >
            <KeyRound className="h-3 w-3" /> {getToken() ? '更换访问令牌' : '设置访问令牌'}
          </button>
        </div>
      </aside>

      <main className="flex-1 ml-52 p-4 md:p-6 lg:p-8 max-w-[1600px] min-w-0">
        <header className="mb-6">
          <h1 className="text-xl font-bold">{NAV.find((n) => n.key === tab)?.label}</h1>
          <p className="text-xs text-muted-foreground mt-1">
            本地优先 · 双通道字幕流水线（B站官方/AI 字幕 + faster-whisper） · SQLite FTS5 全文索引
          </p>
        </header>

        {authRequired && (
          <div className="mb-6 rounded-lg border border-amber-300 bg-amber-50 p-4 text-sm text-amber-900 space-y-2">
            <div className="font-semibold flex items-center gap-2">
              <KeyRound className="h-4 w-4" /> 后端已启用本地访问令牌（Token）鉴权
            </div>
            <p className="text-xs text-amber-800">
              请打开项目目录下的 <code className="bg-white px-1.5 py-0.5 rounded font-mono">data/api_token.txt</code>（或查看后端启动窗口打印的 token），粘贴到下方。令牌会保存在浏览器本地。
            </p>
            <div className="flex gap-2 max-w-xl">
              <Input
                type="password"
                placeholder="粘贴 X-BiliVault-Token"
                value={tokenInput}
                onChange={(e) => setTokenInput(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && tokenInput.trim() && saveToken()}
              />
              <Button onClick={saveToken} disabled={!tokenInput.trim()}>保存并连接</Button>
            </div>
          </div>
        )}

        {tab === 'tasks' && (
          <TasksPage
            tasks={tasks}
            batches={batches}
            sseConnected={sseConnected}
            videosVersion={videosVersion}
            onRefresh={() => { refreshTasks(); refreshBatches(); }}
            onViewVideo={openInReader}
          />
        )}
        {tab === 'reader' && <ReaderPage selectedBvid={selectedBvid} onSelectBvid={(b) => setSelectedBvid(b || null)} videosVersion={videosVersion} />}
        {tab === 'search' && <SearchPage onOpenInReader={openInReader} />}
        {tab === 'export' && <ExportPage videosVersion={videosVersion} />}
      </main>
    </div>
  );
}
