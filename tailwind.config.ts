import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./app/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/**/*.{js,ts,jsx,tsx,mdx}"
  ],
  theme: {
    extend: {
      fontFamily: {
        sans: ["var(--font-inter)", "Inter", "ui-sans-serif", "system-ui", "-apple-system", "BlinkMacSystemFont", "Segoe UI", "sans-serif"],
        heading: ["var(--font-outfit)", "Outfit", "system-ui", "-apple-system", "BlinkMacSystemFont", "Segoe UI", "sans-serif"]
      },
      colors: {
        slate: {
          100: "#f4f5f7",
          200: "#dfe3ea",
          300: "#bbc4d2",
          400: "#8f9db3",
          500: "#64748b",
          600: "#405271",
          700: "#29446f",
          800: "#142b55",
          900: "#08162f",
          950: "#030816"
        },
        ember: {
          50: "#fffaf0",
          100: "#fdf0d1",
          300: "#e8bd67",
          500: "#bd812b",
          700: "#79501c"
        },
        ether: {
          300: "#54c7ff",
          500: "#0099ff",
          700: "#0756d8"
        },
        relic: {
          300: "#e9c77d",
          400: "#d9ab52",
          500: "#c38b32",
          600: "#a26e25",
          700: "#7b541e"
        }
      },
      boxShadow: {
        glow: "0 0 0 1px rgba(232, 189, 103, 0.4), 0 0 34px rgba(0, 115, 255, 0.3), 0 20px 80px rgba(0, 82, 204, 0.18)"
      }
    }
  },
  plugins: []
};

export default config;
