import React, { useState } from 'react';
import { Search, ExternalLink, BookOpen, Clock } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Badge } from '@/components/ui/badge';
import { api, sourceLabel } from '@/api';
import type { SearchResult } from '@/types';
import { safeHighlightHtml } from '@/lib/utils';

interface Props {
  onOpenInReader: (bvid: string) => void;
}

export default function SearchPage({ onOpenInReader }: Props) {
  const [q, setQ] = useState('');
  const [uploader, setUploader] = useState('');
  const [source, setSource] = useState('');
  const [results, setResults] = useState<SearchResult[]>([]);
  const [loading, setLoading] = useState(false);
  const [searched, setSearched] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const runSearch = async (e?: React.FormEvent) => {
    e?.preventDefault();
    if (!q.trim()) return;
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams({ q: q.trim() });
      if (uploader.trim()) params.set('uploader', uploader.trim());
      if (source) params.set('source', source);
      const res = await api(`/api/search?${params.toString()}`);
      setResults(res.results || []);
      setSearched(true);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="space-y-6 max-w-5xl mx-auto">
      <Card>
        <CardHeader>
          <CardTitle className="text-lg">全文检索（SQLite FTS5）</CardTitle>
          <CardDescription>搜索已提取字幕的标题、UP 主或字幕正文，直接跳转到对应时间点。</CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={runSearch} className="space-y-3">
            <div className="flex gap-3">
              <Input placeholder="输入关键词，如：神经网络、财报分析、开箱…" value={q} onChange={(e) => setQ(e.target.value)} />
              <Button type="submit" disabled={loading} className="shrink-0">
                <Search /> {loading ? '搜索中…' : '搜索'}
              </Button>
            </div>
            <div className="flex flex-wrap gap-3">
              <Input
                className="sm:w-56"
                placeholder="按 UP 主筛选（可选）"
                value={uploader}
                onChange={(e) => setUploader(e.target.value)}
              />
              <select
                className="h-9 rounded-md border border-input bg-background px-3 text-sm"
                value={source}
                onChange={(e) => setSource(e.target.value)}
              >
                <option value="">全部字幕来源</option>
                <option value="bilibili_api">官方字幕</option>
                <option value="ai_subtitle">AI 字幕</option>
                <option value="local_asr">Whisper 转写</option>
              </select>
            </div>
          </form>
          {error && <p className="text-sm text-red-500 mt-3">{error}</p>}
        </CardContent>
      </Card>

      {searched && (
        <div className="space-y-3">
          <div className="text-sm text-muted-foreground">共找到 {results.length} 条匹配</div>
          {results.map((r, idx) => (
            <Card key={`${r.bvid}-${r.cid}-${idx}`} className="hover:shadow-md transition-shadow">
              <CardContent className="p-5">
                <div className="flex items-start justify-between gap-4">
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="font-semibold text-sm">{r.title}</span>
                      <Badge variant="secondary" className="text-[10px]">{sourceLabel(r.subtitle_source)}</Badge>
                      <span className="text-xs text-muted-foreground">P{r.page_num} · {r.part_title}</span>
                    </div>
                    <div className="text-xs text-muted-foreground mt-1">UP主：{r.uploader_name} · <span className="font-mono">{r.bvid}</span></div>
                    <p
                      className="text-sm leading-7 mt-3 bg-muted/40 rounded-md px-3 py-2"
                      dangerouslySetInnerHTML={{ __html: safeHighlightHtml(r.highlight) }}
                    />
                  </div>
                  <div className="flex flex-col gap-2 shrink-0">
                    <a href={r.jump_url} target="_blank" rel="noreferrer">
                      <Button size="sm" variant="default">
                        <Clock /> 跳转时间点{typeof r.jump_seconds === 'number' ? ` (${r.jump_seconds}s)` : ''}
                      </Button>
                    </a>
                    <Button size="sm" variant="outline" onClick={() => onOpenInReader(r.bvid)}>
                      <BookOpen /> 阅读全文
                    </Button>
                  </div>
                </div>
              </CardContent>
            </Card>
          ))}
          {!results.length && (
            <Card>
              <CardContent className="py-12 text-center text-sm text-muted-foreground">
                未找到匹配字幕。请确认相关视频已完成字幕提取。
              </CardContent>
            </Card>
          )}
        </div>
      )}
    </div>
  );
}
