import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

type Theme = "dark" | "light";
interface Ctx { mode: "live"; theme: Theme; toggleTheme: () => void; }

const C = createContext<Ctx>(null as unknown as Ctx);

export function AppState({ children }: { children: ReactNode }) {
  const [theme, setTheme] = useState<Theme>(() => (localStorage.getItem("pt-theme") as Theme) || "dark");
  useEffect(() => {
    document.documentElement.classList.toggle("dark", theme === "dark");
    localStorage.setItem("pt-theme", theme);
  }, [theme]);
  return (
    <C.Provider value={{ mode: "live", theme, toggleTheme: () => setTheme(theme === "dark" ? "light" : "dark") }}>
      {children}
    </C.Provider>
  );
}

export const useMode = () => useContext(C);
export const useTheme = () => { const c = useContext(C); return { isDark: c.theme === "dark", toggle: c.toggleTheme }; };
