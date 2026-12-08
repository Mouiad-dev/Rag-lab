import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

export const THEME_KEY = "ragf.theme";
export const MODE_KEY = "ragf.mode";
export type Theme = "light" | "dark" | "system";
export type Mode = "beginner" | "expert";

type UiPrefs = {
  theme: Theme;
  mode: Mode;
  setTheme: (theme: Theme) => void;
  setMode: (mode: Mode) => void;
};

const UiPrefsContext = createContext<UiPrefs | null>(null);

function readStored<T extends string>(key: string, allowed: readonly T[], fallback: T): T {
  try {
    const stored = window.localStorage.getItem(key);
    return allowed.find((v) => v === stored) ?? fallback;
  } catch {
    return fallback;
  }
}

function store(key: string, value: string) {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // Storage may be unavailable (private mode); the preference still applies.
  }
}

const THEMES = ["light", "dark", "system"] as const;
const MODES = ["beginner", "expert"] as const;
const DARK_QUERY = "(prefers-color-scheme: dark)";

export function UiPrefsProvider({ children }: { children: ReactNode }) {
  const [theme, setThemeState] = useState<Theme>(() => readStored(THEME_KEY, THEMES, "system"));
  const [mode, setModeState] = useState<Mode>(() => readStored(MODE_KEY, MODES, "beginner"));

  useEffect(() => {
    const root = document.documentElement;
    if (theme !== "system") {
      root.classList.toggle("dark", theme === "dark");
      return;
    }
    const query = window.matchMedia(DARK_QUERY);
    const apply = () => {
      root.classList.toggle("dark", query.matches);
    };
    apply();
    query.addEventListener("change", apply);
    return () => {
      query.removeEventListener("change", apply);
    };
  }, [theme]);

  const setTheme = useCallback((next: Theme) => {
    setThemeState(next);
    store(THEME_KEY, next);
  }, []);
  const setMode = useCallback((next: Mode) => {
    setModeState(next);
    store(MODE_KEY, next);
  }, []);

  const value = useMemo(
    () => ({ theme, mode, setTheme, setMode }),
    [theme, mode, setTheme, setMode],
  );
  return <UiPrefsContext.Provider value={value}>{children}</UiPrefsContext.Provider>;
}

export function useUiPrefs(): UiPrefs {
  const ctx = useContext(UiPrefsContext);
  if (ctx === null) throw new Error("useUiPrefs must be used inside UiPrefsProvider");
  return ctx;
}
