import { ApplyProgressPanel } from "./components/ApplyProgressPanel";
import { DbOnlyServerList } from "./components/DbOnlyServerList";
import { DemoScenariosStrip } from "./components/DemoScenariosStrip";
import { LiveServerTile } from "./components/LiveServerTile";
import { RestoreStandIDialog } from "./components/RestoreStandIDialog";
import { SandboxHeader } from "./components/SandboxHeader";
import { ServerConfigDrawer } from "./components/ServerConfigDrawer";
import { useApplyJob } from "./hooks/useApplyJob";
import { useSandboxWorkspace } from "./hooks/useSandboxWorkspace";
import { formatMskTime, formatModifiedHostsRu } from "./utils/sandbox";

export function App() {
  const workspace = useSandboxWorkspace();
  const applyJob = useApplyJob({
    initialActiveJob: workspace.initialActiveJob,
    onJobCompleted: workspace.syncFromCompletedJob,
    onRefreshStatus: () => {
      void workspace.refreshStatus();
    },
  });

  const {
    stands,
    matrixEntries,
    serverPresets,
    standPresets,
    activePresetId,
    presetToast,
    setPresetToast,
    status,
    statusLoading,
    statusError,
    refreshStatus,
    appliedSnapshot,
    draft,
    bootLoading,
    bootError,
    switchingStand,
    workspaceError,
    clearWorkspaceError,
    setSelectedHostName,
    selectedServer,
    tier1Servers,
    tier2Servers,
    modifiedHostNames,
    modifiedCount,
    totalLocalErrors,
    appliedStand,
    hasCrossStandDivergence,
    activeStandSummary,
    statusWarningForBar,
    handleSelectStand,
    handleSelectConnectionMode,
    handleChangeCafeCount,
    handleUpdateServer,
    handleApplyServerPreset,
    handleSelectStandPreset,
    handleResetSingleServer,
    handleRevertDraft,
    handleResetToStandDefaults,
    handleReturnToAppliedStand,
  } = workspace;

  const {
    activeJob,
    jobSteps,
    applyError,
    usingPollingFallback,
    isJobRunning,
    restoreDialogOpen,
    setRestoreDialogOpen,
    submittingRestore,
    handleApply,
    handleConfirmRestoreStandI,
    dismissApplyPanel,
  } = applyJob;

  const disabledControls = isJobRunning || switchingStand;

  return (
    <div className="sb-app sb-shell">
      <SandboxHeader
        stands={stands}
        activeStandId={draft?.stand_id ?? "M"}
        connectionMode={draft?.connection_mode ?? "public"}
        status={status}
        statusLoading={statusLoading}
        statusError={statusError}
        disabledSwitching={disabledControls}
        onSelectStand={handleSelectStand}
        onSelectConnectionMode={handleSelectConnectionMode}
        onRefreshStatus={() => void refreshStatus()}
      />

      <main className="sb-main">
        {/* Applied vs Draft Status Strip */}
        <div className="sb-status-strip" data-testid="applied-draft-strip">
          <div className="sb-status-strip__primary">
            {appliedStand ? (
              <>
                <span>
                  Сейчас на стенде: <strong>{appliedStand}</strong> (
                  {formatMskTime(appliedSnapshot?.applied_at)})
                </span>
                <span className="sb-sep" aria-hidden="true">
                  ·
                </span>
                <span>
                  В черновике:{" "}
                  {hasCrossStandDivergence ? (
                    <strong>
                      стенд {draft?.stand_id}
                      {modifiedCount > 0
                        ? ` (${formatModifiedHostsRu(modifiedCount)})`
                        : " (дефолты)"}
                    </strong>
                  ) : modifiedCount > 0 ? (
                    <strong>{formatModifiedHostsRu(modifiedCount)}</strong>
                  ) : (
                    <span>без изменений</span>
                  )}
                </span>
              </>
            ) : (
              <>
                <span>Стенд ещё не применялся</span>
                {draft && (
                  <>
                    <span className="sb-sep" aria-hidden="true">
                      ·
                    </span>
                    <span>
                      В черновике: стенд <strong>{draft.stand_id}</strong> (
                      {modifiedCount > 0
                        ? formatModifiedHostsRu(modifiedCount)
                        : "без изменений"}
                      )
                    </span>
                  </>
                )}
              </>
            )}
          </div>

          {activeStandSummary && (
            <div className="sb-status-strip__desc">
              {activeStandSummary.description}
            </div>
          )}
        </div>

        {/* Cross-Stand Divergence Banner */}
        {hasCrossStandDivergence && draft && appliedStand && (
          <div
            className="sb-divergence-banner"
            role="status"
            data-testid="cross-stand-banner"
          >
            <div>
              <strong>Расхождение со стендом:</strong> Сейчас на серверах
              применён стенд <strong>{appliedStand}</strong>, а вы редактируете
              черновик стенда <strong>{draft.stand_id}</strong>.
            </div>
            <button
              type="button"
              className="sb-btn sb-btn--amber sb-btn--sm"
              onClick={handleReturnToAppliedStand}
              disabled={isJobRunning}
              data-testid="return-to-applied-stand-btn"
            >
              Вернуться к стенду {appliedStand}
            </button>
          </div>
        )}

        {/* Apply Progress / Post-Apply / Error Panel */}
        <ApplyProgressPanel
          job={activeJob}
          steps={jobSteps}
          error={applyError ?? workspaceError}
          usingPollingFallback={usingPollingFallback}
          stackhandUrl={status?.stackhand.url}
          onDismiss={() => {
            dismissApplyPanel();
            clearWorkspaceError();
          }}
        />

        {bootLoading ? (
          <div className="sb-loading-card">Загрузка конфигурации стенда…</div>
        ) : bootError || !draft ? (
          <div className="sb-apply-alert sb-apply-alert--error" role="alert">
            <strong>Ошибка инициализации:</strong>{" "}
            {bootError ?? "Не удалось получить состояние песочницы."}
          </div>
        ) : (
          <div className="sb-workspace">
            {/* 1-Click Stand Demo Scenarios (draft-only) */}
            <DemoScenariosStrip
              presets={standPresets}
              activePresetId={activePresetId}
              disabled={disabledControls}
              toastMessage={presetToast}
              onSelectPreset={(preset) =>
                void handleSelectStandPreset(preset, isJobRunning)
              }
              onDismissToast={() => setPresetToast(null)}
            />

            {/* Tier 1 — Live VPS & Virtual Targets */}
            <section
              className="sb-section"
              aria-labelledby="tier1-heading"
              data-testid="tier1-live-vps"
            >
              <div className="sb-section__header">
                <div>
                  <h2 id="tier1-heading" className="sb-section__title">
                    Живые VPS стенда
                    <span className="sb-section__count">
                      {tier1Servers.length}
                    </span>
                  </h2>
                  <p className="sb-section__subtitle">
                    Нажмите на карточку хоста или кнопку «Настроить», чтобы
                    изменить присутствие в Stackhand, паспорт U01,
                    live-состояние и синтетику Type A.
                  </p>
                </div>
              </div>

              {tier1Servers.length === 0 ? (
                <div
                  className="sb-empty-card sb-empty-card--k20"
                  data-testid="tier1-empty-k20"
                >
                  В стенде {draft.stand_id} нет живых VPS (0 SSH-мутаций,
                  мгновенное применение) — все серверы ниже являются записями
                  только в БД Stackhand.
                </div>
              ) : (
                <div className="sb-tile-grid">
                  {tier1Servers.map((srv) => (
                    <LiveServerTile
                      key={srv.host_name}
                      server={srv}
                      modified={modifiedHostNames.has(srv.host_name)}
                      onConfigure={setSelectedHostName}
                    />
                  ))}
                </div>
              )}
            </section>

            {/* Tier 2 — DB-only records */}
            {tier2Servers.length > 0 && (
              <DbOnlyServerList
                standId={draft.stand_id}
                cafeCount={draft.cafe_count}
                servers={tier2Servers}
                modifiedHostNames={modifiedHostNames}
                disabledControls={disabledControls}
                onChangeCafeCount={handleChangeCafeCount}
                onConfigure={setSelectedHostName}
              />
            )}
          </div>
        )}
      </main>

      {/* Sticky Bottom Action Bar (CP-S2-F1: position: sticky inside flex column shell) */}
      <footer className="sb-action-bar" data-testid="sticky-action-bar">
        <div className="sb-action-bar__inner">
          <div className="sb-action-bar__info">
            {statusWarningForBar ? (
              <span
                className="sb-action-bar__warn"
                data-testid="action-bar-warning"
              >
                ⚠ {statusWarningForBar}
              </span>
            ) : totalLocalErrors > 0 ? (
              <span className="sb-action-bar__warn">
                ⚠ Найдено ошибок валидации в черновике: {totalLocalErrors}
              </span>
            ) : draft ? (
              <span className="sb-action-bar__summary">
                Черновик: стенд <strong>{draft.stand_id}</strong> (
                <code>{draft.connection_mode}</code>) · серверов:{" "}
                {draft.servers.length}
                {modifiedCount > 0 && (
                  <> · {formatModifiedHostsRu(modifiedCount)}</>
                )}
              </span>
            ) : null}
          </div>

          <div className="sb-action-bar__buttons">
            <button
              type="button"
              className="sb-btn sb-btn--warning-outline"
              onClick={() => setRestoreDialogOpen(true)}
              disabled={disabledControls}
              data-testid="btn-restore-stand-i"
            >
              Вернуть стенд в чистый Stand I
            </button>

            <button
              type="button"
              className="sb-btn sb-btn--ghost"
              onClick={handleResetToStandDefaults}
              disabled={!draft || disabledControls}
              data-testid="btn-reset-stand-defaults"
            >
              Сбросить к дефолтам стенда
            </button>

            <button
              type="button"
              className="sb-btn sb-btn--secondary"
              onClick={() => void handleRevertDraft()}
              disabled={!draft || disabledControls}
              data-testid="btn-revert-draft"
            >
              Отменить правки
            </button>

            <button
              type="button"
              className="sb-btn sb-btn--primary"
              onClick={() => {
                clearWorkspaceError();
                void handleApply(draft, totalLocalErrors);
              }}
              disabled={!draft || disabledControls}
              data-testid="btn-apply-state"
            >
              {isJobRunning ? "Применение…" : "Применить состояние"}
            </button>
          </div>
        </div>
      </footer>

      <ServerConfigDrawer
        server={selectedServer}
        matrixEntries={matrixEntries}
        serverPresets={serverPresets}
        onChange={handleUpdateServer}
        onApplyServerPreset={handleApplyServerPreset}
        onResetServer={handleResetSingleServer}
        onClose={() => setSelectedHostName(null)}
      />

      <RestoreStandIDialog
        open={restoreDialogOpen}
        connectionMode={draft?.connection_mode ?? "public"}
        busy={submittingRestore}
        onCancel={() => setRestoreDialogOpen(false)}
        onConfirm={() => {
          clearWorkspaceError();
          void handleConfirmRestoreStandI(draft?.connection_mode ?? "public");
        }}
      />
    </div>
  );
}

export default App;
