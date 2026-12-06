/** Tailwind CLI config — len pre generovanie static/css/tailwind.css.
 *  Rebuild po zmene tried v šablónach: .\build_css.ps1 (alebo príkaz v ňom).
 */
module.exports = {
  content: ["./templates/**/*.html"],
  theme: {
    extend: {},
  },
  plugins: [],
};
