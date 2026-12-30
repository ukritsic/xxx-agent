import { type KeyboardEvent, useLayoutEffect, useRef } from "react";
import type { FileInfo } from "./api";
import { Icon } from "./Icons";
import { Menu } from "./Menu";
import { toolName } from "./tools";

export const ACCEPTED = ".pdf,.txt,.md,.xlsx,.csv";

export type FileChoice = {
  files: FileInfo[];
  picked: string[];
  onToggle: (id: string) => void;
  onUpload: (files: FileList) => void;
};

type Props = {
  tenant: string;
  choice: FileChoice;
  isNewChat: boolean;
  tools: string[];
  toolsOff: string[];
  onTool: (tool: string) => void;
  text: string;
  onText: (text: string) => void;
  busy: boolean;
  onSend: () => void;
  onStop?: () => void;
};

export function Composer(props: Props) {
  const { tenant, choice, isNewChat, tools, toolsOff, onTool } = props;
  const { text, onText, busy, onSend, onStop } = props;
  const box = useRef<HTMLTextAreaElement>(null);
  const upload = useRef<HTMLInputElement>(null);
  const picked = choice.files.filter((file) => choice.picked.includes(file.id));
  const failed = picked.find((file) => file.status === "failed");
  const reading = picked.some((file) => file.status !== "ready");
  const canSend = text.trim() !== "" && !busy && !reading;

  useLayoutEffect(() => {
    box.current!.style.height = "auto";
    box.current!.style.height = `${box.current!.scrollHeight}px`;
  }, [text]);

  function onKeyDown(event: KeyboardEvent) {
    // While a Thai or other input method is composing, Enter belongs to it.
    if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
    event.preventDefault();
    if (canSend) onSend();
  }

  const toolsOn = tools.filter((tool) => !toolsOff.includes(tool)).length;

  let hint = "";
  if (failed) hint = `${failed.name}: ${failed.error ?? "could not be read"}`;
  else if (reading) hint = "Reading your file…";
  else if (isNewChat && picked.length === 0) hint = "Answers come from your files. Add one with +";

  return (
    <div className="composer">
      <div className="box">
        <Menu label="Add files" className="add" button={<Icon name="plus" />}>
          <button className="row" onClick={() => upload.current!.click()}>
            <Icon name="plus" /> Upload a file
          </button>
          {choice.files.map((file) => (
            <label key={file.id} className="row" title={file.error ?? file.name}>
              <input
                type="checkbox"
                checked={choice.picked.includes(file.id)}
                disabled={file.status === "failed"}
                onChange={() => choice.onToggle(file.id)}
              />
              <span>{file.name}</span>
              {file.status !== "ready" && <span className="quiet">{file.status}</span>}
            </label>
          ))}
        </Menu>
        <input
          ref={upload}
          type="file"
          multiple
          hidden
          aria-label="Upload files"
          accept={ACCEPTED}
          onChange={(e) => {
            if (e.target.files?.length) choice.onUpload(e.target.files);
            e.target.value = "";
          }}
        />
        <textarea
          ref={box}
          rows={1}
          aria-label="Question"
          placeholder="Ask about your files"
          maxLength={10_000}
          value={text}
          onChange={(e) => onText(e.target.value)}
          onKeyDown={onKeyDown}
        />
        {onStop ? (
          <button className="round" aria-label="Stop" onClick={onStop}>
            <Icon name="stop" />
          </button>
        ) : (
          <button className="round" aria-label="Send" disabled={!canSend} onClick={onSend}>
            <Icon name="send" />
          </button>
        )}
      </div>
      <div className="context">
        {tools.length > 0 && (
          <Menu
            label={`Tools: ${toolsOn} of ${tools.length} on`}
            button={
              <>
                Tools {toolsOn}/{tools.length} <Icon name="chevron" />
              </>
            }
          >
            <p className="quiet">Tools for your next question</p>
            {tools.map((tool) => (
              <label key={tool} className="row">
                <input
                  type="checkbox"
                  checked={!toolsOff.includes(tool)}
                  onChange={() => onTool(tool)}
                />
                <span>{toolName(tool.split(":").pop()!)}</span>
              </label>
            ))}
          </Menu>
        )}
        {picked.map((file) => (
          <span key={file.id}>
            <Icon name="file" /> {file.name}
            <button aria-label={`Remove ${file.name}`} onClick={() => choice.onToggle(file.id)}>
              <Icon name="close" />
            </button>
          </span>
        ))}
        <span>
          <Icon name="company" /> {tenant}
        </span>
        <span className={failed ? "hint error" : "hint"} role="status">
          {hint}
        </span>
      </div>
    </div>
  );
}
