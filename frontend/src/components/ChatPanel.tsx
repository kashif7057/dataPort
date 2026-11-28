import { useEffect, useRef, useState } from "react";
import { cx } from "../lib/cx";
import { Badge, Icon } from "./ui";

interface Message {
  role: "assistant" | "user";
  text: string;
}

const EXAMPLES = [
  "Overdue invoices above 5 lakh this financial year, with vendor names",
  "All NEFT payments to MSME vendors last quarter",
  "GL entries for IT Services expense in October",
];

/** Chat layout. The LangGraph assistant (natural language -> Query Spec) is wired up in Phase 4. */
export function ChatPanel({ datasetName }: { datasetName: string | null }) {
  const [messages, setMessages] = useState<Message[]>([{
    role: "assistant",
    text: "Hi! Describe the data you need in plain English. I'll turn it into a request you can review on the left: columns, filters, dates and the exact SQL. Nothing runs until you approve it.",
  }]);
  const [text, setText] = useState("");
  const endRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  function send(msg: string) {
    const m = msg.trim();
    if (!m) return;
    setMessages((xs) => [...xs, { role: "user", text: m }, {
      role: "assistant",
      text: "The AI assistant is connected in Phase 4. For now, build this request with the editor"
        + (datasetName ? ` (you're on ${datasetName}).` : "."),
    }]);
    setText("");
  }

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
        <Badge tone="orange">Phase 4</Badge>
      </div>

      <div className="flex-1 space-y-3 overflow-y-auto px-5 py-4">
        {messages.map((m, i) => (
          <div key={i} className={cx("max-w-[90%] rounded-2xl px-3.5 py-2.5 text-sm leading-relaxed",
            m.role === "user" ? "ml-auto rounded-br-md bg-blue text-white" : "rounded-bl-md border border-line bg-surface text-white/90")}>
            {m.text}
          </div>
        ))}
        {messages.length === 1 && (
          <div className="space-y-2 pt-2">
            <p className="text-xs text-faint">Try asking:</p>
            {EXAMPLES.map((e) => (
              <button key={e} onClick={() => setText(e)}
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
          <textarea rows={2} value={text} onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(text); } }}
            placeholder="Ask for data in plain English…"
            className="flex-1 resize-none bg-transparent px-1.5 py-1 text-sm outline-none placeholder:text-faint" />
          <button type="submit" disabled={!text.trim()}
            className="rounded-lg bg-orange p-2 text-ink transition hover:bg-orange/90 disabled:opacity-30">
            <Icon name="send" />
          </button>
        </div>
        <p className="mt-2 text-center text-[11px] text-faint">The assistant fills in the request. It never runs SQL itself.</p>
      </form>
    </aside>
  );
}
