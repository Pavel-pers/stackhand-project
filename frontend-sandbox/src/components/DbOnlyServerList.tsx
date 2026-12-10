import { useEffect, useMemo, useState, type KeyboardEvent } from "react";
import type { ServerSandboxConfig, StandId } from "../api/types";
import {
  CAFE_COUNT_OPTIONS,
  formatRecordsCountRu,
  getRussianHostRole,
  validateServerLocal,
} from "../utils/sandbox";

const DEFAULT_COLLAPSED_LIMIT = 6;

export interface DbOnlyServerListProps {
  standId: StandId;
  cafeCount: number | null;
  servers: ServerSandboxConfig[];
  modifiedHostNames: ReadonlySet<string>;
  disabledControls: boolean;
  onChangeCafeCount: (count: number) => void;
  onConfigure: (hostName: string) => void;
}

export function DbOnlyServerList({
  standId,
  cafeCount,
  servers,
  modifiedHostNames,
  disabledControls,
  onChangeCafeCount,
  onConfigure,
}: DbOnlyServerListProps) {
  const [searchQuery, setSearchQuery] = useState("");
  const [expanded, setExpanded] = useState(false);

  useEffect(() => {
    setExpanded(false);
    setSearchQuery("");
  }, [standId]);

  const normalizedQuery = searchQuery.trim().toLowerCase();

  const filteredServers = useMemo(() => {
    if (!normalizedQuery) {
      return servers;
    }
    return servers.filter((srv) => {
      const haystack = [
        srv.host_name,
        srv.passport.server_name,
        srv.ip,
        srv.passport.short_desc,
        ...srv.passport.tags,
      ]
        .join(" ")
        .toLowerCase();
      return haystack.includes(normalizedQuery);
    });
  }, [servers, normalizedQuery]);

  const shouldCollapse =
    !expanded &&
    normalizedQuery.length === 0 &&
    filteredServers.length > DEFAULT_COLLAPSED_LIMIT;

  const visibleServers = shouldCollapse
    ? filteredServers.slice(0, DEFAULT_COLLAPSED_LIMIT)
    : filteredServers;

  return (
    <section
      className="sb-section sb-db-section"
      aria-labelledby="db-only-heading"
      data-testid="tier2-db-only"
    >
      <div className="sb-section__header">
        <div>
          <h2 id="db-only-heading" className="sb-section__title">
            Записи только в БД Stackhand
            <span className="sb-section__count">{servers.length}</span>
          </h2>
          <p className="sb-section__subtitle">
            Логические серверы без живых VPS (0 SSH-мутаций): можно править
            паспорт и присутствие в Stackhand.
          </p>
        </div>

        <div className="sb-db-toolbar">
          {standId === "K-20" && (
            <div className="sb-cafe-bar" role="group" aria-label="Число кафе в стенде K-20">
              <span className="sb-cafe-bar__label">Число кафе:</span>
              <div className="sb-cafe-bar__buttons">
                {CAFE_COUNT_OPTIONS.map((count) => {
                  const isActive = cafeCount === count;
                  return (
                    <button
                      key={count}
                      type="button"
                      disabled={disabledControls}
                      className={`sb-cafe-btn ${
                        isActive ? "sb-cafe-btn--active" : ""
                      }`}
                      aria-pressed={isActive}
                      onClick={() => onChangeCafeCount(count)}
                      data-testid={`cafe-count-${count}`}
                    >
                      {count} кафе
                    </button>
                  );
                })}
              </div>
              <span className="sb-cafe-bar__hint">
                Порог Stackhand &gt; 15 серверов (всего в БД: {servers.length})
              </span>
            </div>
          )}

          <div className="sb-search-box">
            <input
              type="search"
              className="sb-input sb-input--search"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Поиск по имени, IP или тегу…"
              aria-label="Поиск записей в БД Stackhand"
              data-testid="db-only-search"
            />
          </div>
        </div>
      </div>

      {filteredServers.length === 0 ? (
        <div className="sb-empty-card">
          По запросу «{searchQuery}» записей в БД не найдено.
        </div>
      ) : (
        <div className="sb-db-table-wrap">
          <ul className="sb-db-list" data-testid="db-only-list">
            {visibleServers.map((srv) => {
              const isModified = modifiedHostNames.has(srv.host_name);
              const errors = validateServerLocal(srv);
              const russianRole = getRussianHostRole(srv);
              const handleRowKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
                if (event.target !== event.currentTarget) {
                  return;
                }
                if (event.key === "Enter" || event.key === " ") {
                  event.preventDefault();
                  onConfigure(srv.host_name);
                }
              };
              return (
                <li key={srv.host_name} className="sb-db-item">
                  <div
                    role="button"
                    tabIndex={0}
                    aria-label={`Настроить сервер ${srv.host_name}`}
                    className={`sb-db-row ${
                      isModified ? "sb-db-row--modified" : ""
                    }`}
                    onClick={() => onConfigure(srv.host_name)}
                    onKeyDown={handleRowKeyDown}
                    data-testid={`db-row-${srv.host_name}`}
                  >
                    <div className="sb-db-row__main">
                      <div className="sb-db-row__identity">
                        <span className="sb-db-row__name">
                          {srv.passport.server_name || srv.host_name}
                        </span>
                        <code className="sb-db-row__ip">{srv.ip}</code>
                        <span
                          className={`sb-pill sb-pill--sm ${
                            srv.authorized_in_stackhand
                              ? "sb-pill--authorized"
                              : "sb-pill--unknown"
                          }`}
                        >
                          {srv.authorized_in_stackhand
                            ? "В Stackhand"
                            : "Неизвестен"}
                        </span>
                        {isModified && (
                          <span
                            className="sb-pill sb-pill--sm sb-pill--modified"
                            data-testid={`modified-badge-${srv.host_name}`}
                          >
                            Изменён
                          </span>
                        )}
                        {errors.length > 0 && (
                          <span className="sb-pill sb-pill--sm sb-pill--danger">
                            Ошибки: {errors.length}
                          </span>
                        )}
                      </div>
                      <p className="sb-db-row__desc">
                        {srv.passport.short_desc || russianRole}
                      </p>
                    </div>

                    <div className="sb-db-row__right">
                      <div className="sb-db-row__tags">
                        {srv.passport.tags.map((tag) => (
                          <span
                            key={tag}
                            className={`sb-tag-chip sb-tag-chip--sm ${
                              tag.startsWith("unsupported:")
                                ? "sb-tag-chip--unsupported"
                                : ""
                            }`}
                          >
                            {tag}
                          </span>
                        ))}
                      </div>
                      <button
                        type="button"
                        className="sb-btn sb-btn--ghost sb-btn--sm"
                        onClick={(e) => {
                          e.stopPropagation();
                          onConfigure(srv.host_name);
                        }}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" || e.key === " ") {
                            e.stopPropagation();
                          }
                        }}
                        data-testid={`configure-${srv.host_name}`}
                      >
                        Настроить
                      </button>
                    </div>
                  </div>
                </li>
              );
            })}
          </ul>

          {normalizedQuery.length === 0 &&
            filteredServers.length > DEFAULT_COLLAPSED_LIMIT && (
              <div className="sb-db-collapse-bar">
                <button
                  type="button"
                  className="sb-btn sb-btn--secondary sb-btn--sm"
                  onClick={() => setExpanded((prev) => !prev)}
                  data-testid="db-only-expand-toggle"
                >
                  {expanded
                    ? "Свернуть"
                    : `Показать все ${formatRecordsCountRu(filteredServers.length)}`}
                </button>
              </div>
            )}
        </div>
      )}
    </section>
  );
}
