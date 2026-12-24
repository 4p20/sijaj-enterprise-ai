import React, { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Check, Copy } from "lucide-react";

const CodeBlock: React.FC<{ className?: string; children?: React.ReactNode }> = ({ className, children }) => {
  const [copied, setCopied] = useState(false);
  const langMatch = /language-(\w+)/.exec(className || "");
  const lang = langMatch ? langMatch[1] : "text";
  const text = String(children ?? "").replace(/\n$/, "");

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      // ignore
    }
  };

  return (
    <div className="my-3 rounded-md border border-subtle overflow-hidden bg-inputbg">
      <div className="flex items-center justify-between px-3 py-1.5 bg-elevated border-b border-subtle text-[11px] font-mono text-txtmuted">
        <span>{lang}</span>
        <button
          type="button"
          onClick={handleCopy}
          className="inline-flex items-center gap-1.5 text-txtsecondary hover:text-txtprimary transition-colors"
        >
          {copied ? <Check size={12} strokeWidth={1.5} className="text-[#10B981]" /> : <Copy size={12} strokeWidth={1.5} />}
          <span>{copied ? "Copied" : "Copy"}</span>
        </button>
      </div>
      <pre className="p-3 overflow-x-auto text-xs font-mono leading-relaxed text-txtprimary">
        <code>{text}</code>
      </pre>
    </div>
  );
};

export const MarkdownContent: React.FC<{ content: string }> = ({ content }) => {
  return (
    <div dir="auto" className="sijaj-prose text-sm leading-relaxed text-txtprimary break-words">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          p({ children, ...props }) {
            return (
              <p dir="auto" {...props}>
                {children}
              </p>
            );
          },
          li({ children, ...props }) {
            return (
              <li dir="auto" {...props}>
                {children}
              </li>
            );
          },
          th({ children, ...props }) {
            return (
              <th dir="auto" {...props}>
                {children}
              </th>
            );
          },
          td({ children, ...props }) {
            return (
              <td dir="auto" {...props}>
                {children}
              </td>
            );
          },
          code({ className, children, ...props }) {
            const isBlock = Boolean(className) || String(children).includes("\n");
            if (!isBlock) {
              return (
                <code
                  className="px-1.5 py-0.5 rounded bg-elevated border border-subtle font-mono text-xs text-txtprimary"
                  {...props}
                >
                  {children}
                </code>
              );
            }
            return <CodeBlock className={className}>{children}</CodeBlock>;
          },
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
};
