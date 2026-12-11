import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  BarChart3,
  Clock3,
  Database,
  HardDrive,
  ListChecks,
  Pause,
  Play,
  RefreshCw,
  Square,
  Trash2,
} from "lucide-react";
import { type FormEvent, useEffect, useState } from "react";
import { errorText, params, request } from "../api";
import {
  duration,
  formatBytes,
  formatNumber,
  formatTime,
  mediaTypes,
  statusNames,
} from "../format";
import type { Bin, Chat, Filters, Job, Settings, Stats } from "../types";
import { usePreviewProgress } from "./LocalAnalysis";
import { Button, Modal } from "./ui";

export const openJobs = new Set(["queued", "running", "waiting", "paused"]);
export const activeJobs = new Set(["queued", "running", "waiting"]);
export type IndexOptions = {
  mode: string;
  limit?: number;
  since?: string;
  until?: string;
};

type QueueStatus = {
  total: number;
  complete: number;
  statuses: Record<string, number>;
  current: (Job & { title: string }) | null;
};

function useQueueStatus() {
  return useQuery({
    queryKey: ["indexing-queue"],
    queryFn: ({ signal }) =>
      request<QueueStatus>("/indexing/queue", { signal }),
    refetchInterval: 3500,
  });
}

export function BulkIndexing({ openControls }: { openControls: () => void }) {
  const client = useQueryClient();
  const [includePreviews, setIncludePreviews] = useState(true);
  const queue = useQueueStatus();
  const start = useMutation({
    mutationFn: () =>
      request<{ queued: number; previews_queued?: boolean }>(
        "/indexing/queue",
        {
          method: "POST",
          body: { include_previews: includePreviews },
        },
      ),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["indexing-queue"] });
      void client.invalidateQueries({ queryKey: ["chats"] });
      void client.invalidateQueries({ queryKey: ["preview-queue"] });
    },
  });
  const state = queue.data;
  const current = state?.current;
  const statuses = state?.statuses ?? {};

  return (
    <section
      className="progress-panel"
      aria-label="Общая индексация"
      data-indexing-active={Object.entries(statuses).some(
        ([status, count]) => count > 0 && activeJobs.has(status),
      )}
    >
      <div className="progress-top">
        <div>
          <Button
            size="small"
            disabled={start.isPending}
            onClick={() => start.mutate()}
          >
            <RefreshCw size={15} />{" "}
            {start.isPending ? "Добавляем чаты…" : "Индексировать все чаты"}
          </Button>
          <Button
            size="small"
            aria-label="Управление индексацией"
            onClick={openControls}
          >
            <ListChecks size={16} /> Управление
          </Button>
          <label className="index-preview-option">
            <input
              type="checkbox"
              checked={includePreviews}
              disabled={start.isPending}
              onChange={(event) => setIncludePreviews(event.target.checked)}
            />
            Включить превью
          </label>
        </div>
        {state && (
          <p className="muted" role="status">
            Полностью: {state.complete} из {state.total}
            {statuses.queued > 0 && ` · В очереди: ${statuses.queued}`}
            {statuses.paused > 0 && ` · На паузе: ${statuses.paused}`}
            {statuses.error > 0 && ` · Ошибок: ${statuses.error}`}
          </p>
        )}
      </div>
      {current && (
        <p className="muted">
          {current.title} · {statusNames[current.status]} ·{" "}
          {formatNumber(current.processed_messages)} сообщений
          {current.total_messages !== null &&
            ` из ${formatNumber(current.total_messages)}`}
        </p>
      )}
      {current?.error_message && (
        <p className="muted">{current.error_message}</p>
      )}
      {start.isError && (
        <p className="error" role="alert">
          {errorText(start.error)}
        </p>
      )}
      {start.isSuccess && (
        <p className="muted" role="status">
          {start.data.queued
            ? `Добавлено в очередь: ${start.data.queued}.`
            : "Новых чатов для очереди нет."}
          {start.data.previews_queued && " Превью поставлены в очередь."}
        </p>
      )}
    </section>
  );
}

const queueActions = {
  pause: "Пауза",
  resume: "Продолжить",
  cancel: "Остановить",
} as const;

export function IndexQueueDialog({ close }: { close: () => void }) {
  const client = useQueryClient();
  const chats = useQueueStatus();
  const previews = usePreviewProgress();
  const statuses = chats.data?.statuses ?? {};
  const activeChats = Object.entries(statuses).reduce(
    (count, [status, total]) => count + (activeJobs.has(status) ? total : 0),
    0,
  );
  const pausedChats = statuses.paused ?? 0;
  const preview = previews.data;
  const active =
    activeChats > 0 || (!!preview && activeJobs.has(preview.status));
  const paused = pausedChats > 0 || preview?.status === "paused";
  const change = useMutation({
    mutationFn: (action: keyof typeof queueActions) =>
      request<{ chats: number; previews: boolean }>(
        `/indexing/queue/${action}`,
        { method: "POST" },
      ),
    onSuccess: () => {
      for (const key of [
        "indexing-queue",
        "preview-queue",
        "chats",
        "chat",
        "job",
        "media",
      ]) {
        void client.invalidateQueries({ queryKey: [key] });
      }
    },
  });

  return (
    <Modal title="Управление индексацией" close={close}>
      <div className="form-stack">
        {chats.data && (
          <p className="muted">
            Чаты в работе или очереди: {activeChats} · На паузе: {pausedChats}
          </p>
        )}
        {preview && (
          <p className="muted">
            Превью · {statusNames[preview.status]} · Обработано:{" "}
            {preview.indexed}
          </p>
        )}
        {(chats.isError || previews.isError || change.isError) && (
          <p className="error" role="alert">
            {errorText(change.error ?? chats.error ?? previews.error)}
          </p>
        )}
        {change.data && change.variables && (
          <p className="muted" role="status">
            {
              {
                pause: "Приостановлено",
                resume: "Возобновлено",
                cancel: "Остановлено",
              }[change.variables]
            }
            {": "}чатов {change.data.chats}
            {change.data.previews && " и очередь превью"}.
          </p>
        )}
        <p className="muted">
          Пауза сохраняет место остановки. Команда «Остановить» отменяет
          оставшиеся задачи. Готовые результаты сохраняются.
        </p>
        <div className="modal-actions queue-actions">
          <Button
            disabled={!active || change.isPending}
            onClick={() => change.mutate("pause")}
          >
            <Pause size={15} /> {queueActions.pause}
          </Button>
          <Button
            disabled={!paused || change.isPending}
            onClick={() => change.mutate("resume")}
          >
            <Play size={15} /> {queueActions.resume}
          </Button>
          <Button
            disabled={(!active && !paused) || change.isPending}
            onClick={() => change.mutate("cancel")}
          >
            <Square size={14} /> {queueActions.cancel}
          </Button>
        </div>
      </div>
    </Modal>
  );
}

export function useIndexJob(chat: Chat | undefined) {
  const client = useQueryClient();
  const initial = chat?.job;
  const id = initial?.id;
  const job = useQuery({
    queryKey: ["job", id],
    queryFn: ({ signal }) => request<Job>(`/indexing/${id}/status`, { signal }),
    enabled: Boolean(id),
    initialData: initial ?? undefined,
    refetchInterval: ({ state }) =>
      state.data && openJobs.has(state.data.status) ? 5000 : false,
  });
  const streaming = job.data && openJobs.has(job.data.status);
  useEffect(() => {
    if (!id || !streaming) return;
    const events = new EventSource(`/api/indexing/${id}/events`);
    events.onmessage = (event) => {
      const state: Job = JSON.parse(event.data);
      client.setQueryData(["job", id], state);
    };
    events.addEventListener("closed", () => events.close());
    return () => events.close();
  }, [client, id, streaming]);
  return job.data;
}

export function IndexProgress({
  job,
  pending,
  action,
}: {
  job: Job;
  pending: boolean;
  action: (action: string) => void;
}) {
  if (job.status === "done" || job.status === "cancelled") return null;
  const active = activeJobs.has(job.status);
  return (
    <section
      className="progress-panel"
      data-indexing-active={activeJobs.has(job.status)}
      aria-live="polite"
    >
      <div className="progress-top">
        <div>
          <Activity size={18} />
          <strong>{statusNames[job.status] || job.status}</strong>
        </div>
        <div className="progress-actions">
          {active && (
            <Button
              variant="ghost"
              size="icon"
              aria-label="Пауза"
              disabled={pending}
              onClick={() => action("pause")}
            >
              <Pause size={16} />
            </Button>
          )}
          {["paused", "error"].includes(job.status) && (
            <Button
              variant="ghost"
              size="icon"
              aria-label="Возобновить"
              disabled={pending}
              onClick={() => action("resume")}
            >
              <Play size={16} />
            </Button>
          )}
          <Button
            variant="ghost"
            size="icon"
            aria-label="Отменить индексацию"
            disabled={pending}
            onClick={() => action("cancel")}
          >
            <Square size={14} />
          </Button>
        </div>
      </div>
      {active && (
        <progress
          aria-label="Прогресс индексации"
          max={100}
          value={job.percent ?? undefined}
        />
      )}
      <p className="muted">
        {formatNumber(job.processed_messages)} сообщений
        {job.total_messages != null &&
          ` из ${formatNumber(job.total_messages)}`}{" "}
        · {job.discovered_media} медиа · {job.saved_media} сохранено ·{" "}
        {job.rate} сообщ./сек · {duration(job.elapsed_seconds)}
      </p>
      {job.error_message && (
        <p className="error" role="alert">
          {job.error_message}
        </p>
      )}
    </section>
  );
}

export function IndexDialog({
  chat,
  close,
  start,
  busy,
  error,
}: {
  chat: Chat;
  close: () => void;
  start: (options: IndexOptions) => void;
  busy: boolean;
  error: string;
}) {
  const [mode, setMode] = useState(chat.last_sync_at ? "incremental" : "full");
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const options: IndexOptions = { mode };
    if (mode === "latest") options.limit = Number(data.get("limit"));
    if (mode === "period") {
      const since = new Date(`${data.get("since")}T00:00:00`);
      const until = new Date(`${data.get("until")}T00:00:00`);
      until.setDate(until.getDate() + 1);
      options.since = since.toISOString();
      options.until = until.toISOString();
    }
    start(options);
  }
  return (
    <Modal title="Индексация истории" close={close}>
      <form className="form-stack" onSubmit={submit}>
        <p className="muted">
          Telegram передаёт сведения о вложениях. Оригиналы файлов загружаются
          только по запросу.
        </p>
        <label>
          Режим
          <select value={mode} onChange={(e) => setMode(e.target.value)}>
            <option value="full">
              {chat.last_sync_at
                ? "Переиндексировать всю историю"
                : "Вся история"}
            </option>
            <option value="latest">Последние N сообщений</option>
            <option value="period">За период</option>
            <option value="incremental">Новые сообщения</option>
          </select>
        </label>
        {mode === "latest" && (
          <label>
            Сообщений
            <input
              name="limit"
              type="number"
              min={1}
              max={1000000}
              defaultValue={1000}
              required
            />
          </label>
        )}
        {mode === "period" && (
          <div className="two-cols">
            <label>
              Начало
              <input type="date" name="since" required />
            </label>
            <label>
              Конец включительно
              <input type="date" name="until" required />
            </label>
          </div>
        )}
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <div className="modal-actions">
          <Button variant="primary" type="submit" disabled={busy}>
            Начать индексацию
          </Button>
        </div>
      </form>
    </Modal>
  );
}

function Breakdown({
  title,
  values,
  choose,
}: {
  title: string;
  values: Bin[];
  choose?: (label: string) => void;
}) {
  const max = Math.max(1, ...values.map((item) => item.total));
  return (
    <section className="chart">
      <h3>{title}</h3>
      {values.length === 0 && <p className="muted">Нет данных</p>}
      {values.map(({ label, total }) => (
        <button
          key={label}
          type="button"
          disabled={!choose}
          onClick={() => choose?.(label)}
          title={`${label} · ${formatNumber(total)}`}
          className="chart-row"
        >
          <span>{mediaTypes[label] ?? label}</span>
          <i style={{ width: `${(100 * total) / max}%` }} />
          <strong>{formatNumber(total)}</strong>
        </button>
      ))}
    </section>
  );
}

export function StatsDialog({
  chat,
  filters,
  close,
  filterType,
  select,
}: {
  chat?: Chat;
  filters: Filters;
  close: () => void;
  filterType: (type: string) => void;
  select: (id: number) => void;
}) {
  const state = useQuery({
    queryKey: ["stats", chat?.id, filters],
    queryFn: ({ signal }) =>
      request<Stats>(
        chat ? `/chats/${chat.id}/stats${params(filters)}` : "/stats",
        { signal },
      ),
  });
  const data = state.data;
  return (
    <Modal
      title={chat ? `Статистика · ${chat.title}` : "Статистика медиатеки"}
      close={close}
    >
      {state.isPending && <p className="muted">Подсчитываем медиа…</p>}
      {state.isError && (
        <p className="error" role="alert">
          {errorText(state.error)}
        </p>
      )}
      {data && (
        <div className="stats-content">
          <p className="muted">
            {data.complete
              ? "Доступная история проиндексирована."
              : "Статистика рассчитана по части истории."}
          </p>
          <div className="metric-grid">
            <div>
              <BarChart3 size={19} />
              <strong>{formatNumber(data.total)}</strong>
              <span>Вложений</span>
            </div>
            <div>
              <HardDrive size={19} />
              <strong>{formatBytes(data.bytes)}</strong>
              <span>Суммарный размер</span>
            </div>
            <div>
              <Clock3 size={19} />
              <strong>{duration(data.seconds)}</strong>
              <span>Длительность видео</span>
            </div>
          </div>
          <dl className="metadata">
            <div>
              <dt>Средний размер файла</dt>
              <dd>{formatBytes(data.avg_bytes)}</dd>
            </div>
            <div>
              <dt>Средняя длительность видео</dt>
              <dd>{duration(data.avg_seconds)}</dd>
            </div>
            {data.largest && (
              <div>
                <dt>Самый большой файл</dt>
                <dd>
                  {chat ? (
                    <button
                      className="text-button"
                      onClick={() => {
                        select(data.largest!.id);
                        close();
                      }}
                    >
                      {data.largest.file_name ??
                        formatBytes(data.largest.value)}
                    </button>
                  ) : (
                    formatBytes(data.largest.value)
                  )}
                </dd>
              </div>
            )}
            {data.longest && (
              <div>
                <dt>Самое длинное видео</dt>
                <dd>
                  {chat ? (
                    <button
                      className="text-button"
                      onClick={() => {
                        select(data.longest!.id);
                        close();
                      }}
                    >
                      {data.longest.file_name ?? duration(data.longest.value)}
                    </button>
                  ) : (
                    duration(data.longest.value)
                  )}
                </dd>
              </div>
            )}
          </dl>
          <div className="chart-grid">
            <Breakdown
              title="Медиа по типам"
              values={data.by_type}
              choose={
                chat
                  ? (type) => {
                      filterType(type);
                      close();
                    }
                  : undefined
              }
            />
            <Breakdown title="Размер файлов" values={data.by_size} />
            <Breakdown title="Длительность видео" values={data.by_duration} />
            <Breakdown title="Медиа по месяцам" values={data.by_month} />
            <Breakdown title="Отправители" values={data.by_sender} />
          </div>
        </div>
      )}
    </Modal>
  );
}

export function SettingsDialog({ close }: { close: () => void }) {
  const client = useQueryClient();
  const [error, setError] = useState("");
  const state = useQuery({
    queryKey: ["settings"],
    queryFn: () => request<Settings>("/settings"),
  });
  const update = useMutation({
    mutationFn: (value: number) =>
      request<Settings>("/settings", {
        method: "PATCH",
        body: { cache_mb: value },
      }),
    onSuccess: (data) => client.setQueryData(["settings"], data),
    onError: (failure) => setError(errorText(failure)),
  });
  const clear = useMutation({
    mutationFn: () => request<Settings>("/cache/clear", { method: "POST" }),
    onSuccess: (data) => client.setQueryData(["settings"], data),
    onError: (failure) => setError(errorText(failure)),
  });

  return (
    <Modal title="Настройки" close={close}>
      {state.isError && (
        <p className="error" role="alert">
          {errorText(state.error)}
        </p>
      )}
      {state.data && (
        <form
          key={state.data.cache_mb}
          className="form-stack"
          onSubmit={(e) => {
            e.preventDefault();
            setError("");
            update.mutate(Number(new FormData(e.currentTarget).get("cache")));
          }}
        >
          <p className="settings-size">
            <Database size={19} /> Кеш занимает{" "}
            {formatBytes(state.data.cache_bytes)}.
          </p>
          <label>
            Предел кеша, МБ
            <input
              name="cache"
              type="number"
              min={0}
              max={8192}
              defaultValue={state.data.cache_mb}
              required
            />
          </label>
          <p className="muted">
            В предел входят аватары, миниатюры и части потоковых файлов.
            Локальные копии вашего аккаунта занимают{" "}
            {formatBytes(state.data.downloads_bytes)}.
          </p>
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
          <div className="modal-actions">
            <Button
              variant="ghost"
              disabled={clear.isPending}
              onClick={() => {
                setError("");
                clear.mutate();
              }}
            >
              <Trash2 size={16} /> Очистить кеш
            </Button>
            <Button type="submit" variant="primary" disabled={update.isPending}>
              Сохранить
            </Button>
          </div>
        </form>
      )}
    </Modal>
  );
}

export function syncLabel(chat: Chat) {
  return chat.last_sync_at
    ? `Синхронизация · ${formatTime(chat.last_sync_at)}`
    : (statusNames[chat.indexing_status] ?? "Ожидает индексации");
}
