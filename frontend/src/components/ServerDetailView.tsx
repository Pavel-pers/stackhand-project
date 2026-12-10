import React from "react";

import { useStackhand } from "../state/store";
import { Icon, iconForTag } from "./Icons";

export function ServerDetailView(): React.ReactElement {
  const { serverDetail, navigateTo, retryServerDetail } = useStackhand();

  if (serverDetail.status === "loading" || serverDetail.status === "idle") {
    return (
      <section className="sd-page sd-A">
        <button
          type="button"
          className="sd-back"
          onClick={() => navigateTo({ kind: "servers" })}
        >
          <Icon name="arrowleft" size={17} />
          К списку серверов
        </button>
        <div className="v5-empty" role="status" style={{ marginTop: 32 }}>
          Загрузка сведений о сервере…
        </div>
      </section>
    );
  }

  if (serverDetail.status === "not_found") {
    return (
      <section className="sd-missing sd-missing-A">
        <div className="sd-miss-sign">
          <Icon name="server" size={30} />
        </div>
        <h1>Сервера нет в списке</h1>
        <p>Возможно, запись удалили. Откройте актуальный список серверов.</p>
        <button
          type="button"
          className="sh-btn sh-primary"
          onClick={() => navigateTo({ kind: "servers" })}
        >
          <Icon name="arrowleft" size={17} />
          Вернуться к списку
        </button>
      </section>
    );
  }

  if (serverDetail.status === "error" || !serverDetail.data) {
    return (
      <section className="sd-page sd-A">
        <button
          type="button"
          className="sd-back"
          onClick={() => navigateTo({ kind: "servers" })}
        >
          <Icon name="arrowleft" size={17} />
          К списку серверов
        </button>
        <div className="v5-error-box" role="alert" style={{ marginTop: 32 }}>
          <Icon name="alert" size={24} />
          <p>{serverDetail.error ?? "Не удалось загрузить сведения о сервере."}</p>
          <button
            type="button"
            className="sh-btn sh-primary"
            onClick={() => void retryServerDetail()}
          >
            Повторить
          </button>
        </div>
      </section>
    );
  }

  const server = serverDetail.data;

  return (
    <section className="sd-page sd-A">
      <button
        type="button"
        className="sd-back"
        onClick={() => navigateTo({ kind: "servers" })}
      >
        <Icon name="arrowleft" size={17} />
        К списку серверов
      </button>

      <div className="sd-hero">
        <div className="sd-emblem">
          <Icon name="server" size={29} />
        </div>
        <div>
          <div className="sd-line">
            <h1 className="sd-name">{server.server_name}</h1>
            <span className="sd-ip">{server.ip}</span>
          </div>
          <p className="sd-desc">{server.short_desc}</p>
        </div>
      </div>

      <h2>Теги и описания</h2>
      <div className="sd-rows">
        {server.tags.map((tag) => {
          const isUnsupported = tag.startsWith("unsupported:");
          const description = server.tags_short_desc[tag] ?? "";
          return (
            <div key={tag} className={`sd-tagrow${isUnsupported ? " sd-off" : ""}`}>
              <div className="sd-mark">
                <span className="sd-symbol">
                  <Icon name={iconForTag(tag)} size={23} />
                </span>
                <span className="sd-tag">{tag}</span>
              </div>
              <div className="sd-words">
                <p className="sd-note">{description}</p>
                {isUnsupported && (
                  <span className="sd-unsupported">
                    <Icon name="info" size={14} />
                    Обнаружен, не обслуживается
                  </span>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
