import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./src/**/*.{js,ts,jsx,tsx,mdx}"],
  theme: {
    extend: {
      fontFamily: {
        sans: ['"Helvetica Neue"', "Helvetica", "Inter", "Arial", "sans-serif"],
        mono: ["ui-monospace", "SFMono-Regular", "Menlo", "Consolas", "monospace"]
      },
      colors: {
        sl: {
          bg: "var(--sl-bg)",
          surface: "var(--sl-surface)",
          "surface-alt": "var(--sl-surface-alt)",
          ink: "var(--sl-ink)",
          muted: "var(--sl-muted)",
          border: "var(--sl-border)",
          "border-strong": "var(--sl-border-strong)",
          red: "var(--sl-red)",
          amber: "var(--sl-amber)",
          "amber-ink": "var(--sl-amber-ink)",
          emerald: "var(--sl-emerald)",
          cobalt: "var(--sl-cobalt)"
        }
      },
      boxShadow: {
        "sl-hud": "var(--sl-shadow)"
      }
    }
  },
  plugins: []
};

export default config;
