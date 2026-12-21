import type { ServerSandboxConfig } from "../../api/types";
import { OnboardingCheatsheet } from "./passport/OnboardingCheatsheet";
import { PassportEditor } from "./passport/PassportEditor";

export interface PassportPresenceSectionProps {
  server: ServerSandboxConfig;
  onChange: (updated: ServerSandboxConfig) => void;
}

export function PassportPresenceSection({
  server,
  onChange,
}: PassportPresenceSectionProps) {
  const updatePassport = (
    updater: (
      passport: ServerSandboxConfig["passport"],
    ) => ServerSandboxConfig["passport"],
  ) => {
    onChange({
      ...server,
      passport: updater(server.passport),
    });
  };

  const handleToggleAuthorized = (checked: boolean) => {
    onChange({
      ...server,
      authorized_in_stackhand: checked,
    });
  };

  const handleSetLoggerAbsent = () => {
    onChange({
      ...server,
      history_state: {
        ...server.history_state,
        logger_mode: "absent",
      },
    });
  };

  return (
    <div className="sb-drawer-section" data-testid="passport-presence-section">
      <div className="sb-presence-card">
        <label className="sb-toggle-row">
          <input
            type="checkbox"
            checked={server.authorized_in_stackhand}
            onChange={(e) => handleToggleAuthorized(e.target.checked)}
            data-testid="toggle-authorized-in-stackhand"
          />
          <div>
            <div className="sb-toggle-row__title">
              Уже добавлен в Stackhand со старта
            </div>
            <div className="sb-toggle-row__hint">
              {server.authorized_in_stackhand
                ? "Сервер будет присутствовать в БД Stackhand сразу после применения с паспортом U01 ниже."
                : "Сервер будет отсутствовать в БД Stackhand — подходит для сценариев ручного Add Server."}
            </div>
          </div>
        </label>
      </div>

      {server.authorized_in_stackhand ? (
        <PassportEditor
          passport={server.passport}
          onChangePassport={updatePassport}
        />
      ) : (
        <OnboardingCheatsheet
          server={server}
          onSetLoggerAbsent={handleSetLoggerAbsent}
        />
      )}
    </div>
  );
}
