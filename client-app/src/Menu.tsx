import { type CSSProperties, type ReactNode, useEffect, useRef, useState } from "react";

type Props = {
  label: string;
  button: ReactNode;
  className?: string;
  floating?: boolean; // for a button in a scrolling list, which would cut the panel off
  children: ReactNode | ((close: () => void) => ReactNode);
};

/** A button that opens a small panel. Escape or a click elsewhere closes it. */
export function Menu({ label, button, className = "", floating, children }: Props) {
  const [open, setOpen] = useState(false);
  const [place, setPlace] = useState<CSSProperties>();
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    const onClick = (event: MouseEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setOpen(false);
      trigger.current?.focus();
    };
    document.addEventListener("mousedown", onClick);
    document.addEventListener("keydown", onKey);
    // A floating panel does not move with its button, so close it instead.
    const onMove = () => setOpen(false);
    if (floating) {
      document.addEventListener("scroll", onMove, true);
      window.addEventListener("resize", onMove);
    }
    return () => {
      document.removeEventListener("mousedown", onClick);
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("scroll", onMove, true);
      window.removeEventListener("resize", onMove);
    };
  }, [open, floating]);

  function toggle() {
    if (floating) setPlace(nextTo(trigger.current!));
    setOpen(!open);
  }

  return (
    <div className={`menu ${className}`} ref={root}>
      <button
        ref={trigger}
        type="button"
        aria-label={label}
        aria-expanded={open}
        onClick={toggle}
      >
        {button}
      </button>
      {open && (
        <div className="panel" style={place}>
          {typeof children === "function" ? children(() => setOpen(false)) : children}
        </div>
      )}
    </div>
  );
}

/** Below the button, or above it near the bottom of the window. */
function nextTo(button: HTMLElement): CSSProperties {
  const { top, bottom, right } = button.getBoundingClientRect();
  const below = window.innerHeight - bottom > 120;
  return {
    position: "fixed",
    top: below ? bottom + 4 : "auto",
    bottom: below ? "auto" : window.innerHeight - top + 4,
    left: "auto",
    right: document.documentElement.clientWidth - right,
  };
}
