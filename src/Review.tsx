import { useEffect, useRef, useState } from "react";
import {
  ArrowDownToLine,
  Check,
  Pause,
  Play,
  Film,
  Loader2,
  Clock3,
  X,
  CircleAlert,
  History,
  ChevronDown,
  Clapperboard,
  Columns2,
} from "lucide-react";

export type Run = {
  line_test?: number;
  created?: number;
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

function kind(r: Run) {
  if (r.comparison) return "Scene 1 comparison";
  if (r.line_test) return "Lip sync test";
  if (r.approved_at) return "Full episode";
  return "Vertical preview";
}
export function running(r: Run) {
  return r.state === "working" || r.state === "queued";
}
function label(r: Run) {
  if (running(r)) return r.state === "queued" ? "Queued" : "In progress";
  if (r.state === "paused") return "Paused";
  if (r.state === "sync_rejected" || r.state === "sync_review")
    return "Lip sync stopped";
  if (!r.current || r.state === "superseded" || r.state === "archived")
    return "Earlier version";
  if (r.state === "awaiting_approval") return "Needs review";
  return "Ready";
}

function Player({ run }: { run: Run }) {
  const media = useRef<HTMLVideoElement>(null);
  const labels: Record<string, string> = run.comparison
    ? {
        comparison: "Side by side",
        omni: "Gemini Omni Flash 1.2",
        veo: "Veo 3.1",
      }
    : { episode: "Full episode", short: "Preview", "lip-test": "First line" };
  const choices = Object.keys(labels).filter((name) =>
    run.outputs.includes(name + ".mp4"),
  );
  const [view, setView] = useState("");
  const chosen = choices.includes(view) ? view : choices[0];
  useEffect(() => {
    const video = media.current;
    if (!video) return;
    const visibility = new ResizeObserver(() => {
      if (!video.clientWidth && !video.paused) video.pause();
    });
    visibility.observe(video);
    return () => visibility.disconnect();
  }, [chosen]);
  if (!chosen) return null;
  const url = "/api/productions/" + run.id + "/files/" + chosen;
  const captions = run.outputs.includes(chosen + ".vtt");
  return (
    <div className="cz-results">
      {choices.length > 1 && (
        <div role="group" aria-label="Choose video" className="cz-toggle">
          {choices.map((key) => (
            <button
              key={key}
              aria-pressed={key === chosen}
              onClick={() => setView(key)}
            >
              {labels[key]}
            </button>
          ))}
        </div>
      )}
      <video
        ref={media}
        key={chosen}
        aria-label={labels[chosen]}
        controls
        playsInline
        preload="metadata"
        src={url + ".mp4"}
      >
        {captions && (
          <track
            kind="captions"
            src={url + ".vtt"}
            label="Narration"
            srcLang="und"
          />
        )}
      </video>
      <div className="cz-downloads">
        <a href={url + ".mp4"} download={labels[chosen] + ".mp4"}>
          <ArrowDownToLine size={15} /> Download MP4
        </a>
        {captions && (
          <a href={url + ".vtt"} download>
            Captions
          </a>
        )}
      </div>
    </div>
  );
}

type Props = {
  runs: Run[];
  selected: string;
  choose: (id: string) => void;
  voice: string;
  narrator: (voice: string) => string;
  busy: boolean;
  opening?: string;
  editOpening: () => void;
  compare: () => void;
  preview: () => void;
  control: (
    run: Run,
    action: "pause" | "resume" | "approve" | "retry-sync",
  ) => void;
};

export function Review({
  runs,
  selected,
  choose,
  voice,
  narrator,
  busy,
  opening,
  editOpening,
  compare,
  preview,
  control,
}: Props) {
  const history = useRef<HTMLDialogElement>(null);
  const area = useRef<HTMLDivElement>(null);
  const active = runs.find(running);
  const run = runs.find((r) => r.id === selected) || active || runs[0];
  const awaiting = runs.find(
    (r) =>
      r.state === "awaiting_approval" &&
      r.current &&
      r.voice === voice &&
      r.art_source &&
      r.preview_sha256 &&
      r.outputs.includes("short.mp4"),
  );
  const jump = active || awaiting;
  useEffect(() => {
    if (area.current) area.current.scrollTop = 0;
  }, [run?.id]);
  function select(id: string) {
    choose(id);
    history.current?.close();
    if (area.current) area.current.scrollTop = 0;
  }
  return (
    <section className="cz-videos" aria-label="Video review">
      <div className="cz-panelhead">
        <h2>
          <Film size={18} />
          Videos
        </h2>
        {runs.length > 1 && (
          <>
            <button
              className="cz-history"
              onClick={() => history.current?.showModal()}
            >
              <History size={16} />
              Versions ({runs.length})<ChevronDown size={14} />
            </button>
            <dialog
              ref={history}
              className="cz-dialog cz-versions"
              aria-label="Video versions"
            >
              <button
                className="cz-close"
                aria-label="Close versions"
                onClick={() => history.current?.close()}
              >
                <X size={19} />
              </button>
              <h2>Video versions</h2>
              {runs.map((r, i) => (
                <button
                  key={r.id}
                  className="cz-version"
                  aria-current={run.id === r.id}
                  onClick={() => select(r.id)}
                >
                  <span>
                    <strong>{kind(r)}</strong>
                    <small>
                      {i === 0 ? "Latest · " : ""}
                      {r.created
                        ? new Date(r.created * 1000).toLocaleString(undefined, {
                            dateStyle: "medium",
                            timeStyle: "short",
                          })
                        : "Version " + (runs.length - i)}
                    </small>
                  </span>
                  <span>{label(r)}</span>
                  {r.id === run.id && <Check size={16} />}
                </button>
              ))}
            </dialog>
          </>
        )}
      </div>
      <div className="cz-review-scroll" ref={area} tabIndex={0}>
        {jump && run !== jump && (
          <button className="cz-jump" onClick={() => select(jump.id)}>
            {active ? "Show current progress" : "Review pending preview"} →
          </button>
        )}
        {!run ? (
          <div className="cz-empty">
            {opening ? (
              <button onClick={editOpening}>
                <img
                  className="cz-portrait"
                  src={opening}
                  alt="Opening frame for this production"
                />
              </button>
            ) : (
              <span>
                <Clapperboard size={31} />
              </span>
            )}
            <h3>{opening ? "Opening frame saved" : "Ready for a preview"}</h3>
            <p>
              Choose a narrator in chat, then generate a 15–30 second preview.
              The full episode waits for your approval.
            </p>
          </div>
        ) : (
          <article key={run.id} className={"cz-run " + run.state}>
            <header className="cz-runhead">
              <div>
                <h3>{kind(run)}</h3>
                <p>{narrator(run.voice)}</p>
              </div>
              <span role="status">
                {running(run) ? (
                  <Loader2 size={14} className="cz-spin" />
                ) : run.state === "paused" || run.state.startsWith("sync_") ? (
                  <CircleAlert size={14} />
                ) : run === awaiting ? (
                  <Clock3 size={14} />
                ) : null}
                {label(run)}
              </span>
            </header>
            {(run.state === "sync_review" || run.state === "sync_rejected") && (
              <div className="cz-progress">
                <p role="alert">{run.error}</p>
                {run.state === "sync_rejected" && !!run.current && (
                  <>
                    <p>
                      Retrying uses provider credits and keeps completed work.{" "}
                      {run.line_test
                        ? "This test stops after the first line."
                        : run.comparison
                          ? "This comparison stops after Scene 1."
                          : run.approved_at
                            ? "This continues your approved episode."
                            : "The preview will stop for your approval."}
                    </p>
                    <button
                      className="cz-primary"
                      disabled={busy || !!active}
                      onClick={() => control(run, "retry-sync")}
                    >
                      <Play size={15} /> Retry lip sync
                    </button>
                  </>
                )}
              </div>
            )}
            {(running(run) || run.state === "paused") && (
              <div className="cz-progress">
                <p aria-live="polite">{run.error || run.step}</p>
                <button
                  className="cz-light"
                  disabled={busy || (run.state === "paused" && !!active)}
                  onClick={() =>
                    control(run, run.state === "paused" ? "resume" : "pause")
                  }
                >
                  {run.state === "paused" ? (
                    <>
                      <Play size={15} />
                      Resume production
                    </>
                  ) : (
                    <>
                      <Pause size={15} />
                      Pause production
                    </>
                  )}
                </button>
              </div>
            )}
            {!run.current && !running(run) && (
              <p className="cz-older">
                The script, narrator or opening frame has changed since this
                version.
              </p>
            )}
            <Player run={run} />
            {run.state === "awaiting_approval" && (
              <div className="cz-review">
                {run === awaiting ? (
                  <>
                    <p>
                      Check the voice, movement and lip sync. Approval starts
                      the 6–8 minute episode and uses provider credits.
                    </p>
                    <button
                      className="cz-primary"
                      disabled={busy || !!active}
                      onClick={() => control(run, "approve")}
                    >
                      <Check size={16} />
                      Approve preview &amp; make episode
                    </button>
                  </>
                ) : (
                  <p>
                    {run.current && voice !== run.voice
                      ? "Select the original narrator to approve this preview."
                      : "Generate a matching preview before approving the episode."}
                  </p>
                )}
              </div>
            )}
            {run.approved_at !== null && (
              <p className="cz-approved">
                Preview approved ·{" "}
                {new Date(run.approved_at * 1000).toLocaleString()}
              </p>
            )}
            {run.state === "archived" && run.error && (
              <p className="cz-older">{run.error}</p>
            )}
            <SceneStrip run={run} />
          </article>
        )}
      </div>
      <div className="cz-video-actions">
        <button
          disabled={busy || !!active}
          className="cz-light"
          onClick={compare}
        >
          <Columns2 size={15} />
          Compare Scene 1
        </button>
        <button
          disabled={busy || !!active}
          className={awaiting ? "cz-light" : "cz-primary"}
          onClick={preview}
        >
          <Clapperboard size={16} />
          {runs.length ? "Generate new preview" : "Generate preview"}
        </button>
      </div>
    </section>
  );
}
