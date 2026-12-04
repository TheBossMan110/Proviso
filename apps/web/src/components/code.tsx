import { cn } from "@/lib/format";

const KEYWORDS = new Set([
  "def", "return", "if", "elif", "else", "and", "or", "not", "is", "in", "None", "True", "False",
]);
const TOOLS = new Set([
  "get_order", "get_customer", "issue_refund", "cancel_order", "update_address", "send_email",
  "escalate", "add_note",
]);

const TOKEN =
  /(#.*$)|([fF]?"(?:[^"\\]|\\.)*"|[fF]?'(?:[^'\\]|\\.)*')|(\b\d[\d_]*\b)|(\b[A-Za-z_][A-Za-z0-9_]*\b)/gm;

function highlightLine(line: string, key: number, definitions: Set<string>) {
  const parts: React.ReactNode[] = [];
  let last = 0;
  for (const match of line.matchAll(TOKEN)) {
    const index = match.index ?? 0;
    if (index > last) parts.push(line.slice(last, index));
    const [text, comment, string, number, word] = match;
    let cls = "";
    if (comment) cls = "tok-cmt";
    else if (string) cls = "tok-str";
    else if (number) cls = "tok-num";
    else if (word && KEYWORDS.has(word)) cls = word === "None" || word === "True" || word === "False" ? "tok-const" : "tok-kw";
    else if (word && TOOLS.has(word)) cls = "tok-tool";
    else if (word && definitions.has(word)) cls = "tok-fn";
    parts.push(
      cls ? (
        <span key={`${key}-${index}`} className={cls}>
          {text}
        </span>
      ) : (
        text
      ),
    );
    last = index + text.length;
  }
  if (last < line.length) parts.push(line.slice(last));
  return parts;
}

/** A small highlighter for the skill language (a restricted subset of Python). */
export function Code({
  source,
  className,
  highlightLines,
}: {
  source: string;
  className?: string;
  highlightLines?: Set<number>;
}) {
  const lines = source.replace(/\n$/, "").split("\n");
  const definitions = new Set(
    [...source.matchAll(/def\s+([A-Za-z_]\w*)/g)].map((match) => match[1]),
  );
  return (
    <pre className={cn("code overflow-auto scrollbar-thin py-4", className)}>
      {lines.map((line, i) => (
        <div
          key={i}
          className={cn(
            "flex pr-4",
            highlightLines?.has(i + 1) && "bg-blocked-soft shadow-[inset_2px_0_0_var(--color-blocked)]",
          )}
        >
          <span className="w-10 shrink-0 select-none pr-4 text-right text-faint/70">{i + 1}</span>
          <code className="whitespace-pre text-fg/90">{highlightLine(line, i, definitions)}</code>
        </div>
      ))}
    </pre>
  );
}
