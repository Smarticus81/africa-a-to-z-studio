import { useLayoutEffect, useRef, useState } from "react";
import { ArrowDown, ChevronUp, FileText, X, ChevronRight } from "lucide-react";

export type Message = { role: string; text: string; intent?: string };

export function unreadable(text: string) {
  return (
    text.startsWith("PK\u0003\u0004") ||
    text.includes("\u0000") ||
    /\uFFFD.{0,20}\uFFFD.{0,20}\uFFFD/s.test(text)
  );
}

export function filmName(text: string) {
  if (unreadable(text)) return "Unreadable import";
  const first = text
    .trim()
    .split("\n")[0]
    .replace(/^#+\s*/, "")
    .replace(/^(?:pilot script|script|title)\s*:\s*/i, "")
    .trim();
  if (!first) return "Untitled production";
  const title =
    first === first.toUpperCase() && /[A-Z]{4}/.test(first)
      ? first
          .toLowerCase()
          .replace(
            /(^|\s)([a-z])/g,
            (_, space, letter) => space + letter.toUpperCase(),
          )
          .replace(/\s(And|The|Of|In|To|A)(?=\s)/g, (word) =>
            word.toLowerCase(),
          )
      : first;
  return title.length > 76 ? title.slice(0, 75).trimEnd() + "…" : title;
}

function DocumentMessage({ text }: { text: string }) {
  const reader = useRef<HTMLDialogElement>(null);
  return (
    <>
      <button
        className="cz-document"
        onClick={() => reader.current?.showModal()}
        aria-label="Read saved script"
      >
        <FileText size={21} />
        <span>
          <strong>{filmName(text)}</strong>
          <small>
            Script · {text.trim().split(/\s+/).length.toLocaleString()} words
          </small>
        </span>
        <ChevronRight size={17} />
      </button>
      <dialog
        ref={reader}
        className="cz-dialog cz-reader"
        aria-label="Script at the time of this message"
      >
        <button
          className="cz-close"
          aria-label="Close script"
          onClick={() => reader.current?.close()}
        >
          <X size={20} />
        </button>
        <h2>Saved script</h2>
        <p>{text}</p>
      </dialog>
    </>
  );
}

function Body({ message, script }: { message: Message; script: boolean }) {
  const [expanded, setExpanded] = useState(false);
  const text = message.text.trim();
  if (unreadable(text))
    return (
      <p className="cz-missing">This earlier file couldn’t be read as text.</p>
    );
  if (script) return <DocumentMessage text={text} />;
  const short = text.split("\n").slice(0, 6).join("\n").slice(0, 380);
  const long = short.length < text.length;
  const shown = !long || expanded ? text : short.trimEnd() + "…";
  return (
    <div className="cz-bubble">
      <p>
        {message.role === "user"
          ? shown
          : shown
              .split(/(\*\*[^*\n]+\*\*)/g)
              .map((part, i) =>
                part.startsWith("**") &&
                part.endsWith("**") &&
                part.length > 4 ? (
                  <strong key={i}>{part.slice(2, -2)}</strong>
                ) : (
                  part
                ),
              )}
      </p>
      {long && (
        <button
          className="cz-expand"
          aria-expanded={expanded}
          onClick={() => setExpanded(!expanded)}
        >
          {expanded ? "Show less" : "Read more"}
        </button>
      )}
    </div>
  );
}

// Phrases previously inserted by buttons are still in older conversations.
const actions: Record<string, string> = {
  "Compare Scene 1 with Gemini Omni Flash and Veo 3.1.": "Compare Scene 1",
  "Generate an animated preview for my review.": "Generate a preview",
  "Test lip sync with the saved opening line only.": "Test the first line",
  "Use Nano Banana Pro for all artwork and Veo for action scenes. Generate a preview.":
    "Generate a preview with Nano Banana and Veo",
};

export function Conversation({
  messages,
  brief,
  pending,
  mark,
}: {
  messages: Message[];
  brief: string;
  pending: Message | null;
  mark: React.ReactNode;
}) {
  const [limit, setLimit] = useState(4);
  const [away, setAway] = useState(false);
  const scroll = useRef<HTMLDivElement>(null);
  const oldBottom = useRef<number | null>(null);
  const followLatest = useRef(true);
  const start = Math.max(0, messages.length - limit);
  function toBottom() {
    followLatest.current = true;
    const el = scroll.current;
    if (el)
      el.scrollTop =
        el.scrollHeight - el.clientHeight <= 28 ? 0 : el.scrollHeight;
    setAway(false);
  }
  useLayoutEffect(() => {
    const el = scroll.current;
    if (!el) return;
    if (oldBottom.current !== null) {
      el.scrollTop = el.scrollHeight - oldBottom.current;
      oldBottom.current = null;
    } else toBottom();
  }, [messages.length, limit, pending]);

  useLayoutEffect(() => {
    const el = scroll.current;
    if (!el) return;
    const resize = new ResizeObserver(() => {
      if (el.clientHeight && followLatest.current) toBottom();
    });
    resize.observe(el);
    return () => resize.disconnect();
  }, []);

  return (
    <div className="cz-thread">
      <div
        className="cz-scroll"
        ref={scroll}
        aria-label="Conversation"
        role="region"
        tabIndex={0}
        onScroll={(e) => {
          const el = e.currentTarget;
          if (!el.clientHeight) return;
          const distance = el.scrollHeight - el.clientHeight - el.scrollTop;
          followLatest.current =
            distance < 8 || el.scrollHeight - el.clientHeight <= 28;
          setAway(distance > 80);
        }}
      >
        <div className="cz-messages">
          {start > 0 && (
            <button
              className="cz-earlier"
              onClick={() => {
                const el = scroll.current;
                if (el) oldBottom.current = el.scrollHeight - el.scrollTop;
                setLimit((n) => n + 12);
              }}
            >
              <ChevronUp size={15} />
              Show earlier messages ({start})
            </button>
          )}
          <div
            role="log"
            aria-label="Producer messages"
            aria-relevant="additions"
          >
            {[...messages.slice(start), ...(pending ? [pending] : [])].map(
              (m, offset) => {
                const index = start + offset;
                const me = m.role === "user";
                const script =
                  me &&
                  (m.intent === "script" ||
                    index === 0 ||
                    m.text === brief ||
                    (!m.intent &&
                      /^(pilot script|script|title)\s*:/i.test(m.text)));
                const action =
                  me &&
                  !script &&
                  m.intent !== "chat" &&
                  Object.hasOwn(actions, m.text)
                    ? actions[m.text]
                    : undefined;
                return (
                  <article
                    key={index}
                    className={"cz-message " + (me ? "user" : "assistant")}
                  >
                    <div className="cz-speaker">
                      {me ? "You" : <>{mark}Studio producer</>}
                    </div>
                    <Body
                      message={action ? { ...m, text: action } : m}
                      script={script}
                    />
                  </article>
                );
              },
            )}
            {pending && (
              <div className="cz-thinking" role="status">
                {mark}Working on it…
              </div>
            )}
          </div>
        </div>
      </div>
      {away && (
        <button className="cz-latest" onClick={toBottom}>
          <ArrowDown size={14} />
          Latest messages
        </button>
      )}
    </div>
  );
}
