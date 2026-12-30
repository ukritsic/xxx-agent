import { useEffect, useRef, useState } from "react";
import type { Api, Citation, RunEvent } from "./api";
import { Composer, type FileChoice } from "./Composer";
import { Icon } from "./Icons";
import { Markdown } from "./Markdown";
import { toolName } from "./tools";
import { applyEvent, type Item, newTurn, type Turn, turnsFrom } from "./turn";

type Props = {
  api: Api;
  conversationId?: string;
  tools: string[];
  tenant: string;
  choice: FileChoice;
  onStarted: (conversationId: string) => void;
  onFinished: () => void;
};

// Off until the user switches them on: answers come from the files.
const WEB_TOOLS = ["files:web_search", "files:web_fetch"];

export function Chat(props: Props) {
  const { api, conversationId, tools, tenant, choice, onStarted, onFinished } = props;
  const [toolsOff, setToolsOff] = useState(WEB_TOOLS);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [question, setQuestion] = useState("");
  const [error, setError] = useState("");
  const abort = useRef<AbortController>(null);
  const end = useRef<HTMLDivElement>(null);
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
    setTurns((all) => [...all, newTurn(text)]);
    try {
      const chosen = tools.filter((tool) => !toolsOff.includes(tool));
      const signal = abort.current!.signal;
      await consume(api.ask(text, choice.picked, conversationId, chosen, signal));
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
    <div className="desk">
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
                      <SourcePill citation={citation} />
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
    </div>
  );

  /** A waiting run has no open stream, so read the final event after stopping it. */
  function resume() {
    if (current.state === "waiting") {
      consume(api.follow(current.runId!, current.lastEvent, abort.current!.signal)).catch(report);
    }
  }
}

function SourcePill({ citation }: { citation: Citation }) {
  const { label, location } = citation;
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
