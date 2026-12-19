import { useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";


const API_URL = import.meta.env.VITE_API_URL ?? "";

function guestHistory() {
  try { return JSON.parse(localStorage.getItem("researchmind-guest-history")) || []; }
  catch { return []; }
}

export default function App() {
  const [topic, setTopic] = useState("");
  const [maxPapers, setMaxPapers] = useState(10);
  const [submittedTopic, setSubmittedTopic] = useState("");
  const [result, setResult] = useState(null);
  const [reviewing, setReviewing] = useState(false);
  const [reviewError, setReviewError] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [account, setAccount] = useState(() => {
    try { return JSON.parse(localStorage.getItem("researchmind-session")) || null; }
    catch { return null; }
  });
  const [accountMenuOpen, setAccountMenuOpen] = useState(false);
  const [authMode, setAuthMode] = useState("login");
  const [authOpen, setAuthOpen] = useState(false);
  const [authForm, setAuthForm] = useState({ name: "", email: "", password: "" });
  const [authError, setAuthError] = useState("");
  const [authLoading, setAuthLoading] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [history, setHistory] = useState(guestHistory);
  const [historyError, setHistoryError] = useState("");
  const hasConversation = Boolean(submittedTopic);

  useEffect(() => {
    if (!account?.token) {
      setHistory(guestHistory());
      setHistoryError("");
      return;
    }
    const controller = new AbortController();
    setHistory([]);
    setHistoryError("");
    fetch(`${API_URL}/api/history`, { headers: { Authorization: `Bearer ${account.token}` }, signal: controller.signal })
      .then((response) => response.ok ? response.json() : Promise.reject(new Error("Could not load account history. Please sign in again or check your connection.")))
      .then((payload) => setHistory(payload.items || []))
      .catch((error) => { if (error.name !== "AbortError") setHistoryError(error.message || "Could not load account history."); });
    return () => controller.abort();
  }, [account?.token]);

  function saveGuestHistory(item) {
    const entries = [{ ...item, id: `guest-${Date.now()}`, created_at: new Date().toISOString() }, ...history].slice(0, 12);
    setHistory(entries);
    setResult(entries[0]);
    localStorage.setItem("researchmind-guest-history", JSON.stringify(entries));
  }

  function restoreHistory(item) {
    setSubmittedTopic(item.topic);
    setResult(item);
    setReviewError("");
    setError("");
    setLoading(false);
    setHistoryOpen(false);
  }

  async function retryReview() {
    if (reviewing) return;
    setReviewing(true);
    setReviewError("");
    const guest = String(result.id).startsWith("guest-");
    try {
      const response = await fetch(`${API_URL}/api/review`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...(!guest && account?.token ? { Authorization: `Bearer ${account.token}` } : {}),
        },
        body: JSON.stringify(guest ? {
          topic: result.topic, report: result.report,
          papers: result.papers.map(({ title, year, abstract }) => ({ title, year, abstract })),
        } : { history_id: result.id }),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(typeof payload.detail === "string" ? payload.detail : "Could not review this report.");
      const update = item => item.id === result.id ? { ...item, feedback: payload.feedback, retried: true } : item;
      setResult(update(result));
      if (guest) {
        const entries = guestHistory().map(update);
        localStorage.setItem("researchmind-guest-history", JSON.stringify(entries));
        if (!account) setHistory(entries);
      } else {
        setHistory(items => items.map(update));
      }
    } catch (err) {
      setReviewError(err.message || "Could not reach the reviewer. Please try again.");
    } finally {
      setReviewing(false);
    }
  }

  function openAuth(mode) {
    setAuthMode(mode);
    setAuthError("");
    setAccountMenuOpen(false);
    setAuthOpen(true);
  }

  async function submitAuth(event) {
    event.preventDefault();
    setAuthLoading(true);
    setAuthError("");
    try {
      const response = await fetch(`${API_URL}/api/auth/${authMode === "login" ? "login" : "signup"}`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify(authMode === "login"
          ? { email: authForm.email, password: authForm.password }
          : authForm),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.detail || "Could not complete that request.");
      const session = { token: payload.token, user: payload.user };
      localStorage.setItem("researchmind-session", JSON.stringify(session));
      setAccount(session);
      setAuthOpen(false);
      setAuthForm({ name: "", email: "", password: "" });
    } catch (requestError) {
      setAuthError(requestError.message || "Could not connect to the account service.");
    } finally {
      setAuthLoading(false);
    }
  }

  async function logout() {
    const token = account?.token;
    localStorage.removeItem("researchmind-session");
    setAccount(null);
    setSubmittedTopic("");
    setReviewError("");
    setResult(null);
    setHistory([]);
    setAccountMenuOpen(false);
    if (token) {
      try { await fetch(`${API_URL}/api/auth/logout`, { method: "POST", headers: { Authorization: `Bearer ${token}` } }); }
      catch { /* Clearing the local session still signs this browser out. */ }
    }
  }

  async function submit(event) {
    event.preventDefault();
    const cleanTopic = topic.trim();
    if (cleanTopic.length < 3) {
      setError("Enter a research topic of at least three characters.");
      return;
    }
    setSubmittedTopic(cleanTopic);
    setTopic("");
    setLoading(true);
    setError("");
    setReviewError("");
    setResult(null);
    try {
      const response = await fetch(`${API_URL}/api/research`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...(account?.token ? { Authorization: `Bearer ${account.token}` } : {}),
        },
        body: JSON.stringify({ topic: cleanTopic, max_papers: maxPapers }),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.detail || "Research request failed.");
      if (account?.token) {
        setResult({ ...payload, id: payload.history_id });
        setHistory((items) => [{ ...payload, id: payload.history_id, created_at: new Date().toISOString() }, ...items]);
      } else {
        saveGuestHistory(payload);
      }
    } catch (requestError) {
      setError(requestError.message || "Could not connect to the research API.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className={`agent-app ${hasConversation ? "has-conversation" : "empty"}`}>
      <nav className="topbar">
        <div className="nav-start">
          <button className="history-trigger" disabled={loading || reviewing} onClick={() => setHistoryOpen(true)} aria-label="Open research history" title="Research history"><HistoryIcon /></button>
          <a className="brand" href="/" title="Start a new ResearchMind chat">
          <span aria-hidden="true" className="brand-mark">R</span> ResearchMind
          </a>
        </div>
        <div className="topbar-actions">
          <span className="agent-label">Research workspace</span>
          <div className="account-control">
            <button className="account-avatar" aria-label={account ? `${initials(account.user.name)} account options` : "Account options"} aria-expanded={accountMenuOpen}
              onClick={() => setAccountMenuOpen((open) => !open)}>
              {account ? initials(account.user.name) : <UserIcon />}
            </button>
            {accountMenuOpen && <div className="account-menu">
              {account ? <>
                <div className="account-summary"><b>{account.user.name}</b><span>{account.user.email}</span></div>
                <button disabled={loading || reviewing} onClick={logout}>Sign out</button>
              </> : <>
                <p>Save your account for future ResearchMind features.</p>
                <button disabled={loading || reviewing} onClick={() => openAuth("login")}>Log in</button>
                <button className="menu-primary" disabled={loading || reviewing} onClick={() => openAuth("signup")}>Create account</button>
              </>}
            </div>}
          </div>
        </div>
      </nav>

      {historyOpen && <HistoryPanel items={history} error={historyError} signedIn={Boolean(account?.token)} close={() => setHistoryOpen(false)} restore={restoreHistory} />}

      {!hasConversation && <Welcome />}
      {/* Errors from validation can occur before a conversation starts */}
      {!hasConversation && error && <p className="error standalone" role="alert">{error}</p>}
      {hasConversation && <section className="conversation" aria-live="polite">
        <div className="user-turn"><span>You asked about</span><p>{submittedTopic}</p></div>
        {loading && <Thinking />}
        {error && <p className="error" role="alert">{error}</p>}
        {result && <Results result={result} retry={retryReview} reviewing={reviewing} error={reviewError} />}
      </section>}
      <Composer topic={topic} setTopic={setTopic} maxPapers={maxPapers} setMaxPapers={setMaxPapers}
        loading={loading || reviewing} submit={submit} />
      {authOpen && <AuthDialog mode={authMode} form={authForm} setForm={setAuthForm} error={authError}
        loading={authLoading} close={() => setAuthOpen(false)} switchMode={() => { setAuthMode(authMode === "login" ? "signup" : "login"); setAuthError(""); }} submit={submitAuth} />}
    </main>
  );
}

function initials(name) {
  return name.split(/\s+/).slice(0, 2).map((part) => part[0]).join("").toUpperCase();
}

function UserIcon() {
  return <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><circle cx="12" cy="8" r="3.25" fill="none" stroke="currentColor" strokeWidth="1.8" /><path d="M5.5 20c.7-3.15 3-5 6.5-5s5.8 1.85 6.5 5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" /></svg>;
}

function HistoryIcon() {
  return <svg viewBox="0 0 24 24" width="19" height="19" aria-hidden="true"><path d="M4.5 12a7.5 7.5 0 1 0 2.2-5.3L4.5 9" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" /><path d="M4.5 4.5V9h4.5M12 7.6V12l3.1 1.9" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" /></svg>;
}

function HistoryPanel({ items, error, signedIn, close, restore }) {
  return <aside className="history-panel" aria-label="Research history">
    <header><div><span>ResearchMind</span><h2>History</h2></div><button onClick={close} aria-label="Close history">×</button></header>
    {error ? <p className="error" role="alert">{error}</p> : items.length ? <div className="history-list">{items.map((item) => <button className="history-item" key={item.id} onClick={() => restore(item)}>
      <b>{item.topic}</b><span>{new Date(item.created_at).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" })}</span>
    </button>)}</div> : <div className="history-empty"><b>No saved research yet</b><p>Completed reports will appear here.</p></div>}
    <footer>{signedIn ? "Your history is saved to your account." : "Guest history is saved only in this browser. Sign in to keep it with your account."}</footer>
  </aside>;
}

function AuthDialog({ mode, form, setForm, error, loading, close, switchMode, submit }) {
  const creating = mode === "signup";
  function update(field, value) { setForm((current) => ({ ...current, [field]: value })); }
  return <div className="auth-backdrop" role="presentation" onMouseDown={close}>
    <section className="auth-dialog" role="dialog" aria-modal="true" aria-labelledby="auth-title" onMouseDown={(event) => event.stopPropagation()}>
      <button className="dialog-close" onClick={close} aria-label="Close">×</button>
      <span aria-hidden="true" className="brand-mark">R</span>
      <h2 id="auth-title">{creating ? "Create your account" : "Welcome back"}</h2>
      <p>{creating ? "Create an optional account to personalize ResearchMind." : "Log in to your ResearchMind account."}</p>
      <form onSubmit={submit}>
        {creating && <label>Name<input autoComplete="name" value={form.name} onChange={(event) => update("name", event.target.value)} required /></label>}
        <label>Email<input type="email" autoComplete="email" value={form.email} onChange={(event) => update("email", event.target.value)} required /></label>
        <label>Password<input type="password" autoComplete={creating ? "new-password" : "current-password"} minLength="8" value={form.password} onChange={(event) => update("password", event.target.value)} required /></label>
        {error && <p className="auth-error" role="alert">{error}</p>}
        <button className="auth-submit" type="submit" disabled={loading}>{loading ? "Please wait…" : creating ? "Create account" : "Log in"}</button>
      </form>
      <button className="auth-switch" onClick={switchMode}>{creating ? "Already have an account? Log in" : "New to ResearchMind? Create an account"}</button>
      <small>Signing in is optional. You can continue researching as a guest.</small>
    </section>
  </div>;
}

function Welcome() {
  return <section className="welcome">
    <h1>What would you like to research?</h1>
    <p className="lede">Describe a topic and get the most relevant papers, plus a written report that cites them.</p>
    <div className="source-row">
      <span className="source-label">Searches</span>
      <ul className="source-pills">
        <li>IEEE Xplore</li><li>ACM DL</li><li>Semantic Scholar</li><li>OpenAlex</li>
      </ul>
    </div>
    <p className="privacy-note">Topics go to external search and AI services. Avoid sensitive details. Guest history stays on this device. Hosted accounts and saved reports may reset on restart.</p>
  </section>;
}

function Composer({ topic, setTopic, maxPapers, setMaxPapers, loading, submit }) {
  return <div className="composer-wrap">
    <form onSubmit={submit} className="composer">
      <textarea maxLength={500} id="topic" value={topic} rows="1" disabled={loading}
        onChange={(event) => {
          setTopic(event.target.value);
          event.target.style.height = "auto";
          event.target.style.height = `${Math.min(event.target.scrollHeight, 160)}px`;
        }}
        onKeyDown={(event) => {
          if (event.key === "Enter" && !event.shiftKey) {
            event.preventDefault();
            event.currentTarget.form.requestSubmit();
          }
        }}
        placeholder="Enter a research topic…" aria-label="Research topic" />
      <label className="paper-count" title="Choose how many papers to retrieve">
        <span>Papers <b>{maxPapers}</b></span>
        <input type="range" min="5" max="30" value={maxPapers} disabled={loading}
          onChange={(event) => setMaxPapers(Number(event.target.value))}
          aria-label={`Maximum research papers: ${maxPapers}`} />
      </label>
      <button type="submit" disabled={loading || !topic.trim()} aria-label="Run research">
        {loading ? <span className="spinner" /> : (
          <svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true">
            <path d="M10 16V4M4.5 9.5 10 4l5.5 5.5" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        )}
      </button>
    </form>
    <p className="composer-hint">Sources are provided for review. Read primary papers before relying on conclusions.</p>
  </div>
}

function Thinking() {
  return <article className="assistant-turn thinking" role="status">
    <span className="avatar">R</span>
    <div className="assistant-content">
      <strong>Research results</strong>
      <p><i /> Preparing your report. Requests are processed in order and may take a minute…</p>
      <div className="skeleton" aria-hidden="true">
        <span style={{ width: "92%" }} /><span style={{ width: "78%" }} /><span style={{ width: "86%" }} /><span style={{ width: "54%" }} />
      </div>
    </div>
  </article>;
}

function sourceClass(source = "") {
  const s = source.toLowerCase();
  if (s.includes("ieee")) return "src-ieee";
  if (s.includes("acm")) return "src-acm";
  if (s.includes("semantic")) return "src-s2";
  if (s.includes("openalex")) return "src-oa";
  return "src-other";
}

function Results({ result, retry, reviewing, error }) {
  const pending = result.papers.length > 0 && result.feedback.startsWith("The AI review ");
  return <article className="assistant-turn result-turn">
    <span className="avatar">R</span>
    <div className="assistant-content">
      <strong>Research results</strong>
      <p className="intro">{result.papers.length ? `I found ${result.papers.length} papers and prepared a report.` : "No papers found. Try a different topic."}</p>
      <details className="papers" open>
        <summary>Research papers <b>{result.papers.length}</b></summary>
        <ol className="paper-list">
          {result.papers.map((paper, index) => <li className="paper" key={`${paper.url}-${index}`}>
            <span className="paper-num">{index + 1}</span>
            <div className="paper-body">
              <a href={paper.url} target="_blank" rel="noreferrer">{paper.title}</a>
              <p>{paper.authors.length ? paper.authors.join(", ") : "Author metadata unavailable"}
                {paper.year ? ` (${paper.year})` : ""}{paper.venue ? ` · ${paper.venue}` : ""}</p>
              <div className="paper-meta">
                <small className={`source-tag ${sourceClass(paper.source)}`}>{paper.source}</small>
                {paper.citation_count ? <small className="cites">{paper.citation_count.toLocaleString()} citations</small> : null}
              </div>
            </div>
          </li>)}
        </ol>
      </details>
      <section className="report"><ReactMarkdown skipHtml disallowedElements={["img"]}>{result.report}</ReactMarkdown></section>
      <button className="download-report" onClick={() => downloadReport(result)}>
        <svg viewBox="0 0 20 20" width="16" height="16" aria-hidden="true">
          <path d="M10 3v10M5.5 8.5 10 13l4.5-4.5M4 16.5h12" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
        Download report as PDF
      </button>
      <details className="critique" open={pending || result.retried || undefined}>
        <summary>Critic feedback</summary>
        <div className="critique-body">
          <ReactMarkdown skipHtml disallowedElements={["img"]}>{result.feedback}</ReactMarkdown>
          {pending && <>
            <button className="download-report" disabled={reviewing} onClick={retry}>
              {reviewing ? "Reviewing saved report…" : "Retry feedback"}
            </button>
            {error && <p role="alert" className="error">{error}</p>}
          </>}
        </div>
      </details>
    </div>
  </article>;
}

async function downloadReport(result) {
  const { jsPDF } = await import("jspdf");
  const document = new jsPDF({ unit: "pt", format: "a4" });
  const page = { width: 595, height: 842, margin: 52, lineHeight: 16 };
  let cursorY = page.margin;

  function write(text, { size = 10, style = "normal", gap = 8 } = {}) {
    const cleanText = printableText(text);
    if (!cleanText) {
      cursorY += gap;
      return;
    }
    document.setFont("helvetica", style);
    document.setFontSize(size);
    const lines = document.splitTextToSize(cleanText, page.width - page.margin * 2);
    const blockHeight = lines.length * (size + 3) + gap;
    if (cursorY + blockHeight > page.height - page.margin) {
      document.addPage();
      cursorY = page.margin;
    }
    document.text(lines, page.margin, cursorY);
    cursorY += blockHeight;
  }

  write(`Research Report: ${result.topic}`, { size: 18, style: "bold", gap: 14 });
  for (const line of result.report.split("\n")) {
    if (line.startsWith("# ")) write(line.slice(2), { size: 16, style: "bold", gap: 12 });
    else if (line.startsWith("## ")) write(line.slice(3), { size: 13, style: "bold", gap: 8 });
    else write(line, { size: 10, gap: 7 });
  }
  document.save(`${result.topic.replace(/[^a-z0-9]+/gi, "-").replace(/^-|-$/g, "").toLowerCase() || "research-report"}.pdf`);
}

function printableText(text) {
  return text
    .replace(/!?(\[([^\]]+)\]\(([^)]+)\))/g, "$2 - $3")
    .replace(/[*_`#]/g, "")
    .replace(/[–—]/g, "-")
    .replace(/[“”]/g, '"')
    .replace(/[‘’]/g, "'")
    .trim();
}
