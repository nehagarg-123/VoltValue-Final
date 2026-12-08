import type { Config } from "tailwindcss";

// Tekion palette from the hackathon template.
const config: Config = {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        teal: { DEFAULT: "#06DFBE", deep: "#067A6B" },
        ink: { DEFAULT: "#0B1F24", card: "#113239" },
        mist: { DEFAULT: "#F4FBFA", card: "#DCF3ED" },
      },
      fontFamily: { sans: ["Inter", "system-ui", "sans-serif"], display: ["Space Grotesk", "Inter", "sans-serif"] },
    },
  },
  plugins: [],
};
export default config;
