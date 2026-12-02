const number = Intl.NumberFormat("ru-RU");
const decimal = Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 });
const date = Intl.DateTimeFormat("ru-RU", { dateStyle: "medium" });
const dateTime = Intl.DateTimeFormat("ru-RU", {
  dateStyle: "medium",
  timeStyle: "short",
});

export const formatNumber = (value: number) => number.format(value);
export const formatDate = (value: string | null) =>
  value ? date.format(new Date(value)) : "—";
export const formatTime = (value: string | null) =>
  value ? dateTime.format(new Date(value)) : "—";

export function formatBytes(bytes: number | null) {
  if (bytes === null) return "—";
  let value = bytes;
  const units = ["Б", "КБ", "МБ", "ГБ", "ТБ"];
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit++;
  }
  return `${decimal.format(value)} ${units[unit]}`;
}

export function duration(seconds: number | null) {
  if (seconds === null) return "—";
  const whole = Math.floor(seconds);
  return [Math.floor(whole / 3600), Math.floor((whole % 3600) / 60), whole % 60]
    .map((part) => String(part).padStart(2, "0"))
    .join(":");
}

export const mediaTypes: Record<string, string> = {
  video: "Видео",
  photo: "Фото",
  animation: "Анимация",
  round_video: "Видеосообщение",
  audio: "Аудио",
  voice: "Голосовое",
  document: "Документ",
  archive: "Архив",
  pdf: "PDF",
  sticker: "Стикер",
  other: "Другое",
};

export const chatTypes: Record<string, string> = {
  private: "Личная переписка",
  group: "Группа",
  supergroup: "Супергруппа",
  channel: "Канал",
  saved: "Избранное Telegram",
};

export const statusNames: Record<string, string> = {
  idle: "Ожидает индексации",
  queued: "В очереди",
  running: "Индексация",
  paused: "На паузе",
  waiting: "Ожидание Telegram",
  cancelled: "Отменено",
  done: "Синхронизировано",
  error: "Ошибка",
};
