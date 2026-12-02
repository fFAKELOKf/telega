import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { errorText, request } from "../api";
import { statusNames } from "../format";
import type { Media } from "../types";
import { Button } from "./ui";

type Analysis = {
  processed: boolean;
  recognized_text: string | null;
};

export function LocalAnalysis({ item }: { item: Media }) {
  const client = useQueryClient();
  const route = `/media/${item.id}/analysis`;
  const key = ["local-analysis", item.id];
  const query = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => request<Analysis>(route, { signal }),
  });
  const run = useMutation({
    mutationFn: () => request<Analysis>(route, { method: "POST" }),
    onSuccess: (result) => {
      client.setQueryData(key, result);
      void client.invalidateQueries({ queryKey: ["media"] });
    },
  });
  const result = query.data;
  return (
    <section className="local-analysis" aria-label="Анализ локальной копии">
      <div className="detail-actions">
        <Button onClick={() => run.mutate()} disabled={run.isPending}>
          {run.isPending
            ? "Обработка…"
            : result?.processed
              ? "Обработать повторно"
              : "Обработать копию"}
        </Button>
      </div>
      {(run.isError || query.isError) && (
        <p className="error" role="alert">
          {errorText(run.error ?? query.error)}
        </p>
      )}
      {result?.recognized_text ? (
        <details className="caption">
          <summary>Текст из файла</summary>
          <p>{result.recognized_text}</p>
        </details>
      ) : (
        result?.processed && (
          <p className="muted">В файле не удалось распознать текст.</p>
        )
      )}
    </section>
  );
}

export function FindSimilar({
  item,
  onReady,
}: {
  item: Media;
  onReady: () => void;
}) {
  const run = useMutation({
    mutationFn: () =>
      request(`/media/${item.id}/preview-analysis`, { method: "POST" }),
    onSuccess: onReady,
  });
  return (
    <div className="local-analysis">
      <Button onClick={() => run.mutate()} disabled={run.isPending}>
        {run.isPending ? "Сравниваем превью…" : "Найти похожие"}
      </Button>
      {run.isError && (
        <p className="error" role="alert">
          {errorText(run.error)}
        </p>
      )}
    </div>
  );
}

export function AnalysisBatch() {
  const client = useQueryClient();
  const controller = useRef<AbortController | null>(null);
  const [running, setRunning] = useState(false);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  useEffect(() => () => controller.current?.abort(), []);

  async function run() {
    const task = new AbortController();
    controller.current = task;
    setRunning(true);
    setStatus("Обрабатываем сохранённые копии…");
    setError("");
    let after = 0;
    let finished = 0;
    let failed = 0;
    const summary = () =>
      `Обработано: ${finished}${failed ? `. Ошибок: ${failed}` : ""}.`;
    try {
      while (!task.signal.aborted) {
        const result = await request<{
          next: number | null;
          error?: string;
        }>(`/media/analysis/next?after=${after}`, {
          method: "POST",
          signal: task.signal,
        });
        if (result.next === null) break;
        after = result.next;
        if (result.error) {
          failed++;
          setError(result.error);
        } else finished++;
        setStatus(summary());
      }
      if (!task.signal.aborted) setStatus(summary());
    } catch (failure) {
      if (!task.signal.aborted) setError(errorText(failure));
      setStatus(summary());
    } finally {
      setRunning(false);
      controller.current = null;
      void client.invalidateQueries({ queryKey: ["media"] });
      void client.invalidateQueries({ queryKey: ["local-analysis"] });
    }
  }

  return (
    <div className="analysis-batch">
      <Button
        size="small"
        onClick={() => (running ? controller.current?.abort() : void run())}
      >
        {running ? "Остановить обработку" : "Распознать текст в копиях"}
      </Button>
      {status && (
        <span className="muted" role="status">
          {status}
        </span>
      )}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

type PreviewProgress = {
  status: string;
  indexed: number;
  skipped: number;
  failed: number;
  error: string | null;
};

const queuePath = "/media/preview-analysis/queue";

export function usePreviewProgress() {
  return useQuery({
    queryKey: ["preview-queue"],
    queryFn: ({ signal }) =>
      request<PreviewProgress | null>(queuePath, { signal }),
    refetchInterval: 3000,
  });
}

export function PreviewQueuePanel() {
  const client = useQueryClient();
  const progress = usePreviewProgress();
  const state = progress.data;
  const active =
    !!state && ["queued", "running", "waiting"].includes(state.status);
  const change = useMutation({
    mutationFn: (pause: boolean) =>
      request(pause ? `${queuePath}/pause` : queuePath, { method: "POST" }),
    onSuccess: () =>
      void client.invalidateQueries({ queryKey: ["preview-queue"] }),
  });
  useEffect(() => {
    if (state?.status === "done")
      void client.invalidateQueries({ queryKey: ["media"] });
  }, [client, state?.status]);

  return (
    <div className="analysis-batch" data-indexing-active={active}>
      <Button
        size="small"
        disabled={change.isPending}
        onClick={() => change.mutate(active)}
      >
        {active
          ? "Приостановить превью"
          : state?.status === "paused"
            ? "Продолжить превью"
            : "Индексировать превью"}
      </Button>
      {state && (
        <span className="muted" role="status">
          Превью ·{" "}
          {state.status === "done" ? "Готово" : statusNames[state.status]} ·
          Обработано: {state.indexed}
          {state.skipped > 0 && ` · Пропущено: ${state.skipped}`}
          {state.failed > 0 && ` · Ошибок: ${state.failed}`}
        </span>
      )}
      {(change.isError || state?.error) && (
        <p className="error" role="alert">
          {change.isError ? errorText(change.error) : state?.error}
        </p>
      )}
    </div>
  );
}
