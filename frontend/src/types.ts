export type Account = {
  id: number;
  username: string | null;
  first_name: string | null;
  last_name: string | null;
};

export type Auth = {
  state: "phone" | "code" | "password" | "authorized";
  configured: boolean;
  account: Account | null;
  error: string | null;
};

export type Chat = {
  id: number;
  telegram_chat_id: number;
  title: string;
  chat_type: string;
  archived: boolean;
  favorite: boolean;
  forum: boolean;
  protected: boolean;
  last_sync_at: string | null;
  indexing_status: string;
  media_count: number;
  history_complete: boolean;
  job?: Job | null;
};

export type Job = {
  id: number;
  chat_id: number;
  status: string;
  mode: string;
  processed_messages: number;
  discovered_media: number;
  saved_media: number;
  total_messages: number | null;
  rate: number;
  elapsed_seconds: number;
  percent: number | null;
  error_message: string | null;
};

export type Media = {
  id: number;
  chat_title: string;
  telegram_chat_id: number;
  duplicate_count?: number;
  similarity?: number;
  chat_id: number;
  message_id: number;
  sender_id: number | null;
  sender_name: string | null;
  topic_id: number | null;
  media_type: string;
  telegram_document_id: number | null;
  file_name: string | null;
  file_size: number | null;
  duration: number | null;
  width: number | null;
  height: number | null;
  mime_type: string | null;
  caption: string | null;
  message_text: string | null;
  message_date: string;
  indexed_at: string;
  thumbnail_available: boolean;
  local: boolean;
  protected: boolean;
  message_link: string | null;
};

export type Filters = {
  recognized_only?: boolean;
  q?: string;
  media_type?: string;
  extension?: string;
  mime_type?: string;
  name?: string;
  text?: string;
  caption?: string;
  sender?: string;
  sender_id?: number;
  min_duration?: number;
  max_duration?: number;
  min_size?: number;
  max_size?: number;
  height?: number;
  width?: number;
  resolution?: number;
  orientation?: string;
  aspect?: string;
  from_date?: string;
  to_date?: string;
  has_caption?: boolean;
  local?: boolean;
  topic_id?: number;
  sort?: string;
  order?: string;
};

export type Preset = { id: number; name: string; filters_json: Filters };

export type MediaPage = {
  items: Media[];
  total: number;
  next_offset: number | null;
};
export type ChatPage = { items: Chat[]; next_offset: number | null };
export type TopicCursor = {
  offset_topic: number;
  offset_id: number;
  offset_date: string;
};
export type TopicPage = {
  items: { id: number; title: string }[];
  next: TopicCursor | null;
};

export type Settings = {
  cache_mb: number;
  cache_bytes: number;
  downloads_bytes: number;
};
export type Bin = { label: string; total: number };
export type Extreme = { id: number; file_name: string | null; value: number };
export type Stats = {
  total: number;
  bytes: number | null;
  avg_bytes: number | null;
  seconds: number | null;
  avg_seconds: number | null;
  complete: boolean;
  largest: Extreme | null;
  longest: Extreme | null;
  by_type: Bin[];
  by_size: Bin[];
  by_duration: Bin[];
  by_month: Bin[];
  by_sender: Bin[];
};
