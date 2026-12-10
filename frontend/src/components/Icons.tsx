import React from "react";

const ICON_PATHS = {
  plus: "M5 12h14M12 5v14",
  right: "m9 6 6 6-6 6",
  arrowup: "M12 20V4m-7 7 7-7 7 7",
  arrowright: "M4 12h16m-7-7 7 7-7 7",
  arrowleft: "M20 12H4m7-7-7 7 7 7",
  check: "m5 12 4.5 4.5L19 7",
  checkcircle: "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M7.9 12l2.8 2.8 5.6-5.6",
  x: "M6 6l12 12M18 6 6 18",
  chat: "M21 11.5a8.8 8.8 0 0 1-9 8.5c-1.5 0-2.8-.3-4-.8L3 21l1.5-4.7A8.2 8.2 0 0 1 3 11.5C3 6.8 7 3 12 3s9 3.8 9 8.5Z",
  edit: "M12 4H6a3 3 0 0 0-3 3v11a3 3 0 0 0 3 3h11a3 3 0 0 0 3-3v-6M17 3a2.5 2.5 0 1 1 3.5 3.5L12 15l-4 1 1-4Z",
  server:
    "M5 3h14q2 0 2 2v3q0 2-2 2H5q-2 0-2-2V5q0-2 2-2ZM5 14h14q2 0 2 2v3q0 2-2 2H5q-2 0-2-2v-3q0-2 2-2ZM6.5 6.5h.7m-.7 11h.7",
  boxes:
    "m12 2 5 2.75v5.5L12 13l-5-2.75v-5.5L12 2Zm-5 3 5 2.8L17 5m-5 3v5M7 10.3l-5 2.8v5.5l5 2.8 5-2.8 5 2.8 5-2.8v-5.5l-5-2.8M2 13l5 2.8 5-2.8 5 2.8 5-2.8M7 16v5m5-8v5m5-2v5",
  globe: "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M2 12h20M12 2c-5 4-5 16 0 20 5-4 5-16 0-20Z",
  key: "M14 13a6 6 0 1 0-3-3l-8 8v3h4v-3h3v-2ZM17 7h.1",
  lock: "M6 10h12q2 0 2 2v7q0 2-2 2H6q-2 0-2-2v-7q0-2 2-2ZM7.5 10V7a4.5 4.5 0 1 1 9 0v3M12 14v3",
  info: "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 11v5m0-9v.25",
  alert: "M10.3 4a2 2 0 0 1 3.4 0l8 14a2 2 0 0 1-1.7 3H4a2 2 0 0 1-1.7-3ZM12 9v4m0 3.5v.15",
  grid: "M3 3h7v7H3Zm11 0h7v7h-7ZM3 14h7v7H3Zm11 0h7v7h-7Z",
  list: "M8 6h13M8 12h13M8 18h13M3 6h.3M3 12h.3M3 18h.3",
  trash:
    "M3 6h18M9 6V3h6v3M5 6l1 13q0 2 2 2h8q2 0 2-2l1-13m-9 4v7m4-7v7",
  thumbup:
    "M7 10v11H4q-2 0-2-2v-7q0-2 2-2Zm0 0c4-3 4-8 5-8 4 0 3 4 2 7h5q3 0 2.5 3L20 19q-.5 2-3 2H7",
  thumbdown:
    "M7 10v11H4q-2 0-2-2v-7q0-2 2-2Zm0 0c4-3 4-8 5-8 4 0 3 4 2 7h5q3 0 2.5 3L20 19q-.5 2-3 2H7",
  stop: "M6 5h12q1 0 1 1v12q0 1-1 1H6q-1 0-1-1V6q0-1 1-1Z",
  loader: "M21 12a9 9 0 1 1-9-9m4 .9.1.1m3 2 .1.1m1.6 2.4.1.1",
  user: "M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM4 21v-2q0-4 5-4h6q5 0 5 4v2",
  tag: "M3 3h9l9 9-9 9-9-9ZM7 7h.2",
  db: "M21 6a9 3.5 0 1 1-18 0 9 3.5 0 1 1 18 0Zm0 0v12a9 3.5 0 0 1-18 0V6m18 6a9 3.5 0 0 1-18 0",
  archive: "M3 4h18v5H3Zm2 5v11h14V9m-9 4h4",
  corner: "M20 5v7q0 3-3 3H4m5-5-5 5 5 5",
  checkshield: "M12 2 3.5 5v6q0 7 8.5 11 8.5-4 8.5-11V5L12 2ZM8 12l3 3 5-6",
  refresh: "M3 10a9 9 0 0 1 15-5l3 3m0-5v5h-5M21 14a9 9 0 0 1-15 5l-3-3m0 5v-5h5",
} as const;

export type IconName = keyof typeof ICON_PATHS;

export interface IconProps {
  name: IconName;
  size?: number;
  color?: string;
  strokeWidth?: number;
}

export function Icon({
  name,
  size = 18,
  color = "currentColor",
  strokeWidth = 1.8,
}: IconProps): React.ReactElement {
  const path = ICON_PATHS[name];
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke={color}
      strokeWidth={strokeWidth}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={path} transform={name === "thumbdown" ? "rotate(180 12 12)" : undefined} />
    </svg>
  );
}

export function StackhandLogo({ size = 24 }: { size?: number }): React.ReactElement {
  return (
    <svg width={size} height={size} viewBox="0 0 36 36" fill="none" aria-hidden="true">
      <path d="M2 10.5 18 2l16 8.5L18 19Z" fill="#215fd0" />
      <path d="M2 15.2 18 23l16-7.8v5L18 28 2 20.2Z" fill="#376fde" />
      <path d="M2 24 18 31.6 34 24v3.8L18 35 2 27.8Z" fill="#183959" />
      <path d="m12 10.6 6-3.1 6 3.1-6 3.2Z" fill="white" />
    </svg>
  );
}

/** Map a server tag name to its canonical mockup icon. */
export function iconForTag(tagName: string): IconName {
  if (tagName === "host") return "server";
  if (tagName === "web" || tagName.startsWith("web/")) return "globe";
  if (tagName === "docker") return "boxes";
  if (tagName === "unsupported:1c") return "grid";
  if (tagName === "unsupported:db") return "db";
  return "tag";
}
