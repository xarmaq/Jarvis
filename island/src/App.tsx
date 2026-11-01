import { useEffect, useRef, useState, type ReactNode } from "react";
import { AnimatePresence, motion, type Transition } from "motion/react";
import { ThinkingOrb } from "thinking-orbs";
import { BorderBeam } from "border-beam";
import { VoiceBeam } from "voice-glow";
import {
  AppWindow, Ban, BatteryCharging, BatteryFull, BatteryLow, BatteryMedium, Check, Clipboard, Cpu, Crosshair, Eye,
  File, FolderSearch, Gauge, Globe, Keyboard, Layers, MemoryStick, Minimize2, MousePointerClick, Music, Pause, PanelTop,
  Play, Power, ScanSearch, Search, SkipBack, SkipForward, Sun, Terminal, TextCursorInput, Timer, Trash2, Volume2,
  VolumeX, X, Send, MessageCircle, BookOpen, type LucideIcon,
} from "lucide-react";
import "./App.css";

type State = "loading" | "idle" | "listening" | "thinking" | "acting" | "speaking" | "confirm" | "offline";
type Card = { kind: string; [k: string]: unknown };
type Step = { tool: string; args: Record<string, unknown>; status: "running" | "done" | "error" | "declined"; card?: Card };
type Snapshot = { s: State; heard?: string; live?: string; reply?: string; detail?: unknown; steps?: Step[] };
type TimerAct = { id: number; label: string; ends: number; total: number };
type MediaAct = { title: string; artist: string; playing: boolean; art: string | null };
type Activities = { timers: TimerAct[]; media: MediaAct | null };
type Box = [number, number, number, number]; // x, y, w, h as fractions of the window
type Vision = { mode: "scan" | "read" | "lock" | "click"; img: string; aspect: number; boxes: Box[];
  target: Box | null; label: string; app: string; at: number };

// Apple-like springs: geometry overshoots a touch, content settles softly
const SPRING: Transition = { type: "spring", stiffness: 380, damping: 30, mass: 0.9 };
const SOFT: Transition = { type: "spring", stiffness: 260, damping: 28 };
const BLUR_IN = {
  initial: { opacity: 0, y: 8, filter: "blur(6px)" },
  animate: { opacity: 1, y: 0, filter: "blur(0px)" },
  exit: { opacity: 0, y: -8, filter: "blur(6px)" },
};

const ORB: Record<State, Parameters<typeof ThinkingOrb>[0]["state"]> = {
  loading: "connecting",
  offline: "connecting",
  idle: "breathing",
  listening: "listening",
  thinking: "solving",
  acting: "working",
  speaking: "composing",
  confirm: "searching",
};

const TOOLS: Record<string, [LucideIcon, string]> = {
  open_app: [AppWindow, "Открываю"],
  close_app: [X, "Закрываю"],
  list_windows: [Layers, "Смотрю окна"],
  focus_window: [PanelTop, "Переключаюсь"],
  window_control: [Minimize2, "Окно"],
  set_volume: [Volume2, "Громкость"],
  change_volume: [Volume2, "Громкость"],
  mute: [VolumeX, "Звук"],
  media: [Music, "Плеер"],
  set_brightness: [Sun, "Яркость"],
  open_url: [Globe, "Открываю сайт"],
  web_search: [Search, "Ищу"],
  type_text: [Keyboard, "Печатаю"],
  press_keys: [Keyboard, "Клавиши"],
  get_clipboard: [Clipboard, "Буфер обмена"],
  set_clipboard: [Clipboard, "Копирую"],
  ui_elements: [ScanSearch, "Изучаю окно"],
  ui_click: [MousePointerClick, "Нажимаю"],
  click: [MousePointerClick, "Нажимаю"],
  type_into: [TextCursorInput, "Ввожу"],
  read_screen: [BookOpen, "Читаю экран"],
  look_at_screen: [Eye, "Смотрю на экран"],
  click_on_screen: [Crosshair, "Ищу на экране"],
  send_message: [Send, "Пишу"],
  open_chat: [MessageCircle, "Открываю чат"],
  read_chat: [BookOpen, "Читаю чат"],
  find_files: [FolderSearch, "Ищу файлы"],
  open_path: [File, "Открываю файл"],
  system_status: [Gauge, "Проверяю систему"],
  set_timer: [Timer, "Таймер"],
  run_powershell: [Terminal, "PowerShell"],
  power: [Power, "Питание"],
  delete_path: [Trash2, "В корзину"],
};

const WINDOW_ACTION: Record<string, string> = { minimize: "свернуть", maximize: "развернуть", restore: "восстановить" };
const MEDIA_ACTION: Record<string, [LucideIcon, string]> = {
  play_pause: [Play, "Пауза / воспроизведение"],
  next: [SkipForward, "Следующий трек"],
  previous: [SkipBack, "Предыдущий трек"],
};
const SITE: Record<string, string> = { google: "Google", youtube: "YouTube", maps: "Карты" };

function stepDetail({ tool, args }: Step): string {
  const a = args as Record<string, string>;
  switch (tool) {
    case "open_app":
    case "close_app":
      return a.name;
    case "web_search":
      return `«${a.query}»${a.site && a.site !== "google" ? ` · ${SITE[a.site] ?? a.site}` : ""}`;
    case "open_url":
      return host(a.url);
    case "set_volume":
    case "set_brightness":
      return `${a.percent}%`;
    case "change_volume":
      return `${Number(a.delta) > 0 ? "+" : ""}${a.delta}%`;
    case "window_control":
      return [WINDOW_ACTION[a.action] ?? a.action, a.title].filter(Boolean).join(" · ");
    case "media":
      return MEDIA_ACTION[a.action]?.[1] ?? a.action;
    case "set_timer":
      return `${a.minutes} мин${a.label ? ` · ${a.label}` : ""}`;
    case "ui_type":
      return a.text ? `«${a.text}»` : "";
    case "ui_click":
      return "";
    case "click":
      return a.target;
    case "type_into":
      return `«${a.text}»`;
    case "send_message":
      return `${a.contact} · «${a.text}»`;
    case "open_chat":
    case "read_chat":
      return a.contact ?? "";
    case "read_screen":
      return a.app ?? "";
    default: {
      const first = Object.values(a).find((v) => typeof v === "string" && v);
      return first ? String(first) : "";
    }
  }
}

const host = (url: string) => String(url).replace(/^https?:\/\/(www\.)?/, "").replace(/\/.*$/, "");
const clock = (ms: number) => {
  const s = Math.max(0, Math.ceil(ms / 1000));
  const h = Math.floor(s / 3600);
  const mm = String(Math.floor((s % 3600) / 60)).padStart(h ? 2 : 1, "0");
  return `${h ? h + ":" : ""}${mm}:${String(s % 60).padStart(2, "0")}`;
};

function useNow(active: boolean) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!active) return;
    const id = setInterval(() => setNow(Date.now()), 250);
    return () => clearInterval(id);
  }, [active]);
  return now;
}

const WS_URL = "ws://127.0.0.1:8765";
const MAX_STEPS = 4;
const STEP_H = 30;
const CARD_H = 64;
const VISION_H = 132;
const VISION_TTL = 6000;

export default function App() {
  const [snap, setSnap] = useState<Snapshot>({ s: "offline" });
  const [acts, setActs] = useState<Activities>({ timers: [], media: null });
  const [spoken, setSpoken] = useState(0);
  const [vision, setVision] = useState<Vision | null>(null);
  const level = useRef(0);

  useEffect(() => {
    const demo = new URLSearchParams(location.search).get("demo");
    if (demo) return runDemo(demo, setSnap, setActs, setSpoken, setVision, level);
    let ws: WebSocket;
    let retry: number;
    const connect = () => {
      ws = new WebSocket(WS_URL);
      ws.onmessage = (e) => {
        const m = JSON.parse(e.data);
        if (m.t === "level") level.current = m.v;
        else if (m.t === "spoken") setSpoken(m.n);
        else if (m.t === "activities") setActs({ timers: m.timers, media: m.media });
        else if (m.t === "vision") setVision({ ...m, at: Date.now() });
        else if (m.t === "state") setSnap(m);
      };
      ws.onclose = () => {
        setSnap((p) => (p.s === "offline" ? p : { s: "offline" }));
        retry = window.setTimeout(connect, 1000);
      };
    };
    connect();
    return () => {
      clearTimeout(retry);
      ws.onclose = null;
      ws.close();
    };
  }, []);

  const s = snap.s;
  const resting = s === "idle" || s === "offline" || s === "loading";
  const timer = acts.timers.length ? [...acts.timers].sort((a, b) => a.ends - b.ends)[0] : null;
  const media = acts.media;
  const now = useNow(!!timer);
  const live = resting && s === "idle" && (timer || media);

  const allSteps = s === "acting" || s === "thinking" || s === "speaking" ? snap.steps ?? [] : [];
  const card = s === "speaking" ? [...allSteps].reverse().find((st) => st.card)?.card : undefined;
  // "what he sees": the window Jarvis is reading or acting on, while he works on it
  const seeing = (s === "acting" || s === "thinking") && vision && Date.now() - vision.at < VISION_TTL ? vision : null;
  const steps = card ? [] : allSteps.slice(seeing ? -3 : -MAX_STEPS);

  const voiced = s === "listening" || s === "speaking";
  const busy = s === "thinking" || s === "acting" || s === "confirm";

  // geometry
  let width = 460;
  let height = seeing
    ? 84 + VISION_H + 14
    : 84 + (steps.length ? 6 + steps.length * STEP_H : 0) + (card ? CARD_H : 0);
  let radius = steps.length || card || seeing ? 34 : 42;
  if (resting) [width, height, radius] = live ? [timer && media ? 236 : 280, 36, 18] : [112, 34, 17];

  return (
    <div className="stage">
      <div className="row">
        <BorderBeam
          size={resting ? "sm" : "md"}
          colorVariant={s === "confirm" ? "sunset" : "ocean"}
          active={busy}
          borderRadius={radius}
          strength={0.9}
          theme="dark"
        >
          <VoiceBeam level={() => (voiced ? level.current : 0)} idle={0} type="pill" scale={1.4}>
            <motion.div
              className={`island s-${s}`}
              initial={false}
              animate={{ width, height, borderRadius: radius }}
              transition={SPRING}
            >
              <AnimatePresence mode="popLayout" initial={false}>
                {resting ? (
                  live ? (
                    <motion.div key="live" className="live-row" {...BLUR_IN} transition={SOFT}>
                      {timer ? <TimerLive t={timer} now={now} /> : <MediaLive m={media!} />}
                    </motion.div>
                  ) : (
                    <motion.div key="rest" className="rest" {...BLUR_IN} transition={SOFT}>
                      <ThinkingOrb state={ORB[s]} size={20} theme="dark" />
                    </motion.div>
                  )
                ) : (
                  <motion.div key="open" className="open" {...BLUR_IN} transition={SOFT}>
                    <Head snap={snap} spoken={spoken} busy={busy} />
                    {seeing ? (
                      <div className="seeing">
                        <VisionPanel v={seeing} />
                        <Steps steps={steps} compact />
                      </div>
                    ) : (
                      steps.length > 0 && <Steps steps={steps} />
                    )}
                    {card && <ResultCard card={card} />}
                  </motion.div>
                )}
              </AnimatePresence>
            </motion.div>
          </VoiceBeam>
        </BorderBeam>

        {/* second live activity floats beside the island, like the split island on iPhone */}
        <AnimatePresence>
          {resting && timer && media && (
            <motion.div
              key="bubble"
              className="bubble"
              initial={{ opacity: 0, scale: 0.4, x: -28 }}
              animate={{ opacity: 1, scale: 1, x: 0 }}
              exit={{ opacity: 0, scale: 0.4, x: -28 }}
              transition={SPRING}
            >
              <Art m={media} size={26} />
            </motion.div>
          )}
        </AnimatePresence>
      </div>
    </div>
  );
}

// ---------- expanded ----------

function Head({ snap, spoken, busy }: { snap: Snapshot; spoken: number; busy: boolean }) {
  const s = snap.s;
  let body: ReactNode = null;
  let key = s;
  let sub = "";
  if (s === "listening") {
    body = snap.live ? <LiveWords text={snap.live} /> : <span className="placeholder">Слушаю, сэр…</span>;
  } else if (s === "thinking" || s === "acting") {
    body = snap.heard;
    const cur = s === "acting" ? snap.steps?.[snap.steps.length - 1] : undefined;
    sub = cur
      ? [TOOLS[cur.tool]?.[1] ?? cur.tool, stepDetail(cur)].filter(Boolean).join(" · ")
      : s === "thinking" ? "Обдумываю" : "Выполняю";
  } else if (s === "speaking" || s === "confirm") {
    body = <Karaoke text={snap.reply ?? ""} spoken={spoken} />;
    key = `${s}:${snap.reply}` as State;
    if (s === "confirm") sub = "Скажите «да» или «нет»";
  }
  return (
    <div className="head">
      <div className="orb">
        <ThinkingOrb state={ORB[s]} size={64} theme="dark" />
      </div>
      <div className="text">
        <AnimatePresence mode="popLayout" initial={false}>
          <motion.div key={key} {...BLUR_IN} transition={SOFT}>
            <div className="title">{body}</div>
            {sub && <div className={`sub ${busy ? "shimmer" : ""}`}>{sub}</div>}
          </motion.div>
        </AnimatePresence>
      </div>
    </div>
  );
}

/** Words of the user's speech blur in as whisper hears them. */
function LiveWords({ text }: { text: string }) {
  const words = text.split(/\s+/).filter(Boolean);
  return (
    <span className="live">
      {words.map((w, i) => (
        <motion.span
          key={i + w}
          className="word"
          initial={{ opacity: 0, filter: "blur(4px)", y: 3 }}
          animate={{ opacity: 1, filter: "blur(0px)", y: 0 }}
          transition={{ duration: 0.28 }}
        >
          {w}{" "}
        </motion.span>
      ))}
      <span className="caret" />
    </span>
  );
}

/** Reply words light up in step with the voice (char count streamed from the core). */
function Karaoke({ text, spoken }: { text: string; spoken: number }) {
  let pos = 0;
  return (
    <span>
      {text.split(/(\s+)/).map((w, i) => {
        const start = pos;
        pos += w.length;
        if (!w.trim()) return w;
        return (
          <span key={i} className={`k ${start < spoken ? "on" : ""}`}>
            {w}
          </span>
        );
      })}
    </span>
  );
}

function Steps({ steps, compact = false }: { steps: Step[]; compact?: boolean }) {
  return (
    <ul className={`steps ${compact ? "compact" : ""}`}>
      <AnimatePresence initial={false}>
        {steps.map((st, i) => {
          const [Icon, label] = TOOLS[st.tool] ?? [Terminal, st.tool];
          return (
            <motion.li
              key={i}
              layout
              className={`step ${st.status}`}
              initial={{ opacity: 0, y: -8, filter: "blur(4px)" }}
              animate={{ opacity: 1, y: 0, filter: "blur(0px)" }}
              transition={SOFT}
            >
              <span className="ico"><Icon size={13} strokeWidth={2.2} /></span>
              <span className="label">{label}</span>
              <span className="detail">{stepDetail(st)}</span>
              <span className="status">
                <AnimatePresence mode="wait" initial={false}>
                  <motion.span
                    key={st.status}
                    initial={{ scale: 0.3, opacity: 0 }}
                    animate={{ scale: 1, opacity: 1 }}
                    exit={{ scale: 0.3, opacity: 0 }}
                    transition={{ type: "spring", stiffness: 600, damping: 22 }}
                  >
                    {st.status === "running" && <span className="spinner" />}
                    {st.status === "done" && <Check size={14} strokeWidth={2.8} />}
                    {st.status === "error" && <X size={14} strokeWidth={2.8} />}
                    {st.status === "declined" && <Ban size={13} strokeWidth={2.4} />}
                  </motion.span>
                </AnimatePresence>
              </span>
            </motion.li>
          );
        })}
      </AnimatePresence>
    </ul>
  );
}

// ---------- what he sees ----------

const VISION_WORD: Record<Vision["mode"], string> = { read: "Читаю", scan: "Сканирую", lock: "Цель", click: "Нажал" };

/** Thumbnail of the window Jarvis works on: a scan sweeps it, detected elements outline themselves,
 *  then brackets lock onto the target and a ripple marks the click. */
function VisionPanel({ v }: { v: Vision }) {
  const maxW = 214;
  const h = Math.min(VISION_H, maxW / v.aspect);
  const w = Math.min(maxW, h * v.aspect);
  const pct = (b: Box) => ({ left: `${b[0] * 100}%`, top: `${b[1] * 100}%`, width: `${b[2] * 100}%`, height: `${b[3] * 100}%` });
  const locked = v.mode === "lock" || v.mode === "click";
  return (
    <motion.div
      className={`vision m-${v.mode}`}
      style={{ width: w, height: h }}
      initial={{ opacity: 0, scale: 0.94, filter: "blur(8px)" }}
      animate={{ opacity: 1, scale: 1, filter: "blur(0px)" }}
      transition={SOFT}
    >
      <img src={v.img.startsWith("data:") ? v.img : `data:image/jpeg;base64,${v.img}`} alt="" />
      <div className="tint" />
      {!locked && <div className="scanline" key={v.at} />}
      {!locked &&
        v.boxes.map((b, i) => (
          <motion.span
            key={`${v.at}-${i}`}
            className="vbox"
            style={pct(b)}
            initial={{ opacity: 0, scale: 1.3 }}
            animate={{ opacity: 1, scale: 1 }}
            transition={{ delay: Math.min(i * 0.012, 0.5), duration: 0.25 }}
          />
        ))}
      {locked && v.target && (
        <motion.span
          key={`lock-${v.label}`}
          className="lock"
          initial={{ left: "0%", top: "0%", width: "100%", height: "100%", opacity: 0 }}
          animate={{ ...pct(v.target), opacity: 1 }}
          transition={{ type: "spring", stiffness: 260, damping: 24 }}
        >
          <i className="c tl" />
          <i className="c tr" />
          <i className="c bl" />
          <i className="c br" />
          {v.mode === "click" && <span className="ripple" />}
        </motion.span>
      )}
      <div className="vlabel">
        <span className={`dot ${v.mode}`} />
        {VISION_WORD[v.mode]}
        <span className="vname">{locked ? v.label : v.app.replace(/[.]exe$/i, "")}</span>
      </div>
    </motion.div>
  );
}

// ---------- result cards ----------

function ResultCard({ card }: { card: Card }) {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any -- card fields vary by kind
  const c = card as Record<string, any>;
  let content: ReactNode;
  switch (card.kind) {
    case "level": {
      const Icon = c.what === "brightness" ? Sun : c.muted || c.value === 0 ? VolumeX : Volume2;
      content = (
        <>
          <span className="card-ico"><Icon size={18} /></span>
          <div className="meter">
            <motion.div
              className="meter-fill"
              initial={{ width: 0 }}
              animate={{ width: `${c.value}%` }}
              transition={{ type: "spring", stiffness: 160, damping: 20, delay: 0.15 }}
            />
          </div>
          <span className="card-num">{c.value}%</span>
        </>
      );
      break;
    }
    case "app":
      content = (
        <>
          {c.icon ? <img className="app-icon" src={c.icon} alt="" /> : <span className="card-ico"><AppWindow size={18} /></span>}
          <div className="card-text">
            <div className="card-title">{c.name}</div>
            <div className="card-sub">Открыто</div>
          </div>
          <span className="card-ok"><Check size={16} strokeWidth={2.8} /></span>
        </>
      );
      break;
    case "status": {
      const b = c.battery as number | null;
      const Bat = c.charging ? BatteryCharging : b == null ? BatteryFull : b < 20 ? BatteryLow : b < 60 ? BatteryMedium : BatteryFull;
      const d = new Date();
      content = (
        <>
          <div className="card-text">
            <div className="big-time">{d.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })}</div>
            <div className="card-sub">{d.toLocaleDateString("ru-RU", { weekday: "long", day: "numeric", month: "long" })}</div>
          </div>
          <div className="chips">
            {b != null && <span className={`chip ${b < 20 && !c.charging ? "low" : "good"}`}><Bat size={14} />{b}%</span>}
            <span className="chip"><Cpu size={13} />{Math.round(c.cpu)}%</span>
            <span className="chip"><MemoryStick size={13} />{Math.round(c.ram)}%</span>
          </div>
        </>
      );
      break;
    }
    case "timer":
      content = (
        <>
          <span className="card-ico warn"><Timer size={18} /></span>
          <div className="card-text">
            <div className="card-title">{c.minutes} мин</div>
            <div className="card-sub">{c.label || "Таймер запущен"}</div>
          </div>
        </>
      );
      break;
    case "search":
      content = (
        <>
          <span className="card-ico"><Search size={18} /></span>
          <div className="card-text">
            <div className="card-title">«{c.query}»</div>
            <div className="card-sub">{SITE[c.site] ?? c.site} · Helium</div>
          </div>
        </>
      );
      break;
    case "web":
      content = (
        <>
          <span className="card-ico"><Globe size={18} /></span>
          <div className="card-text">
            <div className="card-title">{host(c.url)}</div>
            <div className="card-sub">Открыто в Helium</div>
          </div>
        </>
      );
      break;
    case "message":
      content = (
        <>
          <span className="card-ico"><Send size={17} /></span>
          <div className="card-text">
            <div className="card-title">{c.contact}</div>
            <div className="card-sub">«{c.text}»</div>
          </div>
          <span className="card-ok"><Check size={16} strokeWidth={2.8} /></span>
        </>
      );
      break;
    case "media": {
      const [Icon, label] = MEDIA_ACTION[c.action] ?? [Music, c.action];
      content = (
        <>
          <span className="card-ico"><Icon size={18} /></span>
          <div className="card-text"><div className="card-title">{label}</div></div>
        </>
      );
      break;
    }
    default:
      return null;
  }
  return (
    <motion.div
      className="card"
      initial={{ opacity: 0, scale: 0.96, y: -6, filter: "blur(6px)" }}
      animate={{ opacity: 1, scale: 1, y: 0, filter: "blur(0px)" }}
      transition={{ ...SOFT, delay: 0.08 }}
    >
      {content}
    </motion.div>
  );
}

// ---------- live activities (resting island) ----------

function TimerLive({ t, now }: { t: TimerAct; now: number }) {
  const left = t.ends - now;
  const frac = Math.max(0, Math.min(1, left / t.total));
  const R = 9;
  const C = 2 * Math.PI * R;
  return (
    <>
      <span className="ring">
        <svg className="ring-track" width="24" height="24" viewBox="0 0 24 24">
          <circle cx="12" cy="12" r={R} className="ring-bg" />
          <circle cx="12" cy="12" r={R} className="ring-fg" strokeDasharray={C} strokeDashoffset={C * (1 - frac)} />
        </svg>
        <Timer size={11} strokeWidth={2.6} />
      </span>
      <span className="live-label">{t.label || "Таймер"}</span>
      <span className="countdown">{clock(left)}</span>
    </>
  );
}

function MediaLive({ m }: { m: MediaAct }) {
  return (
    <>
      <Art m={m} size={24} />
      <span className="live-label">
        <span className="media-title">{m.title}</span>
        {m.artist && <span className="media-artist"> · {m.artist}</span>}
      </span>
      {m.playing ? <Bars /> : <Pause size={14} className="paused" />}
    </>
  );
}

function Art({ m, size }: { m: MediaAct; size: number }) {
  return m.art ? (
    <img className={`art ${m.playing ? "" : "dim"}`} src={m.art} alt="" style={{ width: size, height: size }} />
  ) : (
    <span className="art art-empty" style={{ width: size, height: size }}><Music size={size * 0.5} /></span>
  );
}

function Bars() {
  return (
    <span className="bars" aria-hidden>
      {[0, 1, 2, 3].map((i) => <i key={i} style={{ animationDelay: `${i * -0.23}s` }} />)}
    </span>
  );
}

// ---------- design previews: ?demo=<name> ----------

function runDemo(
  demo: string,
  setSnap: (s: Snapshot) => void,
  setActs: (a: Activities) => void,
  setSpoken: (n: number) => void,
  setVision: (v: Vision) => void,
  level: { current: number },
) {
  if (demo.startsWith("see-")) {
    const mode = demo.slice(4) as Vision["mode"];
    const boxes: Box[] = Array.from({ length: 12 }, (_, i) => [0.02, 0.07 + i * 0.074, 0.27, 0.066] as Box);
    boxes.push([0.32, 0.91, 0.65, 0.065], [0.93, 0.02, 0.05, 0.06], [0.33, 0.02, 0.3, 0.06]);
    const rows = Array.from({ length: 12 }, (_, i) =>
      `<circle cx='26' cy='${38 + i * 28}' r='10' fill='#3a5068'/><rect x='44' y='${32 + i * 28}' width='110' height='5' rx='2' fill='#5b7088'/><rect x='44' y='${41 + i * 28}' width='80' height='4' rx='2' fill='#34465a'/>`).join("");
    const svg = `<svg xmlns='http://www.w3.org/2000/svg' width='640' height='380'><rect width='640' height='380' fill='#17212b'/><rect width='190' height='380' fill='#0e1621'/>${rows}<rect x='210' y='60' width='240' height='34' rx='12' fill='#2b5278'/><rect x='380' y='110' width='230' height='34' rx='12' fill='#182533'/><rect x='210' y='160' width='200' height='34' rx='12' fill='#2b5278'/><rect x='205' y='345' width='420' height='24' rx='10' fill='#242f3d'/></svg>`;
    setVision({
      mode, img: "data:image/svg+xml;utf8," + encodeURIComponent(svg), aspect: 640 / 380, boxes, label: "Андрей", app: "AyuGram.exe", at: Date.now() + 1e9,
      target: mode === "lock" || mode === "click" ? [0.02, 0.29, 0.27, 0.066] : null,
    });
    setSnap({ s: "acting", heard: "Нажми на контакт Андрея", steps: [
      { tool: "ui_elements", args: { filter: "Андрей" }, status: "done" },
      { tool: "ui_click", args: { id: 0 }, status: mode === "click" ? "done" : "running" },
    ] });
    return () => {};
  }
  const art = "data:image/svg+xml;utf8," + encodeURIComponent(
    `<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 40 40'><defs><linearGradient id='g' x1='0' y1='0' x2='1' y2='1'><stop offset='0' stop-color='#ff375f'/><stop offset='1' stop-color='#5e5ce6'/></linearGradient></defs><rect width='40' height='40' fill='url(#g)'/><circle cx='20' cy='20' r='7' fill='#000' opacity='.35'/></svg>`);
  const media = { title: "Back in Black", artist: "AC/DC", playing: true, art };
  const timer = { id: 1, label: "Пицца", ends: Date.now() + 4 * 60e3 + 32e3, total: 10 * 60e3 };
  const reply = "Готово, сэр. Громкость установлена на сорок процентов.";
  const cards: Record<string, Card> = {
    "card-level": { kind: "level", what: "volume", value: 40 },
    "card-app": { kind: "app", name: "AyuGram", icon: null },
    "card-status": { kind: "status", battery: 82, charging: true, cpu: 12, ram: 41 },
    "card-search": { kind: "search", query: "погода в Киеве", site: "google" },
  };
  const base = { heard: "Сделай громкость сорок процентов", live: "Сделай громкость сорок" };
  if (demo === "live-music") setActs({ timers: [], media });
  if (demo === "live-timer") setActs({ timers: [timer], media: null });
  if (demo === "live-both") setActs({ timers: [timer], media });
  if (demo.startsWith("live")) setSnap({ s: "idle" });
  else if (demo in cards)
    setSnap({ s: "speaking", ...base, reply, steps: [{ tool: "set_volume", args: { percent: 40 }, status: "done", card: cards[demo] }] });
  else
    setSnap({
      s: demo as State, ...base, reply: demo === "confirm" ? "Подтвердите закрыть AyuGram, сэр?" : reply,
      steps: demo === "acting" ? [
        { tool: "open_app", args: { name: "Helium" }, status: "done" },
        { tool: "web_search", args: { query: "lofi hip hop", site: "youtube" }, status: "running" },
      ] : [],
    });
  setSpoken(24);
  const id = setInterval(() => (level.current = 0.35 + 0.35 * Math.sin(Date.now() / 160)), 33);
  return () => clearInterval(id);
}
