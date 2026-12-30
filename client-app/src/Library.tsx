// The Files and Reports pages.

import { useRef } from "react";
import type { FileInfo, Report } from "./api";
import { ACCEPTED } from "./Composer";
import { Icon } from "./Icons";
import { Markdown } from "./Markdown";

type FilesProps = {
  files: FileInfo[];
  onUpload: (files: FileList) => void;
  onAsk: (file: FileInfo) => void;
  onDelete: (file: FileInfo) => void;
};

export function FilesPage({ files, onUpload, onAsk, onDelete }: FilesProps) {
  const upload = useRef<HTMLInputElement>(null);
  return (
    <main className="page">
      <header>
        <h1>Files</h1>
        <button className="primary" onClick={() => upload.current!.click()}>
          Upload
        </button>
        <input
          ref={upload}
          type="file"
          multiple
          hidden
          aria-label="Upload files"
          accept={ACCEPTED}
          onChange={(e) => {
            if (e.target.files?.length) onUpload(e.target.files);
            e.target.value = "";
          }}
        />
      </header>
      {files.length === 0 && (
        <p className="quiet">No files yet. Upload a PDF, text, Excel or CSV file.</p>
      )}
      <ul className="list">
        {files.map((file) => (
          <li key={file.id}>
            <Icon name="file" />
            <div>
              <span>{file.name}</span>
              {!file.mine && <p className="quiet">Shared by a colleague</p>}
              {file.error && <p className="error">{file.error}</p>}
            </div>
            {file.status === "ready" ? (
              <button className="pill" onClick={() => onAsk(file)}>
                Ask about it
              </button>
            ) : (
              <span className="quiet">{file.status}</span>
            )}
            {file.can_delete && (
              <button aria-label={`Delete ${file.name}`} onClick={() => onDelete(file)}>
                Delete
              </button>
            )}
          </li>
        ))}
      </ul>
    </main>
  );
}

export function ReportsPage({ reports }: { reports: Report[] }) {
  return (
    <main className="page">
      <header>
        <h1>Reports</h1>
      </header>
      {reports.length === 0 && (
        <p className="quiet">None yet. In a chat, ask the agent to save its answer.</p>
      )}
      {reports.map((report) => (
        <details key={report.id} className="report">
          <summary>
            {report.title}
            <span className="quiet">{new Date(report.created_at).toLocaleString()}</span>
          </summary>
          <Markdown text={report.body} />
        </details>
      ))}
    </main>
  );
}
