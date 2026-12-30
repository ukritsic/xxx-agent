import { useEffect, useRef, useState } from "react";
import type { Api, Citation, RunEvent } from "./api";
import { Composer, type FileChoice, type UseCaseChoice } from "./Composer";
import { Divider } from "./Divider";
import { Icon } from "./Icons";
import { Markdown } from "./Markdown";
import { SourcePanel } from "./SourcePanel";
import { toolName } from "./tools";
import { answerOf, applyEvent, type Item, newTurn, type Turn, turnsFrom } from "./turn";

type Props = {
  api: Api;
  conversationId?: string;
  tools: string[]; // the ones of the use case that the user may use
  tenant: string;
  choice: FileChoice;
  useCase: UseCaseChoice;
  onStarted: (conversationId: string) => void;
  onFinished: () => void;
};

// Off until the user switches them on: answers come from the files.
const WEB_TOOLS = ["files:web_search", "files:web_fetch"];
// Below this width the source covers the chat, so it only opens when asked. Same as in the CSS.
const SIDE_BY_SIDE = "(min-width: 1101px)";

type Chosen = { turn: number; citation: Citation };

export function Chat(props: Props) {
  const { api, conversationId, tools, tenant, choice, useCase, onStarted, onFinished } = props;
  const [toolsOff, setToolsOff] = useState(WEB_TOOLS);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [question, setQuestion] = useState("");
  const [error, setError] = useState("");
  const abort = useRef<AbortController>(null);
  const end = useRef<HTMLDivElement>(null);
  // The source on show. Undefined follows the latest answer, null means the user closed it.
  const [chosen, setChosen] = useState<Chosen | null>();
  const opener = useRef<HTMLElement>(null);
  const shown = chosen === undefined ? latestSource(turns) : chosen;
  const current = turns[turns.length - 1];
  const busy = current !== undefined && current.state !== "done";

  const replaceLast = (change: (turn: Turn) => Turn) =>
    setTurns((all) => [...all.slice(0, -1), change(all[all.length - 1])]);

  async function consume(events: AsyncGenerator<RunEvent>) {
    for await (const event of events) {
      if (event.type === "run_started") onStarted(event.data.conversation_id);
      replaceLast((turn) => applyEvent(turn, event));
      if (event.type === "done") onFinished();
    }
  }

  function report(problem: unknown) {
    if (abort.current?.signal.aborted) return; // the user opened another chat
    setError(problem instanceof Error ? problem.message : "Something went wrong");
  }

  async function open(id: string, signal: AbortSignal) {
    const loaded = turnsFrom(await api.messages(id));
    if (signal.aborted) return;
    setTurns(loaded);
    const last = loaded[loaded.length - 1];
    if (last?.state === "running") await consume(api.follow(last.runId!, 0, signal));
  }

  useEffect(() => {
    const controller = new AbortController();
    abort.current = controller;
    if (conversationId) open(conversationId, controller.signal).catch(report);
    return () => controller.abort();
    // The parent remounts this component to open another chat.
  }, []);

  useEffect(() => {
    // Braces matter: newer browsers return a promise here, and React would call it as cleanup.
    end.current?.scrollIntoView({ block: "end" });
  }, [turns]);

  async function send() {
    const text = question.trim();
    setError("");
    setQuestion("");
    if (chosen) setChosen(undefined);
    setTurns((all) => [...all, newTurn(text)]);
    try {
      const chosen = tools.filter((tool) => !toolsOff.includes(tool));
      const signal = abort.current!.signal;
      const useCaseId = useCase.current?.id;
      await consume(api.ask(text, choice.picked, conversationId, useCaseId, chosen, signal));
    } catch (problem) {
      report(problem);
      // Refused before it started: give the question back.
      setTurns((all) => (all[all.length - 1]?.runId ? all : all.slice(0, -1)));
      setQuestion(text);
    }
  }

  async function decide(approvalId: string, approved: boolean) {
    setError("");
    try {
      await api.decide(current.runId!, approvalId, approved);
      const decided = current.items.map((item) =>
        item.kind === "approval" && item.id === approvalId
          ? { ...item, state: "decided" as const }
          : item,
      );
      const waiting = decided.some((item) => item.kind === "approval" && item.state === "pending");
      replaceLast((turn) => ({ ...turn, items: decided, state: waiting ? "waiting" : "running" }));
      if (!waiting) {
        await consume(api.follow(current.runId!, current.lastEvent, abort.current!.signal));
      }
    } catch (problem) {
      report(problem);
    }
  }

  const stoppable = busy && current.runId;
  return (
    <div className={shown ? "desk with-source" : "desk"}>
      <main className={turns.length || conversationId ? "chat" : "chat new"}>
        <div className="turns">
          {turns.map((turn, index) => (
            <section key={index}>
              <h2 className="question">{turn.question}</h2>
              <div aria-live="polite">
                {turn.items.map((item, i) => (
                  <TurnItem key={i} item={item} onDecide={decide} />
                ))}
              </div>
              {turn.state === "running" && <p className="working">Working…</p>}
              {turn.citations.length > 0 && (
                <ul className="sources" aria-label="Sources">
                  {turn.citations.map((citation) => (
                    <li key={citation.label}>
                      <SourceButton
                        citation={citation}
                        open={shown?.turn === index && shown.citation.label === citation.label}
                        onOpen={(button) => {
                          opener.current = button;
                          setChosen({ turn: index, citation });
                        }}
                      />
                    </li>
                  ))}
                </ul>
              )}
            </section>
          ))}
          <div ref={end} />
        </div>
        {turns.length === 0 && !conversationId && <h1>What do you want to know?</h1>}
        {error && <p className="error" role="alert">{error}</p>}
        <Composer
          tenant={tenant}
          choice={choice}
          useCase={useCase}
          isNewChat={!conversationId && turns.length === 0}
          tools={tools}
          toolsOff={toolsOff}
          onTool={(tool) =>
            setToolsOff((off) =>
              off.includes(tool) ? off.filter((name) => name !== tool) : [...off, tool],
            )
          }
          text={question}
          onText={setQuestion}
          busy={busy}
          onSend={send}
          onStop={stoppable ? () => api.cancel(current.runId!).then(resume, report) : undefined}
        />
      </main>
      {shown && <Divider />}
      {shown && (
        <SourcePanel
          key={`${shown.turn} ${shown.citation.label}`}
          api={api}
          citation={shown.citation}
          answer={answerOf(turns[shown.turn])}
          focus={Boolean(chosen)}
          onClose={() => {
            setChosen(null);
            opener.current?.focus();
          }}
        />
      )}
    </div>
  );

  /** A waiting run has no open stream, so read the final event after stopping it. */
  function resume() {
    if (current.state === "waiting") {
      consume(api.follow(current.runId!, current.lastEvent, abort.current!.signal)).catch(report);
    }
  }
}

/** While a new answer is being written, the source of the one before it stays. */
function latestSource(turns: Turn[]): Chosen | undefined {
  if (!window.matchMedia(SIDE_BY_SIDE).matches) return undefined;
  const turn = turns.findLastIndex((t) => t.state === "done");
  const files = turns[turn]?.citations.filter((c) => c.file_id) ?? [];
  // Rows picked out for the user come before a source that is only mentioned.
  const citation = files.find((c) => c.filters?.length) ?? files[0];
  return citation && { turn, citation };
}

type SourceProps = {
  citation: Citation;
  open: boolean;
  onOpen: (button: HTMLElement) => void;
};

function SourceButton({ citation, open, onOpen }: SourceProps) {
  const { label, file_id, location } = citation;
  if (file_id) {
    return (
      <button className="pill" aria-pressed={open} onClick={(e) => onOpen(e.currentTarget)}>
        <span>{label}</span> <Icon name="arrow" />
      </button>
    );
  }
  if (!/^https?:\/\//i.test(location)) return <span className="pill">{label}</span>;
  return (
    <a className="pill" href={location} target="_blank" rel="noopener noreferrer">
      <span>{label}</span> <Icon name="outside" />
    </a>
  );
}

type ItemProps = { item: Item; onDecide: (id: string, approved: boolean) => void };

function TurnItem({ item, onDecide }: ItemProps) {
  if (item.kind === "text") return <Markdown text={item.text} />;
  if (item.kind === "tool") {
    const state = { running: "running…", ok: "", error: "failed" }[item.state];
    const line = (
      <>
        {toolName(item.name)} {state}
      </>
    );
    if (!item.note) return <p className="tool">{line}</p>;
    return (
      <details className="tool">
        <summary>
          {line} <Icon name="chevron" />
        </summary>
        {item.note}
      </details>
    );
  }
  if (item.state === "decided") return null;
  return (
    <div className="approval">
      <strong>{toolName(item.tool)}: is this OK?</strong>
      {Object.entries(item.input).map(([name, value]) => (
        <p key={name}>
          <span>{name}</span> {typeof value === "string" ? value : JSON.stringify(value)}
        </p>
      ))}
      <button className="primary" onClick={() => onDecide(item.id, true)}>Approve</button>
      <button onClick={() => onDecide(item.id, false)}>
        Reject
      </button>
    </div>
  );
}
