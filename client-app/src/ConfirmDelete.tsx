import { type ReactNode, useEffect, useRef } from "react";

type Props = {
  title: string;
  children: ReactNode; // what will be lost
  onCancel: () => void;
  onDelete: () => void;
};

/** Asks before something is deleted. Escape or a click outside cancels. */
export function ConfirmDelete({ title, children, onCancel, onDelete }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const button = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const element = dialog.current!;
    element.showModal();
    button.current!.focus();
    return () => element.close(); // gives the focus back
  }, []);

  return (
    <dialog
      ref={dialog}
      className="confirm"
      aria-labelledby="confirm-title"
      aria-describedby="confirm-text"
      onCancel={(e) => {
        e.preventDefault(); // the parent removes the dialog
        onCancel();
      }}
      onKeyDown={(e) => e.key === "Escape" && e.stopPropagation()} // keep the sidebar open
      onMouseDown={(e) => e.target === e.currentTarget && onCancel()}
    >
      <div>
        <h2 id="confirm-title">{title}</h2>
        <p id="confirm-text" className="quiet">{children}</p>
        <footer>
          <button onClick={onCancel}>Cancel</button>
          <button ref={button} className="danger" onClick={onDelete}>
            Delete
          </button>
        </footer>
      </div>
    </dialog>
  );
}
