import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import type { Conversation } from "./api";
import { Icon } from "./Icons";
import { Menu } from "./Menu";
import { useStored } from "./stored";
import { toolName } from "./tools";

// Below this width the sidebar slides over the page. Same as in the CSS.
const SMALL = "(max-width: 720px)";

export type View = "chat" | "files" | "reports" | "use-cases";

type Props = {
  user: { name: string; tenant: string; isAdmin: boolean; tools: string[] };
  chats?: Conversation[]; // missing until they are loaded
  chatId?: string;
  view: View;
  onNew: () => void;
  onOpenChat: (id: string) => void;
  onRenameChat: (id: string, title: string) => void;
  onDeleteChat: (chat: Conversation) => void;
  onView: (view: View) => void;
  onSignOut: () => void;
};

/** The list of chats, with the other pages above it and the account below. */
export function Sidebar(props: Props) {
  const { user, chats, chatId, view, onNew, onOpenChat, onView, onSignOut } = props;
  // On a small screen it starts closed every time. On a larger one, the choice is remembered.
  const [open, setOpen] = useState(false);
  const [hidden, setHidden] = useStored("sidebar-hidden", false);
  const showButton = useRef<HTMLButtonElement>(null);
  const hideButton = useRef<HTMLButtonElement>(null);
  const [query, setQuery] = useState("");

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open]);

  function show(visible: boolean) {
    // At once, because the button to focus next is not on the page before that.
    flushSync(() =>
      window.matchMedia(SMALL).matches ? setOpen(visible) : setHidden(!visible),
    );
    (visible ? hideButton : showButton).current?.focus();
  }

  const go = (action: () => void) => () => {
    setOpen(false);
    action();
  };

  return (
    <>
      <header className={hidden ? "topbar rail" : "topbar"}>
        <button
          ref={showButton}
          aria-label="Show sidebar"
          title="Show sidebar"
          aria-expanded={open}
          onClick={() => show(true)}
        >
          <Icon name="sidebar" />
        </button>
      </header>
      {open && <div className="backdrop" onClick={() => setOpen(false)} />}
      <nav
        className={`sidebar${open ? " open" : ""}${hidden ? " hidden" : ""}`}
        aria-label="Main"
      >
        <div>
          <div className="top">
            <button className="row" onClick={go(onNew)}>
              <Icon name="plus" /> New chat
            </button>
            <button
              ref={hideButton}
              className="hide"
              aria-label="Hide sidebar"
              title="Hide sidebar"
              onClick={() => show(false)}
            >
              <Icon name="sidebar" />
            </button>
          </div>
          <label className="row">
            <Icon name="search" />
            <input
              type="search"
              aria-label="Search chats"
              placeholder="Search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </label>
          <button
            className="row"
            aria-current={view === "files" ? "page" : undefined}
            onClick={go(() => onView("files"))}
          >
            <Icon name="folder" /> Files
          </button>
          <button
            className="row"
            aria-current={view === "reports" ? "page" : undefined}
            onClick={go(() => onView("reports"))}
          >
            <Icon name="report" /> Reports
          </button>
          {user.isAdmin && (
            <button
              className="row"
              aria-current={view === "use-cases" ? "page" : undefined}
              onClick={go(() => onView("use-cases"))}
            >
              <Icon name="target" /> Use cases
            </button>
          )}
        </div>

        <History
          chats={chats}
          query={query}
          chatId={view === "chat" ? chatId : undefined}
          onOpen={(id) => go(() => onOpenChat(id))()}
          onRename={props.onRenameChat}
          onDelete={props.onDeleteChat}
        />

        <Menu className="account" label="Account" button={<span>{user.name}</span>}>
          <p className="quiet">
            {user.tenant}
            {user.isAdmin && " · admin"}
          </p>
          <p className="quiet group">Tools you can use</p>
          <ul>
            {user.tools.map((tool) => (
              <li key={tool}>
                <Icon name="check" /> {toolName(tool.split(":")[1])}
              </li>
            ))}
          </ul>
          <button className="row" onClick={onSignOut}>
            Sign out
          </button>
        </Menu>
      </nav>
    </>
  );
}

type HistoryProps = {
  chats?: Conversation[];
  query: string;
  chatId?: string;
  onOpen: (id: string) => void;
  onRename: (id: string, title: string) => void;
  onDelete: (chat: Conversation) => void;
};

function History({ chats, query, chatId, onOpen, onRename, onDelete }: HistoryProps) {
  const wanted = query.trim().toLowerCase();
  const groups = groupByDate((chats ?? []).filter((c) => c.title.toLowerCase().includes(wanted)));
  return (
    <div className="chats">
      {groups.map(([label, items]) => (
        <section key={label} aria-label={label}>
          <p className="quiet">{label}</p>
          {items.map((chat) => (
            <ChatRow
              key={chat.id}
              title={chat.title}
              current={chat.id === chatId}
              onOpen={() => onOpen(chat.id)}
              onRename={(title) => onRename(chat.id, title)}
              onDelete={() => onDelete(chat)}
            />
          ))}
        </section>
      ))}
      {chats && groups.length === 0 && (
        <p className="quiet">{wanted ? "No chat matches." : "No chats yet."}</p>
      )}
    </div>
  );
}

type ChatRowProps = {
  title: string;
  current: boolean;
  onOpen: () => void;
  onRename: (title: string) => void;
  onDelete: () => void;
};

function ChatRow({ title, current, onOpen, onRename, onDelete }: ChatRowProps) {
  const [renaming, setRenaming] = useState(false);

  if (renaming) {
    return (
      <input
        className="rename"
        aria-label="Chat name"
        autoFocus
        maxLength={80}
        defaultValue={title}
        onFocus={(e) => e.target.select()}
        onBlur={(e) => {
          setRenaming(false);
          const wanted = e.target.value.trim();
          if (wanted && wanted !== title) onRename(wanted);
        }}
        onKeyDown={(e) => {
          if (e.nativeEvent.isComposing) return;
          if (e.key === "Escape") {
            e.stopPropagation(); // on a small screen it would close the sidebar too
            e.currentTarget.value = title;
          }
          if (e.key === "Escape" || e.key === "Enter") e.currentTarget.blur();
        }}
      />
    );
  }
  return (
    <div className="item">
      <button
        className="row"
        title={title}
        aria-current={current ? "page" : undefined}
        onClick={onOpen}
      >
        <span>{title}</span>
      </button>
      <Menu label={`Options for ${title}`} floating button={<Icon name="dots" />}>
        {(close) => (
          <>
            <button className="row" onClick={() => setRenaming(true)}>
              <Icon name="pencil" /> Rename
            </button>
            <button
              className="row error"
              onClick={() => {
                close();
                onDelete();
              }}
            >
              <Icon name="trash" /> Delete
            </button>
          </>
        )}
      </Menu>
    </div>
  );
}

function groupByDate(chats: Conversation[]): [string, Conversation[]][] {
  const today = new Date().toDateString();
  const yesterday = new Date();
  yesterday.setDate(yesterday.getDate() - 1);
  const groups = new Map<string, Conversation[]>();
  for (const chat of chats) {
    const day = new Date(chat.created_at).toDateString();
    const label =
      day === today ? "Today" : day === yesterday.toDateString() ? "Yesterday" : "Earlier";
    groups.set(label, [...(groups.get(label) ?? []), chat]);
  }
  return [...groups];
}
