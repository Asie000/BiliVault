import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ExternalLink, Search, FileDown, Copy, Check, ChevronLeft, ChevronRight, BookOpen, RefreshCw, Trash2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Badge } from '@/components/ui/badge';
import { api, sourceLabel } from '@/api';
import type { Episode, VideoDetail, VideoSummary } from '@/types';
import { formatDuration, formatPubdate } from '@/lib/utils';

interface Props {
  selectedBvid: string | null;
  onSelectBvid: (bvid: string) => void;
  videosVersion?: number;
}

export default function ReaderPage({ selectedBvid, onSelectBvid, videosVersion = 0 }: Props) {
  const [videos, setVideos] = useState<VideoSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [filter, setFilter] = useState('');
  const [detail, setDetail] = useState<VideoDetail | null>(null);
  const [activeCid, setActiveCid] = useState<number | null>(null);
  const [copied, setCopied] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [refreshTick, setRefreshTick] = useState(0);
  const [listError, setListError] = useState<string | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailRetry, setDetailRetry] = useState(0);
  const detailReqRef = useRef(0);
  const listReqRef = useRef(0);
  const pageSize = 15;

  useEffect(() => {
    const reqId = ++listReqRef.current;
    const timer = setTimeout(() => {
      api(`/api/videos?page=${page}&page_size=${pageSize}${filter ? `&q=${encodeURIComponent(filter)}` : ''}`)
        .then((res) => {
          if (reqId !== listReqRef.current) return;
          setListError(null);
          setVideos(res.items || []);
          setTotal(res.total || 0);
          if (!selectedBvid && res.items?.length) onSelectBvid(res.items[0].bvid);
        })
        .catch((e: any) => {
          if (reqId !== listReqRef.current) return;
          setListError(e?.message || '加载视频列表失败');
        });
    }, 250);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page, filter, videosVersion, refreshTick]);

  useEffect(() => {
    const reqId = ++detailReqRef.current;
    if (!selectedBvid) {
      setDetail(null);
      setDetailError(null);
      setDetailLoading(false);
      return;
    }
    setDetailLoading(true);
    setDetailError(null);
    setDetail(null);
    api<VideoDetail>(`/api/videos/${selectedBvid}`)
      .then((d) => {
        if (reqId !== detailReqRef.current) return;
        setDetailLoading(false);
        setDetail(d);
        setActiveCid((prevCid) => (prevCid && d.episodes.some((e) => e.cid === prevCid) ? prevCid : d.episodes[0]?.cid ?? null));
      })
      .catch((e: any) => {
        if (reqId !== detailReqRef.current) return;
        setDetailLoading(false);
        setDetail(null);
        setDetailError(e?.message || '加载字幕详情失败');
      });
  }, [selectedBvid, detailRetry]);

  const activeEpisode: Episode | undefined = useMemo(
    () => detail?.episodes.find((e) => e.cid === activeCid) || detail?.episodes[0],
    [detail, activeCid],
  );

  // Backend returns unified merge_paragraphs() output; do not re-implement client-side merging.
  const paragraphs = useMemo(() => {
    return (activeEpisode?.paragraphs || []).map((p) => ({ start: p.start, text: p.text }));
  }, [activeEpisode]);

  const downloadText = (filename: string, content: string) => {
    const blob = new Blob([content], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="grid grid-cols-1 md:grid-cols-12 gap-5">
      <Card className="md:col-span-4 lg:col-span-4 xl:col-span-3 flex flex-col">
        <div className="p-4 border-b space-y-3">
          <div className="flex items-center justify-between">
            <div className="font-semibold text-sm">已入库视频（{total}）</div>
            <Button variant="ghost" size="sm" onClick={() => setRefreshTick((x) => x + 1)} title="刷新列表">
              <RefreshCw />
            </Button>
          </div>
          <div className="relative">
            <Search className="h-4 w-4 absolute left-2.5 top-2.5 text-muted-foreground" />
            <Input
              placeholder="筛选标题或 UP 主…"
              className="pl-8"
              value={filter}
              onChange={(e) => {
                setFilter(e.target.value);
                setPage(1);
              }}
            />
          </div>
        </div>
        {listError && (
          <div className="m-3 text-xs text-red-600 bg-red-50 rounded p-2 flex items-center justify-between gap-2">
            <span className="truncate" title={listError}>{listError}</span>
            <button className="shrink-0 underline" onClick={() => setRefreshTick((x) => x + 1)}>重试</button>
          </div>
        )}
        <div className="divide-y max-h-[72vh] overflow-y-auto">
          {videos.map((v) => (
            <button
              key={v.bvid}
              onClick={() => onSelectBvid(v.bvid)}
              className={`w-full text-left p-3 hover:bg-accent/50 transition-colors ${selectedBvid === v.bvid ? 'bg-accent border-l-2 border-l-primary' : ''}`}
            >
              <div className="text-sm font-medium line-clamp-2 leading-snug">{v.title}</div>
              <div className="flex items-center justify-between text-xs text-muted-foreground mt-1.5">
                <span className="truncate max-w-[60%]">{v.uploader_name}</span>
                <Badge variant={v.subtitle_count ? 'secondary' : 'outline'} className="text-[10px] px-1.5 py-0">
                  {v.subtitle_count}/{v.episode_count}P 有字幕
                </Badge>
              </div>
            </button>
          ))}
          {!videos.length && <div className="p-8 text-center text-xs text-muted-foreground">暂无已入库视频</div>}
        </div>
        <div className="p-3 border-t flex items-center justify-between text-xs">
          <Button variant="ghost" size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>
            <ChevronLeft /> 上一页
          </Button>
          <span className="text-muted-foreground">第 {page} 页</span>
          <Button variant="ghost" size="sm" disabled={page * pageSize >= total} onClick={() => setPage(page + 1)}>
            下一页 <ChevronRight />
          </Button>
        </div>
      </Card>

      <Card className="md:col-span-8 lg:col-span-8 xl:col-span-9 min-h-[60vh] min-w-0">
        {detailError ? (
          <div className="h-full flex flex-col items-center justify-center py-24 text-center px-6 space-y-3">
            <p className="text-sm font-medium text-red-600">加载失败：{detailError}</p>
            <Button variant="outline" size="sm" onClick={() => setDetailRetry((n) => n + 1)}>
              <RefreshCw /> 重试
            </Button>
          </div>
        ) : detailLoading ? (
          <div className="h-full flex flex-col items-center justify-center py-24 text-muted-foreground">
            <RefreshCw className="h-6 w-6 mb-2 animate-spin opacity-60" />
            <p className="text-sm">正在加载字幕…</p>
          </div>
        ) : !detail ? (
          <div className="h-full flex flex-col items-center justify-center py-24 text-muted-foreground">
            <BookOpen className="h-10 w-10 mb-3 opacity-30" />
            <p className="text-sm">选择左侧视频查看字幕，或先在「任务队列」提交提取任务</p>
          </div>
        ) : (
          <div>
            <div className="p-5 border-b flex gap-4">
              {detail.cover_url && (
                <img src={detail.cover_url} alt="" className="hidden sm:block w-32 h-20 object-cover rounded-md bg-muted" referrerPolicy="no-referrer" />
              )}
              <div className="flex-1 min-w-0">
                <h2 className="font-semibold text-base leading-snug">{detail.title}</h2>
                <div className="text-xs text-muted-foreground mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1">
                  <span>UP主：{detail.uploader_name}</span>
                  <span>发布：{formatPubdate(detail.pubdate)}</span>
                  <span>时长：{formatDuration(detail.duration)}</span>
                </div>
                <div className="flex flex-wrap items-center gap-2 mt-3">
                  <a href={`https://www.bilibili.com/video/${detail.bvid}`} target="_blank" rel="noreferrer">
                    <Button variant="outline" size="sm">
                      <ExternalLink /> 原视频
                    </Button>
                  </a>
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={!activeEpisode?.markdown}
                    onClick={async () => {
                      await navigator.clipboard.writeText(activeEpisode?.markdown || '');
                      setCopied(true);
                      setTimeout(() => setCopied(false), 1500);
                    }}
                  >
                    {copied ? <Check className="text-emerald-600" /> : <Copy />} 复制 Markdown
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={!activeEpisode?.srt}
                    onClick={() => downloadText(`${detail.bvid}_P${activeEpisode?.page_num}.srt`, activeEpisode?.srt || '')}
                  >
                    <FileDown /> 下载 SRT
                  </Button>
                  <Button
                    variant={confirmDelete ? 'destructive' : 'outline'}
                    size="sm"
                    onClick={async () => {
                      if (!confirmDelete) {
                        setConfirmDelete(true);
                        setTimeout(() => setConfirmDelete(false), 3000);
                        return;
                      }
                      try {
                        await api(`/api/videos/${detail.bvid}`, { method: 'DELETE' });
                        setConfirmDelete(false);
                        setDetail(null);
                        setRefreshTick((x) => x + 1);
                        onSelectBvid('');
                      } catch (e: any) {
                        setDetailError(e?.message || '删除视频失败');
                        setConfirmDelete(false);
                      }
                    }}
                    title="删除该视频的已存字幕（不影响任务记录）"
                  >
                    <Trash2 /> {confirmDelete ? '确认删除？' : '删除'}
                  </Button>
                </div>
              </div>
            </div>

            {detail.episodes.length > 0 ? (
              <>
                <div className="px-5 pt-4 flex flex-wrap gap-2">
                  {detail.episodes.map((ep) => (
                    <button
                      key={ep.cid}
                      onClick={() => setActiveCid(ep.cid)}
                      className={`px-3 py-1.5 rounded-md text-xs border transition-colors ${
                        activeEpisode?.cid === ep.cid
                          ? 'bg-primary text-white border-primary'
                          : 'bg-background hover:bg-muted border-input'
                      }`}
                      title={ep.part_title}
                    >
                      P{ep.page_num} · {ep.part_title?.slice(0, 14)}
                    </button>
                  ))}
                </div>
                <div className="px-5 pt-3 flex items-center gap-2 text-xs text-muted-foreground">
                  <Badge variant="secondary">{sourceLabel(activeEpisode?.subtitle_source)}</Badge>
                  <span>共 {activeEpisode?.subtitles.length || 0} 句 / {paragraphs.length} 段</span>
                  <span>· 点击左侧时间戳可跳转到 B 站对应秒数</span>
                </div>
                <CardContent className="pt-4 max-h-[58vh] overflow-y-auto">
                  {paragraphs.length === 0 ? (
                    <div className="py-12 text-center text-sm text-muted-foreground">该分P暂无字幕内容</div>
                  ) : (
                    <div className="space-y-4 leading-7 text-[15px]">
                      {paragraphs.map((p, i) => (
                        <div key={i} className="flex items-start gap-3 group">
                          <a
                            href={`https://www.bilibili.com/video/${detail.bvid}?p=${activeEpisode?.page_num}&t=${Math.floor(p.start)}`}
                            target="_blank"
                            rel="noreferrer"
                            className="shrink-0 font-mono text-xs mt-1 px-2 py-0.5 rounded bg-accent text-primary font-semibold hover:underline"
                          >
                            {formatDuration(Math.floor(p.start))}
                          </a>
                          <p className="flex-1 text-foreground/90">{p.text}</p>
                        </div>
                      ))}
                    </div>
                  )}
                </CardContent>
              </>
            ) : (
              <div className="p-12 text-center text-sm text-muted-foreground">
                该视频还没有分P数据。请到「任务队列」提交该 BV 的提取任务后再查看。
              </div>
            )}
          </div>
        )}
      </Card>
    </div>
  );
}
