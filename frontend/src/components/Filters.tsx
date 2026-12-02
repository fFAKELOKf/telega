import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bookmark, RotateCcw, Save, Trash2 } from "lucide-react";
import { type FormEvent, useState } from "react";
import { errorText, params, request } from "../api";
import { mediaTypes } from "../format";
import type { Chat, Filters, Preset, TopicCursor, TopicPage } from "../types";
import { Button, Modal } from "./ui";

const mib = 1048576;
const lengths = [
  ["До 30 секунд", 0, 30],
  ["30 секунд – 1 минута", 30, 60],
  ["1–5 минут", 60, 300],
  ["5–10 минут", 300, 600],
  ["10–30 минут", 600, 1800],
  ["30 минут – 1 час", 1800, 3600],
  ["От 1 часа", 3600, null],
] as const;
const sizes = [
  ["До 1 МБ", 0, 1],
  ["1–10 МБ", 1, 10],
  ["10–50 МБ", 10, 50],
  ["50–100 МБ", 50, 100],
  ["100–500 МБ", 100, 500],
  ["500 МБ – 1 ГБ", 500, 1024],
  ["1–2 ГБ", 1024, 2048],
  ["От 2 ГБ", 2048, null],
] as const;

function localDay(iso: string | undefined) {
  if (!iso) return "";
  const date = new Date(iso);
  return [date.getFullYear(), date.getMonth() + 1, date.getDate()]
    .map((part) => String(part).padStart(2, "0"))
    .join("-");
}

export function FilterDialog({
  chat,
  filters,
  apply,
  close,
}: {
  chat?: Chat;
  filters: Filters;
  apply: (filters: Filters) => void;
  close: () => void;
}) {
  const [draft, setDraft] = useState<Filters>(filters);
  const [presetName, setPresetName] = useState("");
  const [topicSearch, setTopicSearch] = useState("");
  const [topicCursor, setTopicCursor] = useState<TopicCursor | null>(null);
  const [error, setError] = useState("");
  const client = useQueryClient();

  const presets = useQuery({
    queryKey: ["presets"],
    queryFn: ({ signal }) => request<Preset[]>("/presets", { signal }),
  });
  const topics = useQuery({
    queryKey: ["topics", chat?.id, topicSearch, topicCursor],
    queryFn: ({ signal }) =>
      request<TopicPage>(
        `/chats/${chat?.id}/topics${params({ q: topicSearch, ...topicCursor })}`,
        { signal },
      ),
    enabled: chat?.forum,
  });
  const save = useMutation({
    mutationFn: () =>
      request<Preset>("/presets", {
        method: "POST",
        body: { name: presetName, filters: draft },
      }),
    onSuccess: () => {
      setPresetName("");
      void client.invalidateQueries({ queryKey: ["presets"] });
    },
    onError: (failure) => setError(errorText(failure)),
  });
  const remove = useMutation({
    mutationFn: (id: number) => request(`/presets/${id}`, { method: "DELETE" }),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["presets"] }),
    onError: (failure) => setError(errorText(failure)),
  });

  function field<K extends keyof Filters>(key: K, value: Filters[K]) {
    setDraft((existing) => ({ ...existing, [key]: value }));
  }

  function numberField(key: keyof Filters, value: string, multiplier = 1) {
    field(
      key,
      value.length
        ? Math.round(Number(value) * multiplier * 10000) / 10000
        : undefined,
    );
  }

  function updateDate(key: "from_date" | "to_date", value: string) {
    field(
      key,
      value
        ? new Date(
            `${value}T${key === "from_date" ? "00:00:00" : "23:59:59.999"}`,
          ).toISOString()
        : undefined,
    );
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (
      (draft.min_duration != null &&
        draft.max_duration != null &&
        draft.min_duration > draft.max_duration) ||
      (draft.min_size != null &&
        draft.max_size != null &&
        draft.min_size > draft.max_size) ||
      (draft.from_date && draft.to_date && draft.from_date > draft.to_date)
    ) {
      setError("Нижняя граница диапазона больше верхней.");
      return;
    }
    apply(draft);
    close();
  }

  return (
    <Modal title="Фильтры медиа" close={close}>
      <form onSubmit={submit} className="filter-form">
        <div className="filter-grid">
          <label>
            Тип медиа
            <select
              value={draft.media_type ?? ""}
              onChange={(e) => field("media_type", e.target.value || undefined)}
            >
              <option value="">Все типы</option>
              {Object.entries(mediaTypes).map(([key, value]) => (
                <option key={key} value={key}>
                  {value}
                </option>
              ))}
            </select>
          </label>
          <label>
            Расширение
            <input
              value={draft.extension ?? ""}
              placeholder="mp4"
              onChange={(e) => field("extension", e.target.value)}
            />
          </label>
          <label>
            MIME-тип
            <input
              value={draft.mime_type ?? ""}
              placeholder="video/mp4"
              onChange={(e) => field("mime_type", e.target.value)}
            />
          </label>
          <label>
            Длительность
            <select
              value=""
              onChange={(event) => {
                const range = lengths[Number(event.target.value)];
                if (event.target.value && range)
                  setDraft({
                    ...draft,
                    min_duration: range[1],
                    max_duration: range[2] ?? undefined,
                  });
                else
                  setDraft({
                    ...draft,
                    min_duration: undefined,
                    max_duration: undefined,
                  });
              }}
            >
              <option value="">Выбрать диапазон</option>
              {lengths.map(([name], index) => (
                <option key={name} value={index}>
                  {name}
                </option>
              ))}
            </select>
          </label>
          <label>
            От, сек
            <input
              min="0"
              step="any"
              type="number"
              value={draft.min_duration ?? ""}
              onChange={(e) => numberField("min_duration", e.target.value)}
            />
          </label>
          <label>
            До, сек
            <input
              min="0"
              step="any"
              type="number"
              value={draft.max_duration ?? ""}
              onChange={(e) => numberField("max_duration", e.target.value)}
            />
          </label>
          <label>
            Размер
            <select
              value=""
              onChange={(event) => {
                const range = sizes[Number(event.target.value)];
                if (event.target.value && range)
                  setDraft({
                    ...draft,
                    min_size: range[1] * mib,
                    max_size: range[2] == null ? undefined : range[2] * mib,
                  });
                else
                  setDraft({
                    ...draft,
                    min_size: undefined,
                    max_size: undefined,
                  });
              }}
            >
              <option value="">Выбрать диапазон</option>
              {sizes.map(([name], index) => (
                <option key={name} value={index}>
                  {name}
                </option>
              ))}
            </select>
          </label>
          <label>
            От, МБ
            <input
              min="0"
              step="any"
              type="number"
              value={draft.min_size == null ? "" : draft.min_size / mib}
              onChange={(e) =>
                field(
                  "min_size",
                  e.target.value
                    ? Math.round(Number(e.target.value) * mib)
                    : undefined,
                )
              }
            />
          </label>
          <label>
            До, МБ
            <input
              min="0"
              step="any"
              type="number"
              value={draft.max_size == null ? "" : draft.max_size / mib}
              onChange={(e) =>
                field(
                  "max_size",
                  e.target.value
                    ? Math.round(Number(e.target.value) * mib)
                    : undefined,
                )
              }
            />
          </label>
          <label>
            Разрешение
            <select
              value={draft.resolution ?? ""}
              onChange={(e) => numberField("resolution", e.target.value)}
            >
              <option value="">Любое</option>
              {[360, 480, 720, 1080, 1440, 2160].map((value) => (
                <option key={value} value={value}>
                  {value === 2160 ? "2160p / 4K" : `${value}p`}
                </option>
              ))}
            </select>
          </label>
          <label>
            Ширина, px
            <input
              min="1"
              type="number"
              value={draft.width ?? ""}
              onChange={(e) => numberField("width", e.target.value)}
            />
          </label>
          <label>
            Высота, px
            <input
              min="1"
              type="number"
              value={draft.height ?? ""}
              onChange={(e) => numberField("height", e.target.value)}
            />
          </label>
          <label>
            Ориентация
            <select
              value={draft.orientation ?? ""}
              onChange={(e) =>
                field("orientation", e.target.value || undefined)
              }
            >
              <option value="">Любая</option>
              <option value="landscape">Горизонтальная</option>
              <option value="portrait">Вертикальная</option>
              <option value="square">Квадратная</option>
            </select>
          </label>
          <label>
            Соотношение сторон
            <input
              pattern="[1-9][0-9]{0,3}:[1-9][0-9]{0,3}"
              placeholder="16:9"
              value={draft.aspect ?? ""}
              onChange={(e) => field("aspect", e.target.value)}
            />
          </label>
          <label>
            Отправитель
            <input
              value={draft.sender ?? ""}
              onChange={(e) => field("sender", e.target.value)}
            />
          </label>
          <label>
            Имя файла
            <input
              value={draft.name ?? ""}
              onChange={(e) => field("name", e.target.value)}
            />
          </label>
          <label>
            Текст сообщения
            <input
              value={draft.text ?? ""}
              onChange={(e) => field("text", e.target.value)}
            />
          </label>
          <label>
            Текст подписи
            <input
              value={draft.caption ?? ""}
              onChange={(e) => field("caption", e.target.value)}
            />
          </label>
          <label>
            Дата с
            <input
              type="date"
              value={localDay(draft.from_date)}
              onChange={(e) => updateDate("from_date", e.target.value)}
            />
          </label>
          <label>
            Дата по
            <input
              type="date"
              value={localDay(draft.to_date)}
              onChange={(e) => updateDate("to_date", e.target.value)}
            />
          </label>
          <label>
            Подпись
            <select
              value={draft.has_caption == null ? "" : String(draft.has_caption)}
              onChange={(e) =>
                field(
                  "has_caption",
                  e.target.value ? e.target.value === "true" : undefined,
                )
              }
            >
              <option value="">Любая</option>
              <option value="true">Есть</option>
              <option value="false">Без подписи</option>
            </select>
          </label>
          <label>
            Локальная копия
            <select
              value={draft.local == null ? "" : String(draft.local)}
              onChange={(e) =>
                field(
                  "local",
                  e.target.value ? e.target.value === "true" : undefined,
                )
              }
            >
              <option value="">Любая</option>
              <option value="true">Есть</option>
              <option value="false">Нет</option>
            </select>
          </label>
          {chat?.forum && (
            <>
              <label>
                Поиск темы
                <input
                  value={topicSearch}
                  onChange={(e) => {
                    setTopicCursor(null);
                    setTopicSearch(e.target.value);
                  }}
                />
              </label>
              <label>
                Тема
                <select
                  value={draft.topic_id ?? ""}
                  onChange={(e) => numberField("topic_id", e.target.value)}
                >
                  <option value="">Все темы</option>
                  {draft.topic_id &&
                    !topics.data?.items.some(
                      (item) => item.id === draft.topic_id,
                    ) && (
                      <option value={draft.topic_id}>
                        Тема #{draft.topic_id}
                      </option>
                    )}
                  {topics.data?.items.map((topic) => (
                    <option key={topic.id} value={topic.id}>
                      {topic.title}
                    </option>
                  ))}
                </select>
              </label>
              <div className="filter-topic-actions">
                {topicCursor && (
                  <Button size="small" onClick={() => setTopicCursor(null)}>
                    К началу
                  </Button>
                )}
                {topics.data?.next && (
                  <Button
                    size="small"
                    onClick={() => setTopicCursor(topics.data?.next ?? null)}
                  >
                    Далее
                  </Button>
                )}
              </div>
            </>
          )}
        </div>
        {topics.isError && (
          <p className="error" role="alert">
            {errorText(topics.error)}
          </p>
        )}
        <section className="presets">
          <h3>
            <Bookmark size={16} /> Сохранённые фильтры
          </h3>
          <div className="preset-save">
            <input
              aria-label="Имя набора фильтров"
              placeholder="Имя набора"
              value={presetName}
              maxLength={80}
              onChange={(e) => setPresetName(e.target.value)}
            />
            <Button
              size="small"
              disabled={!presetName.trim() || save.isPending}
              onClick={() => {
                setError("");
                save.mutate();
              }}
            >
              <Save size={15} /> Сохранить
            </Button>
          </div>
          {presets.isError && (
            <p className="error" role="alert">
              {errorText(presets.error)}
            </p>
          )}
          {presets.data?.map((preset) => (
            <div className="preset-row" key={preset.id}>
              <Button
                variant="ghost"
                onClick={() => setDraft(preset.filters_json)}
              >
                {preset.name}
              </Button>
              <Button
                variant="ghost"
                size="icon"
                aria-label={`Удалить набор ${preset.name}`}
                onClick={() => remove.mutate(preset.id)}
              >
                <Trash2 size={15} />
              </Button>
            </div>
          ))}
        </section>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <div className="modal-actions">
          <Button variant="ghost" onClick={() => setDraft({})}>
            <RotateCcw size={16} /> Сбросить
          </Button>
          <Button variant="primary" type="submit">
            Применить
          </Button>
        </div>
      </form>
    </Modal>
  );
}
