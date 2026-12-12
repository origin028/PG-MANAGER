/** @type {import('tailwindcss').Config} */
export default {
  content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
  ],
  theme: {
    extend: {
      // Same palette as the Smart Group PGs app (apps/mobile/src/lib/theme.ts).
      colors: {
        page: "#f7f8f6",
        card: "#fefefe",
        cream: "#eef0ec",
        ink: { DEFAULT: "#151a16", 2: "#3c443e", 3: "#616a63" },
        line: "#e0e4de",
        leaf: { DEFAULT: "#23684a", dark: "#1c5640", soft: "#e4efe8", deep: "#163829" },
        warn: { DEFAULT: "#8a5300", soft: "#fbf0dc" },
        bad: { DEFAULT: "#b3261e", soft: "#fbe9e7" },
      },
      fontFamily: { sans: ["Geist", "ui-sans-serif", "system-ui", "sans-serif"] },
    },
  },
  plugins: [],
}
