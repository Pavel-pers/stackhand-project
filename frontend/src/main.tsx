import React, { Suspense, lazy } from "react";
import { createRoot } from "react-dom/client";

import { App } from "./App";
import "./styles/stackhand.css";

const LazyOperatorDashboardApp = lazy(() => import("./operator/OperatorDashboardApp"));

export function isOperatorPathname(pathname: string): boolean {
  return pathname === "/operator" || pathname.startsWith("/operator/");
}

export function RootEntry({ pathname }: { pathname: string }): React.ReactElement {
  if (isOperatorPathname(pathname)) {
    return (
      <Suspense fallback={<div style={{ padding: "24px" }}>Загрузка панели оператора...</div>}>
        <LazyOperatorDashboardApp />
      </Suspense>
    );
  }
  return <App />;
}

const container = document.getElementById("root");
if (container) {
  createRoot(container).render(
    <React.StrictMode>
      <RootEntry pathname={window.location.pathname} />
    </React.StrictMode>,
  );
}
