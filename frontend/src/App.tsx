import React, { useEffect, useRef } from "react";

import type { StackhandApiClient } from "./api/client";
import { AddServerFormView, ReplaceChatModal } from "./components/AddServerFormView";
import { ChatHistoryView } from "./components/ChatHistoryView";
import { ChatSessionView } from "./components/ChatSessionView";
import { NewChatView } from "./components/NewChatView";
import { ServerDetailView } from "./components/ServerDetailView";
import { DeleteServerModal, ServerListView } from "./components/ServerListView";
import { Sidebar } from "./components/Sidebar";
import { TopBar } from "./components/TopBar";
import { type AppView, StackhandProvider, useStackhand } from "./state/store";

function StackhandShell(): React.ReactElement {
  const {
    view,
    drawerOpen,
    deleteTarget,
    isDeletingServer,
    cancelDeleteServer,
    confirmDeleteServer,
    pendingAddReplace,
    isConfirmingAddReplace,
    cancelAddReplace,
    confirmAddReplace,
    toastMessage,
  } = useStackhand();

  const mainRef = useRef<HTMLElement | null>(null);
  const hasModal = deleteTarget !== null || pendingAddReplace !== null;

  useEffect(() => {
    const main = mainRef.current;
    if (!main) {
      return;
    }
    if (view.kind === "session" && !view.isArchiveView) {
      main.scrollTop = main.scrollHeight;
      const openCard = main.querySelector<HTMLElement>(".wk-card.is-open");
      if (openCard) {
        const top = openCard.getBoundingClientRect().top - main.getBoundingClientRect().top;
        if (top < 12) {
          main.scrollTop += Math.floor(top) - 12;
        }
      }
    } else {
      main.scrollTop = 0;
    }
  }, [view]);

  let content: React.ReactNode;
  switch (view.kind) {
    case "new-chat":
      content = <NewChatView />;
      break;
    case "chats":
      content = <ChatHistoryView />;
      break;
    case "session":
      content = (
        <ChatSessionView sessionId={view.sessionId} isArchiveView={view.isArchiveView} />
      );
      break;
    case "servers":
      content = <ServerListView />;
      break;
    case "server-detail":
      content = <ServerDetailView />;
      break;
    case "add-server":
      content = <AddServerFormView />;
      break;
  }

  return (
    <>
      <div className={`sh-screen sh-dir-A${drawerOpen ? " with-drawer" : ""}`}>
        <Sidebar inert={hasModal} />
        <div
          className="sh-flank"
          inert={hasModal}
        >
          <TopBar />
          <main ref={mainRef} className="main" id="view">
            {content}
          </main>
        </div>

        {deleteTarget && (
          <DeleteServerModal
            server={deleteTarget}
            deleting={isDeletingServer}
            onCancel={cancelDeleteServer}
            onConfirm={() => void confirmDeleteServer()}
          />
        )}

        {pendingAddReplace && (
          <ReplaceChatModal
            pending={pendingAddReplace}
            confirming={isConfirmingAddReplace}
            onCancel={cancelAddReplace}
            onConfirm={() => void confirmAddReplace()}
          />
        )}
      </div>

      <div id="toast" role="status" hidden={toastMessage === null}>
        {toastMessage ?? ""}
      </div>
    </>
  );
}

export interface AppProps {
  apiClient?: StackhandApiClient;
  initialView?: AppView;
}

export function App({ apiClient, initialView }: AppProps): React.ReactElement {
  return (
    <StackhandProvider
      {...(apiClient !== undefined ? { apiClient } : {})}
      {...(initialView !== undefined ? { initialView } : {})}
    >
      <StackhandShell />
    </StackhandProvider>
  );
}

export default App;
