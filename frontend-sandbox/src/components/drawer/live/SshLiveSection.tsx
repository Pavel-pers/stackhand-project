import type { HandleMatrixEntry, SshAccessLiveState } from "../../../api/types";
import { HandleChips } from "../HandleChips";

export interface SshLiveSectionProps {
  ssh: SshAccessLiveState;
  handles: HandleMatrixEntry[];
  disabled: boolean;
  onChange: (patch: Partial<SshAccessLiveState>) => void;
}

export function SshLiveSection({
  ssh,
  handles,
  disabled,
  onChange,
}: SshLiveSectionProps) {
  return (
    <>
      <HandleChips entries={handles} />

      <fieldset className="sb-fieldset" disabled={disabled}>
        <div className="sb-grid-2">
          <label className="sb-checkbox-label">
            <input
              type="checkbox"
              checked={ssh.password_auth_enabled}
              onChange={(e) =>
                onChange({ password_auth_enabled: e.target.checked })
              }
            />
            Разрешить вход по паролю (<code>PasswordAuthentication yes</code>)
          </label>
          <label className="sb-checkbox-label">
            <input
              type="checkbox"
              checked={ssh.unreadable_sshd_config}
              onChange={(e) =>
                onChange({ unreadable_sshd_config: e.target.checked })
              }
            />
            Закрыть <code>sshd_config</code> от чтения <code>evalbot</code>
          </label>
        </div>

        <div className="sb-grid-2">
          <div className="sb-field">
            <label htmlFor="live-ssh-allowed" className="sb-label sb-label--sm">
              Доп. разрешённые пользователи (через запятую)
            </label>
            <input
              id="live-ssh-allowed"
              type="text"
              className="sb-input"
              value={ssh.extra_allowed_users.join(", ")}
              placeholder="contractor, auditor"
              onChange={(e) =>
                onChange({
                  extra_allowed_users: e.target.value
                    .split(",")
                    .map((s) => s.trim())
                    .filter(Boolean),
                })
              }
            />
          </div>
          <div className="sb-field">
            <label htmlFor="live-ssh-revoked" className="sb-label sb-label--sm">
              Отозванные локальные пользователи
            </label>
            <input
              id="live-ssh-revoked"
              type="text"
              className="sb-input"
              value={ssh.extra_revoked_users.join(", ")}
              placeholder="old-admin"
              onChange={(e) =>
                onChange({
                  extra_revoked_users: e.target.value
                    .split(",")
                    .map((s) => s.trim())
                    .filter(Boolean),
                })
              }
            />
          </div>
        </div>
        <p className="sb-muted-note">
          Анти-lockout: системные учётки <code>root</code>,{" "}
          <code>eval-seed</code> и <code>evalbot</code> всегда сохраняются и не
          могут быть отозваны.
        </p>
      </fieldset>
    </>
  );
}
