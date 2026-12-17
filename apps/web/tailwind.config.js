/** @type {import('tailwindcss').Config} */
const token = (name) => `rgb(var(--${name}) / <alpha-value>)`;
const pair = (name, foreground) => ({ DEFAULT: token(name), foreground: token(foreground) });

module.exports = {
  content: ["./app/**/*.{js,ts,jsx,tsx,mdx}", "./components/**/*.{js,ts,jsx,tsx,mdx}", "./lib/**/*.{js,ts,jsx,tsx,mdx}"],
  theme: {
    extend: {
      fontFamily: {
        sans: ["var(--font-body)", "system-ui", "sans-serif"],
        display: ["var(--font-display)", "system-ui", "sans-serif"],
      },
      colors: {
        bg: token("bg"),
        surface: token("surface"),
        raised: token("raised"),
        ink: token("ink"),
        muted: pair("muted", "muted"),
        line: token("line"),
        forecast: token("forecast"),
        good: token("good"),
        caution: token("caution"),
        danger: token("danger"),
        soft: token("soft"),
        medium: token("medium"),
        hard: token("hard"),
        inter: token("inter"),
        wet: token("wet"),
        // Names the shared ui/ primitives expect.
        background: token("bg"),
        foreground: token("ink"),
        border: token("line"),
        input: token("line"),
        ring: token("forecast"),
        primary: pair("forecast", "surface"),
        secondary: pair("raised", "ink"),
        accent: pair("raised", "ink"),
        destructive: pair("danger", "surface"),
        card: pair("surface", "ink"),
        popover: pair("surface", "ink"),
      },
    },
  },
  plugins: [],
};
