import { useEffect, useMemo, useRef, useState } from "react";
import { type Api, ApiError, type Citation, type Source } from "./api";
import { highlight, type Paragraph } from "./highlight";
import { Icon } from "./Icons";

type Props = {
  api: Api;
  citation: Citation;
  answer: string; // without the names of its sources
  focus: boolean; // the user opened it, so the keyboard should follow
  onClose: () => void;
};

/** The cited page, lines or sheet, next to the answer that used it. */
export function SourcePanel({ api, citation, answer, focus, onClose }: Props) {
  const [source, setSource] = useState<Source>();
  const [error, setError] = useState("");
  const close = useRef<HTMLButtonElement>(null);
  const page = useMemo(
    () => source?.lines && highlight(source.lines, answer),
    [source, answer],
  );
  const marked = page?.some((p) => p.sentences.some((s) => s.marked));

  useEffect(() => {
    const controller = new AbortController();
    api.source(citation, controller.signal).then(setSource, (problem) => {
      if (controller.signal.aborted) return;
      const gone = problem instanceof ApiError && problem.status === 404;
      setError(gone ? "This source is no longer available." : "The source could not be opened.");
    });
    return () => controller.abort();
    // The parent remounts this component to show another source.
  }, []);

  useEffect(() => {
    if (focus) close.current?.focus();
  }, [focus]);

  return (
    <aside
      className="source"
      aria-label="Source"
      onKeyDown={(e) => e.key === "Escape" && onClose()}
    >
      <header>
        <div>
          <h2>{source?.name ?? citation.label}</h2>
          {source && (
            <p className="quiet">
              {source.position}
              {marked && ". Highlighted: the closest match to the answer"}
            </p>
          )}
        </div>
        <button ref={close} className="round soft" aria-label="Close source" onClick={onClose}>
          <Icon name="close" />
        </button>
      </header>
      <div className="source-body" tabIndex={0} role="group" aria-label="Source content">
        {error && <p className="quiet" role="alert">{error}</p>}
        {!source && !error && <p className="quiet">Opening the source…</p>}
        {page && <Passage page={page} />}
        {source?.table && <Table table={source.table} />}
      </div>
    </aside>
  );
}

function Passage({ page }: { page: Paragraph[] }) {
  const first = useRef<HTMLElement>(null);
  const start = page.flatMap((p) => p.sentences).find((s) => s.marked);

  useEffect(() => {
    // Moves only this panel. scrollIntoView would also move the chat on small screens.
    const body = first.current?.closest(".source-body");
    if (!body) return;
    const down = first.current!.getBoundingClientRect().top - body.getBoundingClientRect().top;
    body.scrollTop += down - body.clientHeight / 3;
  }, [page]);

  return (
    <>
      {page.map((paragraph, i) => {
        const text = paragraph.sentences.map((s, j) =>
          s.marked ? (
            <mark key={j} ref={s === start ? first : undefined}>
              {s.text}
            </mark>
          ) : (
            s.text
          ),
        );
        return paragraph.heading ? <h3 key={i}>{text}</h3> : <p key={i}>{text}</p>;
      })}
    </>
  );
}

function legend({ rows, row_count, filter }: NonNullable<Source["table"]>): string {
  const count = row_count.toLocaleString();
  const cut = rows.length < row_count;
  if (filter) {
    const matching = `${count} of ${filter.all_rows.toLocaleString()} rows match`;
    return cut ? `${matching}. These are the first ${rows.length}.` : matching;
  }
  return cut
    ? `First ${rows.length} of ${count} rows. The answer could use them all.`
    : "The sheet this answer was calculated from";
}

function Table({ table }: { table: NonNullable<Source["table"]> }) {
  const { header, rows, filter } = table;
  const number = /^-?\d+(\.\d+)?$/;
  return (
    <>
      {filter && (
        <ul className="filters" aria-label="Filter">
          {filter.conditions.map((condition) => (
            <li key={condition} className="pill">{condition}</li>
          ))}
        </ul>
      )}
      <p className="legend quiet">{legend(table)}</p>
      <div className="sheet">
        <table>
          <thead>
            <tr>
              {header.map((name, i) => (
                <th key={i} className={number.test(rows[0]?.[i] ?? "") ? "number" : ""}>{name}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, i) => (
              <tr key={i}>
                {row.map((cell, j) => (
                  <td key={j} className={number.test(cell) ? "number" : ""}>{cell}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
