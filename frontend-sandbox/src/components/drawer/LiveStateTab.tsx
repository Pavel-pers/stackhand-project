import { useState } from "react";
import type { HandleMatrixEntry, ServerSandboxConfig } from "../../api/types";
import { hasTagFamily } from "../../utils/sandbox";
import { DrawerAccordion } from "./DrawerAccordion";
import { DockerLiveSection } from "./live/DockerLiveSection";
import { HostLiveSection } from "./live/HostLiveSection";
import { ReadonlyHostFactsCard } from "./live/ReadonlyHostFactsCard";
import { SshLiveSection } from "./live/SshLiveSection";
import { UnsupportedLiveSection } from "./live/UnsupportedLiveSection";
import { WebLiveSection } from "./live/WebLiveSection";

export interface LiveStateTabProps {
  server: ServerSandboxConfig;
  matrixEntries: HandleMatrixEntry[];
  onChange: (updated: ServerSandboxConfig) => void;
}

type SectionKey = "host" | "web" | "docker" | "ssh" | "unsupported";

export function LiveStateTab({
  server,
  matrixEntries,
  onChange,
}: LiveStateTabProps) {
  const tags = server.passport.tags;
  const hostInPassport = hasTagFamily(tags, "host");
  const webInPassport = hasTagFamily(tags, "web");
  const dockerInPassport = hasTagFamily(tags, "docker");
  const unsupportedInPassport = hasTagFamily(tags, "unsupported");

  const [openSections, setOpenSections] = useState<Record<SectionKey, boolean>>({
    host: hostInPassport,
    web: webInPassport,
    docker: dockerInPassport,
    ssh: hostInPassport,
    unsupported: unsupportedInPassport,
  });

  const toggleSection = (key: SectionKey) => {
    setOpenSections((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const liveDisabledAll =
    server.host_kind !== "live_vps" || !server.capabilities.supports_live_ssh;
  const liveDisabledReason =
    server.capabilities.disabled_reasons.live_ssh ||
    "Для данного хоста недоступны живые SSH-мутации.";

  const readonlyHandles = matrixEntries.filter(
    (e) => e.mutability === "read_only_host_fact" || e.ui_section === "readonly",
  );
  const liveHandles = matrixEntries.filter((e) => e.ui_section === "live");

  const hostHandles = liveHandles.filter(
    (e) =>
      e.tag === "host" &&
      e.handle_name !== "host.ssh_access" &&
      e.handle_name !== "insp.os_packages",
  );
  const webHandles = liveHandles.filter((e) => e.tag === "web");
  const dockerHandles = liveHandles.filter((e) => e.tag === "docker");
  const sshHandles = liveHandles.filter(
    (e) =>
      e.handle_name === "host.ssh_access" ||
      e.handle_name === "insp.account_rights" ||
      e.handle_name === "insp.path_check",
  );
  const unsupportedHandles = liveHandles.filter(
    (e) => e.handle_name === "insp.os_packages",
  );

  const live = server.live_state;

  const updateLive = (
    updater: (
      curr: ServerSandboxConfig["live_state"],
    ) => ServerSandboxConfig["live_state"],
  ) => {
    onChange({
      ...server,
      live_state: updater(server.live_state),
    });
  };

  const updateHost = (patch: Partial<typeof live.host>) => {
    updateLive((curr) => ({ ...curr, host: { ...curr.host, ...patch } }));
  };

  const updateWeb = (patch: Partial<typeof live.web>) => {
    updateLive((curr) => ({ ...curr, web: { ...curr.web, ...patch } }));
  };

  const updateDocker = (patch: Partial<typeof live.docker>) => {
    updateLive((curr) => ({ ...curr, docker: { ...curr.docker, ...patch } }));
  };

  const updateSsh = (patch: Partial<typeof live.ssh_access>) => {
    updateLive((curr) => ({
      ...curr,
      ssh_access: { ...curr.ssh_access, ...patch },
    }));
  };

  const updateUnsupported = (patch: Partial<typeof live.unsupported>) => {
    updateLive((curr) => ({
      ...curr,
      unsupported: { ...curr.unsupported, ...patch },
    }));
  };

  const webDisabled = liveDisabledAll || !server.capabilities.supports_web;
  const dockerEngineDisabled =
    liveDisabledAll || !server.capabilities.supports_docker;
  const allowDockerMarkerOnly =
    !liveDisabledAll &&
    (server.capabilities.supports_docker || server.host_name === "web-01");
  const oneCDisabled = liveDisabledAll || !server.capabilities.supports_1c;

  return (
    <div className="sb-drawer-section" data-testid="live-state-tab">
      {liveDisabledAll && (
        <div
          className="sb-disabled-callout"
          role="note"
          data-testid="live-ssh-disabled-notice"
        >
          <strong>Live-мутации недоступны:</strong> {liveDisabledReason}
        </div>
      )}

      <ReadonlyHostFactsCard
        readonlyHandles={readonlyHandles}
        capabilities={server.capabilities}
      />

      <DrawerAccordion
        title="host · Ресурсы, службы, диски и журналы"
        open={openSections.host}
        inPassport={hostInPassport}
        testId="live-accordion-host"
        triggerTestId="live-accordion-trigger-host"
        onToggle={() => toggleSection("host")}
      >
        <HostLiveSection
          host={live.host}
          handles={hostHandles}
          disabled={liveDisabledAll}
          onChange={updateHost}
        />
      </DrawerAccordion>

      <DrawerAccordion
        title="web · Nginx/Apache, TLS и access-логи"
        open={openSections.web}
        inPassport={webInPassport}
        testId="live-accordion-web"
        triggerTestId="live-accordion-trigger-web"
        onToggle={() => toggleSection("web")}
      >
        <WebLiveSection
          web={live.web}
          capabilities={server.capabilities}
          handles={webHandles}
          disabled={webDisabled}
          onChange={updateWeb}
        />
      </DrawerAccordion>

      <DrawerAccordion
        title="docker · Контейнеры и маркер /var/lib/docker"
        open={openSections.docker}
        inPassport={dockerInPassport}
        testId="live-accordion-docker"
        triggerTestId="live-accordion-trigger-docker"
        onToggle={() => toggleSection("docker")}
      >
        <DockerLiveSection
          docker={live.docker}
          capabilities={server.capabilities}
          handles={dockerHandles}
          engineDisabled={dockerEngineDisabled}
          allowMarkerOnly={allowDockerMarkerOnly}
          onChange={updateDocker}
        />
      </DrawerAccordion>

      <DrawerAccordion
        title="SSH и права · sshd и ограничения evalbot"
        open={openSections.ssh}
        inPassport={hostInPassport}
        testId="live-accordion-ssh"
        triggerTestId="live-accordion-trigger-ssh"
        onToggle={() => toggleSection("ssh")}
      >
        <SshLiveSection
          ssh={live.ssh_access}
          handles={sshHandles}
          disabled={liveDisabledAll}
          onChange={updateSsh}
        />
      </DrawerAccordion>

      <DrawerAccordion
        title="unsupported:* · Артефакты БД, 1С и прочие маркеры"
        open={openSections.unsupported}
        inPassport={unsupportedInPassport}
        testId="live-accordion-unsupported"
        triggerTestId="live-accordion-trigger-unsupported"
        onToggle={() => toggleSection("unsupported")}
      >
        <UnsupportedLiveSection
          unsupported={live.unsupported}
          capabilities={server.capabilities}
          handles={unsupportedHandles}
          disabled={liveDisabledAll}
          oneCDisabled={oneCDisabled}
          onChange={updateUnsupported}
        />
      </DrawerAccordion>
    </div>
  );
}
