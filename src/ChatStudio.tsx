import { useEffect, useRef, useState } from "react";
import {
  ArrowDownToLine,
  ArrowRight,
  AudioLines,
  Check,
  ChevronDown,
  CircleHelp,
  Clapperboard,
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
import "./chat.css";

type Voice = {
  id: string;
  name: string;
  verification: number;
  confirmed: boolean;
};
type Run = {
  comparison?: number;
  recorded?: boolean;
  id: string;
  state: string;
  step: string;
  error: string | null;
  outputs: string[];
  voice: string;
  current: number;
  preview_sha256: string | null;
  approved_at: number | null;
  art_source: "midjourney" | "fal" | null;
  scenes: { index: number; status: "checking" | "passed" | "ready" }[];
};
type FilmState = {
  id: string;
  opening: string | null;
  brief: string;
  voice: string;
  version: number;
  messages: { role: string; text: string }[];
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
function Output({ run, name }: { run: Run; name: string }) {
  const root = "/api/productions/" + run.id + "/files/" + name;
  const test = name === "lip-test";
  return (
    <article className={"cz-output " + name}>
      <video controls preload="metadata" playsInline src={root + ".mp4"}>
        {!test && (
          <track
            kind="captions"
            src={root + ".vtt"}
            label="Narration"
            srcLang="und"
          />
        )}
      </video>
      <div>
        <strong>
          {test
            ? "Opening line · Lip sync test"
            : name === "short"
              ? "Vertical preview"
              : "Full episode"}
        </strong>
        <a href={root + ".mp4"} download={name + ".mp4"}>
          <ArrowDownToLine size={15} /> MP4
        </a>
        {!test && (
          <a href={root + ".vtt"} download>
            Captions
          </a>
        )}
      </div>
    </article>
  );
}

function SceneStrip({ run }: { run: Run }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [open, setOpen] = useState<number | null>(null);
  const scene = run.scenes.find((item) => item.index === open);
  const root = (n: number) =>
    "/api/productions/" + run.id + "/scenes/" + n + "/";
  if (!run.scenes.length) return null;
  return (
    <section className="cz-scenes">
      <strong>{run.comparison ? "Shot references" : "Preview scenes"}</strong>
      <span>
        {run.art_source === "midjourney"
          ? "Midjourney + Nano Banana"
          : run.art_source === "fal"
            ? "Nano Banana Pro"
            : "Earlier cut"}
      </span>
      <div className="cz-frames">
        {run.scenes.map(({ index, status }) => (
          <button
            type="button"
            key={index}
            disabled={status === "checking"}
            onClick={() => {
              setOpen(index);
              dialog.current?.showModal();
            }}
          >
            {status === "checking" ? (
              <span>
                <Loader2 size={18} className="cz-spin" />
              </span>
            ) : (
              <img src={root(index) + "art.jpg"} loading="lazy" alt="" />
            )}
            <strong>
              {run.comparison ? "Shot" : "Scene"} {index}
            </strong>
            <small>
              {status === "checking"
                ? run.state === "working"
                  ? "Checking"
                  : "On hold"
                : status === "ready"
                  ? "Play scene"
                  : "View still"}
            </small>
          </button>
        ))}
      </div>
      <dialog
        className="cz-scene"
        ref={dialog}
        onClose={() => setOpen(null)}
        aria-label={"Preview scene " + open}
      >
        {scene && (
          <>
            <header>
              <strong>Scene {scene.index}</strong>
              <button
                type="button"
                aria-label="Close scene"
                onClick={() => dialog.current?.close()}
              >
                <X size={19} />
              </button>
            </header>
            {scene.status === "ready" ? (
              <video
                controls
                playsInline
                preload="metadata"
                poster={root(scene.index) + "art.jpg"}
                src={root(scene.index) + "segment.mp4"}
              />
            ) : (
              <img
                alt={"Artwork for scene " + scene.index}
                src={root(scene.index) + "art.jpg"}
              />
            )}
          </>
        )}
      </dialog>
    </section>
  );
}

function Comparison({ run }: { run: Run }) {
  const [view, setView] = useState("comparison");
  const labels: Record<string, string> = {
    comparison: "Side by side",
    omni: "Gemini Omni Flash 1.2",
    veo: "Veo 3.1",
  };
  const available = Object.keys(labels).filter((k) =>
    run.outputs.includes(k + ".mp4"),
  );
  const choice = available.includes(view) ? view : available[0];
  const root = "/api/productions/" + run.id + "/files/";
  if (!choice) return null;
  return (
    <article className="cz-compare">
      <div className="cz-quick">
        {available.map((key) => (
          <button
            key={key}
            aria-pressed={key === choice}
            onClick={() => setView(key)}
          >
            {labels[key]}
          </button>
        ))}
      </div>
      <video
        key={choice}
        aria-label={labels[choice]}
        controls
        playsInline
        preload="metadata"
        src={root + choice + ".mp4"}
      />
      <p>
        Same opening frames and voice. Compare the face, outfit and doorway
        across all three shots.
      </p>
      <div>
        {available.map((key) => (
          <a
            key={key}
            download={"Scene-1-" + key + ".mp4"}
            href={root + key + ".mp4"}
          >
            <ArrowDownToLine size={14} />
            {labels[key]}
          </a>
        ))}
      </div>
    </article>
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
  const [sidebar, setSidebar] = useState(false);
  const [scriptEdit, setScriptEdit] = useState("");
  const input = useRef<HTMLTextAreaElement>(null);
  const file = useRef<HTMLInputElement>(null);
  const latest = useRef<HTMLDivElement>(null);
  const currentFilm = useRef<string | null>(null);
  function openFilm(value: FilmState) {
    currentFilm.current = value.id;
    setFilm(value);
    setVoice(value.voice);
    setText("");
    setSidebar(false);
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
    if (!a.signedIn) return;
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
    boot().catch((e) => setError(e.message));
  }, []);
  const active = film?.runs.some(
    (r) => r.state === "queued" || r.state === "working",
  );
  useEffect(() => {
    if (!active || !film) return;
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
  }, [active, film?.id]);
  useEffect(() => {
    if (film?.messages.length)
      latest.current?.scrollIntoView({
        block: film.runs[0]?.state === "awaiting_approval" ? "start" : "center",
      });
  }, [
    film?.id,
    film?.messages.length,
    film?.runs[0]?.state === "awaiting_approval",
  ]);
  async function send(
    message: string,
    intent: "chat" | "script" | "generate" | "compare" | "test-line" = "chat",
    art_source: "midjourney" | "fal" = "midjourney",
  ) {
    if (!message.trim()) return;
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
      setFilm(next);
      setVoice(next.voice);
      setText("");
      setModal("");
      await refresh();
    });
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
  if (!access || !access.signedIn)
    return (
      <main className="cz-gate">
        <div>
          <Mark />
          <h1>Africa A to Z Studio</h1>
          {!access ? (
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
    <div className="chat-studio">
      <aside className={"cz-sidebar " + (sidebar ? "show" : "")}>
        <div className="cz-brand">
          <Mark />
          <div>
            Africa A to Z<small>Production studio</small>
          </div>
          <button
            className="cz-mobile"
            onClick={() => setSidebar(false)}
            aria-label="Close navigation"
          >
            <X />
          </button>
        </div>
        <button
          className="cz-new"
          disabled={busy}
          onClick={() => {
            currentFilm.current = null;
            setFilm(null);
            setText("");
            setVoice("default");
            setError("");
            setSidebar(false);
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
                className={f.id === film?.id ? "current" : ""}
                disabled={busy}
                onClick={() =>
                  task(async () => openFilm(await request("films/" + f.id)))
                }
              >
                <Film size={15} />
                <span>{f.title || "Untitled production"}</span>
              </button>
            ))
          ) : (
            <small>Your saved scripts appear here.</small>
          )}
        </nav>
        <div className="cz-navfoot">
          <button onClick={() => setModal("setup")}>
            <Settings2 size={17} />
            Studio connections
          </button>
          <a href="?view=editor">
            <Clapperboard size={17} />
            Storyboard editor
          </a>
          {access.configured && (
            <button
              onClick={() =>
                task(async () => {
                  await request("logout", "POST");
                  await boot();
                })
              }
            >
              <LockKeyhole size={16} />
              Lock studio
            </button>
          )}
        </div>
      </aside>
      <section className="cz-main">
        <header>
          <div>
            <button
              className="cz-mobile"
              onClick={() => setSidebar(true)}
              aria-label="Open navigation"
            >
              <Menu />
            </button>
            <span className="cz-crumb">Workspace</span>
            <b>/</b>Director’s room
          </div>
          <button className="cz-connection" onClick={() => setModal("setup")}>
            <i className={catalog.missing.length ? "pending" : ""} />
            {catalog.missing.length ? "Connect services" : "Services connected"}
          </button>
        </header>
        <div className="cz-scroll">
          <div className="cz-conversation">
            {!film?.messages.length ? (
              <section className="cz-welcome">
                <div className="cz-filmstrip" aria-hidden="true">
                  <b />
                  <b />
                  <b />
                  <b />
                </div>
                <p className="cz-eyebrow">Director’s room</p>
                <h1>
                  What’s your <em>story?</em>
                </h1>
                <p>
                  Paste your script and choose an African narrator. Watch the
                  animated preview, then approve it to start the full episode.
                </p>
                <div className="cz-formats">
                  <span>
                    <Video size={18} />
                    <strong>Vertical preview</strong>
                    <small>15–30 sec · Shorts & Reels</small>
                  </span>
                  <span>
                    <Film size={18} />
                    <strong>After approval</strong>
                    <small>6–8 min · Full episode</small>
                  </span>
                </div>
              </section>
            ) : (
              <>
                <div className="cz-thread-heading">
                  <p className="cz-eyebrow">Production</p>
                  <h1>
                    {film.brief.trim().split("\n")[0].slice(0, 65) ||
                      "Your episode"}
                  </h1>
                </div>
                {film.messages.map((m, i) => (
                  <article className={"cz-message " + m.role} key={i}>
                    <div className="cz-speaker">
                      {m.role === "user" ? (
                        <span className="cz-initial">Y</span>
                      ) : (
                        <Mark />
                      )}
                      {m.role === "user" ? "You" : "Studio producer"}
                    </div>
                    <p>{m.text}</p>
                  </article>
                ))}
                <div ref={latest} />
                {film.runs.map((r) => (
                  <section
                    key={r.id}
                    className={"cz-run " + r.state}
                    aria-live="polite"
                  >
                    <div className="cz-runhead">
                      {r.state === "ready" ? (
                        <Check />
                      ) : r.state === "queued" || r.state === "working" ? (
                        <Loader2 className="cz-spin" />
                      ) : r.state === "paused" ? (
                        <CircleHelp />
                      ) : (
                        <Clapperboard />
                      )}
                      <strong>{r.step}</strong>
                      <small>
                        {r.state === "awaiting_approval"
                          ? "Awaiting approval"
                          : r.state}
                      </small>
                    </div>
                    {r.state === "awaiting_approval" && (
                      <div className="cz-review">
                        <strong>
                          {catalog.voices.find((v) => v.id === r.voice)?.name} ·
                          60 fps
                        </strong>
                        {!r.art_source ? (
                          <p>
                            This preview predates the artwork checks. Generate a
                            new preview to check each scene before animation.
                          </p>
                        ) : r.current &&
                          voice === r.voice &&
                          r.preview_sha256 &&
                          r.outputs.includes("short.mp4") ? (
                          <>
                            <p>
                              Listen for a distinct African accent and check the
                              movement and lip sync. Approval starts the 6–8
                              minute episode and uses provider credits.
                            </p>
                            <button
                              className="cz-primary"
                              disabled={busy || active}
                              onClick={() =>
                                task(async () => {
                                  await request(
                                    "productions/" + r.id + "/approve",
                                    "POST",
                                    { preview_sha256: r.preview_sha256 },
                                  );
                                  setFilm(await request("films/" + film.id));
                                })
                              }
                            >
                              <Check size={16} /> Approve preview &amp; make
                              episode
                            </button>
                            <p>
                              Want changes? Tell the producer in chat, then
                              generate a new preview.
                            </p>
                          </>
                        ) : (
                          <p>
                            The script, narrator or opening frame changed, or
                            the preview is missing. Generate a new preview
                            before approving.
                          </p>
                        )}
                      </div>
                    )}
                    {r.approved_at !== null && (
                      <p>
                        Preview approved ·{" "}
                        {new Date(r.approved_at * 1000).toLocaleString()}
                      </p>
                    )}
                    {r.error && <p>{r.error}</p>}
                    <div className="cz-results">
                      {!!r.comparison && <Comparison run={r} />}
                      {["lip-test", "short", "episode"]
                        .filter((n) => r.outputs.includes(n + ".mp4"))
                        .map((n) => (
                          <Output key={n} run={r} name={n} />
                        ))}
                    </div>
                    <SceneStrip run={r} />
                    {(r.state === "working" || r.state === "queued") && (
                      <button
                        className="cz-light"
                        disabled={busy}
                        onClick={() =>
                          task(async () => {
                            await request(
                              "productions/" + r.id + "/pause",
                              "POST",
                            );
                            setFilm(await request("films/" + film.id));
                          })
                        }
                      >
                        Pause production
                      </button>
                    )}
                    {r.state === "paused" && (
                      <button
                        className="cz-light"
                        disabled={busy}
                        onClick={() =>
                          task(async () => {
                            await request(
                              "productions/" + r.id + "/resume",
                              "POST",
                            );
                            setFilm(await request("films/" + film.id));
                          })
                        }
                      >
                        Resume production
                      </button>
                    )}
                  </section>
                ))}
              </>
            )}
          </div>
        </div>
        <div className="cz-inputarea">
          {error && !modal && status}
          {film?.brief && (
            <div className="cz-quick">
              <button
                onClick={() => {
                  setScriptEdit(film.brief);
                  setModal("script");
                }}
              >
                <FileText size={14} />
                Edit script
              </button>
              <button
                disabled={busy || active}
                onClick={() => {
                  setPortrait(null);
                  setModal("opening");
                }}
              >
                {film.opening ? (
                  <img
                    className="cz-face"
                    alt=""
                    src={"/api/films/" + film.id + "/opening?v=" + film.opening}
                  />
                ) : (
                  <ImageIcon size={14} />
                )}
                Opening frame
              </button>
              <button
                disabled={busy || active}
                onClick={() => setModal("compare")}
              >
                <Video size={14} />
                Compare Scene 1
              </button>
              <button
                disabled={busy || active}
                onClick={() =>
                  catalog.missing.length === 1 &&
                  catalog.missing[0] === "Midjourney"
                    ? setModal("setup")
                    : send(
                        "Generate an animated preview for my review.",
                        "generate",
                      )
                }
              >
                <Clapperboard size={14} />
                {film.runs.length ? "Generate new preview" : "Generate preview"}
              </button>
            </div>
          )}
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
                film?.brief
                  ? "Message your producer…"
                  : "Paste your script here…"
              }
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                  e.preventDefault();
                  if (!busy) send(text);
                }
              }}
            />
            <div className="cz-tools">
              <button
                type="button"
                title="Import a script"
                onClick={() => file.current?.click()}
              >
                <FileText size={16} />
                <span>Script</span>
              </button>
              <input
                hidden
                ref={file}
                type="file"
                accept=".txt,.md,text/plain"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f)
                    task(async () => {
                      if (f.size > 160000)
                        throw Error("Please choose a shorter text file.");
                      const value = await f.text();
                      if (value.length > 40000)
                        throw Error("Use a script under 40,000 characters.");
                      setScriptEdit(value);
                      setModal("script");
                    });
                  e.target.value = "";
                }}
              />
              <label className="cz-select">
                <AudioLines size={17} />
                <select
                  aria-label="Narrator voice"
                  value={voice}
                  onChange={(e) => {
                    if (e.target.value === "add") setModal("voice");
                    else setVoice(e.target.value);
                  }}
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
                <ChevronDown size={13} />
              </label>
              <button
                className="cz-send"
                aria-label="Send message"
                disabled={busy || !text.trim()}
              >
                {busy ? (
                  <Loader2 size={18} className="cz-spin" />
                ) : (
                  <ArrowRight size={19} />
                )}
              </button>
            </div>
          </form>
        </div>
      </section>
      {modal && (
        <div className="cz-overlay">
          <section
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
            {modal === "setup" ? (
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
                {catalog.missing.length === 1 &&
                  catalog.missing[0] === "Midjourney" &&
                  film?.brief && (
                    <>
                      <p>
                        Midjourney is disconnected. You can use Nano Banana Pro
                        for all artwork and Veo for action scenes. The same
                        visual checks apply. This uses fal credits.
                      </p>
                      <button
                        className="cz-light"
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
                    </>
                  )}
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
                    To test one line, select the narrator from a completed Scene
                    1 comparison for this script.
                  </p>
                )}
                <label>
                  {film.opening ? "Replace image" : "Choose image"} · 9:16, up
                  to 12 MB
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
                  Watch the first scene in Gemini Omni Flash 1.2 and Veo 3.1.
                  Both start from the same three checked images. Sync 3 matches
                  each mouth to the same recorded voice.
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
          </section>
        </div>
      )}
    </div>
  );
}
