import React, { useEffect, useState } from 'react';
import { Download, FileArchive, FolderDown, RefreshCw, Trash2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { Badge } from '@/components/ui/badge';
import { api, withTokenParam } from '@/api';
import type { ExportItem, VideoSummary } from '@/types';

interface ExportResult {
  filename: string;
  path: string;
  download_url: string;
  count: number;
}

export default function ExportPage({ videosVersion = 0 }: { videosVersion?: number }) {
  const [videos, setVideos] = useState<VideoSummary[]>([]);
  const [kw, setKw] = useState('');
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [exporting, setExporting] = useState(false);
  const [lastResult, setLastResult] = useState<ExportResult | null>(null);
  const [archives, setArchives] = useState<ExportItem[]>([]);
  const [error, setError] = useState<string | null>(null);

  const loadVideos = async () => {
    const all: VideoSummary[] = [];
    for (let p = 1; p <= 50; p++) {
      const res = await api(`/api/videos?page=${p}&page_size=100`);
      const batch: VideoSummary[] = res.items || [];
      all.push(...batch);
      if (all.length >= (res.total || 0) || !batch.length) break;
    }
    setVideos(all);
  };
  const loadArchives = async () => {
    const res = await api('/api/exports');
    setArchives(res.items || []);
  };

  useEffect(() => {
    loadVideos().catch(() => {});
    loadArchives().catch(() => {});
  }, [videosVersion]);

  const filtered = kw.trim()
    ? videos.filter((v) => (v.title || '').toLowerCase().includes(kw.trim().toLowerCase()) || (v.uploader_name || '').toLowerCase().includes(kw.trim().toLowerCase()))
    : videos;

  const toggle = (bvid: string) => {
    const next = new Set(selected);
    if (next.has(bvid)) next.delete(bvid);
    else next.add(bvid);
    setSelected(next);
  };

  const toggleAll = () => {
    const allSelected = filtered.length > 0 && filtered.every((v) => selected.has(v.bvid));
    const next = new Set(selected);
    if (allSelected) {
      filtered.forEach((v) => next.delete(v.bvid));
    } else {
      filtered.forEach((v) => next.add(v.bvid));
    }
    setSelected(next);
  };

  const doExport = async () => {
    if (!selected.size) return;
    setExporting(true);
    setError(null);
    try {
      const res = await api<ExportResult>('/api/exports/zip', {
        method: 'POST',
        body: JSON.stringify({ bvids: Array.from(selected) }),
      });
      setLastResult(res);
      await loadArchives();
    } catch (e: any) {
      setError(e.message);
    } finally {
      setExporting(false);
    }
  };

  return (
    <div className="space-y-6 max-w-5xl mx-auto">
      <Card>
        <CardHeader className="flex-row items-start justify-between space-y-0">
          <div>
            <CardTitle className="text-lg flex items-center gap-2">
              <FileArchive className="h-5 w-5 text-primary" /> 批量导出 ZIP 本地归档
            </CardTitle>
            <CardDescription className="mt-1">
              勾选视频后打包为 .zip（内含 Markdown + SRT + index.md），统一落盘到项目目录 <code className="bg-muted px-1.5 py-0.5 rounded">data/exports/</code>。
            </CardDescription>
          </div>
          <Button variant="outline" size="sm" onClick={() => { loadVideos(); loadArchives(); }}>
            <RefreshCw /> 刷新
          </Button>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex items-center justify-between border rounded-md px-4 py-2.5 bg-muted/30">
            <label className="flex items-center gap-3 text-sm font-medium cursor-pointer">
              <Checkbox checked={filtered.length > 0 && filtered.every((v) => selected.has(v.bvid))} onCheckedChange={toggleAll} />
              全选当前列表（已选 {selected.size} 个视频）
            </label>
            <Button onClick={doExport} disabled={!selected.size || exporting}>
              <Download /> {exporting ? '正在打包…' : `导出选中 (${selected.size})`}
            </Button>
          </div>

          {error && <div className="text-sm text-red-600 bg-red-50 rounded-md p-3">{error}</div>}

          {lastResult && (
            <div className="rounded-md border border-emerald-200 bg-emerald-50 p-4 space-y-2 text-sm">
              <div className="font-medium text-emerald-800">归档生成成功：{lastResult.filename}</div>
              <div className="text-xs text-emerald-700 break-all">本地路径：<code>{lastResult.path}</code></div>
              <a href={withTokenParam(lastResult.download_url)} download={lastResult.filename}>
                <Button size="sm" variant="secondary" className="mt-1">
                  <Download /> 下载 ZIP 到浏览器
                </Button>
              </a>
            </div>
          )}

          <Input placeholder="按标题或 UP 主筛选要导出的视频…" value={kw} onChange={(e) => setKw(e.target.value)} />

          <div className="divide-y border rounded-md max-h-[520px] overflow-y-auto">
            {filtered.map((v) => (
              <label key={v.bvid} className="flex items-center gap-3 p-3 cursor-pointer hover:bg-muted/30">
                <Checkbox checked={selected.has(v.bvid)} onCheckedChange={() => toggle(v.bvid)} />
                <div className="flex-1 min-w-0">
                  <div className="text-sm font-medium truncate">{v.title}</div>
                  <div className="text-xs text-muted-foreground">UP主：{v.uploader_name} · {v.bvid}</div>
                </div>
                <Badge variant="secondary" className="text-xs">{v.subtitle_count || 0}P 字幕</Badge>
              </label>
            ))}
            {!videos.length && <div className="p-8 text-center text-sm text-muted-foreground">暂无视频可导出</div>}
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-base flex items-center gap-2">
            <FolderDown className="h-4 w-4" /> data/exports/ 目录下的历史归档
          </CardTitle>
        </CardHeader>
        <CardContent>
          {archives.length === 0 ? (
            <div className="text-sm text-muted-foreground">暂无归档文件</div>
          ) : (
            <div className="space-y-2">
              {archives.map((a) => (
                <div key={a.filename} className="flex items-center justify-between text-sm border rounded-md px-3 py-2">
                  <div className="truncate font-mono text-xs">{a.filename}</div>
                  <div className="flex items-center gap-3 shrink-0 ml-3">
                    <span className="text-xs text-muted-foreground">{(a.size / 1024).toFixed(1)} KB</span>
                    <a href={withTokenParam(a.download_url)} download={a.filename}>
                      <Button size="sm" variant="outline">下载</Button>
                    </a>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="text-red-600 hover:text-red-700 hover:bg-red-50"
                      onClick={async () => {
                        try {
                          await api(`/api/exports/${encodeURIComponent(a.filename)}`, { method: 'DELETE' });
                          setArchives((prev) => prev.filter((x) => x.filename !== a.filename));
                        } catch (e: any) {
                          setError(e.message || '删除归档失败');
                        }
                      }}
                    >
                      <Trash2 className="h-4 w-4" /> 删除
                    </Button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
