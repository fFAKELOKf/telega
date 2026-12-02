import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { errorText, request } from "../api";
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

export function AnalysisBatch({ mode }: { mode: "preview" | "text" }) {
  const client = useQueryClient();
  const preview = mode === "preview";
  const controller = useRef<AbortController | null>(null);
  const [running, setRunning] = useState(false);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  useEffect(() => () => controller.current?.abort(), []);

  async function run() {
    const task = new AbortController();
    controller.current = task;
    setRunning(true);
    setStatus(
      preview ? "Индексируем миниатюры…" : "Обрабатываем сохранённые копии…",
    );
    setError("");
    let after = 0;
    let finished = 0;
    let failed = 0;
    let skipped = 0;
    const summary = () =>
      `Обработано: ${finished}${skipped ? `. Пропущено: ${skipped}` : ""}${failed ? `. Ошибок: ${failed}` : ""}.`;
    try {
      while (!task.signal.aborted) {
        const result = await request<{
          next: number | null;
          error?: string;
          skipped?: boolean;
        }>(
          `/media/${preview ? "preview-analysis" : "analysis"}/next?after=${after}`,
          { method: "POST", signal: task.signal },
        );
        if (result.next === null) break;
        after = result.next;
        if (result.error) {
          failed++;
          setError(result.error);
        } else if (result.skipped) skipped++;
        else finished++;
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
        {running
          ? "Остановить обработку"
          : preview
            ? "Индексировать превью"
            : "Распознать текст в копиях"}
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
