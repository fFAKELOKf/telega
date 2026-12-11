import { useVirtualizer } from "@tanstack/react-virtual";
import {
  AudioLines,
  Download,
  ExternalLink,
  FileText,
  Film,
  Image as ImageIcon,
  Lock,
  Play,
  X,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  duration,
  formatBytes,
  formatDate,
  formatTime,
  mediaTypes,
} from "../format";
import type { Media } from "../types";
import { FindSimilar, LocalAnalysis } from "./LocalAnalysis";
import { Button } from "./ui";

export type View = "grid" | "list" | "table";
const playableTypes = new Set([
  "photo",
  "video",
  "animation",
  "round_video",
  "audio",
  "voice",
]);

function MediaIcon({ type, size }: { type: string; size: number }) {
  const icon = ["video", "round_video", "animation"].includes(type)
    ? Film
    : ["audio", "voice"].includes(type)
      ? AudioLines
      : type === "photo"
        ? ImageIcon
        : FileText;
  const Icon = icon;
  return <Icon size={size} strokeWidth={1.5} />;
}

export function displayName(media: Media) {
  return (
    media.file_name ||
    `${mediaTypes[media.media_type] ?? "Вложение"} #${media.message_id}`
  );
}

export function Thumb({ item }: { item: Media }) {
  const [failed, setFailed] = useState(false);
  return (
    <div className={`thumb thumb-${item.media_type}`}>
      {item.thumbnail_available && !item.protected && !failed ? (
        <img
          src={`/api/media/${item.id}/thumbnail`}
          alt=""
          loading="lazy"
          onError={() => setFailed(true)}
        />
      ) : item.protected ? (
        <Lock size={25} />
      ) : (
        <MediaIcon type={item.media_type} size={28} />
      )}
      {item.duration != null && (
        <span className="duration">{duration(item.duration)}</span>
      )}
    </div>
  );
}

function Card({
  item,
  selected,
  choose,
  showChat,
}: {
  item: Media;
  selected: boolean;
  choose: (play?: boolean) => void;
  showChat: boolean;
}) {
  return (
    <article className={`media-card${selected ? " selected" : ""}`}>
      <button
        className="card-preview"
        type="button"
        title={displayName(item)}
        onClick={() => choose()}
      >
        <Thumb item={item} />
      </button>
      <div className="card-info">
        <button
          className="card-title"
          type="button"
          title={displayName(item)}
          onClick={() => choose()}
        >
          {displayName(item)}
        </button>
        <p>
          {[
            formatDate(item.message_date),
            formatBytes(item.file_size),
            item.width && item.height ? `${item.width} × ${item.height}` : null,
          ]
            .filter(Boolean)
            .join(" · ")}
        </p>
        {(showChat || item.sender_name) && (
          <p
            className="card-sender"
            title={showChat ? item.chat_title : (item.sender_name ?? undefined)}
          >
            {showChat ? item.chat_title : item.sender_name}
            {item.duplicate_count && ` · Копий: ${item.duplicate_count}`}
            {item.similarity != null && ` · Сходство: ${item.similarity}%`}
          </p>
        )}
        <div className="card-actions">
          {canPlay(item) && (
            <Button
              variant="ghost"
              size="icon"
              aria-label="Воспроизвести"
              onClick={() => choose(true)}
            >
              <Play size={15} />
            </Button>
          )}
          {!item.protected && item.telegram_document_id != null && (
            <Button asChild variant="ghost" size="icon">
              <a
                href={`/api/media/${item.id}/download`}
                download
                aria-label="Скачать"
              >
                <Download size={15} />
              </a>
            </Button>
          )}
          {item.message_link && (
            <Button asChild variant="ghost" size="icon">
              <a
                href={item.message_link}
                target="_blank"
                rel="noreferrer"
                aria-label="Открыть в Telegram"
              >
                <ExternalLink size={15} />
              </a>
            </Button>
          )}
        </div>
      </div>
    </article>
  );
}

export function Gallery({
  items,
  view,
  selected,
  select,
  showChat,
}: {
  items: Media[];
  view: View;
  selected: number | null;
  select: (media: Media, play?: boolean) => void;
  showChat: boolean;
}) {
  const viewport = useRef<HTMLDivElement>(null);
  const [{ width, gap, minColumn, maxColumns }, setLayout] = useState({
    width: 640,
    gap: 16,
    minColumn: 212,
    maxColumns: Infinity,
  });
  const columns =
    view === "grid"
      ? Math.min(
          maxColumns,
          Math.max(1, Math.floor((width + gap) / (minColumn + gap))),
        )
      : 1;
  const rowHeight =
    view === "grid"
      ? Math.round((((width - (columns - 1) * gap) / columns) * 9) / 16) + 105
      : view === "list"
        ? 78
        : 49;
  const rows = useVirtualizer({
    count: Math.ceil(items.length / columns),
    getScrollElement: () => viewport.current,
    estimateSize: () => rowHeight,
    gap: view === "grid" ? gap : 0,
    overscan: 3,
  });
  useEffect(() => {
    if (!viewport.current) return;
    const observer = new ResizeObserver(([entry]) => {
      const style = getComputedStyle(entry.target);
      setLayout({
        width: entry.contentRect.width,
        gap: parseFloat(style.getPropertyValue("--gallery-gap")) || 16,
        minColumn:
          parseFloat(style.getPropertyValue("--gallery-min-column")) || 212,
        maxColumns:
          parseInt(style.getPropertyValue("--gallery-max-columns"), 10) ||
          Infinity,
      });
    });
    observer.observe(viewport.current);
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    rows.measure();
  }, [columns, gap, rowHeight, rows]);

  return (
    <div className="gallery-wrap">
      {view === "table" && (
        <div className="table-head media-line" role="row">
          <span>Имя файла</span>
          <span>Тип</span>
          <span>Размер</span>
          <span>Длительность</span>
          <span>Дата</span>
        </div>
      )}
      <div className="gallery-scroll" ref={viewport} aria-label="Медиатека">
        <div className="virtual-list" style={{ height: rows.getTotalSize() }}>
          {rows.getVirtualItems().map((row) => (
            <div
              className={`virtual-row view-${view}`}
              key={row.key}
              data-index={row.index}
              ref={view === "grid" ? rows.measureElement : undefined}
              style={{
                transform: `translateY(${row.start}px)`,
                gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))`,
              }}
            >
              {items
                .slice(row.index * columns, row.index * columns + columns)
                .map((item) =>
                  view === "grid" ? (
                    <Card
                      key={item.id}
                      item={item}
                      showChat={showChat}
                      selected={selected === item.id}
                      choose={(play) => select(item, play)}
                    />
                  ) : (
                    <button
                      type="button"
                      key={item.id}
                      className={`media-line ${view === "list" ? "list-line" : ""}${selected === item.id ? " selected" : ""}`}
                      onClick={() => select(item)}
                    >
                      <span className="line-name">
                        {view === "list" ? (
                          <Thumb item={item} />
                        ) : (
                          <MediaIcon type={item.media_type} size={17} />
                        )}
                        <span>
                          <strong>{displayName(item)}</strong>
                          {(showChat || view === "list") && (
                            <small
                              title={showChat ? item.chat_title : undefined}
                            >
                              {showChat
                                ? item.chat_title
                                : item.sender_name ||
                                  mediaTypes[item.media_type]}
                              {item.duplicate_count &&
                                ` · Копий: ${item.duplicate_count}`}
                              {item.similarity != null &&
                                ` · Сходство: ${item.similarity}%`}
                            </small>
                          )}
                        </span>
                      </span>
                      <span>{mediaTypes[item.media_type]}</span>
                      <span>{formatBytes(item.file_size)}</span>
                      <span>{duration(item.duration)}</span>
                      <span>{formatDate(item.message_date)}</span>
                    </button>
                  ),
                )}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

function canPlay(item: Media) {
  return (
    !item.protected &&
    item.telegram_document_id != null &&
    playableTypes.has(item.media_type)
  );
}

export function MediaDetails({
  item,
  duplicateCount,
  showDuplicates,
  openChat,
  similar,
  initiallyPlaying,
  close,
  copyPending,
  save,
  removeCopy,
}: {
  item: Media;
  duplicateCount?: number;
  showDuplicates?: () => void;
  openChat?: () => void;
  similar: () => void;
  initiallyPlaying: boolean;
  close: () => void;
  copyPending: boolean;
  save: () => void;
  removeCopy: () => void;
}) {
  const [playing, setPlaying] = useState(initiallyPlaying);
  const [failed, setFailed] = useState(false);
  const [speed, setSpeed] = useState(1);
  const player = useRef<HTMLMediaElement | null>(null);
  const attachPlayer = useCallback((node: HTMLMediaElement | null) => {
    const previous = player.current;
    player.current = node;
    if (previous && previous !== node)
      queueMicrotask(() => {
        if (!previous.isConnected) {
          previous.pause();
          previous.removeAttribute("src");
          previous.load();
        }
      });
  }, []);
  const url = `/api/media/${item.id}/stream`;
  const audio = ["audio", "voice"].includes(item.media_type);
  const picture =
    item.mime_type?.startsWith("image/") && item.media_type !== "sticker";
  useEffect(() => {
    if (player.current) player.current.playbackRate = speed;
  }, [playing, speed]);

  return (
    <aside className="details" aria-label="Подробности медиа">
      <div className="details-heading">
        <span>О файле</span>
        <Button
          variant="ghost"
          size="icon"
          onClick={close}
          aria-label="Закрыть файл"
        >
          <X size={19} />
        </Button>
      </div>
      <div className="details-body">
        <div className="detail-preview">
          {playing && !failed && canPlay(item) ? (
            picture ? (
              <img
                className="full-preview"
                src={url}
                alt={displayName(item)}
                onError={() => setFailed(true)}
              />
            ) : audio ? (
              <audio
                src={url}
                controls
                autoPlay
                onError={() => setFailed(true)}
                ref={attachPlayer}
              />
            ) : (
              <video
                src={url}
                controls
                autoPlay
                playsInline
                onError={() => setFailed(true)}
                ref={attachPlayer}
              />
            )
          ) : (
            <Thumb item={item} />
          )}
        </div>
        <h2>{displayName(item)}</h2>
        {item.protected && (
          <p className="protection">
            <Lock size={15} /> Защищённый контент Telegram
          </p>
        )}
        {failed && (
          <p className="error" role="alert">
            Воспроизведение недоступно. Скачайте файл и откройте его во внешнем
            проигрывателе.
          </p>
        )}
        <div className="detail-actions">
          {canPlay(item) && !playing && (
            <Button variant="primary" onClick={() => setPlaying(true)}>
              <Play size={16} /> {picture ? "Открыть" : "Воспроизвести"}
            </Button>
          )}
          {item.telegram_document_id != null && !item.protected && (
            <Button asChild>
              <a href={`/api/media/${item.id}/download`} download>
                <Download size={16} /> Скачать
              </a>
            </Button>
          )}
        </div>
        {playing && !failed && !picture && (
          <div className="player-settings">
            <label>
              Скорость
              <select
                value={speed}
                onChange={(e) => setSpeed(Number(e.target.value))}
              >
                {[0.5, 0.75, 1, 1.25, 1.5, 2].map((rate) => (
                  <option key={rate} value={rate}>
                    {rate}×
                  </option>
                ))}
              </select>
            </label>
            <Button
              size="small"
              variant="ghost"
              onClick={() => setPlaying(false)}
            >
              Остановить
            </Button>
          </div>
        )}
        <dl className="metadata">
          {Object.entries({
            Тип: mediaTypes[item.media_type],
            Размер: formatBytes(item.file_size),
            Длительность: duration(item.duration),
            Разрешение:
              item.width && item.height
                ? `${item.width} × ${item.height}`
                : "—",
            MIME: item.mime_type,
            Отправлено: formatTime(item.message_date),
            Отправитель: item.sender_name,
            "ID отправителя": item.sender_id,
            "ID сообщения": item.message_id,
            Чат: item.chat_title,
            "ID чата": item.telegram_chat_id,
            ...(duplicateCount ? { "Копий в индексе": duplicateCount } : {}),
            Тема: item.topic_id,
          }).map(([key, value]) => (
            <div key={key}>
              <dt>{key}</dt>
              <dd>{value ?? "—"}</dd>
            </div>
          ))}
        </dl>
        {(item.caption || item.message_text) && (
          <div className="caption">
            <h3>{item.caption ? "Подпись" : "Текст сообщения"}</h3>
            <p>{item.caption ?? item.message_text}</p>
            {item.caption &&
              item.message_text &&
              item.caption !== item.message_text && (
                <>
                  <h3>Текст сообщения</h3>
                  <p>{item.message_text}</p>
                </>
              )}
          </div>
        )}
        <div className="detail-actions">
          {showDuplicates && (
            <Button onClick={showDuplicates}>Показать все копии</Button>
          )}
          {openChat && (
            <Button onClick={openChat}>Открыть чат в медиатеке</Button>
          )}
          {item.message_link && (
            <Button asChild>
              <a href={item.message_link} target="_blank" rel="noreferrer">
                <ExternalLink size={16} /> В Telegram
              </a>
            </Button>
          )}
          {item.local ? (
            <Button disabled={copyPending} onClick={removeCopy}>
              {copyPending ? "Удаляется…" : "Удалить локальную копию"}
            </Button>
          ) : (
            item.telegram_document_id != null &&
            !item.protected && (
              <Button disabled={copyPending} onClick={save}>
                {copyPending ? "Сохраняется…" : "Сохранить в медиатеке"}
              </Button>
            )
          )}
        </div>
        {!item.protected &&
          item.thumbnail_available &&
          ["photo", "video", "round_video", "animation"].includes(
            item.media_type,
          ) && <FindSimilar key={item.id} item={item} onReady={similar} />}
        {item.local &&
          !item.protected &&
          (["photo", "pdf"].includes(item.media_type) ||
            item.mime_type === "image/gif") && (
            <LocalAnalysis key={item.id} item={item} />
          )}
      </div>
    </aside>
  );
}
