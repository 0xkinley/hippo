# Clinical browser runtime

Clinical Analyse starts one dedicated worker when a researcher opens a locked protocol. The worker reads the application bundle, standard library, WebAssembly engine and scientific packages from the dashboard's own origin. The server sends versioned runtime assets with a one-year private, immutable cache policy and serves WebAssembly as `application/wasm`. Project settings, result packages, figures and exports use `Cache-Control: no-store`. Forget terminates the worker and clears the page's exact results and file controls.

| Component | Pinned version | Clinical use |
| --- | --- | --- |
| Pyodide / CPython | 0.29.4 / 3.13.2 | WebAssembly interpreter in the worker |
| NumPy | 2.2.5 | Arrays, quantiles and model matrices |
| SciPy | 1.14.1 | Tests, intervals, optimization and separation checks |
| statsmodels | 0.14.4 | Binomial intervals and adjusted logistic models |
| Matplotlib | 3.8.4 in the pinned distribution | Available in the vendor distribution. The worker draws portable SVGs directly from protected aggregates. Publication downloads use the server's pinned Matplotlib and the saved aggregate values. |
| openpyxl / et-xmlfile / defusedxml | 3.1.5 / 2.0.0 / 0.7.1 | XLSX reading, writing and XML parsing |

The scientific wheels are verified against the official release lock. The published SHA-256 of the full release is `10a44a5f851396bbd7bce73ebae7168aced12fed004dd9c3f92fa59f8887cfa6`. The release omits openpyxl. The build adds the three pinned universal wheels above after matching their PyPI distribution digests. All downloads happen during vendoring. [Official Pyodide release](https://github.com/pyodide/pyodide/releases/tag/0.29.4) · [Release asset digests](https://api.github.com/repos/pyodide/pyodide/releases/tags/0.29.4) · [openpyxl distribution](https://pypi.org/project/openpyxl/3.1.5/#files)

## Rebuild and verify

The repository tracks the versioned SHA-256 manifest. Build the runtime on a fresh checkout before running the dashboard tests or deploying the release. Use Python 3.12 or 3.13, Node.js and tar. The installer writes the verified assets under `evolab/ui/vendor/pyodide/0.29.4/`, an ignored directory. Include this directory in the deployed application. [Pinned runtime manifest](../evolab/pyodide-0.29.4.manifest.json)

```sh
python3 scripts/fetch_pyodide.py
.venv/bin/python -m unittest discover -s tests -p test_browser_bundle.py
.venv/bin/python tests/browser/clinical.py --workspace-copy .evolab
```

The installer compares the complete staged file set and every SHA-256 digest, including precompiled assets, with the committed manifest before publishing files. Running it again verifies an existing installation and reuses matching assets. To verify an installed or copied runtime without downloading, run `python3 scripts/fetch_pyodide.py --verify-only`. For an offline rebuild, supply the official release tarball with `--archive PATH` and a directory of the three pinned universal wheels with `--wheels DIRECTORY`.

The fetch script uses the release's own interpreter to compile the standard library and scientific Python modules. It packages the installed dependencies into a read-only distribution image with a filename and byte-offset index. At runtime the worker verifies the image digest, mounts its files in ephemeral WebAssembly memory and imports the statistics modules before reporting ready. This avoids compiling Python source and decompressing thousands of individual wheel entries on each visit. Each upstream or derived asset has a SHA-256 entry in the runtime manifest.

The separate application bundle is tracked in Git. Rebuild it after a clinical Python change with `python3 scripts/build_browser_bundle.py`. Its builder follows imports from `clinical_browser.Session`. Its builder rejects server, storage and operating-system dependencies. A rebuild test compares the zip and manifest byte for byte. When changing the package format or analytical methods, version both the producer and validator together. Publish updated runtime images at a new versioned path if any immutable runtime bytes change.

The Chrome check creates a temporary signed HTTPS pilot and an ephemeral browser profile. It captures requests from the page and dedicated workers, exercises the actual chart form, checks storage and logs, compares results with native Python and enforces timing targets. Set `CHROME_BIN` or pass `--chrome` to select a local Chrome/Chromium executable.
