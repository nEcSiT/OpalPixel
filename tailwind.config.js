/** @type {import('tailwindcss').Config} */
module.exports = {
  darkMode: 'class',
  content: [
    './app/templates/**/*.html',
    './app/static/js/**/*.js',
  ],
  theme: {
    extend: {
      fontFamily: {
        sans: ['Inter', 'Noto Sans', 'ui-sans-serif', 'system-ui', 'sans-serif'],
        display: ['Inter', 'Noto Sans', 'ui-sans-serif', 'system-ui', 'sans-serif'],
      },
      colors: {
        ink: {
          900: '#0B0B0C',
          700: '#26272B',
          500: '#6B6E76',
          300: '#C9CBD1',
          100: '#EEF0F3',
        },
        paper: '#FAFAF9',
        opal: {
          600: '#0E8F83',
          500: '#19B3A4',
          100: '#D8F3EF',
        },
        violet: {
          500: '#7C6CF2',
        },
        accent: {
          DEFAULT: '#0E8F83',
          light: '#19B3A4',
          dark: '#0B7A70',
          50: '#D8F3EF',
          600: '#0E8F83',
        },
        surface: {
          light: '#FFFFFF',
          dark: '#0E0F12',
          'card-light': '#FFFFFF',
          'card-dark': '#16181D',
          'hover-light': '#EEF0F3',
          'hover-dark': '#1E2128',
        },
        darkbg: '#0E0F12',
        darkcard: '#16181D',
        darkborder: '#262932',
      },
      borderRadius: {
        card: '10px',
      },
    },
  },
  plugins: [],
};
