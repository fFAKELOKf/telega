// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
} from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { request } from "../src/api";
import { IndexQueueDialog } from "../src/components/Panels";
import type { Chat, Job } from "../src/types";
import { useChatIndexing } from "../src/useChatIndexing";

vi.mock("../src/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../src/api")>()),
  request: vi.fn(),
}));

const api = vi.mocked(request);
const nativeShowModal = HTMLDialogElement.prototype.showModal;

afterEach(() => {
  cleanup();
  api.mockReset();
  vi.unstubAllGlobals();
  if (!nativeShowModal) {
    Reflect.deleteProperty(HTMLDialogElement.prototype, "showModal");
  }
});

function makeClient() {
  return new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
}

it("pauses, resumes, and cancels a chat using the extracted indexing hook", async () => {
  const job: Job = {
    id: 54,
    chat_id: 42,
    status: "running",
    mode: "full",
    processed_messages: 10,
    discovered_media: 2,
    saved_media: 2,
    total_messages: 20,
    rate: 1,
    elapsed_seconds: 10,
    percent: 50,
    error_message: null,
  };
  const chat: Chat = {
    id: 42,
    telegram_chat_id: 123,
    title: "Тестовый канал",
    chat_type: "channel",
    archived: false,
    favorite: false,
    forum: false,
    protected: false,
    last_sync_at: null,
    indexing_status: "running",
    media_count: 2,
    history_complete: false,
    job,
  };
  const close = vi.fn();
  vi.stubGlobal(
    "EventSource",
    class {
      close = close;
      addEventListener = vi.fn();
    },
  );
  const client = makeClient();
  const { result } = renderHook(() => useChatIndexing(chat, vi.fn(), vi.fn()), {
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
  expect(result.current).toMatchObject({ working: true, busy: true });

  for (const [action, status, working, busy] of [
    ["pause", "paused", false, true],
    ["resume", "queued", true, true],
    ["cancel", "cancelled", false, false],
  ] as const) {
    api.mockResolvedValueOnce({ ...job, status });
    await act(async () => {
      await result.current.changeJob.mutateAsync({ id: job.id, action });
    });
    expect(api).toHaveBeenLastCalledWith(`/indexing/54/${action}`, {
      method: "POST",
    });
    await waitFor(() =>
      expect(result.current).toMatchObject({ job: { status }, working, busy }),
    );
  }
  expect(close).toHaveBeenCalled();
});

it("reloads the queue and preview status after each queue action", async () => {
  if (!nativeShowModal) {
    Object.defineProperty(HTMLDialogElement.prototype, "showModal", {
      configurable: true,
      value(this: HTMLDialogElement) {
        this.open = true;
      },
    });
  }
  let status = "running";
  const actions = new Map([
    ["/indexing/queue/pause", "paused"],
    ["/indexing/queue/resume", "queued"],
    ["/indexing/queue/cancel", "cancelled"],
  ]);
  api.mockImplementation(async (path, options) => {
    if (path === "/indexing/queue") {
      return {
        total: 1,
        complete: 0,
        statuses: { [status]: 1 },
        current: null,
      };
    }
    if (path === "/media/preview-analysis/queue") {
      return { status, indexed: 2, skipped: 0, failed: 0, error: null };
    }
    const next = actions.get(path);
    if (options?.method === "POST" && next) {
      status = next;
      return { chats: 1, previews: true };
    }
    throw new Error(`Unexpected indexing request: ${path}`);
  });
  const client = makeClient();
  render(
    <QueryClientProvider client={client}>
      <IndexQueueDialog close={vi.fn()} />
    </QueryClientProvider>,
  );

  await screen.findByText("Чаты в работе или очереди: 1 · На паузе: 0");
  for (const [button, action, active, paused, preview] of [
    ["Пауза", "pause", 0, 1, "На паузе"],
    ["Продолжить", "resume", 1, 0, "В очереди"],
    ["Остановить", "cancel", 0, 0, "Отменено"],
  ] as const) {
    fireEvent.click(screen.getByRole("button", { name: button }));
    await screen.findByText(
      `Чаты в работе или очереди: ${active} · На паузе: ${paused}`,
    );
    await screen.findByText(`Превью · ${preview} · Обработано: 2`);
    expect(api).toHaveBeenCalledWith(`/indexing/queue/${action}`, {
      method: "POST",
    });
  }
  expect(screen.getByRole("button", { name: "Остановить" })).toHaveProperty(
    "disabled",
    true,
  );
});
