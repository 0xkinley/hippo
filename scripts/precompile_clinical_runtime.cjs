// Compile the upstream Python sources with the exact interpreter that runs the study.
const fs = require("node:fs");
const path = require("node:path");
const vendor = path.resolve(process.argv[2]);
const {loadPyodide} = require(path.join(vendor, "pyodide.js"));
(async () => {
  const python = await loadPyodide({indexURL:vendor + "/", stdout:()=>{}});
  python.FS.mkdir("/assets");
  python.FS.mount(python.FS.filesystems.NODEFS, {root:vendor}, "/assets");
  python.runPython(fs.readFileSync(path.join(__dirname, "precompile_clinical_runtime.py"), "utf8"));
})().catch(error => { console.error(error.message); process.exitCode = 1; });
