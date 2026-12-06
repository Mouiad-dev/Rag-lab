import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { useTranslation } from "react-i18next";
import { setToken } from "../api/token.ts";

export default function SignInDialog({
  invalid,
  onClose,
  onSignedIn,
}: {
  invalid: boolean;
  onClose: () => void;
  onSignedIn: () => void;
}) {
  const { t } = useTranslation();
  const ref = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const [value, setValue] = useState("");
  const [badFormat, setBadFormat] = useState(false);

  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    inputRef.current?.focus();
    return () => {
      previous?.focus();
    };
  }, []);

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "Escape") {
      e.stopPropagation();
      onClose();
      return;
    }
    if (e.key !== "Tab") return;
    const items = Array.from(
      ref.current?.querySelectorAll<HTMLElement>("input, button:not([disabled])") ?? [],
    );
    const first = items[0];
    const last = items[items.length - 1];
    if (!first || !last) return;
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (setToken(value.trim())) {
      setValue("");
      setBadFormat(false);
      onSignedIn();
    } else {
      setBadFormat(true);
    }
  };

  return (
    <div
      className="auth-backdrop"
      data-testid="auth-backdrop"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-labelledby="auth-dialog-h"
        className="auth-dialog"
        onKeyDown={onKeyDown}
      >
        <h2 id="auth-dialog-h">{t("auth.signin.title")}</h2>
        <form onSubmit={submit}>
          {invalid && <p role="alert">{t("auth.signin.invalid")}</p>}
          <p>
            <label htmlFor="auth-token-input">{t("auth.signin.label")}</label>
            <br />
            <input
              id="auth-token-input"
              ref={inputRef}
              type="password"
              autoComplete="off"
              spellCheck={false}
              dir="ltr"
              value={value}
              onChange={(e) => {
                setValue(e.target.value);
              }}
            />
          </p>
          {badFormat && <p role="alert">{t("auth.signin.format")}</p>}
          <button type="button" onClick={onClose}>
            {t("auth.signin.cancel")}
          </button>{" "}
          <button type="submit">{t("auth.signin.submit")}</button>
        </form>
      </div>
    </div>
  );
}
