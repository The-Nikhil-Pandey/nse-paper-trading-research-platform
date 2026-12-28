import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes } from "react-router";
import Layout from "./components/Layout";
import "./index.css";
import { AuthError } from "./lib/api";
import { AppState } from "./lib/state";
import Accuracy from "./pages/Accuracy";
import Charts from "./pages/Charts";
import Fno from "./pages/Fno";
import Login from "./pages/Login";
import Mistakes from "./pages/Mistakes";
import Models from "./pages/Models";
import Overview from "./pages/Overview";
import Performance from "./pages/Performance";
import Readiness from "./pages/Readiness";
import Suggestions from "./pages/Suggestions";
import System from "./pages/System";
import Trades from "./pages/Trades";

const onError = (e: unknown) => {
  if (e instanceof AuthError && !location.pathname.startsWith("/login")) location.assign("/login");
};
const qc = new QueryClient({
  queryCache: new QueryCache({ onError }),
  mutationCache: new MutationCache({ onError }),
  defaultOptions: { queries: { staleTime: 30_000, refetchOnWindowFocus: false } },
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={qc}>
      <AppState>
        <BrowserRouter>
          <Routes>
            <Route path="/login" element={<Login />} />
            <Route element={<Layout />}>
              <Route index element={<Overview />} />
              <Route path="suggestions" element={<Suggestions />} />
              <Route path="charts" element={<Charts />} />
              <Route path="fno" element={<Fno />} />
              <Route path="trades" element={<Trades />} />
              <Route path="performance" element={<Performance />} />
              <Route path="accuracy" element={<Accuracy />} />
              <Route path="mistakes" element={<Mistakes />} />
              <Route path="models" element={<Models />} />
              <Route path="system" element={<System />} />
              <Route path="readiness" element={<Readiness />} />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Route>
          </Routes>
        </BrowserRouter>
      </AppState>
    </QueryClientProvider>
  </StrictMode>,
);
