import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { errorText, request } from "./api";
import {
  activeJobs,
  openJobs,
  useIndexJob,
  type IndexOptions,
} from "./components/Panels";
import type { Chat, Job } from "./types";

export function useChatIndexing(
  chat: Chat | undefined,
  setError: (message: string) => void,
  onStarted: () => void,
) {
  const client = useQueryClient();
  const autoStarted = useRef(new Set<number>());
  const job = useIndexJob(chat);
  const working = !!job && activeJobs.has(job.status);
  const busy = !!job && openJobs.has(job.status);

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
      onStarted();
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
  return { job, working, busy, start, starting, changeJob };
}
