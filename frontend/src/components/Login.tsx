import {
  ArrowRight,
  ExternalLink,
  KeyRound,
  LockKeyhole,
  Send,
  ShieldCheck,
} from "lucide-react";
import { type FormEvent, useState } from "react";
import { errorText, request } from "../api";
import type { Auth } from "../types";
import { Button } from "./ui";

export function Login({
  auth,
  onChange,
}: {
  auth: Auth;
  onChange: (state: Auth) => void;
}) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [resending, setResending] = useState(false);
  const [showKeys, setShowKeys] = useState(false);
  const state = resending ? "phone" : auth.state;
  const configured = auth.configured && !showKeys;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    setError("");
    setBusy(true);
    try {
      const action =
        state === "phone"
          ? "send-code"
          : state === "code"
            ? "verify-code"
            : "verify-password";
      const body: Record<string, unknown> = Object.fromEntries(
        [...data].filter(([, value]) => value !== ""),
      );
      if (body.api_id) body.api_id = Number(body.api_id);
      if (state !== "phone") form.reset();
      const result = await request<Auth>(`/auth/${action}`, {
        method: "POST",
        body,
      });
      setResending(false);
      onChange(result);
    } catch (failure) {
      setError(errorText(failure));
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="login-layout">
      <section className="login-card">
        <div className="brand">
          <span className="brand-mark">
            <Send size={20} aria-hidden="true" />
          </span>
          <span>Media Browser</span>
        </div>
        <div className="login-content">
          <h1>
            {state === "phone"
              ? "Вход в Telegram"
              : state === "code"
                ? "Код подтверждения"
                : "Двухфакторная защита"}
          </h1>
          <p className="muted">
            {state === "phone"
              ? "Подключите свой аккаунт, чтобы просматривать медиа из личных чатов, групп и каналов."
              : state === "code"
                ? "Введите код, который прислал Telegram."
                : "Введите облачный пароль вашего аккаунта Telegram."}
          </p>
          <form onSubmit={submit} className="form-stack" key={state}>
            {state === "phone" ? (
              <>
                <label>
                  Номер телефона
                  <input
                    name="phone"
                    type="tel"
                    autoComplete="tel"
                    placeholder="+7 000 000 00 00"
                    required
                  />
                </label>
                {!configured && (
                  <>
                    <div className="two-cols">
                      <label>
                        API ID
                        <input
                          name="api_id"
                          type="number"
                          min="1"
                          placeholder="123456"
                          required
                        />
                      </label>
                      <label>
                        API Hash
                        <input
                          name="api_hash"
                          type="password"
                          autoComplete="off"
                          pattern="[0-9a-fA-F]{32}"
                          placeholder="32 символа"
                          required
                        />
                      </label>
                    </div>
                    <a
                      className="inline-link"
                      href="https://my.telegram.org"
                      target="_blank"
                      rel="noreferrer"
                    >
                      Получить ключи Telegram <ExternalLink size={13} />
                    </a>
                  </>
                )}
                {auth.configured && (
                  <button
                    type="button"
                    className="text-button"
                    onClick={() => setShowKeys(!showKeys)}
                  >
                    <KeyRound size={15} />{" "}
                    {showKeys
                      ? "Использовать сохранённые ключи"
                      : "Указать другие ключи"}
                  </button>
                )}
              </>
            ) : state === "code" ? (
              <label>
                Код
                <input
                  name="code"
                  required
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  maxLength={20}
                />
              </label>
            ) : (
              <label>
                Пароль 2FA
                <input
                  name="password"
                  type="password"
                  autoComplete="current-password"
                  required
                  maxLength={1024}
                />
              </label>
            )}
            {(error || auth.error) && (
              <p className="error" role="alert">
                {error || auth.error}
              </p>
            )}
            <Button type="submit" variant="primary" disabled={busy}>
              {busy
                ? "Ожидание Telegram…"
                : state === "phone"
                  ? "Получить код"
                  : "Продолжить"}{" "}
              <ArrowRight size={18} />
            </Button>
            {state !== "phone" && (
              <button
                type="button"
                disabled={busy}
                className="text-button"
                onClick={() => {
                  setError("");
                  setResending(true);
                }}
              >
                Запросить новый код
              </button>
            )}
          </form>
          <div className="privacy-note">
            <ShieldCheck size={18} />
            <span>Сессия и индекс хранятся на вашем компьютере.</span>
          </div>
        </div>
      </section>
      <aside className="login-aside" aria-label="Хранение данных">
        <div className="orbit orbit-one"></div>
        <div className="orbit orbit-two"></div>
        <div className="orbit orbit-three"></div>
        <div className="login-illustration" aria-hidden="true">
          <LockKeyhole size={78} strokeWidth={1.1} />
        </div>
        <p>
          Локальная медиатека
          <br />
          Telegram
        </p>
      </aside>
    </main>
  );
}
