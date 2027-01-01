import { useEffect, useRef, useState } from "react";
import {
  ArrowUp,
  Paperclip,
  MessageCircle,
  FolderOpen,
  ArrowRight,
  AudioLines,
  ChevronDown,
  FileText,
  Film,
  Image as ImageIcon,
  Loader2,
  LockKeyhole,
  Menu,
  Mic,
  Plus,
  Settings2,
  Video,
  X,
} from "lucide-react";
import {
  Conversation,
  filmName,
  unreadable,
  type Message,
} from "./Conversation";
import { Review, running, type Run } from "./Review";
import "./chat.css";

type Voice = {
  id: string;
  name: string;
  verification: number;
  confirmed: boolean;
};
type FilmState = {
  id: string;
  opening: string | null;
  brief: string;
  voice: string;
  version: number;
  messages: Message[];
  runs: Run[];
};
type Catalog = {
  films: { id: string; title: string }[];
  voices: Voice[];
  missing: string[];
};
type Access = { signedIn: boolean; configured: boolean };

async function request<T>(
  path: string,
  method = "GET",
  body?: unknown,
): Promise<T> {
  const upload = body instanceof FormData;
  const response = await fetch("/api/" + path, {
    method,
    headers:
      body && !upload ? { "Content-Type": "application/json" } : undefined,
    body: upload ? body : body ? JSON.stringify(body) : undefined,
  });
  const result = await response.json();
  if (!response.ok)
    throw Error(
      typeof result.detail === "string"
        ? result.detail
        : "The request could not be completed.",
    );
  return result;
}
function Mark() {
  return (
    <span className="cz-mark" aria-hidden="true">
      <i />
      <i />
      <i />
    </span>
  );
}
export function ChatStudio() {
  const [access, setAccess] = useState<Access | null>(null);
  const [password, setPassword] = useState("");
  const [catalog, setCatalog] = useState<Catalog>({
    films: [],
    voices: [],
    missing: [],
  });
  const [film, setFilm] = useState<FilmState | null>(null);
  const [text, setText] = useState("");
  const [voice, setVoice] = useState("default");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [modal, setModal] = useState<
    "" | "voice" | "setup" | "script" | "compare" | "opening"
  >("");
  const [voiceName, setVoiceName] = useState("");
  const [sample, setSample] = useState<File | null>(null);
  const [portrait, setPortrait] = useState<File | null>(null);
  const recording = film?.runs.find((r) => r.recorded && r.voice === voice);
  const [consent, setConsent] = useState(false);
  const [accentConfirmed, setAccentConfirmed] = useState(false);
  const [selected, choose] = useState("");
  const [panel, setPanel] = useState<"chat" | "videos">("chat");
  const [pending, setPending] = useState<Message | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [previewSetup, setPreviewSetup] = useState(false);
  const navigation = useRef<HTMLDialogElement>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const drafts = useRef(new Map<string, string>());
  function resetView(id: string) {
    if (currentFilm.current) drafts.current.set(currentFilm.current, text);
    currentFilm.current = id || null;
    setText(drafts.current.get(id) || "");
    setError("");
    choose("");
    setPanel("chat");
    navigation.current?.close();
  }
  const [scriptEdit, setScriptEdit] = useState("");
  const input = useRef<HTMLTextAreaElement>(null);
  const file = useRef<HTMLInputElement>(null);
  const currentFilm = useRef<string | null>(null);
  function openFilm(value: FilmState) {
    resetView(value.id);
    setFilm(value);
    setVoice(value.voice);
    if (
      value.runs.some(
        (r) => running(r) || (r.state === "awaiting_approval" && r.current),
      )
    )
      setPanel("videos");
    localStorage.setItem("az.recent", value.id);
  }
  async function refresh() {
    const data = await request<Catalog>("films");
    setCatalog(data);
    return data;
  }
  async function boot() {
    const a = await request<Access>("access");
    setAccess(a);
    if (!a.signedIn) {
      setFilm(null);
      setText("");
      setScriptEdit("");
      setPortrait(null);
      setSample(null);
      setVoiceName("");
      setConsent(false);
      setAccentConfirmed(false);
      drafts.current.clear();
      currentFilm.current = null;
      return;
    }

    const data = await refresh();
    const last =
      data.films.find((f) => f.id === localStorage.getItem("az.recent")) ||
      data.films[0];
    if (last) openFilm(await request<FilmState>("films/" + last.id));
  }
  async function task(fn: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    boot()
      .catch((e) => setError(e.message))
      .finally(() => setLoaded(true));
  }, []);
  const active = film?.runs.some(running);
  const opening = film?.opening
    ? "/api/films/" + film.id + "/opening?v=" + film.opening
    : undefined;
  const hasFilm = !!film?.brief;
  const needsReview = film?.runs.some(
    (r) => r.state === "awaiting_approval" && r.current && r.voice === voice,
  );
  function editOpening() {
    setPortrait(null);
    setModal("opening");
  }
  useEffect(() => {
    const el = dialog.current;
    if (modal && el && !el.open) el.showModal();
    if (!modal) setPreviewSetup(false);
  }, [modal]);
  function action(
    run: Run,
    name: "pause" | "resume" | "approve" | "retry-sync",
  ) {
    if (!film) return;
    task(async () => {
      await request(
        "productions/" + run.id + "/" + name,
        "POST",
        name === "approve" ? { preview_sha256: run.preview_sha256 } : undefined,
      );
      setFilm(await request("films/" + film.id));
      choose(run.id);
      setPanel("videos");
    });
  }
  function generate() {
    if (catalog.missing.length === 1 && catalog.missing[0] === "Midjourney") {
      setPreviewSetup(true);
      setModal("setup");
    } else send("Generate an animated preview for my review.", "generate");
  }
  useEffect(() => {
    if (!active || !film || busy) return;
    const id = film.id;
    let live = true;
    const handle = setInterval(
      () =>
        request<FilmState>("films/" + id)
          .then((state) => {
            if (live && currentFilm.current === id) setFilm(state);
          })
          .catch((e) => {
            if (live) setError(e.message);
          }),
      3000,
    );
    return () => {
      live = false;
      clearInterval(handle);
    };
  }, [active, film?.id, busy]);
  async function send(
    message: string,
    intent: "chat" | "script" | "generate" | "compare" | "test-line" = "chat",
    art_source: "midjourney" | "fal" = "midjourney",
  ) {
    if (busy || !message.trim()) return;
    if (unreadable(message)) {
      setError(
        "Paste the text from your document or choose a .txt or .md file.",
      );
      return;
    }
    if (!modal && film?.brief)
      setPending({ role: "user", text: message, intent });
    await task(async () => {
      let selected = film;
      if (!selected) {
        selected = await request<FilmState>("films", "POST");
        currentFilm.current = selected.id;
        setFilm(selected);
        localStorage.setItem("az.recent", selected.id);
      }
      const next = await request<FilmState>(
        "films/" + selected.id + "/messages",
        "POST",
        {
          text: message,
          voice,
          intent,
          art_source,
          version: selected.version,
          recording: intent === "test-line" ? recording?.id : undefined,
        },
      );
      const started =
        next.runs[0]?.id !== selected.runs[0]?.id ||
        next.runs.some(
          (r) =>
            running(r) &&
            !selected.runs.some((old) => old.id === r.id && running(old)),
        );
      if (started) {
        choose("");
        setPanel("videos");
      } else if (intent === "chat" || intent === "script" || !active)
        setPanel("chat");
      setFilm(next);
      setPending(null);
      setVoice(next.voice);
      if (intent === "chat" || !selected.brief) setText("");
      setModal("");
      await refresh();
    });
    setPending(null);
  }
  function saveOpening(selected: FilmState, image: File | null) {
    return task(async () => {
      const data = new FormData();
      if (image) data.set("file", image);
      const updated = await request<FilmState>(
        "films/" + selected.id + "/opening?version=" + selected.version,
        image ? "POST" : "DELETE",
        image ? data : undefined,
      );
      setFilm(updated);
      setPortrait(null);
    });
  }
  const status = (
    <div className="cz-error" role="alert">
      {error}
      <button onClick={() => setError("")} aria-label="Dismiss">
        <X size={15} />
      </button>
    </div>
  );
  if (!loaded || !access || !access.signedIn)
    return (
      <main className="cz-gate">
        <div>
          <Mark />
          <h1>Africa A to Z Studio</h1>
          {!loaded || !access ? (
            <p>Opening the studio…</p>
          ) : access.configured ? (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                task(async () => {
                  await request("login", "POST", { password });
                  setPassword("");
                  await boot();
                });
              }}
            >
              <label>
                Studio password
                <input
                  type="password"
                  autoComplete="current-password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                />
              </label>
              <button className="cz-primary" disabled={busy}>
                Open studio <ArrowRight size={16} />
              </button>
            </form>
          ) : (
            <p>
              Set <code>STUDIO_PASSWORD</code> in the service’s Railway
              variables to open your private studio.
            </p>
          )}
          {error && status}
        </div>
      </main>
    );
  return (
    <div
      className={"chat-studio " + (hasFilm ? "cz-has-film" : "cz-start")}
      data-panel={panel}
    >
      <header className="cz-top">
        <div className="cz-top-left">
          <div className="cz-brand">
            <Mark />
            <span>Africa A to Z</span>
          </div>
          <button
            className="cz-projects"
            aria-label="Open navigation"
            title="Your productions"
            onClick={() => navigation.current?.showModal()}
          >
            <Menu className="cz-mobile" size={21} />
            <FolderOpen className="cz-wide" size={17} />
            <span>Productions</span>
            <ChevronDown className="cz-wide" size={14} />
          </button>
        </div>
        {hasFilm && (
          <h1 title={filmName(film!.brief)}>{filmName(film!.brief)}</h1>
        )}
        <button
          className="cz-connection"
          onClick={() => setModal("setup")}
          aria-label="Studio connections"
          title="Studio connections"
        >
          <Settings2 size={19} />
          <span>Settings</span>
        </button>
      </header>
      <dialog
        className="cz-sidebar"
        ref={navigation}
        aria-label="Productions"
        onClick={(e) => {
          if (e.clientX > e.currentTarget.getBoundingClientRect().right)
            navigation.current?.close();
        }}
      >
        <div className="cz-drawer">
          <div className="cz-brand">
            <Mark />
            Africa A to Z
            <button
              onClick={() => navigation.current?.close()}
              aria-label="Close navigation"
            >
              <X size={20} />
            </button>
          </div>
          <button
            className="cz-new"
            disabled={busy}
            onClick={() => {
              resetView("");
              setFilm(null);
              setVoice("default");
              localStorage.removeItem("az.recent");
              input.current?.focus();
            }}
          >
            <Plus size={17} />
            New production
          </button>
          <p className="cz-eyebrow">Your productions</p>
          <nav>
            {catalog.films.length ? (
              catalog.films.map((f) => (
                <button
                  key={f.id}
                  aria-current={f.id === film?.id}
                  disabled={busy}
                  onClick={() =>
                    task(async () => openFilm(await request("films/" + f.id)))
                  }
                >
                  <Film size={16} />
                  <span>{filmName(f.title)}</span>
                </button>
              ))
            ) : (
              <p>Your saved scripts appear here.</p>
            )}
          </nav>
          <div className="cz-navfoot">
            <button
              onClick={() => {
                navigation.current?.close();
                setModal("setup");
              }}
            >
              <Settings2 size={17} />
              Studio connections
            </button>
            {access.configured && (
              <button
                disabled={busy}
                onClick={() =>
                  task(async () => {
                    await request("logout", "POST");
                    navigation.current?.close();
                    await boot();
                  })
                }
              >
                <LockKeyhole size={16} />
                Lock studio
              </button>
            )}
          </div>
        </div>
      </dialog>
      {hasFilm && (
        <div className="cz-switch" role="group" aria-label="Studio view">
          <button
            aria-pressed={panel === "chat"}
            onClick={() => setPanel("chat")}
          >
            <MessageCircle size={16} />
            Chat
          </button>
          <button
            aria-pressed={panel === "videos"}
            onClick={() => setPanel("videos")}
          >
            <Film size={16} />
            {film?.runs.length ? "Videos" : "Make preview"}
            {active ? (
              <Loader2 size={14} className="cz-spin" />
            ) : needsReview ? (
              <small>Review</small>
            ) : null}
          </button>
        </div>
      )}
      {error && !modal && status}
      <main className="cz-work">
        <section className="cz-chat" aria-label="Producer chat">
          {film?.brief ? (
            <>
              <div className="cz-panelhead">
                <h2>
                  <MessageCircle size={18} />
                  Producer chat
                </h2>
                <div className="cz-shortcuts">
                  <button
                    onClick={() => {
                      setScriptEdit(film.brief);
                      setModal("script");
                    }}
                    disabled={busy}
                  >
                    <FileText size={16} />
                    Edit script
                  </button>
                  <button disabled={busy || active} onClick={editOpening}>
                    {opening ? (
                      <img src={opening} className="cz-face" alt="" />
                    ) : (
                      <ImageIcon size={16} />
                    )}
                    Opening frame
                  </button>
                </div>
              </div>
              <Conversation
                key={film.id}
                messages={film.messages}
                brief={film.brief}
                mark={<Mark />}
                pending={pending}
              />
            </>
          ) : (
            <div className="cz-welcome">
              <div className="cz-filmstrip" aria-hidden="true">
                <b />
                <b />
                <b />
                <b />
              </div>
              <h1>
                What’s your <em>story?</em>
              </h1>
              <p>
                Paste a script or upload a text file. Choose an African narrator
                and review a 15–30 second preview before approving the full
                episode.
              </p>
            </div>
          )}
          <div className="cz-inputarea">
            <form
              className="cz-composer"
              onSubmit={(e) => {
                e.preventDefault();
                send(text);
              }}
            >
              <textarea
                aria-label="Message the producer"
                ref={input}
                value={text}
                maxLength={40000}
                placeholder={
                  hasFilm ? "Message your producer…" : "Paste your script here…"
                }
                readOnly={!!pending}
                onChange={(e) => setText(e.target.value)}
                onKeyDown={(e) => {
                  if (
                    e.key === "Enter" &&
                    !e.nativeEvent.isComposing &&
                    (e.metaKey ||
                      e.ctrlKey ||
                      (hasFilm && !e.shiftKey && !e.altKey))
                  ) {
                    e.preventDefault();
                    if (!busy) send(text);
                  }
                }}
              />
              <div className="cz-tools">
                <button
                  type="button"
                  aria-label="Import a script"
                  disabled={busy}
                  title="Import a text script"
                  onClick={() => file.current?.click()}
                >
                  <Paperclip size={17} />
                  {!hasFilm && <span>Upload script</span>}
                </button>
                <input
                  hidden
                  ref={file}
                  type="file"
                  accept=".txt,.md,text/plain"
                  onChange={(e) => {
                    const selected = e.target.files?.[0];
                    if (selected)
                      task(async () => {
                        if (selected.size > 160000)
                          throw Error("Please choose a shorter text file.");
                        const value = await selected.text();
                        if (unreadable(value))
                          throw Error(
                            "Paste the text of your script or upload a .txt or .md file.",
                          );
                        if (value.length > 40000)
                          throw Error("Use a script under 40,000 characters.");
                        setScriptEdit(value);
                        setModal("script");
                      });
                    e.target.value = "";
                  }}
                />
                <label className="cz-select">
                  <AudioLines size={16} />
                  <select
                    aria-label="Narrator voice"
                    value={voice}
                    disabled={busy}
                    onChange={(e) =>
                      e.target.value === "add"
                        ? setModal("voice")
                        : setVoice(e.target.value)
                    }
                  >
                    {catalog.voices
                      .filter((v) => v.confirmed && !v.verification)
                      .map((v) => (
                        <option key={v.id} value={v.id}>
                          {v.name}
                        </option>
                      ))}
                    <option value="add">＋ Add a voice clone…</option>
                  </select>
                  <ChevronDown size={14} />
                </label>
                <button
                  className="cz-send"
                  aria-label="Send message"
                  disabled={busy || !text.trim()}
                  title={
                    hasFilm
                      ? "Send · Shift + Enter for a new line"
                      : "Save script"
                  }
                >
                  {busy ? (
                    <Loader2 size={18} className="cz-spin" />
                  ) : hasFilm ? (
                    <ArrowUp size={18} />
                  ) : (
                    <>
                      <span>Save script</span>
                      <ArrowRight size={18} />
                    </>
                  )}
                </button>
              </div>
            </form>
            {hasFilm && (
              <span className="cz-hint">
                Enter to send · Shift + Enter for a new line
              </span>
            )}
          </div>
        </section>
        {film?.brief && (
          <Review
            key={film.id}
            runs={film.runs}
            selected={selected}
            choose={choose}
            voice={voice}
            narrator={(id) =>
              catalog.voices.find((v) => v.id === id)?.name ||
              "Earlier narrator"
            }
            busy={busy}
            control={action}
            opening={opening}
            editOpening={editOpening}
            compare={() => setModal("compare")}
            preview={generate}
          />
        )}
      </main>
      {modal && (
        <dialog
          ref={dialog}
          onCancel={() => setModal("")}
          className="cz-dialog"
          role="dialog"
          aria-modal="true"
          aria-label={
            modal === "voice"
              ? "Add your voice"
              : modal === "opening"
                ? "Opening frame"
                : modal === "compare"
                  ? "Compare Scene 1"
                  : modal === "script"
                    ? "Edit script"
                    : "Studio connections"
          }
        >
          <button
            className="cz-close"
            aria-label="Close"
            onClick={() => setModal("")}
          >
            <X size={20} />
          </button>
          {modal === "setup" && previewSetup ? (
            <>
              <h2>Generate a preview</h2>
              <p>
                Midjourney isn’t connected. Use Nano Banana Pro for artwork and
                Veo for action shots with your existing fal credits.
              </p>
              <p>The studio stops after the 15–30 second preview.</p>
              <button
                className="cz-primary"
                disabled={busy || active}
                onClick={() =>
                  send(
                    "Use Nano Banana Pro for all artwork and Veo for action scenes. Generate a preview.",
                    "generate",
                    "fal",
                  )
                }
              >
                Generate with Nano Banana + Veo
              </button>
              <button
                className="cz-light"
                onClick={() => setPreviewSetup(false)}
              >
                Studio connections
              </button>
            </>
          ) : modal === "setup" ? (
            <>
              <Settings2 />
              <h2>Studio connections</h2>
              <p>
                Add your provider keys in Railway’s studio service variables.
                Railway restarts the service when you apply the changes.
              </p>
              {[
                ["story editor", "OPENAI_API_KEY"],
                ["voice studio", "ELEVENLABS_API_KEY"],
                ["video renderer", "FAL_KEY"],
                ["Midjourney", "MIDJOURNEY_MCP_URL"],
              ].map(([service, key]) => (
                <div className="cz-provider" key={key}>
                  <span>
                    {service}
                    <code>{key}</code>
                  </span>
                  <small>
                    {catalog.missing.includes(service)
                      ? "Setup needed"
                      : "Configured"}
                  </small>
                </div>
              ))}
              <p>
                Use your trusted Midjourney MCP server’s HTTPS address. If it
                requires a bearer token, add <code>MIDJOURNEY_MCP_TOKEN</code>{" "}
                in Railway.
              </p>
            </>
          ) : modal === "opening" && film ? (
            <>
              <h2>Opening frame</h2>
              <p>
                Choose a vertical image with one clear face and visible lips.
                New previews and comparisons start here and reuse the
                character’s design across shots.
              </p>
              {film.opening && (
                <img
                  className="cz-portrait"
                  src={"/api/films/" + film.id + "/opening?v=" + film.opening}
                  alt="Saved opening frame"
                />
              )}
              {film.opening && recording && !portrait && (
                <>
                  <p>
                    Try the first line from your last comparison with{" "}
                    {catalog.voices.find((v) => v.id === voice)?.name}. Sync 3
                    uses up to 8 seconds of fal credits, about $1. No other
                    scenes will render.
                  </p>
                  <button
                    className="cz-primary"
                    disabled={busy || active}
                    onClick={() =>
                      send(
                        "Test lip sync with the saved opening line only.",
                        "test-line",
                      )
                    }
                  >
                    <AudioLines size={16} /> Test first line
                  </button>
                </>
              )}
              {film.opening && !recording && (
                <p>
                  To test one line, select the narrator from a completed Scene 1
                  comparison for this script.
                </p>
              )}
              <label>
                {film.opening ? "Replace image" : "Choose image"} · 9:16, up to
                12 MB
                <input
                  key={film.opening || "new"}
                  type="file"
                  accept="image/jpeg,image/png,image/webp"
                  onChange={(e) => setPortrait(e.target.files?.[0] || null)}
                />
              </label>
              <p>
                Saving a new frame is free. You’ll need a matching preview
                before you can approve an episode.
              </p>
              {portrait && (
                <button
                  className="cz-primary"
                  disabled={busy || active}
                  onClick={() => saveOpening(film, portrait)}
                >
                  Save opening frame
                </button>
              )}
              {film.opening && !portrait && (
                <button
                  className="cz-light"
                  disabled={busy || active}
                  onClick={() => saveOpening(film, null)}
                >
                  Remove saved frame
                </button>
              )}
            </>
          ) : modal === "compare" ? (
            <>
              <Video />
              <h2>Compare Scene 1</h2>
              <p>
                Watch the first scene in Gemini Omni Flash 1.2 and Veo 3.1. Both
                start from the same three checked images. Sync 3 matches each
                mouth to the same recorded voice.
              </p>
              <p>
                This uses credits for artwork, voice, visual checks and six
                8-second clips, plus about 40 seconds of lip sync. The
                comparison ends after Scene 1. Your preview and approval stay
                unchanged.
              </p>
              <button
                className="cz-primary"
                disabled={busy || active}
                onClick={() =>
                  send(
                    "Compare Scene 1 with Gemini Omni Flash and Veo 3.1.",
                    "compare",
                    "fal",
                  )
                }
              >
                Generate both versions
              </button>
            </>
          ) : modal === "script" ? (
            <>
              <FileText />
              <h2>Your script</h2>
              <textarea
                aria-label="Edit script text"
                value={scriptEdit}
                onChange={(e) => setScriptEdit(e.target.value)}
                maxLength={40000}
              />
              <button
                className="cz-primary"
                disabled={busy || !scriptEdit.trim()}
                onClick={() => send(scriptEdit, "script")}
              >
                Save script
              </button>
            </>
          ) : (
            <>
              <Mic />
              <h2>Add your voice</h2>
              <p>
                Upload 1–3 minutes of clean speech from one speaker with a
                distinct African accent. ElevenLabs uses this sample to create
                the narrator.
              </p>
              <label>
                Voice name
                <input
                  value={voiceName}
                  maxLength={70}
                  onChange={(e) => setVoiceName(e.target.value)}
                  placeholder="My narrator"
                />
              </label>
              <label>
                Voice sample
                <input
                  type="file"
                  accept="audio/*,.m4a,.webm"
                  onChange={(e) => {
                    setSample(e.target.files?.[0] || null);
                    setConsent(false);
                    setAccentConfirmed(false);
                  }}
                />
              </label>
              <label className="cz-check">
                <input
                  type="checkbox"
                  checked={consent}
                  onChange={(e) => setConsent(e.target.checked)}
                />
                I have the speaker’s explicit permission to clone this voice
                with ElevenLabs and use it in these videos.
              </label>
              <label className="cz-check">
                <input
                  type="checkbox"
                  checked={accentConfirmed}
                  onChange={(e) => setAccentConfirmed(e.target.checked)}
                />
                I confirm this speaker has a distinct, natural African accent.
              </label>
              <button
                className="cz-primary"
                disabled={
                  busy ||
                  !sample ||
                  !consent ||
                  !accentConfirmed ||
                  !voiceName.trim()
                }
                onClick={() =>
                  task(async () => {
                    const form = new FormData();
                    form.set("name", voiceName);
                    form.set("consent", "true");
                    form.set("african_accent", "true");
                    form.set("file", sample!);
                    const v = await request<Voice>(
                      "voices/enroll",
                      "POST",
                      form,
                    );
                    await refresh();
                    setSample(null);
                    setConsent(false);
                    setAccentConfirmed(false);
                    if (v.verification)
                      throw Error(
                        "ElevenLabs requires speaker verification. Complete it there, then check below.",
                      );
                    setVoice(v.id);
                    setModal("");
                  })
                }
              >
                Create narrator
              </button>
              {catalog.voices
                .filter((v) => !v.confirmed)
                .map((v) => (
                  <button
                    className="cz-light"
                    disabled={busy}
                    key={v.id}
                    onClick={() =>
                      task(async () => {
                        await request(
                          "voices/" + v.id + "/confirm-accent",
                          "POST",
                          { african_accent: true },
                        );
                        await refresh();
                        if (!v.verification) {
                          setVoice(v.id);
                          setModal("");
                        }
                      })
                    }
                  >
                    I confirm {v.name} has a distinct African accent
                  </button>
                ))}
              {catalog.voices
                .filter((v) => v.confirmed && v.verification)
                .map((v) => (
                  <button
                    className="cz-light"
                    key={v.id}
                    onClick={() =>
                      task(async () => {
                        await request("voices/" + v.id + "/verify", "POST");
                        await refresh();
                        setVoice(v.id);
                        setModal("");
                      })
                    }
                  >
                    Check verification for {v.name}
                  </button>
                ))}
            </>
          )}
          {error && status}
        </dialog>
      )}
    </div>
  );
}
