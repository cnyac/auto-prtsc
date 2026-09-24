/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ["../../../templates/index.html"],
  darkMode: 'class',
  theme: {
    extend: {},
  },
  plugins: [
    require('@tailwindcss/container-queries'),
  ],
}
