// One question and everything the agent did for it, built up from run events.

import type { Citation, Message, RunEvent } from "./api";

export type Item =
  | { kind: "text"; step: number; text: string }
  | { kind: "tool"; name: string; state: "running" | "ok" | "error"; note: string }
  | {
      kind: "approval";
      id: string;
      tool: string;
      input: Record<string, unknown>;
      state: "pending" | "decided";
    };

export type Turn = {
  runId?: string;
  question: string;
  items: Item[];
  citations: Citation[];
  lastEvent: number;
  state: "running" | "waiting" | "done";
};

export const newTurn = (question: string, runId?: string): Turn => ({
  runId,
  question,
  items: [],
  citations: [],
  lastEvent: 0,
  state: "running",
});

/** A saved chat has only messages. A question with no answer yet is still running. */
export function turnsFrom(messages: Message[]): Turn[] {
  const turns: Turn[] = [];
  for (const message of messages) {
    if (message.role === "user") {
      turns.push(newTurn(message.content, message.run_id));
    } else {
      const turn = turns[turns.length - 1];
      turn.items = [{ kind: "text", step: 0, text: message.content }];
      turn.citations = message.citations;
      turn.state = "done";
    }
  }
  return turns;
}

/** What the agent wrote, without the names of its sources: those would match every page. */
export function answerOf(turn: Turn): string {
  const text = turn.items.map((item) => (item.kind === "text" ? item.text : "")).join("\n");
  return turn.citations.reduce((rest, { label }) => rest.replaceAll(label, " "), text);
}

export function applyEvent(turn: Turn, { id, type, data }: RunEvent): Turn {
  const next: Turn = { ...turn, items: [...turn.items], lastEvent: id };
  const { items } = next;
  const last = items[items.length - 1];
  switch (type) {
    case "run_started":
      next.runId = data.run_id;
      break;
    case "token":
      if (last?.kind === "text" && last.step === data.step) {
        items[items.length - 1] = { ...last, text: last.text + data.text };
      } else {
        items.push({ kind: "text", step: data.step, text: data.text });
      }
      break;
    case "step_reset": // the model call is being repeated, so its partial text is void
      next.items = items.filter((item) => item.kind !== "text" || item.step !== data.step);
      break;
    case "tool_started":
      items.push({ kind: "tool", name: data.tool, state: "running", note: "" });
      break;
    case "tool_finished": {
      if (last?.kind === "tool" && last.state === "running") items.pop();
      const note = data.ok ? data.sources.join("; ") : data.error_code;
      items.push({ kind: "tool", name: data.tool, state: data.ok ? "ok" : "error", note });
      break;
    }
    case "approval_required":
      items.push({
        kind: "approval",
        id: data.approval_id,
        tool: data.tool,
        input: data.input,
        state: "pending",
      });
      break;
    case "done":
      // The final answer is authoritative: it also explains why a run stopped early.
      if (last?.kind === "text") items.pop();
      items.push({ kind: "text", step: 0, text: data.answer });
      next.citations = data.citations;
      break;
  }
  if (type === "done") next.state = "done";
  else if (type === "approval_required") next.state = "waiting";
  else next.state = "running";
  if (next.state !== "waiting") {
    next.items = next.items.map((item) =>
      item.kind === "approval" ? { ...item, state: "decided" } : item,
    );
  }
  return next;
}
