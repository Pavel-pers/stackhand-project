import { useState } from "react";
import type { HandleMatrixEntry, ServerSandboxConfig } from "../../api/types";
import { hasTagFamily } from "../../utils/sandbox";
import { DrawerAccordion } from "./DrawerAccordion";
import { DockerHistorySection } from "./history/DockerHistorySection";
import { HostHistorySection } from "./history/HostHistorySection";
import { LoggerModeSelector } from "./history/LoggerModeSelector";
import { WebHistorySection } from "./history/WebHistorySection";

export interface HistoryStateTabProps {
  server: ServerSandboxConfig;
  matrixEntries: HandleMatrixEntry[];
  onChange: (updated: ServerSandboxConfig) => void;
}

type HistorySectionKey = "host" | "web" | "docker";

export function HistoryStateTab({
  server,
  matrixEntries,
  onChange,
}: HistoryStateTabProps) {
  const tags = server.passport.tags;
  const hostInPassport = hasTagFamily(tags, "host");
  const webInPassport = hasTagFamily(tags, "web");
  const dockerInPassport = hasTagFamily(tags, "docker");

  const [openSections, setOpenSections] = useState<
    Record<HistorySectionKey, boolean>
  >({
    host: hostInPassport,
    web: webInPassport,
    docker: dockerInPassport,
  });

  const toggleSection = (key: HistorySectionKey) => {
    setOpenSections((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const historyDisabledAll =
    server.host_kind !== "live_vps" || !server.capabilities.supports_live_ssh;
  const disabledReason =
    server.capabilities.disabled_reasons.live_ssh ||
    "Историческая синтетика Type A доступна только для живых VPS.";

  const history = server.history_state;
  const typeAHandles = matrixEntries.filter((e) => e.ui_section === "history");
  const hostHandles = typeAHandles.filter((e) => e.tag === "host");
  const webHandles = typeAHandles.filter((e) => e.tag === "web");
  const dockerHandles = typeAHandles.filter((e) => e.tag === "docker");

  const updateHistory = (
    updater: (
      curr: ServerSandboxConfig["history_state"],
    ) => ServerSandboxConfig["history_state"],
  ) => {
    onChange({
      ...server,
      history_state: updater(server.history_state),
    });
  };

  const updateHostHist = (patch: Partial<typeof history.host>) => {
    updateHistory((curr) => ({ ...curr, host: { ...curr.host, ...patch } }));
  };

  const updateWebHist = (patch: Partial<typeof history.web>) => {
    updateHistory((curr) => ({ ...curr, web: { ...curr.web, ...patch } }));
  };

  const updateDockerHist = (patch: Partial<typeof history.docker>) => {
    updateHistory((curr) => ({
      ...curr,
      docker: { ...curr.docker, ...patch },
    }));
  };

  const webDisabled = historyDisabledAll || !server.capabilities.supports_web;
  const dockerDisabled =
    historyDisabledAll || !server.capabilities.supports_docker;

  return (
    <div className="sb-drawer-section" data-testid="history-state-tab">
      {historyDisabledAll && (
        <div
          className="sb-disabled-callout"
          role="note"
          data-testid="history-disabled-notice"
        >
          <strong>Исторические данные недоступны:</strong> {disabledReason}
        </div>
      )}

      <LoggerModeSelector
        hostName={server.host_name}
        history={history}
        disabled={historyDisabledAll}
        onUpdateHistory={updateHistory}
      />

      <div className="sb-anchor-hint">
        Все временные метки привязаны относительно момента нажатия «Применить» (
        <code>apply_started_at</code>): вопросы Stackhand «за последний час /
        сутки / неделю» всегда попадают в окно данных.
      </div>

      <DrawerAccordion
        title="host · Пики нагрузки, тома 14д, бэкапы и события"
        open={openSections.host}
        inPassport={hostInPassport}
        testId="history-accordion-host"
        triggerTestId="history-accordion-trigger-host"
        onToggle={() => toggleSection("host")}
      >
        <HostHistorySection
          host={history.host}
          syncBackupPathWithPassport={history.sync_backup_path_with_passport}
          defaultTopProcessName={server.live_state.host.top_process_name}
          capabilities={server.capabilities}
          handles={hostHandles}
          disabled={historyDisabledAll}
          onChangeHost={updateHostHist}
          onChangeSyncBackupPath={(checked) =>
            updateHistory((curr) => ({
              ...curr,
              sync_backup_path_with_passport: checked,
            }))
          }
        />
      </DrawerAccordion>

      <DrawerAccordion
        title="web · История HTTP-ошибок и проб доступности"
        open={openSections.web}
        inPassport={webInPassport}
        testId="history-accordion-web"
        triggerTestId="history-accordion-trigger-web"
        onToggle={() => toggleSection("web")}
      >
        <WebHistorySection
          web={history.web}
          capabilities={server.capabilities}
          handles={webHandles}
          disabled={webDisabled}
          onChangeWeb={updateWebHist}
        />
      </DrawerAccordion>

      <DrawerAccordion
        title="docker · События и ресурсы контейнеров"
        open={openSections.docker}
        inPassport={dockerInPassport}
        testId="history-accordion-docker"
        triggerTestId="history-accordion-trigger-docker"
        onToggle={() => toggleSection("docker")}
      >
        <DockerHistorySection
          docker={history.docker}
          capabilities={server.capabilities}
          handles={dockerHandles}
          disabled={dockerDisabled}
          onChangeDocker={updateDockerHist}
        />
      </DrawerAccordion>
    </div>
  );
}
