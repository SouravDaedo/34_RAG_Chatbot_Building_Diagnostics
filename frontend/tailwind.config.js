import typography from '@tailwindcss/typography'

/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        building_diagnostics: {
          50:  '#f5f3ff',
          100: '#ede9fe',
          500: '#8b5cf6',
          600: '#7c3aed',
          700: '#6d28d9',
          900: '#2e1065',
        },
      },
      animation: {
        'pulse-dot': 'pulse 1.4s cubic-bezier(0.4,0,0.6,1) infinite',
      },
    },
  },
  plugins: [typography],
}
