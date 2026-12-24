/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        canvas: "var(--bg-canvas)",
        surface: "var(--bg-surface)",
        elevated: "var(--bg-elevated)",
        inputbg: "var(--bg-input)",
        subtle: "var(--border-subtle)",
        strong: "var(--border-strong)",
        txtprimary: "var(--text-primary)",
        txtsecondary: "var(--text-secondary)",
        txtmuted: "var(--text-muted)",
        ctabg: "var(--cta-bg)",
        ctatext: "var(--cta-text)",
        siglocal: "#10B981",
        sigmasked: "#F59E0B",
        sigcloud: "#3B82F6",
        sigdanger: "#EF4444",
      },
      fontFamily: {
        sans: ["var(--font-sans)"],
        mono: ["'JetBrains Mono'", "ui-monospace", "SFMono-Regular", "monospace"],
      },
    },
  },
  plugins: [],
};
