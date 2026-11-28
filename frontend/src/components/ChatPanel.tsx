import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "../api/client";
import type { ChatMessage, ChatStatus, QuerySpec, SubmittedRef } from "../api/types";
import { cx } from "../lib/cx";
import { Badge, Button, Icon, Spinner } from "./ui";

const EXAMPLES = [
  "Overdue invoices above 5 lakh this financial year, with vendor names",
  "All NEFT payments to MSME vendors last quarter",
  "Pending invoices from Kerla suppliers, biggest first",
  "What does 'Amount Settled' mean?",
];

const WELCOME: ChatMessage = {
  role: "assistant",
  content: "Hi! Describe the data you need in plain English. I'll fill in the request on the left: columns, filters, dates. You review the exact SQL before anything runs.",
};

const CONFIRM_WORDS = /^\s*(looks good|confirm|confirmed|yes|ok|okay|go ahead|perfect|done)\b/i;
const STEPS = ["Reading the catalog…", "Building the request…", "Checking filter values…", "Compiling and validating…"];

/** Natural language -> Query Spec. The spec appears in the editor; the user reviews, edits, confirms. */
export function ChatPanel({ userId, getSpec, onSpec, onSubmitted }: {
  userId: string;
  getSpec: () => QuerySpec | null;            // current editor spec (null if the user hasn't touched it)
  onSpec: (spec: QuerySpec) => void;           // apply the assistant's spec to the editor
  onSubmitted: (requestId: string) => void;    // "Looks good" submitted an extract request
}) {
  const storageKey = `dataport.thread.${userId}`;
  const [threadId, setThreadId] = useState<string | null>(() => sessionStorage.getItem(storageKey));
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [status, setStatus] = useState<ChatStatus>("");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [step, setStep] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [submitted, setSubmitted] = useState<SubmittedRef | null>(null);
  const endRef = useRef<HTMLDivElement>(null);

  // resume the conversation after a page reload (state lives in the LangGraph checkpoint)
  useEffect(() => {
    if (!threadId) return;
    api.thread(threadId)
      .then((t) => { setMessages(t.messages); setStatus(t.status); })
      .catch(() => { sessionStorage.removeItem(storageKey); setThreadId(null); });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, busy]);

  useEffect(() => {
    if (!busy) return;
    setStep(0);
    const t = setInterval(() => setStep((s) => Math.min(s + 1, STEPS.length - 1)), 1600);
    return () => clearInterval(t);
  }, [busy]);

  async function ensureThread(): Promise<string> {
    if (threadId) return threadId;
    const { thread_id } = await api.newThread();
    sessionStorage.setItem(storageKey, thread_id);
    setThreadId(thread_id);
    return thread_id;
  }

  async function confirm() {
    if (!threadId) return;
    setBusy(true);
    setError(null);
    try {
      const t = await api.confirm(threadId, getSpec());
      setMessages(t.messages);
      setStatus(t.status);
      if (t.request) setSubmitted(t.request);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not confirm");
    } finally {
      setBusy(false);
    }
  }

  async function send(raw: string) {
    const msg = raw.trim();
    if (!msg || busy) return;
    if (status === "ready" && CONFIRM_WORDS.test(msg)) {
      setText("");
      setMessages((m) => [...m, { role: "user", content: msg }]);
      return confirm();
    }
    setText("");
    setError(null);
    setMessages((m) => [...m, { role: "user", content: msg }]);
    setBusy(true);
    try {
      const id = await ensureThread();
      const t = await api.sendMessage(id, msg, getSpec());
      setMessages(t.messages);
      setStatus(t.status);
      if (t.status === "ready" && t.spec) onSpec(t.spec);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "The assistant is unavailable right now.");
      setMessages((m) => m.slice(0, -1));
      setText(msg);
    } finally {
      setBusy(false);
    }
  }

  function newConversation() {
    setSubmitted(null);
    sessionStorage.removeItem(storageKey);
    setThreadId(null);
    setMessages([]);
    setStatus("");
    setError(null);
  }

  const shown = messages.length ? messages : [WELCOME];

  return (
    <aside className="flex h-full flex-col">
      <div className="flex items-center justify-between border-b border-line px-5 py-4">
        <div className="flex items-center gap-2">
          <span className="grid size-7 place-items-center rounded-lg bg-blue/15 text-blue-light"><Icon name="sparkle" className="size-4" /></span>
          <div>
            <div className="text-sm font-semibold">Assistant</div>
            <div className="text-[11px] text-muted">Plain English → reviewed request</div>
          </div>
        </div>
        {status === "confirmed" ? <Badge tone="ok">Confirmed</Badge>
          : messages.length > 0 && <button onClick={newConversation} className="text-xs text-muted hover:text-white">New chat</button>}
      </div>

      <div className="flex-1 space-y-3 overflow-y-auto px-5 py-4">
        {shown.map((m, i) => (
          <div key={i} className={cx("max-w-[92%] rounded-2xl px-3.5 py-2.5 text-sm leading-relaxed whitespace-pre-wrap",
            m.role === "user" ? "ml-auto rounded-br-md bg-blue text-white" : "rounded-bl-md border border-line bg-surface text-white/90")}>
            {m.content}
          </div>
        ))}

        {submitted && (
          <div className="rounded-2xl rounded-bl-md border border-ok/30 bg-ok/10 px-3.5 py-3 text-sm">
            <p className="font-medium text-ok">Submitted as {submitted.reference}</p>
            <p className="mt-1 text-white/80">
              {submitted.status === "pending_approval"
                ? `An approver needs to review it (${submitted.approval_reasons.join("; ")}). You'll get an email either way.`
                : "It's queued now. You'll get an email with a download link when it's ready."}
            </p>
            <button className="mt-2 text-xs font-medium text-blue-light hover:underline" onClick={() => onSubmitted(submitted.request_id)}>
              View in My requests →
            </button>
          </div>
        )}

        {status === "ready" && !busy && (
          <div className="flex flex-wrap gap-2 pl-1">
            <Button variant="accent" className="px-3 py-1.5 text-xs" onClick={confirm}><Icon name="check" className="size-3.5" />Looks good</Button>
            <span className="self-center text-[11px] text-faint">or edit on the left / ask for changes</span>
          </div>
        )}

        {busy && (
          <div className="flex items-center gap-2 rounded-2xl rounded-bl-md border border-line bg-surface px-3.5 py-2.5 text-sm text-muted">
            <Spinner className="size-3.5 text-blue-light" /> {STEPS[step]}
          </div>
        )}
        {error && <div className="rounded-xl border border-bad/30 bg-bad/10 px-3 py-2 text-xs text-bad">{error}</div>}

        {messages.length === 0 && !busy && (
          <div className="space-y-2 pt-2">
            <p className="text-xs text-faint">Try asking:</p>
            {EXAMPLES.map((e) => (
              <button key={e} onClick={() => send(e)}
                className="block w-full rounded-xl border border-line px-3 py-2 text-left text-xs text-muted transition hover:border-blue/50 hover:text-white">
                {e}
              </button>
            ))}
          </div>
        )}
        <div ref={endRef} />
      </div>

      <form className="border-t border-line p-4" onSubmit={(e) => { e.preventDefault(); send(text); }}>
        <div className="flex items-end gap-2 rounded-xl border border-line bg-raised p-2 focus-within:border-blue">
          <textarea rows={2} value={text} onChange={(e) => setText(e.target.value)} disabled={busy}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(text); } }}
            placeholder={status === "ready" ? "Ask for changes, or say “looks good”…" : "Ask for data in plain English…"}
            className="flex-1 resize-none bg-transparent px-1.5 py-1 text-sm outline-none placeholder:text-faint" />
          <button type="submit" disabled={!text.trim() || busy}
            className="rounded-lg bg-orange p-2 text-ink transition hover:bg-orange/90 disabled:opacity-30">
            <Icon name="send" />
          </button>
        </div>
        <p className="mt-2 text-center text-[11px] text-faint">The assistant fills in the request. It never writes or runs SQL.</p>
      </form>
    </aside>
  );
}
