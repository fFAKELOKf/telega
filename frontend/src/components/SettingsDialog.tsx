import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Database, Trash2 } from "lucide-react";
import { useState } from "react";
import { errorText, request } from "../api";
import { formatBytes } from "../format";
import type { Settings } from "../types";
import { Button, Modal } from "./ui";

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
