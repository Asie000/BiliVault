import React, { useEffect, useState } from 'react';
import { RefreshCw, RotateCcw, Trash2, Play, Plus, Radio, Users, X, Filter } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Textarea } from '@/components/ui/textarea';
import { Input } from '@/components/ui/input';
import { Progress } from '@/components/ui/progress';
import { Badge } from '@/components/ui/badge';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogTrigger } from '@/components/ui/dialog';
import { api } from '@/api';
import type { BatchItem, LibraryStats, TaskItem } from '@/types';

const STATUS_MAP: Record<string, { label: string; variant: any }> = {
  pending: { label: '排队中', variant: 'secondary' },
  fetching: { label: '拉取字幕', variant: 'outline' },
  downloading_audio: { label: '下载音频', variant: 'outline' },
  transcribing: { label: 'Whisper 转写', variant: 'default' },
  completed: { label: '已完成', variant: 'secondary' },
  failed: { label: '失败', variant: 'destructive' },
  cancelled: { label: '已取消', variant: 'secondary' },
};

const ACTIVE_STATUSES = ['pending', 'fetching', 'downloading_audio', 'transcribing'];

interface Props {
  tasks: TaskItem[];
  batches: BatchItem[];
  sseConnected: boolean;
  videosVersion?: number;
  onRefresh: () => void;
  onViewVideo: (bvid: string) => void;
}

export default function TasksPage({ tasks, batches, sseConnected, videosVersion = 0, onRefresh, onViewVideo }: Props) {
  const [stats, setStats] = useState<LibraryStats | null>(null);

  useEffect(() => {
    api<LibraryStats>('/api/stats').then(setStats).catch(() => {});
  }, [videosVersion, tasks.length]);
  const [input, setInput] = useState('');
  const [asrFallback, setAsrFallback] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [msg, setMsg] = useState<{ text: string; error?: boolean } | null>(null);
  const [batchDialogOpen, setBatchDialogOpen] = useState(false);
  const [upInput, setUpInput] = useState('');
  const [limitPer, setLimitPer] = useState(20);
  const [sinceDays, setSinceDays] = useState('');
  const [keyword, setKeyword] = useState('');
  const [upAsr, setUpAsr] = useState(true);
  const [batchSubmitting, setBatchSubmitting] = useState(false);
  const [batchFilter, setBatchFilter] = useState<string | null>(null);
  const [opError, setOpError] = useState<string | null>(null);

  const runOp = async (fn: () => Promise<unknown>, fallback: string) => {
    setOpError(null);
    try {
      await fn();
      onRefresh();
    } catch (e: any) {
      setOpError(`${fallback}：${e?.message || '请求失败'}`);
    }
  };

  const submitBatchUploaders = async () => {
    const uploaders = upInput
      .split(/[\n,，]+/)
      .map((s) => s.trim())
      .filter(Boolean);
    if (!uploaders.length) {
      setMsg({ text: '请先输入至少一个 UP 主主页链接或 MID', error: true });
      return;
    }
    setBatchSubmitting(true);
    try {
      const res = await api('/api/tasks/batch-uploaders', {
        method: 'POST',
        body: JSON.stringify({
          uploaders,
          limit_per_uploader: limitPer || 20,
          since_days: sinceDays ? parseInt(sinceDays, 10) : null,
          keyword: keyword.trim() || null,
          enable_asr_fallback: upAsr,
        }),
      });
      setBatchDialogOpen(false);
      setBatchFilter(res.batch_id);
      setMsg({ text: `批量导入已启动（批次 ${res.batch_id}），后台正在展开 UP 主视频列表…` });
      onRefresh();
    } catch (e: any) {
      setMsg({ text: e.message, error: true });
    } finally {
      setBatchSubmitting(false);
    }
  };

  const visibleTasks = batchFilter ? tasks.filter((t) => t.batch_id === batchFilter) : tasks;
  const knownBatchIds = Array.from(
    new Set([...batches.map((b) => b.id), ...tasks.map((t) => t.batch_id).filter((x): x is string => !!x)]),
  );

  const submit = async () => {
    const items = input
      .split(/[\n,，]+/)
      .map((s) => s.trim())
      .filter(Boolean);
    if (!items.length) {
      setMsg({ text: '请先输入至少一个 BV 号或链接', error: true });
      return;
    }
    setSubmitting(true);
    setMsg(null);
    try {
      const res = await api('/api/tasks', {
        method: 'POST',
        body: JSON.stringify({ items, enable_asr_fallback: asrFallback }),
      });
      const nb = res.batches?.length || 0;
      if (nb) setBatchFilter(res.batches[0].batch_id);
      setMsg({
        text: (nb ? `已识别 UP 主主页并创建 ${nb} 个后台展开批次（默认每个最多 20 个视频，展开后自动去重入队）。` : '') +
          `成功提交 ${res.created?.length || 0} 个视频任务` +
          (res.skipped_existing?.length ? `，${res.skipped_existing.length} 个已在队列中跳过` : '') +
          (res.resolve_errors?.length ? `；解析警告：${res.resolve_errors.slice(0, 2).join('；')}` : ''),
        error: (res.created?.length || 0) === 0 && !res.skipped_existing?.length && !nb,
      });
      setInput('');
      onRefresh();
    } catch (e: any) {
      setMsg({ text: e.message, error: true });
    } finally {
      setSubmitting(false);
    }
  };

  const retry = async (id: number, force = false) =>
    runOp(() => api(`/api/tasks/${id}/retry`, { method: 'POST', body: JSON.stringify({ force }) }), '重试失败');

  const cancel = async (id: number) =>
    runOp(() => api(`/api/tasks/${id}/cancel`, { method: 'POST' }), '取消任务失败');

  const remove = async (id: number) =>
    runOp(() => api(`/api/tasks/${id}`, { method: 'DELETE' }), '删除任务记录失败');

  const cancelBatch = async (batchId: string) =>
    runOp(() => api(`/api/batches/${encodeURIComponent(batchId)}/cancel`, { method: 'POST' }), '取消批量展开失败');

  const formatHours = (sec: number) => (sec >= 3600 ? `${(sec / 3600).toFixed(1)}h` : `${Math.round(sec / 60)}m`);
  const formatChars = (n: number) => (n >= 10000 ? `${(n / 10000).toFixed(1)}万` : String(n));

  return (
    <div className="space-y-6">
      {stats && (
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          <Card>
            <CardContent className="p-4">
              <div className="text-xs text-muted-foreground">已归档视频</div>
              <div className="text-2xl font-bold mt-1">{stats.video_count}</div>
            </CardContent>
          </Card>
          <Card>
            <CardContent className="p-4">
              <div className="text-xs text-muted-foreground">字幕分 P</div>
              <div className="text-2xl font-bold mt-1">{stats.subtitle_episode_count} / {stats.episode_count}</div>
            </CardContent>
          </Card>
          <Card>
            <CardContent className="p-4">
              <div className="text-xs text-muted-foreground">累计字幕字数</div>
              <div className="text-2xl font-bold mt-1">{formatChars(stats.total_chars)}</div>
            </CardContent>
          </Card>
          <Card>
            <CardContent className="p-4">
              <div className="text-xs text-muted-foreground">覆盖视频时长</div>
              <div className="text-2xl font-bold mt-1">{formatHours(stats.total_duration_sec)}</div>
            </CardContent>
          </Card>
        </div>
      )}
      {batches.length > 0 && (
        <div className="space-y-3">
          {batches.slice(0, 4).map((b) => (
            <Card key={b.id} className="border-primary/30 bg-accent/30">
              <CardContent className="p-4 flex flex-wrap items-center justify-between gap-4">
                <div>
                  <div className="flex items-center gap-2">
                    <span className="font-semibold text-sm">批量导入批次</span>
                    <code className="text-xs bg-muted px-1.5 py-0.5 rounded">{b.id}</code>
                    <Badge
                      variant={b.status === 'completed' ? 'secondary' : b.status === 'failed' ? 'destructive' : b.status === 'expanding' ? 'default' : 'outline'}
                      className={b.status === 'partial' ? 'border-amber-300 text-amber-700 bg-amber-50' : ''}
                    >
                      {b.status === 'expanding'
                        ? '正在展开 UP 主…'
                        : b.status === 'completed'
                        ? '展开完成'
                        : b.status === 'partial'
                        ? '部分完成'
                        : b.status === 'cancelled'
                        ? '已取消展开'
                        : '展开失败'}
                    </Badge>
                  </div>
                  <div className="text-xs text-muted-foreground mt-1.5 flex flex-wrap gap-x-4 gap-y-1">
                    <span>已扫描 UP 主：<b className="text-foreground">{b.processed_uploaders}</b> / {b.total_uploaders}</span>
                    <span>新入队视频：<b className="text-emerald-600">{b.enqueued_videos}</b></span>
                    <span>已跳过重复：<b className="text-orange-600">{b.skipped_videos}</b></span>
                  </div>
                  {b.error_msg && <div className="text-xs text-amber-700 mt-1 max-w-xl truncate" title={b.error_msg}>{b.error_msg}</div>}
                </div>
                <div className="flex items-center gap-2">
                  <Button variant="outline" size="sm" onClick={() => setBatchFilter(batchFilter === b.id ? null : b.id)}>
                    <Filter /> {batchFilter === b.id ? '取消筛选' : '查看该批次任务'}
                  </Button>
                  {b.status === 'expanding' && (
                    <Button variant="outline" size="sm" onClick={() => cancelBatch(b.id)}>
                      <X /> 取消展开
                    </Button>
                  )}
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      <Card>
        <CardHeader className="flex-row items-start justify-between space-y-0">
          <div>
            <CardTitle className="text-lg flex items-center gap-2">
              <Plus className="h-5 w-5 text-primary" /> 新建提取任务
            </CardTitle>
            <CardDescription className="mt-1">
              支持 BV 号、视频链接、b23 短链、UP 主主页链接（自动抓取每人最新 20 个视频）、收藏夹、合集链接，每行一个可混合提交。
            </CardDescription>
          </div>
          <Dialog open={batchDialogOpen} onOpenChange={setBatchDialogOpen}>
            <DialogTrigger asChild>
              <Button variant="secondary" size="sm">
                <Users /> 批量导入 UP 主
              </Button>
            </DialogTrigger>
            <DialogContent className="max-w-xl">
              <DialogHeader>
                <DialogTitle>批量导入多个 UP 主视频</DialogTitle>
              </DialogHeader>
              <div className="space-y-4 text-sm">
                <div>
                  <label className="font-medium">UP 主列表（每行一个主页链接或纯数字 MID）</label>
                  <Textarea
                    rows={5}
                    className="mt-1.5"
                    placeholder={'https://space.bilibili.com/163637592\n123456'}
                    value={upInput}
                    onChange={(e) => setUpInput(e.target.value)}
                  />
                </div>
                <div className="grid grid-cols-2 gap-4">
                  <div>
                    <label className="font-medium">每人最多视频数（默认 20）</label>
                    <Input type="number" min={1} max={200} className="mt-1.5" value={limitPer} onChange={(e) => setLimitPer(parseInt(e.target.value || '0', 10))} />
                  </div>
                  <div>
                    <label className="font-medium">仅最近 N 天发布（选填）</label>
                    <Input type="number" min={1} placeholder="不限" className="mt-1.5" value={sinceDays} onChange={(e) => setSinceDays(e.target.value)} />
                  </div>
                </div>
                <div>
                  <label className="font-medium">标题关键词过滤（选填）</label>
                  <Input placeholder="只保留标题包含该关键词的视频" className="mt-1.5" value={keyword} onChange={(e) => setKeyword(e.target.value)} />
                </div>
                <label className="flex items-center gap-2 text-sm cursor-pointer">
                  <input type="checkbox" className="accent-pink-400 h-4 w-4" checked={upAsr} onChange={(e) => setUpAsr(e.target.checked)} />
                  无官方字幕时启用 Whisper 兜底
                </label>
                <div className="text-xs text-muted-foreground bg-muted/50 rounded p-2.5 leading-relaxed">
                  后台将以串行 + 随机 1.5~3s 节流方式异步展开，自动跳过已入库或正在排队的视频。可在弹窗外实时查看展开进度。
                </div>
                <div className="flex justify-end gap-2">
                  <Button variant="outline" onClick={() => setBatchDialogOpen(false)}>取消</Button>
                  <Button onClick={submitBatchUploaders} disabled={batchSubmitting}>
                    {batchSubmitting ? '提交中…' : '开始后台导入'}
                  </Button>
                </div>
              </div>
            </DialogContent>
          </Dialog>
        </CardHeader>
        <CardContent className="space-y-4">
          <Textarea
            rows={4}
            placeholder={'BV1xx411c7mD\nhttps://www.bilibili.com/video/BVxxxx?p=2\nhttps://space.bilibili.com/163637592\nhttps://space.bilibili.com/xxxx/favlist?fid=12345'}
            value={input}
            onChange={(e) => setInput(e.target.value)}
          />
          <div className="flex flex-wrap items-center justify-between gap-4">
            <label className="flex items-center gap-2 text-sm cursor-pointer select-none">
              <input type="checkbox" className="accent-pink-400 h-4 w-4" checked={asrFallback} onChange={(e) => setAsrFallback(e.target.checked)} />
              无官方字幕时启用本地 Whisper 语音转写（首次需下载模型）
            </label>
            <Button onClick={submit} disabled={submitting}>
              <Play /> {submitting ? '提交中…' : '提交到队列'}
            </Button>
          </div>
          {msg && (
            <div className={`text-sm rounded-md px-3 py-2 ${msg.error ? 'bg-red-50 text-red-600' : 'bg-emerald-50 text-emerald-700'}`}>
              {msg.text}
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex-row items-center justify-between space-y-0">
          <div>
            <CardTitle className="text-lg">任务队列监控</CardTitle>
            <CardDescription className="mt-1 flex flex-wrap items-center gap-3">
              <span className={`inline-flex items-center gap-1 ${sseConnected ? 'text-emerald-600' : 'text-muted-foreground'}`}>
                <Radio className="h-3.5 w-3.5" /> {sseConnected ? 'SSE 实时推送已连接' : 'SSE 断开，每 5 秒自动轮询'}
              </span>
              {knownBatchIds.length > 0 && (
                <select
                  className="h-7 rounded-md border border-input bg-background px-2 text-xs"
                  value={batchFilter || ''}
                  onChange={(e) => setBatchFilter(e.target.value || null)}
                >
                  <option value="">全部批次</option>
                  {knownBatchIds.map((bid) => (
                    <option key={bid} value={bid}>{bid}</option>
                  ))}
                </select>
              )}
            </CardDescription>
          </div>
          <div className="flex items-center gap-2">
            {batchFilter && (
              <Button variant="ghost" size="sm" onClick={() => setBatchFilter(null)}>
                <X className="h-3.5 w-3.5" /> 清除筛选 ({batchFilter.slice(0, 14)}…)
              </Button>
            )}
            <Button variant="outline" size="sm" onClick={onRefresh}>
              <RefreshCw /> 刷新
            </Button>
          </div>
        </CardHeader>
        <CardContent>
          {opError && (
            <div className="mb-4 text-sm rounded-md px-3 py-2 bg-red-50 text-red-600 flex items-center justify-between gap-3">
              <span>{opError}</span>
              <button className="text-xs underline shrink-0" onClick={() => setOpError(null)}>关闭</button>
            </div>
          )}
          {visibleTasks.length === 0 ? (
            <div className="text-center py-12 text-muted-foreground text-sm">
              {batchFilter ? '该批次暂无已展开入队的任务（或仍在展开中）' : '暂无任务，提交一个 B 站视频开始提取吧'}
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b text-left text-muted-foreground">
                    <th className="py-2.5 font-medium">任务</th>
                    <th className="py-2.5 font-medium w-36">状态</th>
                    <th className="py-2.5 font-medium w-44">进度</th>
                    <th className="py-2.5 font-medium w-40 text-right">操作</th>
                  </tr>
                </thead>
                <tbody>
                  {visibleTasks.map((t) => {
                    const st = STATUS_MAP[t.status] || { label: t.status, variant: 'secondary' };
                    return (
                      <tr key={t.id} className="border-b last:border-0 align-middle">
                        <td className="py-3 pr-4">
                          <button className="font-medium text-left hover:text-primary line-clamp-1" onClick={() => onViewVideo(t.bvid)} title="在字幕阅读器中查看">
                            {t.video_title || t.bvid}
                          </button>
                          <div className="text-xs text-muted-foreground mt-0.5 font-mono">
                            #{t.id} · {t.bvid}
                            {t.batch_id && <span className="ml-2 text-primary/80">[{t.batch_id}]</span>}
                          </div>
                        </td>
                        <td className="py-3">
                          <Badge variant={st.variant} className={t.status === 'completed' ? 'bg-emerald-100 text-emerald-700 border-emerald-200 shadow-none' : ''}>
                            {st.label}
                          </Badge>
                          {t.error_msg && (
                            <div className="text-xs text-red-500 mt-1 max-w-[240px] truncate" title={t.error_msg}>
                              {t.error_msg}
                            </div>
                          )}
                        </td>
                        <td className="py-3">
                          <div className="flex items-center gap-2">
                            <Progress value={t.progress} className="h-2" indicatorClassName={t.status === 'failed' ? 'bg-red-500' : t.status === 'completed' ? 'bg-emerald-500' : ''} />
                            <span className="text-xs text-muted-foreground w-9 text-right">{t.progress}%</span>
                          </div>
                        </td>
                        <td className="py-3 text-right">
                          <div className="inline-flex items-center gap-1">
                            {ACTIVE_STATUSES.includes(t.status) ? (
                              <Button variant="outline" size="sm" onClick={() => cancel(t.id)} title="取消任务">
                                <X className="h-3.5 w-3.5" /> 取消
                              </Button>
                            ) : (
                              <>
                                <Button variant="ghost" size="sm" onClick={() => retry(t.id, false)} title="重试（跳过已提取分P）">
                                  <RotateCcw className="h-3.5 w-3.5" /> 重试
                                </Button>
                                <Button variant="ghost" size="sm" onClick={() => retry(t.id, true)} title="强制重新提取全部分P">
                                  全量
                                </Button>
                              </>
                            )}
                            <Button variant="ghost" size="sm" onClick={() => remove(t.id)} className="text-muted-foreground hover:text-red-500" title="删除记录">
                              <Trash2 className="h-3.5 w-3.5" />
                            </Button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
