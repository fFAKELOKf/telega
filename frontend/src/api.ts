let bootstrap: Promise<void> | null = null;

export class ApiError extends Error {
  public readonly status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

function openLocalSession() {
  bootstrap ??= fetch("/api/local", { cache: "no-store" })
    .then((response) => {
      if (!response.ok)
        throw new ApiError("Локальная сессия недоступна.", response.status);
    })
    .catch((error: unknown) => {
      bootstrap = null;
      throw error;
    });
  return bootstrap;
}

export async function request<T>(
  path: string,
  options: { method?: string; body?: unknown; signal?: AbortSignal } = {},
): Promise<T> {
  await openLocalSession();
  const { method = "GET", body, signal } = options;
  const init = {
    method,
    signal,
    headers: { "Content-Type": "application/json", "X-TMB-Request": "1" },
    body: body === undefined ? undefined : JSON.stringify(body),
  };
  let response = await fetch(`/api${path}`, init);
  if (response.status === 401) {
    const problem = await response
      .clone()
      .json()
      .catch(() => null);
    if (problem?.detail === "Обновите локальную сессию.") {
      bootstrap = null;
      await openLocalSession();
      response = await fetch(`/api${path}`, init);
    }
  }
  if (!response.ok) {
    const problem = await response.json().catch(() => null);
    const fields = problem?.errors?.map((item: { field: string }) =>
      item.field.split(".").at(-1),
    );
    const hint =
      typeof problem?.detail === "string"
        ? problem.detail
        : "Запрос завершился ошибкой.";
    throw new ApiError(
      fields?.length ? `${hint} (${fields.join(", ")})` : hint,
      response.status,
    );
  }
  return response.json() as Promise<T>;
}

export function params(values: Record<string, unknown>) {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(values)) {
    if (value !== undefined && value !== null && value !== "")
      query.set(key, String(value));
  }
  const encoded = query.toString();
  return encoded ? `?${encoded}` : "";
}

export function errorText(error: unknown) {
  return error instanceof Error
    ? error.message
    : "Не удалось выполнить операцию.";
}
