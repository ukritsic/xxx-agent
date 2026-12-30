import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useAuth } from "react-oidc-context";
import {
  type Account,
  type Conversation,
  createApi,
  type FileInfo,
  type Report,
  type UseCase,
  type UseCaseInput,
} from "./api";
import { Chat } from "./Chat";
import { ConfirmDelete } from "./ConfirmDelete";
import { FilesPage, ReportsPage } from "./Library";
import { Sidebar, type View } from "./Sidebar";
import { UseCasesPage } from "./UseCases";

const PENDING = ["queued", "processing"];

/** `useCaseId` is the choice for a new chat. Without one, it is the built-in use case. */
type OpenChat = { key: number; id?: string; useCaseId?: string };

/** What the user asked to delete, until they confirm or cancel. */
type Deleting = { chat: Conversation } | { file: FileInfo };

export function Workspace() {
  const auth = useAuth();
  const token = useRef<string>(undefined);
  token.current = auth.user?.access_token;
  const api = useMemo(() => createApi(() => token.current), []);

  const [account, setAccount] = useState<Account>();
  const [files, setFiles] = useState<FileInfo[]>([]);
  const [picked, setPicked] = useState<string[]>([]);
  const [chats, setChats] = useState<Conversation[]>();
  const [reports, setReports] = useState<Report[]>([]);
  const [useCases, setUseCases] = useState<UseCase[]>([]);
  const [chat, setChat] = useState<OpenChat>({ key: 0 });
  const [view, setView] = useState<View>("chat");
  const [deleting, setDeleting] = useState<Deleting>();
  const [error, setError] = useState("");

  const fail = (problem: unknown) =>
    setError(problem instanceof Error ? problem.message : "Something went wrong");
  const loadFiles = useCallback(() => api.files().then(setFiles).catch(fail), [api]);
  const loadChats = useCallback(() => api.conversations().then(setChats).catch(fail), [api]);
  const loadReports = useCallback(() => api.reports().then(setReports).catch(fail), [api]);
  const loadUseCases = useCallback(() => api.useCases().then(setUseCases).catch(fail), [api]);

  useEffect(() => {
    api.me().then(setAccount).catch(fail);
    loadFiles();
    loadChats();
    loadReports();
    loadUseCases();
  }, [loadFiles, loadChats, loadReports, loadUseCases]);

  useEffect(() => {
    if (!files.some((file) => PENDING.includes(file.status))) return;
    const timer = setTimeout(loadFiles, 700);
    return () => clearTimeout(timer);
  }, [files, loadFiles]);

  async function upload(chosen: FileList): Promise<FileInfo[]> {
    setError("");
    const added: FileInfo[] = [];
    for (const file of chosen) {
      const info = await api.upload(file).catch(fail);
      if (info) added.push(info);
    }
    setFiles((all) => [...added, ...all]);
    loadFiles();
    return added;
  }

  async function saveUseCase(input: UseCaseInput, id?: string) {
    await api.saveUseCase(input, id);
    // The first change to the built-in agent gives it a new ID, also in the chats that have it.
    await Promise.all([loadUseCases(), loadChats()]);
  }

  async function remove(file: FileInfo) {
    await api.deleteFile(file.id).catch(fail);
    setPicked((ids) => ids.filter((id) => id !== file.id));
    loadFiles();
  }

  async function renameChat(id: string, title: string) {
    setError("");
    if (!(await api.renameChat(id, title).catch(fail))) return;
    setChats((all) => all?.map((c) => (c.id === id ? { ...c, title } : c)));
  }

  async function deleteChat({ id }: Conversation) {
    setError("");
    if (!(await api.deleteChat(id).catch(fail))) return;
    setChats((all) => all?.filter((c) => c.id !== id));
    // It may be the chat on screen, or the one kept behind another page: start a new one.
    if (chat.id === id) setPicked([]);
    setChat((now) => (now.id === id ? { key: now.key + 1 } : now));
  }

  const show = (next: View) => {
    setView(next);
    setError("");
  };
  const openChat = (id?: string, files: string[] = [], useCaseId?: string) => {
    setPicked(files);
    setChat(({ key }) => ({ key: key + 1, id, useCaseId }));
    show("chat");
  };
  const toggle = (id: string) =>
    setPicked((ids) => (ids.includes(id) ? ids.filter((i) => i !== id) : [...ids, id]));

  // The token only says who this is. What they may do comes from the API.
  const profile = auth.user!.profile;
  const user = {
    name: profile.name ?? "User",
    tenant: account?.tenant_id ?? "",
    isAdmin: account?.role === "admin",
    tools: account?.tools ?? [],
  };
  const useCaseId = chats?.find((c) => c.id === chat.id)?.use_case_id ?? chat.useCaseId;
  const useCase = useCases.find((u) => u.id === useCaseId) ?? (chat.id ? undefined : useCases[0]);

  return (
    <div className="layout">
      <Sidebar
        user={user}
        chats={chats}
        chatId={chat.id}
        view={view}
        onNew={() => openChat()}
        onOpenChat={(id) => openChat(id)}
        onRenameChat={renameChat}
        onDeleteChat={(chat) => setDeleting({ chat })}
        onView={show}
        onSignOut={() => auth.signoutRedirect()}
      />
      <div className="main">
        {error && <p className="error" role="alert">{error}</p>}
        {/* Kept in the page while hidden, so an answer keeps streaming. */}
        <div className="view" hidden={view !== "chat"}>
          <Chat
            key={chat.key}
            api={api}
            conversationId={chat.id}
            tools={user.tools.filter((tool) => useCase?.tools.includes(tool))}
            tenant={user.tenant}
            choice={{
              files,
              picked,
              onToggle: toggle,
              onUpload: async (chosen) => {
                const added = await upload(chosen);
                setPicked((ids) => [...ids, ...added.map((file) => file.id)]);
              },
            }}
            useCase={{
              all: useCases,
              current: useCase,
              onChoose: (useCaseId) => setChat((now) => ({ ...now, useCaseId })),
            }}
            onStarted={(id) => {
              // Kept until the list of chats says it, so the page does not change in between.
              setChat(({ key }) => ({ key, id, useCaseId: useCase?.id }));
              loadChats();
              loadUseCases(); // an admin may have changed them since this page was opened
            }}
            onFinished={loadReports}
          />
        </div>
        {view === "files" && (
          <FilesPage
            files={files}
            onUpload={upload}
            onAsk={(file) => openChat(undefined, [file.id])}
            onDelete={(file) => setDeleting({ file })}
          />
        )}
        {view === "reports" && <ReportsPage reports={reports} />}
        {view === "use-cases" && user.isAdmin && (
          <UseCasesPage
            useCases={useCases}
            tools={user.tools}
            files={files}
            onUpload={upload}
            onSave={saveUseCase}
            onChat={(chosen) => openChat(undefined, [], chosen.id)}
          />
        )}
      </div>
      {deleting && (
        <ConfirmDelete
          title={"chat" in deleting ? "Delete chat?" : "Delete file?"}
          onCancel={() => setDeleting(undefined)}
          onDelete={() => {
            setDeleting(undefined);
            if ("chat" in deleting) deleteChat(deleting.chat);
            else remove(deleting.file);
          }}
        >
          {"chat" in deleting
            ? `“${deleting.chat.title}” and its messages will be deleted. Your files and saved reports are kept. This cannot be undone.`
            : `“${deleting.file.name}” will be deleted, and chats can no longer use it. This cannot be undone.`}
        </ConfirmDelete>
      )}
    </div>
  );
}
