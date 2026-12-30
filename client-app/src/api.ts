// Every call to agent-runtime. Also reads its event stream and reconnects when it drops.

export type FileInfo = {
  id: string;
  name: string;
  status: "queued" | "processing" | "ready" | "failed";
  error: string | null;
  /** False for a colleague's file. */
  mine: boolean;
  /** Your own files. For an admin, every file of the tenant. */
  can_delete: boolean;
};
export type Account = { tenant_id: string; role: string; tools: string[] };
export type Conversation = {
  id: string;
  title: string;
  use_case_id: string;
  created_at: string;
};
/** What an admin fills in. Every chat of the use case has these tools and files. */
export type UseCaseInput = {
  name: string;
  instructions: string;
  tools: string[];
  file_ids: string[];
};
export type UseCase = UseCaseInput & { id: string; built_in: boolean };
/** `location` is a place in the file, or the address of a web page, which has no `file_id`. */
export type Citation = {
  label: string;
  file_id: string;
  location: string;
  filters?: unknown[]; // which rows of a sheet to show. Only passed back to the API
};
/** The part of a file that a citation names: text, or the first rows of a table. */
export type Source = {
  name: string;
  position: string;
  lines?: string[];
  table?: {
    header: string[];
    rows: string[][];
    row_count: number; // with a filter, the rows that match it
    filter?: { conditions: string[]; all_rows: number };
  };
};
export type Message = {
  role: "user" | "assistant";
  content: string;
  citations: Citation[];
  run_id: string;
};
export type Report = { id: string; title: string; body: string; created_at: string };
export type RunEvent = { id: number; type: string; data: any };

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

export type Api = ReturnType<typeof createApi>;

/** `token` is a function because the access token is replaced every few minutes. */
export function createApi(token: () => string | undefined) {
  async function request(path: string, init: RequestInit = {}): Promise<Response> {
    const headers = new Headers(init.headers);
    headers.set("Authorization", `Bearer ${token() ?? ""}`);
    const response = await fetch(`/api${path}`, { ...init, headers });
    if (response.ok) return response;
    const body = await response.json().catch(() => null);
    const detail = typeof body?.detail === "string" ? body.detail : response.statusText;
    throw new ApiError(response.status, detail || `Error ${response.status}`);
  }

  const get = async <T>(path: string, signal?: AbortSignal): Promise<T> =>
    (await request(path, { signal })).json();
  const send = (method: string, path: string, body?: unknown, signal?: AbortSignal) =>
    request(path, {
      method,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body ?? {}),
      signal,
    });
  const post = (path: string, body?: unknown, signal?: AbortSignal) =>
    send("POST", path, body, signal);

  /** The run lives on the server, so a lost connection only means reading on from `last`. */
  async function* events(
    open: () => Promise<Response>,
    signal: AbortSignal,
    runId?: string,
    last = 0,
  ): AsyncGenerator<RunEvent> {
    let ended = false;
    for (let failures = 0; !ended; failures++) {
      if (failures) await new Promise((r) => setTimeout(r, Math.min(500 * 2 ** failures, 10_000)));
      try {
        for await (const event of readEvents(await open())) {
          failures = 0;
          last = event.id;
          if (event.type === "run_started") runId = event.data.run_id;
          ended = event.type === "done" || event.type === "approval_required";
          yield event;
        }
      } catch (error) {
        const refused = error instanceof ApiError && error.status < 500;
        if (signal.aborted || refused || !runId) throw error;
      }
      open = () => follow(runId!, last, signal);
    }
  }

  const follow = (runId: string, last: number, signal: AbortSignal) =>
    request(`/runs/${runId}/events`, { headers: { "Last-Event-ID": String(last) }, signal });

  return {
    me: () => get<Account>("/me"),
    files: () => get<FileInfo[]>("/files"),
    conversations: () => get<Conversation[]>("/conversations"),
    /** The built-in one is always first. */
    useCases: () => get<UseCase[]>("/use-cases"),
    saveUseCase: (input: UseCaseInput, id?: string) =>
      id ? send("PUT", `/use-cases/${id}`, input) : post("/use-cases", input),
    renameChat: (id: string, title: string) => send("PATCH", `/conversations/${id}`, { title }),
    deleteChat: (id: string) => request(`/conversations/${id}`, { method: "DELETE" }),
    messages: (id: string) => get<Message[]>(`/conversations/${id}/messages`),
    reports: () => get<Report[]>("/reports"),
    async upload(file: File): Promise<FileInfo> {
      const body = new FormData();
      body.append("file", file);
      return (await request("/files", { method: "POST", body })).json();
    },
    source: ({ file_id, location, filters = [] }: Citation, signal: AbortSignal) => {
      const place = new URLSearchParams({ location, filters: JSON.stringify(filters) });
      return get<Source>(`/files/${file_id}/source?${place}`, signal);
    },
    deleteFile: (id: string) => request(`/files/${id}`, { method: "DELETE" }),
    cancel: (runId: string) => post(`/runs/${runId}/cancel`),
    decide: (runId: string, approvalId: string, approved: boolean) =>
      post(`/runs/${runId}/approvals/${approvalId}`, { approved }),
    ask: (
      question: string,
      fileIds: string[],
      conversationId: string | undefined,
      useCaseId: string | undefined,
      tools: string[],
      signal: AbortSignal,
    ) => {
      const body = {
        question,
        file_ids: fileIds,
        conversation_id: conversationId,
        use_case_id: useCaseId,
        tools,
      };
      return events(() => post("/ask", body, signal), signal);
    },
    follow: (runId: string, last: number, signal: AbortSignal) =>
      events(() => follow(runId, last, signal), signal, runId, last),
  };
}

async function* readEvents(response: Response): AsyncGenerator<RunEvent> {
  const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += value;
    const frames = buffer.split("\n\n");
    buffer = frames.pop()!;
    for (const frame of frames) {
      const field = (name: string) =>
        frame.split("\n").find((line) => line.startsWith(`${name}: `))?.slice(name.length + 2);
      const type = field("event");
      if (type) yield { id: Number(field("id")), type, data: JSON.parse(field("data") ?? "null") };
    }
  }
}
