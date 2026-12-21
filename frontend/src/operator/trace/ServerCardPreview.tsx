import React from "react";

import { extractCardFields } from "../traceHelpers";

export interface ServerCardPreviewProps {
  cardRaw: Record<string, unknown>;
  testId?: string;
  latestRevisionLabel?: string;
}

export function ServerCardPreview({
  cardRaw,
  testId,
  latestRevisionLabel,
}: ServerCardPreviewProps): React.ReactElement {
  const card = extractCardFields(cardRaw);
  return (
    <div className="op-server-card" data-testid={testId}>
      <div className="op-server-card-head">
        <strong className="op-server-card-name">{card.serverName}</strong>
        <div className="op-server-card-badges">
          {latestRevisionLabel ? (
            <span
              className="op-step-pill op-step-pill-ok op-nowrap"
              data-testid="digest-latest-revision-badge"
            >
              {latestRevisionLabel}
            </span>
          ) : (
            card.revision !== null && (
              <span className="op-step-pill op-step-pill-neutral op-nowrap">
                ревизия #{card.revision}
              </span>
            )
          )}
          {card.waitId && (
            <span className="op-event-id-tag op-mono" title={card.waitId}>
              wait: {card.waitId}
            </span>
          )}
        </div>
      </div>
      {card.shortDesc && <p className="op-server-card-desc">{card.shortDesc}</p>}
      {card.tags.length > 0 && (
        <div className="op-server-card-tags">
          {card.tags.map((tag) => (
            <span key={tag} className="op-tag-pill op-mono">
              {tag}
            </span>
          ))}
        </div>
      )}
      {card.tagsShortDesc.length > 0 && (
        <dl className="op-server-card-tag-descs">
          {card.tagsShortDesc.map(([tag, desc]) => (
            <div key={tag} className="op-server-card-tag-row">
              <dt className="op-mono">{tag}</dt>
              <dd>{desc}</dd>
            </div>
          ))}
        </dl>
      )}
      {card.consentText && <div className="op-server-card-consent">{card.consentText}</div>}
    </div>
  );
}
