const {readFileSync} = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

// Renderer tests share the icon component that the dashboard loads before its views.
const icons = readFileSync(path.join(__dirname, "../evolab/ui/icons.js"), "utf8");
function createUiContext(bindings) {
  const context = vm.createContext(bindings);
  vm.runInContext(icons, context);
  return context;
}
module.exports = {createUiContext};
