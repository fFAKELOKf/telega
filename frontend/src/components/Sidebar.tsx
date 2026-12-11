import { useInfiniteQuery } from "@tanstack/react-query";
import { Archive, LogOut, RefreshCw, Search, Star } from "lucide-react";
import { useDeferredValue, useState } from "react";
import { errorText, params, request } from "../api";
import { chatTypes, formatNumber, statusNames } from "../format";
import type { Account, Chat, ChatPage } from "../types";
import { Button } from "./ui";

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

export function Sidebar({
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
