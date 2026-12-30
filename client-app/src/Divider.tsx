import { type KeyboardEvent, useLayoutEffect, useRef } from "react";
import { useStored } from "./stored";

// The least room, in pixels, for the chat and for the source. Same as in the CSS.
const MIN_CHAT = 340;
const MIN_SOURCE = 320;
const STEP = 32;
const HALF = 50;

/** The line between the chat and the source. Drag it, or use the arrow keys, to move it. */
export function Divider() {
  const [share, setShare] = useStored("chat-share", HALF); // the chat's part of the width, in %
  const line = useRef<HTMLDivElement>(null);

  // Set on the parent, so that dragging does not render the whole chat again.
  useLayoutEffect(() => {
    line.current!.parentElement!.style.setProperty("--chat", `${share}%`);
  }, [share]);

  function moveTo(x: number) {
    const desk = line.current!.parentElement!.getBoundingClientRect();
    const chat = Math.max(MIN_CHAT, Math.min(x - desk.left, desk.width - MIN_SOURCE));
    setShare((chat / desk.width) * 100);
  }

  function onKeyDown(event: KeyboardEvent) {
    const direction = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (!direction) return;
    event.preventDefault();
    const now = line.current!.getBoundingClientRect();
    moveTo(now.left + now.width / 2 + direction * STEP);
  }

  return (
    <div
      ref={line}
      className="divider"
      role="separator"
      aria-orientation="vertical"
      aria-label="Resize chat and source"
      aria-valuenow={Math.round(share)}
      tabIndex={0}
      title="Drag to resize. Double-click to reset"
      onPointerDown={(e) => e.button === 0 && e.currentTarget.setPointerCapture(e.pointerId)}
      onPointerMove={(e) => e.currentTarget.hasPointerCapture(e.pointerId) && moveTo(e.clientX)}
      onDoubleClick={() => setShare(HALF)}
      onKeyDown={onKeyDown}
    />
  );
}
