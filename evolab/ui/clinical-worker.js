"use strict";
// All application code is fixed at build time. Row values enter Python only as arguments.
const indexURL = new URL("/vendor/pyodide/0.29.4/", self.location.origin).href;
let session, python, invoke;
async function bytes(url) {
  const response = await fetch(url);
  if (!response.ok) throw Error("Analysis engine asset unavailable.");
  return response.arrayBuffer();
}
async function digest(data) {
  return [...new Uint8Array(await crypto.subtle.digest("SHA-256", data))]
    .map(x => x.toString(16).padStart(2,"0")).join("");
}
async function initialize({locked, salt, min_cell, literature}) {
  if (session) throw new Error("The analysis engine is already initialised.");
  importScripts(indexURL + "pyodide.js");
  const [manifest, bundle, runtime, index, packed] = await Promise.all([
    fetch("/py/manifest.json").then(r => r.json()), bytes("/py/evolab_clinical.zip"),
    loadPyodide({indexURL, stdLibURL:indexURL+"clinical-stdlib.zip.gz", checkAPIVersion:true, stdout:()=>{}, stderr:()=>{}}),
    fetch(indexURL+"clinical-packages.json").then(r => r.json()), bytes(indexURL+"clinical-packages.data.gz")
  ]);
  const [bundleHash, packageHash] = await Promise.all([digest(bundle),digest(packed)]);
  if (bundleHash !== manifest.sha256 || bundle.byteLength !== manifest.bytes ||
      packageHash !== index.sha256 || packed.byteLength !== index.bytes) throw Error("Analysis engine checksum failed.");
  python = runtime;
  const installed = "/lib/python3.13/site-packages/";
  const directories = new Set();
  for (const {filename,start,end} of index.files) {
    if (filename.startsWith("/") || filename.split("/").includes("..") ||
        !Number.isSafeInteger(start) || !Number.isSafeInteger(end) || start < 0 || end < start || end > packed.byteLength) {
      throw Error("Invalid analysis package file.");
    }
    const path = installed + filename;
    const directory = path.slice(0,path.lastIndexOf("/"));
    if (!directories.has(directory)) {
      python.FS.mkdirTree(directory);
      directories.add(directory);
    }
    python.FS.writeFile(path,new Uint8Array(packed,start,end-start),{canOwn:true});
  }
  python.unpackArchive(bundle, "zip", {extractDir:"/home/pyodide"});
  const factory = python.runPython(`
import json
from evolab.clinical_browser import Session
def start(settings):
    return Session(**json.loads(settings))
start`);
  try { session = factory(JSON.stringify({locked,salt,min_cell,literature})); }
  finally { factory.destroy(); }
  invoke = python.runPython(`
def run_command(session, action, settings, buffer=None):
    raw = bytes(buffer.to_py()) if buffer is not None else None
    return json.dumps(session.call(action, json.loads(settings), raw), allow_nan=False)
run_command`);
  return true;
}
async function dispatch({id, action, buffer, ...fields}) {
  try {
    const result = action === "init" ? await initialize(fields) :
      JSON.parse(invoke(session, action, JSON.stringify(fields), ...(buffer ? [new Uint8Array(buffer)] : [])));
    self.postMessage({id,result});
  } catch (error) {
    // Pyodide exceptions may include Python source lines and user-controlled cell values.
    const fatal = action === "init" || /out of memory|memory access out of bounds|MemoryError/i.test(error.message);
    self.postMessage({id,fatal,error:fatal ?
      "This browser could not prepare the analysis engine. Try current Chrome, Edge, Firefox or Safari on a device with more memory." :
      "The records could not be processed. Check the file and the validation results in this tab."});
    if (fatal) self.close();
  }
}
// Serialise file replacement, validation, export and run operations for this tab.
let pending = Promise.resolve();
self.onmessage = ({data}) => { pending = pending.then(() => dispatch(data)); };
