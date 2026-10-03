/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ["../../../web/templates/index.html"],
  darkMode: 'class',
  theme: {
    extend: {},
  },
  plugins: [
    require('@tailwindcss/container-queries'),
  ],
}
