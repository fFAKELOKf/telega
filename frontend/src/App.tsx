import {
  keepPreviousData,
  QueryClient,
  QueryClientProvider,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import {
  Archive,
  ArrowDown,
  ArrowUp,
  BarChart3,
  ChevronLeft,
  ChevronRight,
  Download,
  Ellipsis,
  Film,
  LayoutGrid,
  List,
  LogOut,
  Menu,
  Moon,
  RefreshCw,
  RotateCcw,
  Search,
  Send,
  Settings,
  SlidersHorizontal,
  Star,
  Sun,
  Table2,
  X,
} from "lucide-react";
import { useDeferredValue, useEffect, useRef, useState } from "react";
import { errorText, params, request } from "./api";
import { FilterDialog } from "./components/Filters";
import { Gallery, MediaDetails, type View } from "./components/Gallery";
import { AnalysisBatch, PreviewQueuePanel } from "./components/LocalAnalysis";
import { Login } from "./components/Login";
import {
  activeJobs,
  BulkIndexing,
  IndexDialog,
  type IndexOptions,
  IndexProgress,
  IndexQueueDialog,
  openJobs,
  SettingsDialog,
  StatsDialog,
  syncLabel,
  useIndexJob,
} from "./components/Panels";
import { Button } from "./components/ui";
import { chatTypes, formatNumber, mediaTypes, statusNames } from "./format";
import type {
  Account,
  Auth,
  Chat,
  ChatPage,
  Filters,
  Job,
  Media,
  MediaPage,
} from "./types";

const sortOptions = {
  date: "Дата отправки",
  duration: "Длительность",
  size: "Размер файла",
  indexed: "Дата индексации",
  name: "Имя файла",
  width: "Ширина",
  height: "Высота",
  pixels: "Количество пикселей",
  type: "Тип медиа",
  sender: "Отправитель",
};
const viewOptions = [
  ["grid", "Сетка", LayoutGrid],
  ["list", "Список", List],
  ["table", "Таблица", Table2],
] as const;
const pageSize = 120;
// PageFilters in the API allows offsets through 10,000,000.
const maxPage = Math.floor(10_000_000 / pageSize);

function Avatar({ chat }: { chat: Chat }) {
  const [failed, setFailed] = useState(false);
  const initials = chat.title
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => Array.from(part)[0])
    .join("")
    .toUpperCase();
  return (
    <span className={`avatar avatar-${chat.id % 5}`} aria-hidden="true">
      {failed ? (
        initials || "?"
      ) : (
        <img
          src={`/api/chats/${chat.id}/avatar`}
          alt=""
          loading="lazy"
          onError={() => setFailed(true)}
        />
      )}
    </span>
  );
}

function Sidebar({
  selected,
  choose,
  refresh,
  refreshing,
  open,
  close,
  account,
  logout,
  loggingOut,
}: {
  selected: number | null;
  choose: (id: number | null) => void;
  refresh: () => void;
  refreshing: boolean;
  open: boolean;
  close: () => void;
  account: Account;
  logout: () => void;
  loggingOut: boolean;
}) {
  const [search, setSearch] = useState("");
  const [kind, setKind] = useState("");
  const [scope, setScope] = useState<"active" | "favorites" | "archive">(
    "active",
  );
  const q = useDeferredValue(search);
  const results = useInfiniteQuery({
    queryKey: ["chats", q, kind, scope],
    queryFn: ({ pageParam, signal }) =>
      request<ChatPage>(
        `/chats${params({
          q,
          kind,
          archived: scope === "favorites" ? undefined : scope === "archive",
          favorite: scope === "favorites" || undefined,
          offset: pageParam,
        })}`,
        { signal },
      ),
    initialPageParam: 0,
    getNextPageParam: (page) => page.next_offset ?? undefined,
    refetchInterval: 7000,
  });
  const chats = results.data?.pages.flatMap((page) => page.items) ?? [];
  const name =
    [account.first_name, account.last_name].filter(Boolean).join(" ") ||
    account.username ||
    "Telegram";

  return (
    <aside
      className={`sidebar${open ? " sidebar-open" : ""}`}
      aria-label="Чаты"
    >
      <div className="sidebar-top">
        <div className="section-heading">
          <h2>Чаты</h2>
          <Button
            variant="ghost"
            size="icon"
            disabled={refreshing}
            onClick={refresh}
            title="Обновить чаты"
            aria-label="Обновить чаты"
          >
            <RefreshCw size={16} className={refreshing ? "spin" : ""} />
          </Button>
        </div>
        <label className="search-box">
          <Search size={17} />
          <input
            aria-label="Поиск чатов"
            value={search}
            maxLength={250}
            placeholder="Поиск чатов"
            onChange={(e) => setSearch(e.target.value)}
          />
        </label>
        <div className="chat-tabs" aria-label="Разделы чатов">
          <button
            type="button"
            aria-pressed={scope === "active"}
            onClick={() => setScope("active")}
          >
            Все
          </button>
          <button
            type="button"
            aria-pressed={scope === "favorites"}
            onClick={() => setScope("favorites")}
          >
            <Star size={13} /> Избранные
          </button>
          <button
            type="button"
            aria-pressed={scope === "archive"}
            onClick={() => setScope("archive")}
          >
            <Archive size={13} /> Архив
          </button>
        </div>
        <select
          aria-label="Тип чата"
          value={kind}
          onChange={(e) => setKind(e.target.value)}
        >
          <option value="">Все типы чатов</option>
          {Object.entries(chatTypes).map(([key, label]) => (
            <option key={key} value={key}>
              {label}
            </option>
          ))}
        </select>
      </div>
      <nav className="chat-list">
        <button
          className={`chat-row library-entry${selected === null ? " selected" : ""}`}
          type="button"
          aria-current={selected === null ? "true" : undefined}
          onClick={() => {
            choose(null);
            close();
          }}
        >
          <span className="avatar">
            <Search size={18} />
          </span>
          <span className="chat-entry">
            <strong>Все чаты</strong>
            <small>Поиск по индексу</small>
          </span>
        </button>
        {results.isPending && (
          <p className="muted list-note">Загружаем чаты…</p>
        )}
        {results.isError && (
          <p className="error list-note" role="alert">
            {errorText(results.error)}
          </p>
        )}
        {chats.length === 0 && !results.isPending && !results.isError && (
          <p className="muted list-note">
            {refreshing ? "Обновляем список…" : "Здесь пока нет чатов."}
          </p>
        )}
        {chats.map((chat) => (
          <button
            className={`chat-row${selected === chat.id ? " selected" : ""}`}
            type="button"
            key={chat.id}
            onClick={() => {
              choose(chat.id);
              close();
            }}
            aria-current={selected === chat.id ? "true" : undefined}
          >
            <Avatar chat={chat} />
            <span className="chat-entry">
              <strong>
                {chat.title}
                {chat.favorite && <Star size={12} fill="currentColor" />}
              </strong>
              <small>
                {chatTypes[chat.chat_type]}
                {chat.indexing_status !== "idle" && (
                  <span
                    className={`live-dot status-${chat.indexing_status}`}
                    title={statusNames[chat.indexing_status]}
                    aria-label={statusNames[chat.indexing_status]}
                  />
                )}
              </small>
            </span>
            <span className="chat-count" title="Проиндексировано медиа">
              {formatNumber(chat.media_count)}
            </span>
          </button>
        ))}
        {results.hasNextPage && (
          <Button
            variant="ghost"
            className="load-chats"
            onClick={() => void results.fetchNextPage()}
            disabled={results.isFetchingNextPage}
          >
            Ещё чаты
          </Button>
        )}
      </nav>
      <div className="account">
        <span className="account-avatar">
          {Array.from(name)[0]?.toUpperCase()}
        </span>
        <div>
          <strong>{name}</strong>
          <small>
            {account.username ? `@${account.username}` : "Аккаунт Telegram"}
          </small>
        </div>
        <Button
          variant="ghost"
          size="icon"
          title="Выйти"
          aria-label="Выйти"
          onClick={logout}
          disabled={loggingOut}
        >
          <LogOut size={17} />
        </Button>
      </div>
    </aside>
  );
}

function Blank({
  title,
  text,
  children,
}: {
  title: string;
  text?: string;
  children?: React.ReactNode;
}) {
  return (
    <div className="blank">
      <span className="blank-icon">
        <Film size={29} strokeWidth={1.6} />
      </span>
      <h2>{title}</h2>
      {text && <p className="muted">{text}</p>}
      {children}
    </div>
  );
}

function Workspace({
  account,
  signedOut,
  theme,
  toggleTheme,
}: {
  account: Account;
  signedOut: () => void;
  theme: string;
  toggleTheme: () => void;
}) {
  const client = useQueryClient();
  const [selected, setSelected] = useState<number | null>(null);
  const [page, setPage] = useState(0);
  const [duplicates, setDuplicates] = useState(false);
  const [duplicateOf, setDuplicateOf] = useState<number | null>(null);
  const [similarTo, setSimilarTo] = useState<number | null>(null);
  const allChats = selected === null;
  const [view, setView] = useState<View>("grid");
  const [filters, setFilters] = useState<Filters>({});
  const deferred = useDeferredValue(filters);
  const [item, setItem] = useState<{
    id: number;
    play: boolean;
    key: number;
    duplicateCount?: number;
  } | null>(null);
  const [panel, setPanel] = useState<
    | "filters"
    | "index"
    | "index-queue"
    | "stats"
    | "global-stats"
    | "settings"
    | null
  >(null);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [toolsOpen, setToolsOpen] = useState(false);
  const toolsToggle = useRef<HTMLButtonElement>(null);
  const toolsClose = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (toolsOpen) toolsClose.current?.focus();
  }, [toolsOpen]);

  function closeTools() {
    setToolsOpen(false);
    toolsToggle.current?.focus();
  }
  const [error, setError] = useState("");
  const autoRefreshed = useRef(false);
  const autoStarted = useRef(new Set<number>());

  const chatState = useQuery({
    queryKey: ["chat", selected],
    queryFn: ({ signal }) => request<Chat>(`/chats/${selected}`, { signal }),
    enabled: selected !== null,
    refetchInterval: 5000,
  });
  const chat = chatState.data;
  const job = useIndexJob(chat);
  const working = !!job && activeJobs.has(job.status);
  const busy = !!job && openJobs.has(job.status);

  const media = useQuery({
    queryKey: [
      "media",
      selected,
      deferred,
      page,
      duplicates,
      duplicateOf,
      similarTo,
    ],
    queryFn: ({ signal }) => {
      const path = allChats ? "/media" : `/chats/${selected}/media`;
      return request<MediaPage>(
        `${path}${params({
          ...deferred,
          offset: page * pageSize,
          limit: pageSize,
          duplicates: allChats && duplicates ? true : undefined,
          duplicate_of: allChats ? duplicateOf : undefined,
          similar_to: allChats ? similarTo : undefined,
        })}`,
        { signal },
      );
    },
    placeholderData: keepPreviousData,
    refetchInterval: working ? 2200 : 12000,
  });

  const details = useQuery({
    queryKey: ["item", item?.id],
    queryFn: ({ signal }) => request<Media>(`/media/${item?.id}`, { signal }),
    enabled: item !== null,
  });

  const { mutate: refresh, isPending: refreshing } = useMutation({
    mutationFn: () => request("/chats/refresh", { method: "POST" }),
    onMutate: () => setError(""),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["chats"] }),
    onError: (failure) => setError(errorText(failure)),
  });
  useEffect(() => {
    if (autoRefreshed.current) return;
    autoRefreshed.current = true;
    refresh();
  }, [refresh]);

  const { mutate: start, isPending: starting } = useMutation({
    mutationFn: ({ id, options }: { id: number; options: IndexOptions }) =>
      request<Job>(`/chats/${id}/index`, { method: "POST", body: options }),
    onMutate: () => setError(""),
    onSuccess: (result) => {
      client.setQueryData(["job", result.id], result);
      client.setQueryData<Chat>(
        ["chat", result.chat_id],
        (previous) => previous && { ...previous, job: result },
      );
      void client.invalidateQueries({ queryKey: ["chat", result.chat_id] });
      setPanel(null);
    },
    onError: (failure) => setError(errorText(failure)),
  });
  useEffect(() => {
    if (
      chat &&
      !chat.last_sync_at &&
      chat.indexing_status === "idle" &&
      !chat.job &&
      !autoStarted.current.has(chat.id)
    ) {
      autoStarted.current.add(chat.id);
      start({ id: chat.id, options: { mode: "full" } });
    }
  }, [chat, start]);
  useEffect(() => {
    if (job?.status === "done") {
      void client.invalidateQueries({ queryKey: ["media", job.chat_id] });
      void client.invalidateQueries({ queryKey: ["media", null] });
      void client.invalidateQueries({ queryKey: ["chat", job.chat_id] });
      void client.invalidateQueries({ queryKey: ["chats"] });
    }
  }, [client, job?.id, job?.chat_id, job?.status]);

  const changeJob = useMutation({
    mutationFn: ({ id, action }: { id: number; action: string }) =>
      request<Job>(`/indexing/${id}/${action}`, { method: "POST" }),
    onMutate: () => setError(""),
    onSuccess: (state) => {
      client.setQueryData(["job", state.id], state);
      void client.invalidateQueries({ queryKey: ["chat", state.chat_id] });
      void client.invalidateQueries({ queryKey: ["chats"] });
    },
    onError: (failure) => setError(errorText(failure)),
  });
  const favorite = useMutation({
    mutationFn: (target: Chat) =>
      request(`/chats/${target.id}`, {
        method: "PATCH",
        body: { favorite: !target.favorite },
      }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["chats"] });
      void client.invalidateQueries({ queryKey: ["chat", selected] });
    },
    onError: (failure) => setError(errorText(failure)),
  });
  const logout = useMutation({
    mutationFn: () => request("/auth/logout", { method: "POST" }),
    onSuccess: signedOut,
    onError: (failure) => setError(errorText(failure)),
  });
  const copy = useMutation({
    mutationFn: ({ id, remove }: { id: number; remove: boolean }) =>
      request(`/media/${id}/save`, { method: remove ? "DELETE" : "POST" }),
    onMutate: () => setError(""),
    onSuccess: (_, { id }) => {
      void client.invalidateQueries({ queryKey: ["item", id] });
      void client.invalidateQueries({ queryKey: ["media"] });
      void client.invalidateQueries({ queryKey: ["local-analysis", id] });
      void client.invalidateQueries({ queryKey: ["settings"] });
    },
    onError: (failure) => setError(errorText(failure)),
  });

  function openChat(id: number | null) {
    if (selected === id && !(id === null && (similarTo || duplicates))) return;
    setSelected(id);
    setDuplicates(false);
    setDuplicateOf(null);
    setSimilarTo(null);
    setItem(null);
    setPage(0);
    setFilters({});
    setError("");
  }

  function apply(next: Filters) {
    setPage(0);
    setFilters(next);
  }

  function pick(id: number, play = false, duplicateCount?: number) {
    setItem((previous) => ({
      id,
      play,
      key: (previous?.key ?? 0) + 1,
      duplicateCount,
    }));
  }

  const activeFilters = Object.entries(filters).filter(
    ([key, value]) =>
      !["q", "sort", "order", "recognized_only"].includes(key) &&
      value !== "" &&
      value !== null &&
      value !== undefined,
  ).length;
  const data = media.data;
  const loaded = !media.isPlaceholderData && data !== undefined;
  const lastPage = Math.min(
    maxPage,
    Math.max(0, Math.ceil((data?.total ?? 0) / pageSize) - 1),
  );
  useEffect(() => {
    if (loaded && deferred === filters && page > lastPage) setPage(lastPage);
  }, [deferred, filters, lastPage, loaded, page]);
  const startIndex =
    data?.total && loaded && data.items.length ? page * pageSize + 1 : 0;
  const endIndex = startIndex ? startIndex + (data?.items.length ?? 1) - 1 : 0;

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <Button
            variant="ghost"
            size="icon"
            className="mobile-menu"
            aria-label="Открыть чаты"
            onClick={() => setSidebarOpen(!sidebarOpen)}
          >
            <Menu size={21} />
          </Button>
          <span className="brand-mark">
            <Send size={19} />
          </span>
          <h1>Media Browser</h1>
        </div>
        <div className="top-actions">
          <Button
            variant="ghost"
            size="icon"
            aria-label="Статистика медиатеки"
            title="Статистика медиатеки"
            onClick={() => setPanel("global-stats")}
          >
            <BarChart3 size={19} />
          </Button>
          <Button
            variant="ghost"
            size="icon"
            aria-label="Переключить тему"
            title="Переключить тему"
            onClick={toggleTheme}
          >
            {theme === "dark" ? <Sun size={19} /> : <Moon size={19} />}
          </Button>
          <Button
            variant="ghost"
            size="icon"
            aria-label="Настройки"
            title="Настройки"
            onClick={() => {
              setError("");
              setPanel("settings");
            }}
          >
            <Settings size={19} />
          </Button>
        </div>
      </header>
      <div className="workspace">
        {sidebarOpen && (
          <button
            className="sidebar-backdrop"
            aria-label="Закрыть чаты"
            onClick={() => setSidebarOpen(false)}
          />
        )}
        <Sidebar
          selected={selected}
          choose={openChat}
          refresh={refresh}
          refreshing={refreshing}
          open={sidebarOpen}
          close={() => setSidebarOpen(false)}
          account={account}
          logout={() => logout.mutate()}
          loggingOut={logout.isPending}
        />
        <main className="library">
          {error && (
            <div className="workspace-error error" role="alert">
              {error}
            </div>
          )}
          {chatState.isError ? (
            <Blank
              title="Не удалось загрузить чат"
              text={errorText(chatState.error)}
            />
          ) : !allChats && !chat ? (
            <Blank title="Загружаем чат…" />
          ) : (
            <>
              {!chat && (
                <div className="chat-heading library-heading">
                  <div>
                    <h2 className="library-title">
                      {similarTo
                        ? "Похожие файлы"
                        : duplicateOf
                          ? "Копии файла"
                          : "Все чаты"}
                    </h2>
                    <p className="muted">
                      {similarTo
                        ? "Сравнение проиндексированных миниатюр Telegram."
                        : duplicates
                          ? "Совпадения по идентификатору вложения Telegram."
                          : "Поиск по индексу, включая архив. Один файл — один результат."}
                    </p>
                  </div>
                  <Button
                    aria-pressed={duplicates}
                    className={duplicates ? "filter-active" : ""}
                    onClick={() => {
                      setDuplicates(!duplicates);
                      setSimilarTo(null);
                      setDuplicateOf(null);
                      setPage(0);
                      setItem(null);
                    }}
                  >
                    Дубликаты
                  </Button>
                </div>
              )}
              {similarTo && (
                <Button
                  className="back-to-duplicates"
                  size="small"
                  variant="ghost"
                  onClick={() => {
                    setSimilarTo(null);
                    setItem(null);
                    setPage(0);
                  }}
                >
                  <ChevronLeft size={16} /> Все чаты
                </Button>
              )}
              {duplicateOf && (
                <Button
                  className="back-to-duplicates"
                  size="small"
                  variant="ghost"
                  onClick={() => {
                    setDuplicateOf(null);
                    setPage(0);
                    setItem(null);
                  }}
                >
                  <ChevronLeft size={16} /> Все дубликаты
                </Button>
              )}
              {chat && (
                <div className="chat-heading">
                  <div>
                    <div className="chat-title">
                      <h2>{chat.title}</h2>
                      <Button
                        variant="ghost"
                        size="icon"
                        aria-label={
                          chat.favorite ? "Убрать из избранного" : "В избранное"
                        }
                        disabled={favorite.isPending}
                        onClick={() => favorite.mutate(chat)}
                      >
                        <Star
                          size={19}
                          fill={chat.favorite ? "currentColor" : "none"}
                        />
                      </Button>
                    </div>
                    <p className="muted">
                      {chatTypes[chat.chat_type]} ·{" "}
                      {formatNumber(chat.media_count)} медиа · {syncLabel(chat)}
                    </p>
                  </div>
                  <div className="chat-heading-actions">
                    <Button
                      onClick={() => setPanel("index")}
                      disabled={starting || busy}
                    >
                      <RefreshCw size={16} /> <span>Индексация</span>
                    </Button>
                    <Button
                      size="icon"
                      aria-label="Статистика чата"
                      onClick={() => setPanel("stats")}
                    >
                      <BarChart3 size={18} />
                    </Button>
                    <details className="export-menu">
                      <summary
                        className="button outline icon-button"
                        title="Экспорт"
                        aria-label="Экспорт"
                      >
                        <Download size={18} />
                      </summary>
                      <div>
                        {["csv", "xlsx", "json"].map((format) => (
                          <a
                            key={format}
                            href={`/api/chats/${chat.id}/export${params({ ...filters, format })}`}
                            download
                          >
                            {format.toUpperCase()}
                          </a>
                        ))}
                      </div>
                    </details>
                  </div>
                </div>
              )}
              <div className="library-settings">
                <div className="library-toolbar">
                  <label className="search-box">
                    <Search size={18} />
                    <input
                      aria-label="Поиск медиа"
                      placeholder={
                        filters.recognized_only
                          ? "Текст на изображении или в PDF"
                          : "Имя файла, подпись, текст в файле"
                      }
                      maxLength={250}
                      value={filters.q ?? ""}
                      onChange={(e) => apply({ ...filters, q: e.target.value })}
                    />
                  </label>
                  <Button
                    onClick={() => setPanel("filters")}
                    aria-label="Фильтры"
                    className={`filter-button${activeFilters ? " filter-active" : ""}`}
                  >
                    <SlidersHorizontal size={16} />{" "}
                    <span className="filter-label">Фильтры</span>
                    {activeFilters > 0 && (
                      <span className="filter-count">{activeFilters}</span>
                    )}
                  </Button>
                  {activeFilters > 0 && (
                    <Button
                      size="icon"
                      variant="ghost"
                      aria-label="Сбросить фильтры"
                      onClick={() =>
                        apply({
                          q: filters.q,
                          sort: filters.sort,
                          order: filters.order,
                        })
                      }
                    >
                      <RotateCcw size={16} />
                    </Button>
                  )}
                  <Button
                    ref={toolsToggle}
                    className="mobile-tools-toggle"
                    size="icon"
                    aria-label="Индексация и обработка"
                    aria-expanded={toolsOpen}
                    aria-controls="media-tools"
                    onClick={() => setToolsOpen(true)}
                  >
                    <Ellipsis size={21} />
                  </Button>
                </div>
                {toolsOpen && (
                  <button
                    className="mobile-tools-backdrop"
                    type="button"
                    aria-label="Закрыть панель"
                    tabIndex={-1}
                    onClick={closeTools}
                  />
                )}
                <section
                  id="media-tools"
                  className="media-tools"
                  data-open={toolsOpen}
                  aria-label="Индексация и обработка"
                  onKeyDown={(event) => {
                    if (toolsOpen && event.key === "Escape") {
                      event.stopPropagation();
                      closeTools();
                    }
                  }}
                >
                  <div className="mobile-tools-heading">
                    <h2>Индексация и обработка</h2>
                    <Button
                      ref={toolsClose}
                      size="icon"
                      variant="ghost"
                      aria-label="Закрыть инструменты"
                      onClick={closeTools}
                    >
                      <X size={20} />
                    </Button>
                  </div>
                  {allChats && !duplicates && !similarTo && (
                    <BulkIndexing
                      openControls={() => setPanel("index-queue")}
                    />
                  )}
                  {job && (
                    <IndexProgress
                      job={job}
                      pending={changeJob.isPending}
                      action={(action) =>
                        changeJob.mutate({ id: job.id, action })
                      }
                    />
                  )}
                  <div className="analysis-toolbar">
                    <Button
                      size="small"
                      aria-pressed={!!filters.recognized_only}
                      variant={filters.recognized_only ? "quiet" : "outline"}
                      onClick={() =>
                        apply({
                          ...filters,
                          recognized_only: filters.recognized_only
                            ? undefined
                            : true,
                        })
                      }
                    >
                      Текст в файлах
                    </Button>
                    {allChats && <PreviewQueuePanel />}
                    {allChats && !similarTo && <AnalysisBatch />}
                  </div>
                </section>
              </div>
              <div className="gallery-toolbar">
                <div className="type-tabs">
                  {[
                    ["", "Все медиа"],
                    ["video", "Видео"],
                    ["photo", "Фото"],
                    ["audio", "Аудио"],
                    ["document", "Документы"],
                    ...(filters.media_type &&
                    !["video", "photo", "audio", "document"].includes(
                      filters.media_type,
                    )
                      ? [[filters.media_type, mediaTypes[filters.media_type]]]
                      : []),
                  ].map(([type, label]) => (
                    <button
                      type="button"
                      key={type}
                      aria-pressed={(filters.media_type ?? "") === type}
                      onClick={() =>
                        apply({ ...filters, media_type: type || undefined })
                      }
                    >
                      {label}
                    </button>
                  ))}
                </div>
                <div className="gallery-controls">
                  <label>
                    <span className="sr-only">Сортировка</span>
                    <select
                      value={filters.sort ?? "duration"}
                      onChange={(e) =>
                        apply({ ...filters, sort: e.target.value })
                      }
                    >
                      {Object.entries(sortOptions).map(([key, label]) => (
                        <option key={key} value={key}>
                          {label}
                        </option>
                      ))}
                    </select>
                  </label>
                  <Button
                    size="icon"
                    variant="ghost"
                    aria-label={
                      (filters.order ?? "desc") === "desc"
                        ? "Сортировать по возрастанию"
                        : "Сортировать по убыванию"
                    }
                    onClick={() =>
                      apply({
                        ...filters,
                        order:
                          (filters.order ?? "desc") === "desc" ? "asc" : "desc",
                      })
                    }
                  >
                    {filters.order === "asc" ? (
                      <ArrowUp size={17} />
                    ) : (
                      <ArrowDown size={17} />
                    )}
                  </Button>
                  <div className="view-switch" aria-label="Вид медиатеки">
                    {viewOptions.map(([key, label, Icon]) => (
                      <Button
                        variant="ghost"
                        size="icon"
                        key={key}
                        title={label}
                        aria-label={label}
                        aria-pressed={view === key}
                        onClick={() => setView(key)}
                      >
                        <Icon size={16} />
                      </Button>
                    ))}
                  </div>
                </div>
              </div>
              {media.isError ? (
                <Blank
                  title="Не удалось загрузить медиа"
                  text={errorText(media.error)}
                />
              ) : loaded && data.items.length > 0 ? (
                <Gallery
                  key={`${selected}-${view}-${page}-${duplicates}-${duplicateOf}-${similarTo}`}
                  items={data.items}
                  view={view}
                  selected={item?.id ?? null}
                  select={(target, play) =>
                    pick(target.id, play, target.duplicate_count)
                  }
                  showChat={allChats}
                />
              ) : (
                <Blank
                  title={
                    media.isPending || media.isPlaceholderData
                      ? "Загружаем медиа…"
                      : similarTo
                        ? "Похожие файлы не найдены"
                        : duplicates
                          ? "Дубликаты не найдены"
                          : "Медиа не найдены"
                  }
                  text={
                    working
                      ? "Результаты появятся по мере индексации."
                      : similarTo
                        ? "Нажмите «Индексировать превью», чтобы добавить миниатюры других файлов."
                        : allChats
                          ? "Измените фильтры или запустите индексацию чатов."
                          : "Измените фильтры или проиндексируйте историю чата."
                  }
                />
              )}
              {loaded && !!data.total && (
                <footer className="page-controls">
                  <span>
                    {formatNumber(startIndex)}–{formatNumber(endIndex)} из{" "}
                    {formatNumber(data.total)}
                  </span>
                  <Button
                    size="icon"
                    aria-label="Предыдущая страница"
                    disabled={page === 0}
                    onClick={() => setPage(page - 1)}
                  >
                    <ChevronLeft size={17} />
                  </Button>
                  {lastPage > 0 && (
                    <form
                      className="page-picker"
                      onSubmit={(event) => {
                        event.preventDefault();
                        const number = Number(
                          new FormData(event.currentTarget).get("page"),
                        );
                        if (
                          Number.isInteger(number) &&
                          number >= 1 &&
                          number <= lastPage + 1
                        ) {
                          setPage(number - 1);
                        }
                      }}
                    >
                      <label htmlFor="gallery-page">Страница</label>
                      <input
                        key={page}
                        id="gallery-page"
                        name="page"
                        aria-label="Номер страницы"
                        type="number"
                        inputMode="numeric"
                        min={1}
                        max={lastPage + 1}
                        step={1}
                        required
                        defaultValue={page + 1}
                      />
                      <span>из {formatNumber(lastPage + 1)}</span>
                      <Button size="small" type="submit">
                        Перейти
                      </Button>
                    </form>
                  )}
                  <Button
                    size="icon"
                    aria-label="Следующая страница"
                    disabled={data.next_offset === null || page >= lastPage}
                    onClick={() => setPage(page + 1)}
                  >
                    <ChevronRight size={17} />
                  </Button>
                </footer>
              )}
            </>
          )}
        </main>
        {item &&
          (details.data ? (
            <MediaDetails
              key={item.key}
              item={details.data}
              duplicateCount={item.duplicateCount}
              showDuplicates={
                item.duplicateCount && !duplicateOf
                  ? () => {
                      setDuplicateOf(item.id);
                      setItem(null);
                      apply({});
                    }
                  : undefined
              }
              openChat={
                allChats ? () => openChat(details.data.chat_id) : undefined
              }
              similar={() => {
                setSelected(null);
                setDuplicates(false);
                setDuplicateOf(null);
                setSimilarTo(item.id);
                setItem(null);
                apply({});
              }}
              initiallyPlaying={item.play}
              close={() => setItem(null)}
              copyPending={copy.isPending && copy.variables.id === item.id}
              save={() => copy.mutate({ id: item.id, remove: false })}
              removeCopy={() => copy.mutate({ id: item.id, remove: true })}
            />
          ) : (
            <aside className="details details-loading">
              <Button onClick={() => setItem(null)}>Закрыть</Button>
              <p role={details.isError ? "alert" : undefined}>
                {details.isError ? errorText(details.error) : "Загружаем файл…"}
              </p>
            </aside>
          ))}
      </div>
      {panel === "filters" && (
        <FilterDialog
          chat={chat}
          filters={filters}
          apply={apply}
          close={() => setPanel(null)}
        />
      )}
      {panel === "index-queue" && (
        <IndexQueueDialog close={() => setPanel(null)} />
      )}
      {panel === "index" && chat && (
        <IndexDialog
          chat={chat}
          close={() => setPanel(null)}
          start={(options) => start({ id: chat.id, options })}
          busy={starting}
          error={error}
        />
      )}
      {panel === "stats" && (
        <StatsDialog
          chat={chat}
          filters={filters}
          close={() => setPanel(null)}
          filterType={(media_type) => apply({ ...filters, media_type })}
          select={(id) => pick(id)}
        />
      )}
      {panel === "global-stats" && (
        <StatsDialog
          filters={{}}
          close={() => setPanel(null)}
          filterType={() => undefined}
          select={() => undefined}
        />
      )}
      {panel === "settings" && <SettingsDialog close={() => setPanel(null)} />}
    </div>
  );
}

function AccountWorkspace(props: Parameters<typeof Workspace>[0]) {
  const [client] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            retry: false,
            staleTime: 1500,
            refetchOnWindowFocus: false,
          },
        },
      }),
  );
  return (
    <QueryClientProvider client={client}>
      <Workspace {...props} />
    </QueryClientProvider>
  );
}

const blankAuth: Auth = {
  state: "phone",
  configured: false,
  account: null,
  error: null,
};

export function App() {
  const client = useQueryClient();
  const [theme, setTheme] = useState(
    () =>
      localStorage.getItem("tmb-theme") ??
      (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"),
  );
  const auth = useQuery({
    queryKey: ["auth"],
    queryFn: ({ signal }) => request<Auth>("/auth/status", { signal }),
    refetchInterval: 35000,
  });

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("tmb-theme", theme);
  }, [theme]);

  function toggleTheme() {
    setTheme((value) => (value === "dark" ? "light" : "dark"));
  }

  if (auth.isPending)
    return (
      <div className="launch">
        <span className="brand-mark">
          <Send size={24} />
        </span>
        <p>Открываем медиатеку…</p>
      </div>
    );
  if (auth.isError && !auth.data)
    return (
      <div className="launch">
        <p className="error" role="alert">
          {errorText(auth.error)}
        </p>
        <Button onClick={() => void auth.refetch()}>Повторить</Button>
      </div>
    );
  const state = auth.data ?? blankAuth;
  if (state.account)
    return (
      <AccountWorkspace
        key={state.account.id}
        account={state.account}
        theme={theme}
        toggleTheme={toggleTheme}
        signedOut={() => {
          client.clear();
          client.setQueryData(["auth"], {
            ...blankAuth,
            configured: state.configured,
          });
          void client.invalidateQueries({ queryKey: ["auth"] });
        }}
      />
    );
  return (
    <>
      <Button
        variant="ghost"
        size="icon"
        className="login-theme"
        aria-label="Переключить тему"
        onClick={toggleTheme}
      >
        {theme === "dark" ? <Sun size={20} /> : <Moon size={20} />}
      </Button>
      <Login
        auth={state}
        onChange={(next) => client.setQueryData(["auth"], next)}
      />
    </>
  );
}
