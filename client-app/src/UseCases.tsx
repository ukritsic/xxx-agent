// The Agents page, for admins. An agent is a use case: what it is for, with its tools and files.

import { type FormEvent, useRef, useState } from "react";
import type { FileInfo, UseCase, UseCaseInput } from "./api";
import { ACCEPTED } from "./Composer";
import { Icon } from "./Icons";
import { toolName } from "./tools";

const MAX_FILES = 20; // the API's limit

type Props = {
  useCases: UseCase[];
  tools: string[];
  files: FileInfo[];
  onUpload: (files: FileList) => Promise<FileInfo[]>;
  /** Rejects when the API refuses it, with the reason. */
  onSave: (input: UseCaseInput, id?: string) => Promise<void>;
  onChat: (useCase: UseCase) => void;
};

export function UseCasesPage(props: Props) {
  const { useCases, tools, files, onUpload, onSave, onChat } = props;
  const [editing, setEditing] = useState<UseCase | "new">();

  if (editing) {
    const before = editing === "new" ? undefined : editing;
    return (
      <UseCaseForm
        before={before}
        tools={tools}
        files={files}
        onUpload={onUpload}
        onCancel={() => setEditing(undefined)}
        onSave={async (input) => {
          await onSave(input, before?.id);
          setEditing(undefined);
        }}
      />
    );
  }
  return (
    <main className="page">
      <header>
        <h1>Agents</h1>
        <button className="primary" onClick={() => setEditing("new")}>
          Add agent
        </button>
      </header>
      <ul className="list">
        {useCases.map((useCase) => (
          <li key={useCase.id}>
            <Icon name="target" />
            <div>
              <span>{useCase.name}</span>
              <p className="quiet">
                {useCase.built_in && "Built in · "}
                {count(useCase.tools.length, "tool")} · {count(useCase.file_ids.length, "file")}
              </p>
            </div>
            <button className="pill" onClick={() => onChat(useCase)}>
              Start a chat
            </button>
            <button aria-label={`Edit ${useCase.name}`} onClick={() => setEditing(useCase)}>
              Edit
            </button>
          </li>
        ))}
      </ul>
    </main>
  );
}

type FormProps = {
  before?: UseCase;
  tools: string[];
  files: FileInfo[];
  onUpload: (files: FileList) => Promise<FileInfo[]>;
  onCancel: () => void;
  onSave: (input: UseCaseInput) => Promise<void>;
};

function UseCaseForm({ before, tools, files, onUpload, onCancel, onSave }: FormProps) {
  const [name, setName] = useState(before?.name ?? "");
  const [instructions, setInstructions] = useState(before?.instructions ?? "");
  const [toolsOn, setToolsOn] = useState(before?.tools ?? []);
  const [fileIds, setFileIds] = useState(before?.file_ids ?? []);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const upload = useRef<HTMLInputElement>(null);

  // A file can be deleted while the form is open, so only count the ones that are still there.
  const picked = files.filter((file) => fileIds.includes(file.id));
  const failed = picked.find((file) => file.status === "failed");
  const reading = picked.some((file) => file.status !== "ready");
  const complete = name.trim() !== "" && instructions.trim() !== "" && toolsOn.length > 0;

  let hint = "";
  if (failed) hint = `${failed.name}: ${failed.error ?? "could not be read"}`;
  else if (picked.length > MAX_FILES) hint = `Choose at most ${MAX_FILES} files`;
  else if (reading) hint = "Reading your file…";
  else if (!complete) hint = "Needs a name, instructions and at least one tool";

  async function save(event: FormEvent) {
    event.preventDefault();
    setError("");
    setSaving(true);
    try {
      await onSave({ name, instructions, tools: toolsOn, file_ids: picked.map((f) => f.id) });
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : "Something went wrong");
      setSaving(false);
    }
  }

  return (
    <main className="page">
      <form className="form" onSubmit={save}>
        <header>
          <h1>{before ? "Edit agent" : "New agent"}</h1>
        </header>
        {before?.built_in && (
          <p className="quiet">
            This agent is built in. Your changes apply to your company only.
            Others keep the original.
          </p>
        )}
        <label>
          Name
          <input
            autoFocus
            maxLength={80}
            placeholder="Contract review"
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </label>
        <label>
          Instructions
          <textarea
            rows={6}
            maxLength={10_000}
            placeholder="You review contracts for the legal team. Point out unusual clauses…"
            value={instructions}
            onChange={(e) => setInstructions(e.target.value)}
          />
        </label>
        <p className="quiet">
          Say what the agent is for. The rules for reading files and naming sources are added.
        </p>

        <fieldset>
          <legend>Tools</legend>
          <div className="options">
            {tools.map((tool) => (
              <label key={tool} className="row">
                <input
                  type="checkbox"
                  checked={toolsOn.includes(tool)}
                  onChange={() => setToolsOn(toggled(toolsOn, tool))}
                />
                <span>{toolName(tool.split(":").pop()!)}</span>
              </label>
            ))}
          </div>
        </fieldset>

        <fieldset>
          <legend>Files</legend>
          <p className="quiet">
            Every chat with this agent can read these. An upload is added to Files too.
          </p>
          <div className="options">
            {files.map((file) => (
              <label key={file.id} className="row" title={file.error ?? file.name}>
                <input
                  type="checkbox"
                  checked={fileIds.includes(file.id)}
                  disabled={file.status === "failed" && !fileIds.includes(file.id)}
                  onChange={() => setFileIds(toggled(fileIds, file.id))}
                />
                <span>{file.name}</span>
                {file.status !== "ready" && <span className="quiet">{file.status}</span>}
              </label>
            ))}
          </div>
          <button type="button" className="pill" onClick={() => upload.current!.click()}>
            <Icon name="plus" /> Upload a file
          </button>
          <input
            ref={upload}
            type="file"
            multiple
            hidden
            aria-label="Upload files"
            accept={ACCEPTED}
            onChange={async (e) => {
              const chosen = e.target.files;
              if (!chosen?.length) return;
              const added = await onUpload(chosen);
              setFileIds((ids) => [...ids, ...added.map((file) => file.id)]);
              if (upload.current) upload.current.value = "";
            }}
          />
        </fieldset>

        {error && <p className="error" role="alert">{error}</p>}
        <footer>
          <span className={failed ? "error" : "quiet"} role="status">
            {hint}
          </span>
          <button type="button" onClick={onCancel}>
            Cancel
          </button>
          <button className="primary" disabled={saving || hint !== ""}>
            Save
          </button>
        </footer>
      </form>
    </main>
  );
}

const count = (n: number, thing: string) => `${n} ${thing}${n === 1 ? "" : "s"}`;

const toggled = (all: string[], one: string) =>
  all.includes(one) ? all.filter((item) => item !== one) : [...all, one];
