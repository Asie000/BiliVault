export interface TaskItem {
  id: number;
  bvid: string;
  cid: number | null;
  status: string;
  progress: number;
  error_msg?: string | null;
  video_title?: string | null;
  batch_id?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface BatchItem {
  id: string;
  source_type: string;
  total_uploaders: number;
  processed_uploaders: number;
  enqueued_videos: number;
  skipped_videos: number;
  status: string; // expanding | completed | partial | failed | cancelled
  error_msg?: string | null;
  created_at?: string | null;
}

export interface VideoSummary {
  bvid: string;
  aid: number;
  title: string;
  uploader_name?: string;
  uploader_mid?: number;
  pubdate?: number;
  duration?: number;
  cover_url?: string;
  description?: string;
  episode_count?: number;
  subtitle_count?: number;
  created_at?: string;
}

export interface SubtitleSegment {
  from: number;
  to: number;
  content: string;
}

export interface Episode {
  cid: number;
  bvid: string;
  page_num: number;
  part_title?: string;
  duration?: number;
  subtitle_source: string;
  language?: string;
  subtitles: SubtitleSegment[];
  paragraphs?: { start: number; end: number; text: string }[];
  merged_text?: string;
  markdown?: string;
  srt?: string;
}

export interface VideoDetail extends VideoSummary {
  episodes: Episode[];
}

export interface SearchResult {
  bvid: string;
  cid: string | number;
  title: string;
  uploader_name: string;
  snippet?: string;
  highlight: string;
  cover_url?: string;
  page_num?: number;
  part_title?: string;
  subtitle_source?: string;
  jump_seconds?: number | null;
  jump_url: string;
}

export interface LibraryStats {
  video_count: number;
  episode_count: number;
  subtitle_episode_count: number;
  total_duration_sec: number;
  total_chars: number;
  by_source: Record<string, number>;
  top_uploaders: { name: string; count: number }[];
  tasks_by_status: Record<string, number>;
}

export interface ExportItem {
  filename: string;
  size: number;
  download_url: string;
}
