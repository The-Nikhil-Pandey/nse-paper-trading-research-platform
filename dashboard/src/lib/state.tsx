import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

type Mode = "live" | "replay";
type Theme = "dark" | "light";
interface Ctx { mode: Mode; setMode: (m: Mode) => void; theme: Theme; toggleTheme: () => void; }

const C = createContext<Ctx>(null as unknown as Ctx);

export function AppState({ children }: { children: ReactNode }) {
  const [mode, setModeS] = useState<Mode>(() => (localStorage.getItem("pt-mode") as Mode) || "live");
  const [theme, setTheme] = useState<Theme>(() => (localStorage.getItem("pt-theme") as Theme) || "dark");
  useEffect(() => {
    document.documentElement.classList.toggle("dark", theme === "dark");
    localStorage.setItem("pt-theme", theme);
  }, [theme]);
  const setMode = (m: Mode) => { localStorage.setItem("pt-mode", m); setModeS(m); };
  return (
    <C.Provider value={{ mode, setMode, theme, toggleTheme: () => setTheme(theme === "dark" ? "light" : "dark") }}>
      {children}
    </C.Provider>
  );
}

export const useMode = () => useContext(C);
export const useTheme = () => { const c = useContext(C); return { isDark: c.theme === "dark", toggle: c.toggleTheme }; };
