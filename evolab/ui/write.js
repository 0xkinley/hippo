"use strict";

const writeLabels = {
  figures:"Figures", results:"Results", methods:"Methods", introduction:"Introduction",
  discussion:"Discussion", abstract:"Abstract", references:"References",
};
const writeMethodFields = {
  housing:"Housing and husbandry", echo:"Echo acquisition and measurement",
  qpcr:"qPCR preparation and measurement", western:"Western blot preparation and measurement",
};

function writeText(section) {
  return (section.paragraphs || []).map(paragraph => paragraph.text).join("\n\n");
}

function writeWarnings(section) {
  const warnings = (section.warnings || []).map(item => typeof item === "string" ? item : item.message || item.detail).filter(Boolean);
  return warnings.length ? '<div class="write-warnings"><h3>Review before accepting</h3><ul>' +
    warnings.map(warning => '<li>' + escapeHTML(warning) + '</li>').join("") + '</ul>' +
    '<p>Rephrase overlaps in your own words and cite the source. This may lower a similarity-checker score. Results vary by checker.</p></div>' : "";
}

function writeParagraphList(paragraphs) {
  if (!paragraphs?.length) return '<p>No prose has been added yet.</p>';
  return '<ol class="write-provenance">' + paragraphs.map(({text, by, kind}) =>
    '<li><p>' + escapeHTML(text) + '</p><small>' +
    escapeHTML(by || (kind === "researcher" ? "Written by you" : "Unverified author")) + '</small></li>').join("") + '</ol>';
}

function writeSources(sources) {
  const links = (sources || []).map(source => {
    const title = escapeHTML(source.title || source.kind || "Source");
    const url = typeof source.url === "string" && source.url.startsWith("https://") ? source.url :
      /^\d+$/.test(source.pmid || "") ? "https://pubmed.ncbi.nlm.nih.gov/" + source.pmid + "/" : "";
    const link = url ? '<a href="' + escapeHTML(url) + '" target="_blank" rel="noopener noreferrer">' + title + '</a>' : title;
    const cite = /^\d+$/.test(source.pmid || "") ? ' <button class="quiet" type="button" data-write-cite="' +
      source.pmid + '">Cite PMID ' + source.pmid + '</button>' : "";
    return '<li>' + link + cite + '</li>';
  }).join("");
  return '<details class="lc-disclosure write-receipts"><summary>Show the receipts</summary>' +
    (links ? '<ul class="lc-list">' + links + '</ul>' : '<p>No separate sources are attached to this section.</p>') + '</details>';
}

function writeHistory(section) {
  if (!section.history?.length) return "";
  return '<details class="lc-disclosure write-receipts"><summary>Version history</summary><ol class="write-versions">' +
    section.history.slice().reverse().map(item => '<li><details><summary>' +
      escapeHTML((item.at && !Number.isNaN(Date.parse(item.at)) ? new Date(item.at).toLocaleString() : "Saved version") +
        (item.status === "accepted" ? " · Accepted" : "")) + '</summary>' +
      writeParagraphList(item.paragraphs) + '</details></li>').join("") + '</ol></details>';
}

function writeChecklist(items, label = "ARRIVE") {
  if (!items?.length) return "";
  return '<details class="lc-disclosure write-receipts"><summary>' + label + ' checklist</summary><ul class="lc-list">' +
    items.map(({item, status, detail}) => '<li><strong>' + escapeHTML(item) + '</strong> · ' +
      escapeHTML(status) + (detail ? '<p>' + escapeHTML(detail) + '</p>' : '') + '</li>').join("") + '</ul></details>';
}

function writeFigures(base, draft) {
  if (draft.data_kind !== "real" || !draft.figures?.length) {
    if (draft.study_type === "clinical_retrospective") {
      return '<p>Manuscript figures require observed chart-review results. See practice figures in Analyse.</p>';
    }
    return '<p>Figures require observed measurements. Practice and simulation can be explored in Analyse and Simulate.</p>';
  }
  return '<div class="write-figures">' + draft.figures.map(figure => {
    const title = escapeHTML(figure.title || "Analysis figure");
    return '<details class="lc-disclosure"><summary>' + title + '</summary><figure><img loading="lazy" alt="' + title +
      '" src="' + escapeHTML(base + "/figures/" + encodeURIComponent(figure.id) + "?revision=" + draft.revision) + '">' +
      (figure.legend ? '<figcaption>' + escapeHTML(figure.legend) + '</figcaption>' : '') + '</figure></details>';
  }).join("") + '</div>';
}

function writeReferencesStyle(value) {
  return '<label>Reference style<select name="citation_style">' + [["vancouver","Vancouver"],["apa","APA"]].map(([key, title]) =>
    '<option value="' + key + '"' + (value === key ? ' selected' : '') + '>' + title + '</option>').join("") +
    '</select></label>';
}

function writePrivateResults(slots) {
  if (!slots?.length) return "";
  return '<details class="lc-disclosure"><summary>Complete protected estimates in a private copy</summary>' +
    '<p>Keep the Analyse tab open to its exact results. You can fill the marked placeholders in your downloaded Word document, ' +
    'or enter them here for a private Markdown copy. Download it before saving shared edits or leaving Results. These fields clear when the section reloads.</p>' +
    slots.map(({label}, i) => '<label>' + escapeHTML(label) +
      '<textarea data-private-estimate="' + i + '" rows="2" maxlength="2000" autocomplete="off" spellcheck="false"></textarea></label>').join("") +
    '<button type="button" class="secondary" data-write-private-copy>Download private Markdown copy</button></details>';
}

function writeSection(base, draft, section, edit, projectId) {
  const id = section.id;
  const accepted = section.status === "accepted";
  const clinical = draft.study_type === "clinical_retrospective";
  const aiAvailable = draft.local_ai_available !== false;
  const details = {...draft.methods_details, ...edit?.methods};
  const label = section.read_only ? "Generated draft" : section.mode === "outline" ?
    "Write your draft from the outline" : "Edit the draft";
  const outline = section.outline?.length ? '<div class="write-outline"><h3>Suggested outline</h3><ul>' +
    section.outline.map(item => '<li>' + escapeHTML(item) + '</li>').join("") + '</ul>' +
    (section.outline_by ? '<p class="lc-by">' + escapeHTML(section.outline_by) + '</p>' : "") +
    (aiAvailable ? '<button class="quiet" type="button" data-write-action="outline">Suggest an outline</button>' : "") + '</div>' : "";
  const methods = id === "methods" && !clinical ? '<fieldset class="write-methods"><legend>Study details</legend><div class="lc-fields">' +
    Object.entries(writeMethodFields).map(([key, title]) => '<label>' + title + '<textarea name="' + key +
      '" rows="3" maxlength="1800">' + escapeHTML(details[key] || "") + '</textarea></label>').join("") + '</div></fieldset>' : "";
  const originality = section.warnings?.length ? '<label class="write-check"><input type="checkbox" name="acknowledge_originality"> ' +
    'I reviewed the overlap notes for this section.</label>' : "";
  return '<section class="panel lc-panel write-section" aria-labelledby="write-section-title"><div class="panel-head"><div>' +
    '<h2 id="write-section-title" tabindex="-1">' + escapeHTML(section.title || writeLabels[id]) + '</h2>' +
    (accepted ? '<p class="write-accepted">Accepted</p>' : "") + '</div></div><div class="panel-body">' +
    (id === "figures" ? writeFigures(base, draft) : "") + outline +
    (id === "methods" && clinical && projectId ? '<p>This draft starts from the ' +
      '<a href="' + escapeHTML(lcHref(projectId, "design")) + '">locked chart-review protocol</a>. Check it against how you collected and analysed the records.</p>' : "") +
    (id === "results" && draft.private_result_placeholders?.length ?
      '<p>Leave the marked placeholders in this saved draft. Use the private copy option below to fill them from Analyse.</p>' : "") +
    '<form data-write-form><label>' + label + '<textarea name="text" rows="10" spellcheck="true" maxlength="28000"' +
    (section.read_only ? ' readonly' : '') + '>' +
    escapeHTML(edit?.text ?? writeText(section)) + '</textarea></label>' + methods +
    (id === "references" ? writeReferencesStyle(edit?.style ?? draft.citation_style) : "") +
    writeWarnings(section) + originality +
    '<div class="write-actions">' + (!section.read_only || id === "references" ?
      '<button type="submit" class="secondary" data-write-action="save">Save draft</button>' : "") +
    (accepted || !section.paragraphs?.length ? "" : '<button type="submit" class="primary" data-write-action="accept">Accept section</button>') +
    '</div><p class="form-hint" data-write-edit-note></p></form>' +
    (id === "results" ? writePrivateResults(draft.private_result_placeholders) : "") +
    writeSources(section.read_only ? (section.sources || []).map(({pmid, url, ...other}) =>
      ({...other, url: url || (pmid ? "https://pubmed.ncbi.nlm.nih.gov/" + pmid + "/" : "")})) : section.sources) +
    (id === "methods" ? (clinical ? writeChecklist(draft.strobe, "STROBE") : writeChecklist(draft.arrive)) : "") +
    '<details class="lc-disclosure write-receipts"><summary>Paragraph authorship and AI editing</summary>' +
    writeParagraphList(section.paragraphs) + (aiAvailable && !section.read_only && (section.paragraphs || []).some(item => item.text) ?
      '<fieldset class="write-polish"><legend>Improve the wording of one saved paragraph</legend><label>Paragraph' +
      '<select name="paragraph_id" aria-label="Paragraph to polish">' + section.paragraphs.map(({id: pid, text}, index) =>
        '<option value="' + escapeHTML(pid) + '">' + escapeHTML((index + 1) + " · " + text.slice(0, 60)) +
        '</option>').join("") + '</select></label><button class="secondary" type="button" data-write-action="polish">Suggest wording</button>' +
      '</fieldset>' : "") + '</details>' + writeHistory(section) + '</div></section>';
}

function writeRunLabel(run, clinical) {
  const time = new Date(run.created || "");
  const prefix = run.data_kind === "real" ? (clinical ? "Observed chart-review data" : "Observed lab data") : "SYNTHETIC · practice data";
  return prefix + (Number.isNaN(time.getTime()) ? "" : " · " + time.toLocaleString());
}

function writeGenerate(runs, replacement, clinical, runId) {
  const options = runs.map(run => '<option value="' + escapeHTML(run.id) + '"' +
    (run.id === runId ? ' selected' : '') + '>' + escapeHTML(writeRunLabel(run, clinical)) + '</option>').join("");
  return '<form data-write-generate><div class="lc-fields"><label>Saved analysis<select name="run_id">' +
    options + '</select></label>' + writeReferencesStyle("vancouver") + '</div>' +
    '<button class="primary" type="submit">' + (replacement ? "Start a new draft" : "Start a manuscript draft") + '</button></form>';
}

function writeOriginalityPending(draft) {
  return draft.sections.some(section => section.warnings?.length &&
    JSON.stringify(section.warnings) !== JSON.stringify(section.accepted_warnings));
}

function writeDownloads(base, draft) {
  const accepted = draft.sections.every(section => section.status === "accepted");
  const links = [["docx","Download Word"],["md","Download Markdown"],["zip","Download manuscript bundle"]].map(([key, title]) =>
    '<a class="secondary" data-write-export href="' + escapeHTML(base + "/export/" + key + "?revision=" + draft.revision) +
    '" download>' + title + '</a>').join("");
  const warnings = writeOriginalityPending(draft);
  const remote = draft.remote_release_available !== false;
  const publication = draft.publication_ready ? '<details class="lc-disclosure write-publication">' +
    '<summary>' + (remote ? 'Publication package and Zenodo' : 'Publication package') + '</summary><form data-write-publication>' +
    '<label>Author names, one per line<textarea name="authors" rows="3" maxlength="2000" required></textarea></label>' +
    '<label>License<select name="license"><option value="cc-by-4.0">CC BY 4.0</option><option value="cc0-1.0">CC0 1.0</option></select></label>' +
    (remote ? '<label class="write-check"><input type="checkbox" name="confirm_release"> I approve sending the text-only manuscript, ARRIVE checklist, author details, and citation to a private Zenodo draft. Figures stay in my download.</label>' : '') +
    '<div class="write-actions"><button class="secondary" type="submit" data-write-action="package">Prepare citation package</button>' +
    (remote ? '<button class="secondary" type="submit" data-write-action="zenodo">Create private Zenodo draft</button>' : '') +
    '</div></form></details>' : "";
  return '<div data-write-downloads>' + lcPanel("Manuscript downloads", '<p>' + (accepted ? "All sections have been accepted." :
    "Exports are marked as drafts until you accept every section.") + '</p>' +
    (draft.publication_note ? '<p>' + escapeHTML(draft.publication_note) + '</p>' : '') +
    (warnings ? '<label class="write-check"><input type="checkbox" data-write-export-ack> I reviewed the originality notes before exporting.</label>' : '') +
    '<div class="write-actions">' + links + '</div>' +
    '<details class="lc-disclosure write-receipts"><summary>AI-use disclosure</summary><p>' + escapeHTML(draft.ai_disclosure ||
      "Review the AI-use statement before submission.") + '</p><p>Check the target journal’s AI disclosure policy.</p></details>' + publication +
    '<p class="form-hint" data-write-package-result></p>') + '</div>';
}

function writeView(project, state, base, selected, edits, requestedRun) {
  const draft = state.draft;
  const clinical = project.study_type === "clinical_retrospective";
  const chosen = state.runs?.find(run => run.id === requestedRun);
  if (!draft) {
    return state.runs?.length ? lcPanel("Start with a saved analysis", writeGenerate(state.runs, false, clinical, chosen?.id)) :
      lcPanel(clinical ? "Run a chart-review analysis first" : "Run an analysis first",
        '<p>' + escapeHTML(state.reason || "Save a checked analysis to start writing.") + '</p>' +
        '<a class="primary" href="' + lcHref(project.id, "analyse") + '">Open Analyse</a>');
  }
  if (draft.current === false) {
    const next = state.runs?.length ? writeGenerate(state.runs, true, clinical, chosen?.id) :
      '<a class="primary" href="' + lcHref(project.id, "analyse") + '">Open Analyse</a>';
    return lcPanel("Draft from an earlier study version",
      '<p>The design or evidence changed. Start a manuscript from the current analysis.</p>' + next);
  }
  const active = draft.sections.find(section => section.id === selected) || draft.sections[0];
  const sectionNav = '<nav class="write-tabs" aria-label="Manuscript sections"><ol>' + draft.sections.map(section =>
    '<li><button type="button" data-write-section="' + escapeHTML(section.id) + '"' +
    (active.id === section.id ? ' aria-current="step"' : "") + '>' +
    escapeHTML(section.title || writeLabels[section.id]) + (section.status === "accepted" ? ' <span aria-label="accepted">✓</span>' : "") +
    '</button></li>').join("") + '</ol></nav>';
  const practice = draft.data_kind !== "real" ?
    '<p class="lab-stamp" data-source="synthetic">SYNTHETIC · practice manuscript</p>' : "";
  const switchAnalysis = chosen && chosen.id !== draft.run_id;
  const startNew = switchAnalysis ? lcPanel("Start a draft from the selected analysis",
    '<p>Your current draft uses another analysis. Starting a new draft changes which draft is open.</p>' +
    writeGenerate(state.runs, true, clinical, chosen.id)) : "";
  return startNew + practice + sectionNav + writeSection(base, draft, active, edits.get(active.id), project.id) +
    writeDownloads(base, draft) + (!switchAnalysis && state.runs?.length ? '<details class="lc-disclosure write-receipts">' +
      '<summary>Start a new draft</summary>' + writeGenerate(state.runs, true, clinical) + '</details>' : "");
}

function writeEditorInput(form) {
  const text = form.elements.text.value;
  const style = form.elements.citation_style?.value;
  const methods = form.elements.housing ? Object.fromEntries(Object.keys(writeMethodFields).map(key =>
    [key, form.elements[key].value])) : null;
  return {text, style, methods};
}

function writeDownloadBlob(blob, filename) {
  const href = URL.createObjectURL(blob);
  try {
    const link = document.createElement("a");
    link.href = href;
    link.download = filename;
    link.click();
  } finally {
    setTimeout(() => URL.revokeObjectURL(href), 1000);
  }
}

async function writePublicationDownload(path, payload) {
  const response = await fetch(path, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload)});
  if (!response.ok) {
    const error = await response.json();
    throw new Error(error.error || "The publication package could not be downloaded.");
  }
  writeDownloadBlob(await response.blob(), "manuscript-publication.zip");
  return {};
}

async function writePrivateMarkdown(base, draft, fields, acknowledged) {
  const url = base + "/export/md?revision=" + draft.revision + (acknowledged ? "&acknowledge_originality=1" : "");
  const response = await fetch(url);
  if (!response.ok) throw new Error("Review the draft and its originality notes before downloading.");
  const markdown = await response.text();
  const edits = [];
  const offsets = new Map();
  for (const field of fields) {
    const value = field.value.trim();
    const marker = draft.private_result_placeholders[Number(field.dataset.privateEstimate)].marker;
    const start = markdown.indexOf(marker, offsets.get(marker) || 0);
    if (start < 0) throw new Error("Reopen the current draft to match its protected result placeholders.");
    const end = start + marker.length;
    offsets.set(marker, end);
    if (value) edits.push({start, end, value});
  }
  let completed = markdown;
  for (const {start, end, value} of edits.sort((a, b) => b.start - a.start)) {
    completed = completed.slice(0, start) + value + completed.slice(end);
  }
  writeDownloadBlob(new Blob([completed], {type:"text/markdown;charset=utf-8"}), "manuscript-private.md");
}

function openWriteTarget(target) {
  const host = content.querySelector(".write-page");
  if (!host) return;
  if (target === "start") host.querySelector("[data-write-generate] [name=run_id]")?.focus();
  else if (target === "downloads") {
    const heading = host.querySelector("[data-write-downloads] h2");
    if (!heading) return;
    heading.tabIndex = -1;
    heading.focus();
  } else [...host.querySelectorAll("[data-write-section]")].find(tab => tab.dataset.writeSection === target)?.click();
}

async function openWriteStage(project, live, requestedRun) {
  const base = lcPath(project.id, "/write");
  let state = await api(base);
  if (!live()) return;
  let selected = state.draft?.sections?.[0]?.id || "figures";
  let pending = false, timer;
  const edits = new Map();
  content.innerHTML = lcHeader(project, "Start with the results, then write the paper.", "write") +
    '<div class="write-page"><p role="status" data-write-status></p><p role="alert" class="form-error"></p>' +
    '<div data-write-view></div></div>';
  const host = content.querySelector(".write-page"), view = host.querySelector("[data-write-view]");
  const status = host.querySelector("[data-write-status]"), error = host.querySelector("[role=alert]");
  const viewing = () => live() && host.isConnected;
  const section = () => state.draft?.sections.find(item => item.id === selected);
  const activeJob = () => ["queued", "running", "in progress"].includes(state.job?.status);

  function paint(focus = false) {
    view.innerHTML = writeView(project, state, base, selected, edits, requestedRun);
    const headline = content.querySelector(".lc-stage-hero h1");
    if (state.draft?.sections.every(item => item.status === "accepted")) {
      headline.textContent = "Your manuscript sections are accepted.";
      const stamp = content.querySelector("[data-stage-stamp]");
      if (state.draft.publication_ready && stamp && !stamp.textContent) stampStageDone("write");
    } else {
      headline.textContent = "Start with the results, then write the paper.";
    }
    host.querySelector('[data-write-form] [data-write-action="accept"]')?.toggleAttribute("disabled", edits.has(selected));
    if (focus) host.querySelector("#write-section-title")?.focus();
    watchJob();
  }

  function watchJob() {
    clearTimeout(timer);
    if (!activeJob() || !viewing()) return;
    status.textContent = state.job.label || state.job.message || "Checking the wording…";
    timer = setTimeout(async () => {
      if (!viewing() || pending) { watchJob(); return; }
      try {
        const next = await api(base);
        if (!viewing()) return;
        state = next;
        if (!activeJob()) {
          status.textContent = state.job?.message || "Wording check finished.";
          if (state.job?.status === "failed") error.textContent = state.job.error || status.textContent;
          paint();
        } else watchJob();
      } catch (problem) {
        if (viewing()) error.textContent = problem.message;
      }
    }, 650);
  }

  async function action(path, payload, {clearEdit = false, success = ""} = {}) {
    if (pending || !viewing()) return;
    pending = true;
    error.textContent = "";
    status.textContent = "Saving your manuscript…";
    const controls = [...view.querySelectorAll("button:not(:disabled)")];
    controls.forEach(button => { button.disabled = true; });
    try {
      const next = path === "package" ? await writePublicationDownload(base + "/" + path, payload) :
        await api(base + "/" + path, payload);
      if (!viewing()) return;
      if (path === "generate") {
        edits.clear();
        selected = next.draft?.sections?.[0]?.id || "figures";
        requestedRun = next.draft?.run_id;
      } else if (clearEdit) edits.delete(selected);
      if (next.draft || next.runs) {
        state = next;
        status.textContent = success;
        paint(path === "generate" || path === "accept");
        void mountEvo(project, "write", viewing);
      } else {
        status.textContent = success;
        const message = view.querySelector("[data-write-package-result]");
        if (message) {
          message.textContent = next.message || success;
          if (typeof next.draft_url === "string" && next.draft_url.startsWith("https://")) {
            const link = document.createElement("a");
            link.href = next.draft_url;
            link.rel = "noopener noreferrer";
            link.target = "_blank";
            link.textContent = "Open the Zenodo draft";
            message.append(" ", link);
          }
        }
      }
    } catch (problem) {
      if (viewing()) error.textContent = problem.message;
    } finally {
      pending = false;
      controls.forEach(button => { button.disabled = false; });
    }
  }

  function updateEditing(form) {
    const edit = writeEditorInput(form);
    const sameMethods = !edit.methods || Object.keys(edit.methods).every(key =>
      edit.methods[key] === (state.draft.methods_details?.[key] || ""));
    if (edit.text !== writeText(section()) || (edit.style && edit.style !== state.draft.citation_style) || !sameMethods) {
      edits.set(selected, edit);
    } else edits.delete(selected);
    form.querySelector('[data-write-action="accept"]')?.toggleAttribute("disabled", edits.has(selected));
    form.querySelector("[data-write-edit-note]").textContent = edits.has(selected) ? "Save your changes before accepting." : "";
  }

  host.addEventListener("input", event => {
    const form = event.target.closest("[data-write-form]");
    if (form && event.target.name !== "acknowledge_originality") updateEditing(form);
  });

  host.addEventListener("click", async event => {
    const control = event.target.closest("button, [data-write-export]");
    if (!control) return;
    if (control.matches("[data-write-private-copy]")) {
      if (edits.has(selected)) { error.textContent = "Save your shared draft edits before downloading."; return; }
      const fields = view.querySelectorAll("[data-private-estimate]");
      const ack = view.querySelector("[data-write-export-ack]");
      if (ack && !ack.checked) { error.textContent = "Review the originality notes before downloading."; ack.focus(); return; }
      await globalThis.evoStageTrigger?.(project.id, "write", "before_export");
      try { await writePrivateMarkdown(base, state.draft, fields, ack?.checked); }
      catch (problem) { if (viewing()) error.textContent = problem.message; }
    } else if (control.matches("[data-write-export]")) {
      event.preventDefault();
      const ack = view.querySelector("[data-write-export-ack]");
      if (ack && !ack.checked) {
        error.textContent = "Review the originality notes before downloading.";
        ack.focus();
      } else {
        const href = new URL(control.href);
        if (ack?.checked) href.searchParams.set("acknowledge_originality", "1");
        await globalThis.evoStageTrigger?.(project.id, "write", "before_export");
        const download = document.createElement("a");
        download.href = href.href;
        download.download = control.download;
        download.click();
      }
    } else if (control.dataset.writeSection) {
      selected = control.dataset.writeSection;
      paint(true);
    } else if (control.dataset.writeCite) {
      const field = view.querySelector("textarea[name=text]");
      const start = field.selectionStart;
      field.setRangeText((start && !/\s/.test(field.value[start - 1]) ? " " : "") + "[PMID " +
        control.dataset.writeCite + "]", start, field.selectionEnd, "end");
      field.focus();
      updateEditing(field.form);
    } else if (control.dataset.writeAction === "polish") {
      if (edits.has(selected)) { error.textContent = "Save your changes before asking Evo to polish."; return; }
      action("polish", {revision: state.draft.revision, section: selected,
        paragraph_id: control.closest("fieldset").querySelector("select").value}, {success: "Checking the wording…"});
    } else if (control.dataset.writeAction === "outline") {
      action("polish", {revision: state.draft.revision, section: selected, mode: "outline"},
        {success: "Checking the outline…"});
    }
  });

  host.addEventListener("submit", async event => {
    const form = event.target;
    if (!form.matches("[data-write-form], [data-write-generate], [data-write-publication]")) return;
    event.preventDefault();
    const data = new FormData(form);
    const verb = event.submitter?.dataset.writeAction || "save";
    if (form.matches("[data-write-generate]")) {
      action("generate", {run_id: data.get("run_id"), citation_style: data.get("citation_style"),
        ...(state.draft ? {revision: state.draft.revision, new_draft: true} : {})}, {success: "Draft created."});
    } else if (form.matches("[data-write-publication]")) {
      if (verb === "zenodo" && !data.has("confirm_release")) {
        error.textContent = "Approve sending the package before creating the private Zenodo draft.";
        form.elements.confirm_release.focus();
        return;
      }
      const names = String(data.get("authors") || "").split(/\r?\n/).map(name => name.trim()).filter(Boolean);
      const payload = {revision: state.draft.revision, authors: names.map(name => ({name})), license: data.get("license")};
      const ack = view.querySelector("[data-write-export-ack]");
      if (ack && !ack.checked) {
        error.textContent = "Review the originality notes before preparing the publication package.";
        ack.focus();
        return;
      }
      if (ack?.checked) payload.acknowledge_originality = true;
      if (verb === "zenodo") payload.confirm_release = true;
      await globalThis.evoStageTrigger?.(project.id, "write", "before_export");
      action(verb, payload, {success: verb === "zenodo" ? "Private Zenodo draft created." : "Citation package prepared."});
    } else {
      const payload = {revision: state.draft.revision, section: selected};
      if (verb === "accept") {
        if (edits.has(selected)) { error.textContent = "Save your changes before accepting."; return; }
        if (data.has("acknowledge_originality")) payload.acknowledge_originality = true;
      } else {
        const edit = writeEditorInput(form);
        if (selected === "results" && state.draft.private_result_placeholders?.some(slot => !edit.text.includes(slot.marker))) {
          error.textContent = "Keep each placeholder in the shared draft. Enter exact estimates in the private copy below.";
          return;
        }
        if (!section().read_only) payload.text = edit.text;
        if (edit.style) payload.citation_style = edit.style;
        if (edit.methods) payload.methods_details = edit.methods;
      }
      action(verb, payload, {clearEdit: true, success: verb === "accept" ? "Section accepted." : "Draft saved."});
    }
  });

  paint();
}
