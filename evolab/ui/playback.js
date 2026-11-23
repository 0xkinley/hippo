"use strict";

function playbackModel(run, version, records) {
  const predictions = run.predictions || {};
  const design = version?.version === run.version ? version.design : null;
  const arms = design?.arms || [];
  const names = [...new Set([run.control,...arms.map(a => a.name),...Object.keys(predictions)].filter(Boolean))];
  const matchingRows = new Map((records?.quantitative || []).filter(row => row.revision).map(row => [row.revision,row]));
  const groups = names.map(name => {
    const p = Object.hasOwn(predictions,name) ? predictions[name] : {};
    const arm = arms.find(a => a.name === name);
    const dose = p.query ? p.query.dose_mg_kg : arm?.cumulative_dose_mg_kg;
    // Component-only evidence cannot be displayed as a measured response to the combination.
    const sources = (p.case === "additive" ? [] : p.records || [])
      .filter(r => Number.isFinite(r.day) && r.day >= 0 && Number.isFinite(r.effect))
      .map(r => {
        const row = matchingRows.get(r.revision);
        // Older runs can recover operands only from the same saved source revision.
        const inputs = r.record_type ? r : row && row.pmid === r.pmid && row.day === r.day &&
          row.effect === r.effect && row.dose_mg_kg === r.dose_mg_kg ? row : r;
        const paired = inputs.record_type === "arms" && Number.isFinite(inputs.control_mean) &&
          Number.isFinite(inputs.treated_mean) ? inputs : null;
        return {...inputs,...r,paired};
      }).sort((a,b) => a.day-b.day);
    const doseMatches = sources.filter(r => (r.dose_mg_kg ?? null) === (dose ?? null) && r.dose_status !== "unreported");
    const observations = doseMatches.filter(r => r.day <= run.day);
    const measured = doseMatches[0] || sources[0];
    const knownDoseDifference = !doseMatches.length && Number.isFinite(dose) && Number.isFinite(measured?.dose_mg_kg) &&
      sources.every(r => r.dose_mg_kg === measured.dose_mg_kg);
    const singleVisit = p.status === "outside the evidence" && measured?.pmid && (doseMatches.length || knownDoseDifference) &&
      sources.every(r => r.pmid === measured.pmid && r.day === measured.day) ? measured : null;
    const sample = (run.cohort_count ? run.cohort_preview || [] : [])
      .filter(row => row.group === name && Number.isFinite(row.value)).map(row => row.value);
    const exposure = p.query ? [p.query.exposure,p.query.coexposure] : [arm?.intervention,arm?.coexposure];
    const omitted = arm?.intervention && arm.coexposure && p.query?.exposure && !p.query.coexposure;
    const displayName = omitted ? p.query.exposure + " (co-exposure omitted)" : name;
    return {name, displayName, reference:name === run.control, sources, observations, singleVisit, sample, forecast:forecastState(p) === "available",
      effect:p.effect, interval:p.prediction_interval, conditional:p.case === "additive", scale:measurementScales[p.scale] || p.scale || "",
      scaleKey:p.scale, unit:p.unit || "", exposure:exposure.filter(Boolean).join(" + "), dose, reason:p.reason || ""};
  });
  const visits = [...new Set(groups.flatMap(g => g.observations.map(o => o.day)))].sort((a,b) => a-b);
  const chosen = groups.findIndex(g => !g.reference && g.name === arms[run.arm]?.name);
  return {day:run.day,groups,visits,endpoint:run.endpoint,control:run.control,cohortCount:run.cohort_count || 0,
    selected:chosen >= 0 ? chosen : Math.max(0,groups.findIndex(g => !g.reference)),
    specimen:design?.species || "mouse",strain:design?.strain || ""};
}

function playbackSource(record) {
  const id = String(record.pmid ?? "");
  if (!id) return "";
  return /^\d+$/.test(id) ? '<a href="https://pubmed.ncbi.nlm.nih.gov/' + id +
    '/" target="_blank" rel="noopener noreferrer">PMID ' + id + '</a>' : escapeHTML(id);
}

function observationsAt(group, day) {
  return group.observations.filter(r => r.day === day);
}

function playbackEF(model) {
  return /^(?:(?:left ventricular|lv)\s+)?ejection fraction(?:\s*\((?:lv)?ef\))?(?:\s*\(%\))?$|^(?:lv)?ef$/i.test(model.endpoint.trim());
}

function sourceNumber(value) {
  return value !== 0 && Math.abs(value) < 0.001 ? value.toExponential(2) : mouseNumber(value);
}

function signedMeasurement(value) {
  return value === 0 ? "0" : (value < 0 ? "−" : "+") + sourceNumber(Math.abs(value));
}

function playbackReadout(model, group, day) {
  const visit = observationsAt(group,day);
  const atTarget = day === model.day;
  const unit = escapeHTML(group.scale.toLowerCase());
  const settings = ["Requested day " + mouseNumber(model.day),group.exposure,
    Number.isFinite(group.dose) ? mouseNumber(group.dose) + " mg/kg cumulative" : ""].filter(Boolean);
  let html = '<p class="lab-subtitle">' + escapeHTML(settings.join(" · ")) + '</p>';
  const source = group.singleVisit;
  const otherDose = Number.isFinite(source?.dose_mg_kg) && source.dose_mg_kg !== group.dose;
  const showSource = source && (source.day !== model.day || otherDose);
  if (atTarget || (!visit.length && showSource)) {
    html += '<p class="lab-source">' + (group.conditional ? 'Conditional forecast' : 'Forecast') + ' · Day ' + mouseNumber(model.day) + '</p>';
    if (group.forecast) {
      html += '<strong class="lab-specimen-observation">' + signedMeasurement(group.effect) + '</strong> <span class="lab-specimen-unit">' + unit +
        '</span><p class="lab-specimen-note">Compared with ' + escapeHTML(model.control) + ' · 95% prediction interval ' +
        group.interval.map(mouseNumber).join(' to ') + '.</p>';
    } else {
      html += '<strong class="lab-result-status">No forecast available</strong>';
      if (showSource) {
        const sourceVisit = 'day ' + mouseNumber(source.day) + (otherDose ? ' at ' + mouseNumber(source.dose_mg_kg) + ' mg/kg' : '');
        const targetVisit = 'day ' + mouseNumber(model.day) + (otherDose ? ' at ' + mouseNumber(group.dose) + ' mg/kg' : '');
        const buttonText = otherDose ? 'See study result at ' + mouseNumber(source.dose_mg_kg) + ' mg/kg' : 'See ' + sourceVisit + ' result';
        html += '<p class="lab-specimen-note">This study only measured ' + sourceVisit + ', so we can’t predict ' + targetVisit +
          '.' + (otherDose ? ' One measured dose cannot establish how the response changes with dose.' : '') +
          '</p><button type="button" class="lab-result-link" data-result-day="' + source.day + '">' + buttonText + '</button>';
      } else {
        html += '<p class="lab-specimen-note">' +
          escapeHTML(group.reason || 'The saved evidence could not support an estimate for these settings.') + '</p>';
      }
    }
  }
  for (const r of visit) {
    const amount = group.scaleKey === "percentage_points" && Math.abs(r.effect) >= 0.1 ? Math.round(r.effect * 10) / 10 : r.effect;
    html += '<p class="lab-source">Observed group difference · Day ' + mouseNumber(r.day) +
      '</p><strong class="lab-specimen-observation">' + signedMeasurement(amount) + '</strong> <span class="lab-specimen-unit">' + unit +
      '</span><p class="lab-specimen-note">' + escapeHTML(group.exposure || group.displayName) + ' compared with ' +
      escapeHTML(model.control) + '.</p><small class="lab-source">' + playbackSource(r) + '</small>';
  }
  if (!atTarget && !visit.length && !showSource) {
    html += '<strong class="lab-result-status">No measurement at this time</strong><p class="lab-specimen-note">The timeline shows a value only on a recorded visit at the selected dose.</p>';
  }
  return html;
}

function sourceCalculation(model, group, record) {
  const pair = record.paired;
  const sourceUnit = pair?.unit === "%" ? "%" : pair?.unit ? " " + pair.unit : "";
  const unit = group.scaleKey === "percent_change" ? "%" : group.scale.toLowerCase();
  let formula = "", operands = "";
  if (pair) {
    let treated = sourceNumber(pair.treated_mean), control = sourceNumber(pair.control_mean);
    if (treated === control && pair.treated_mean !== pair.control_mean) {
      treated = String(pair.treated_mean);
      control = String(pair.control_mean);
    }
    if (group.scaleKey === "percentage_points") formula = treated + "% − " + control + "%";
    if (group.scaleKey === "log2_fold") formula = "log₂(" + treated + " / " + control + ")";
    if (group.scaleKey === "percent_change") formula = "100 × (" + treated + " / " + control + " − 1)";
    const line = (label,key,mean) => '<div><dt>' + escapeHTML(label) + '</dt><dd>' + escapeHTML(mean + sourceUnit) +
      (Number.isInteger(pair[key + "_n"]) ? ' <small>(n = ' + pair[key + "_n"] + ')</small>' : '') + '</dd></div>';
    operands = '<dl class="lab-operands">' + line([record.exposure,record.coexposure].filter(Boolean).join(" + ") ||
      group.exposure || group.displayName,"treated",treated) + line(record.comparator || model.control,"control",control) + '</dl>';
  } else if (record.record_type === "fold_change" && Number.isFinite(record.value)) {
    formula = "log₂(" + sourceNumber(record.value) + ")";
  }
  const result = signedMeasurement(record.effect) + " " + unit;
  const method = formula ? '<p class="lab-equation">' + escapeHTML(formula + " ≈ " + result) + '</p>' :
    '<p class="lab-equation">' + escapeHTML(result) + '</p><p class="lab-calc-note">' +
    (record.record_type === "effect" || record.record_type === "percent_change" ?
      'The source supplies this contrast directly.' : 'The saved source contains the contrast. Its underlying group means are unavailable.') + '</p>';
  const conditions = ["Day " + mouseNumber(record.day),Number.isFinite(record.dose_mg_kg) ?
    mouseNumber(record.dose_mg_kg) + " mg/kg cumulative" : record.dose_status === "unreported" ? "Dose unreported" : "",
    record.strain,record.sex].filter(Boolean);
  return '<article class="lab-calculation"><h4>' + escapeHTML(conditions.join(" · ")) + '</h4>' + operands + method +
    '<p class="lab-calc-note">' + [playbackSource(record),escapeHTML(record.by || ""),escapeHTML(record.locator || "")].filter(Boolean).join(' · ') + '</p></article>';
}

function playbackCalculations(model, group, day) {
  if (!group.sources.length) return "";
  const visit = observationsAt(group,day);
  const sources = visit.length ? visit : group.sources;
  const label = visit.length ? "Source calculation" : "Inspect source measurements";
  const dates = [...new Set(sources.map(r => r.day))];
  const context = dates.length === 1 ? " · Day " + mouseNumber(dates[0]) : " · " + sources.length + " records";
  return '<details class="lab-calculations"' + (visit.length ? ' open' : '') + '><summary>' + label + context +
    '</summary><div>' + sources.map(r => sourceCalculation(model,group,r)).join("") +
    '<p class="lab-calc-note">These figures come from the measured animals. Changing the virtual group size or random seed leaves the source measurements unchanged.</p></div></details>';
}

function measuredEF(model, group, day) {
  if (!playbackEF(model) || group.scaleKey !== "percentage_points") return null;
  const visit = observationsAt(group,day);
  const pair = visit.length === 1 ? visit[0].paired : null;
  if (!pair || !["%","percent","percentage"].includes(String(pair.unit).trim().toLowerCase()) ||
      [pair.control_mean,pair.treated_mean].some(x => x < 0 || x > 100)) return null;
  return pair;
}

function chamberGraphic(ef) {
  return '<svg class="lab-chamber" viewBox="0 0 100 82" aria-hidden="true"><path class="lab-wall" d="M29 9 C16 16 14 33 21 53 Q31 75 49 77 Q69 76 80 48 C88 24 73 11 63 9 Q45 3 29 9Z"/>' +
    '<path class="lab-cavity" style="--systole:' + Math.sqrt(1 - ef/100) +
    '" d="M31 17 C21 24 21 37 28 51 Q38 66 49 69 Q63 66 73 45 C78 30 70 20 60 17 Q45 12 31 17Z"/></svg>';
}

function playbackHeart(model, group, day) {
  const pair = measuredEF(model,group,day);
  if (!pair) return "";
  const chamber = (name,ef,n) => '<div class="lab-beat"><span class="lab-beat-name">' + escapeHTML(name) + '</span>' +
    chamberGraphic(ef) +
    '<strong>' + mouseNumber(Math.round(ef*10)/10) + '%</strong>' + (Number.isInteger(n) ? '<small>n = ' + n + '</small>' : '') + '</div>';
  return '<section class="lab-physiology" data-beating="false" aria-label="Illustrated ejection fraction comparison">' +
    '<h3>Left ventricular emptying</h3><p class="lab-phys-note">Day ' + mouseNumber(pair.day) +
    ' group means. Each chamber starts at the same normalized volume. The shaded area shows the fraction of blood remaining during one slowed, schematic beat.</p>' +
    '<div class="lab-beats">' + chamber(model.control,pair.control_mean,pair.control_n) + chamber(group.displayName,pair.treated_mean,pair.treated_n) + '</div>' +
    '<button class="quiet" type="button" data-beat-toggle>Play illustrated beat</button></section>';
}

function mousePlayback(run, version, records, model = playbackModel(run,version,records)) {
  const timelineDays = [...new Set([0,...model.visits,model.day])];
  const group = model.groups[model.selected];
  const initialDay = model.day;
  const specimenInfo = [model.strain,model.specimen].filter(Boolean).join(" ");
  const mouse = /^(?:mouse|mice|mus musculus)$/i.test(model.specimen);
  const rows = model.groups.flatMap(g => g.observations.map(r => '<tr><th scope="row">' + escapeHTML(g.displayName) + '</th><td>' +
    mouseNumber(r.day) + '</td><td>' + mouseNumber(r.effect) + ' ' + escapeHTML(g.scale.toLowerCase()) + '</td><td>' + playbackSource(r) + '</td></tr>'));
  const sampleGroups = model.groups.filter(g => g.sample.length);
  return '<section class="panel sim-playback" data-playback aria-labelledby="sim-play-title" tabindex="-1"><header class="lab-head">' +
    '<div class="lab-heading"><span class="lab-meta">Locked design v' + escapeHTML(run.version) + ' · ' + escapeHTML(specimenInfo) +
    '</span><h2 id="sim-play-title">' + escapeHTML(model.endpoint) + '</h2><p class="lab-subtitle">Intervention response relative to ' +
    escapeHTML(model.control) + '</p></div></header>' + (run.sources_changed ? '<p class="lab-caption">This replay uses the evidence saved with the run. The current sources have changed.</p>' : '') +
    '<div class="lab-specimen"><figure class="lab-specimen-plate"><div class="lab-image-frame">' + (mouse ? '<img class="lab-mouse-image" src="/lab-mouse.webp" alt="Illustrated laboratory mouse in side view">' : '') +
    (mouse && playbackEF(model) ? '<span class="lab-callout">Heart</span><span class="lab-organ-window" data-lab-organ hidden aria-hidden="true"></span>' : '') + '</div><figcaption>' +
    (mouse ? 'Illustrative specimen' : escapeHTML(specimenInfo)) + '</figcaption></figure>' +
    '<div class="lab-specimen-readout"><label class="lab-group-select">Study group<select data-play-group>' +
    model.groups.map((g,i) => g.reference ? '' : '<option value="' + i + '"' + (i === model.selected ? ' selected' : '') + '>' + escapeHTML(g.displayName) + '</option>').join("") +
    '</select></label><div data-lab-readout tabindex="-1">' + (group ? playbackReadout(model,group,initialDay) : '') + '</div>' +
    (version?.design ? '<button type="button" class="quiet" data-edit-scenario>Adjust exposure settings</button>' : '') + '</div></div>' +
    '<div data-lab-calculations>' + (group ? playbackCalculations(model,group,initialDay) : '') + '</div>' +
    '<div class="lab-toolbar"><button type="button" data-play-toggle>Play</button><label class="lab-scrub"><output data-play-day>Day ' + mouseNumber(initialDay) +
    '</output><input type="range" aria-label="Study day" min="0" max="10000" value="0"></label>' +
    '<label>Speed <select data-play-speed><option value="0.5">0.5×</option><option value="1" selected>1×</option><option value="2">2×</option></select></label></div>' +
    '<div class="lab-events" aria-label="Study visits">' + timelineDays.map(d => '<button type="button" data-lab-event="' + d + '">Day ' + mouseNumber(d) +
      ' · ' + (model.visits.includes(d) ? 'Measurement' : d === model.day ? 'Forecast' : 'Start') + '</button>').join("") + '</div>' +
    '<p class="lab-caption" data-play-caption></p><div data-lab-heart>' + (group ? playbackHeart(model,group,initialDay) : '') + '</div>' +
    '<details class="lab-register"><summary>Effect plot and source measurements</summary>' + playbackFigure(model) +
    (rows.length ? '<div class="lab-table-wrap"><table class="lab-table"><caption>Published group differences from ' + escapeHTML(model.control) +
    '</caption><thead><tr><th>Study group</th><th>Day</th><th>Effect</th><th>Source</th></tr></thead><tbody>' + rows.join("") + '</tbody></table></div>' : '') + '</details>' +
    (sampleGroups.length ? '<details class="lab-samples" data-play-samples hidden><summary>Simulated individual outcomes</summary><p>First available values, up to 12 per group, from the saved cohort.</p>' +
      sampleGroups.map(g => '<p><strong>' + escapeHTML(g.displayName) + '</strong> · ' + g.sample.map(mouseNumber).join(', ') + ' ' + escapeHTML(g.unit) + '</p>').join('') + '</details>' : '') +
    '<footer class="lab-footer"><button class="quiet" type="button" data-sim-view-result>Full simulation results ↓</button></footer></section>';
}

function mountMousePlayback(slot, run, version, startFromBeginning, records) {
  const model = playbackModel(run,version,records);
  slot.innerHTML = mousePlayback(run,version,records,model);
  const root = slot.firstElementChild;
  const slider = root.querySelector('input[type="range"]'), toggle = root.querySelector("[data-play-toggle]");
  const speed = root.querySelector("[data-play-speed]"), groupSelect = root.querySelector("[data-play-group]");
  const dayLabel = root.querySelector("[data-play-day]"), caption = root.querySelector("[data-play-caption]");
  const readout = root.querySelector("[data-lab-readout]"), heart = root.querySelector("[data-lab-heart]");
  const calculations = root.querySelector("[data-lab-calculations]");
  const samples = root.querySelector("[data-play-samples]"), organ = root.querySelector("[data-lab-organ]");
  const cursors = [...root.querySelectorAll("[data-figure-cursor]")], marks = [...root.querySelectorAll("[data-reveal-day]")];
  const events = [...root.querySelectorAll("[data-lab-event]")];
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const seconds = Math.max(12,Math.min(150,2*model.day));
  let group = model.groups[model.selected];
  const animateRun = startFromBeginning && group?.forecast && !reduced;
  let day = animateRun ? 0 : model.day;
  let playing = false, frame = 0, previousTime = 0, lastVisitKey = "", beatEnabled = !reduced;

  function syncBeat() {
    const diagram = heart.firstElementChild;
    if (!diagram) return;
    if (organ) organ.dataset.beating = String(beatEnabled);
    diagram.dataset.beating = String(beatEnabled);
    diagram.querySelector("[data-beat-toggle]").textContent = beatEnabled ? "Pause illustrated beat" : "Play illustrated beat";
  }

  function render() {
    const fraction = model.day ? day/model.day : 1;
    slider.value = String(Math.round(fraction*10000));
    const onVisit = model.visits.includes(day);
    const atEnd = day >= model.day;
    const displayDay = onVisit || atEnd ? day : Math.floor(day*10)/10;
    const label = "Day " + mouseNumber(displayDay) + " / " + mouseNumber(model.day);
    dayLabel.textContent = label;
    slider.setAttribute("aria-valuetext",label);
    toggle.textContent = playing ? "Pause" : atEnd && model.day ? "Replay" : day > 0 ? "Continue" : "Play";
    toggle.disabled = slider.disabled = model.day === 0;
    for (const cursor of cursors) {
      const x = Number(cursor.dataset.x0) + (Number(cursor.dataset.x1)-Number(cursor.dataset.x0))*fraction;
      cursor.setAttribute("x1",x); cursor.setAttribute("x2",x);
    }
    for (const mark of marks) mark.setAttribute("data-revealed",String(Number(mark.dataset.revealDay) <= day));
    for (const event of events) event.setAttribute("aria-pressed",String(Number(event.dataset.labEvent) === day));
    if (samples) samples.hidden = !atEnd;
    if (!group) return;
    const visit = observationsAt(group,day);
    const key = [groupSelect.value,visit.at(-1)?.day,atEnd].join("/");
    if (lastVisitKey !== key) {
      lastVisitKey = key;
      readout.innerHTML = playbackReadout(model,group,day);
      calculations.innerHTML = playbackCalculations(model,group,day);
      heart.innerHTML = playbackHeart(model,group,day);
      if (organ) {
        const pair = measuredEF(model,group,day);
        organ.innerHTML = pair ? chamberGraphic(pair.treated_mean) : "";
        organ.hidden = !pair;
      }
      syncBeat();
    }
    if (atEnd) {
      caption.textContent = model.cohortCount ? mouseNumber(model.cohortCount) + " virtual animals in the saved cohort." :
        "This run generated 0 virtual animals.";
    } else if (!model.visits.length && !group.forecast) {
      caption.textContent = "No measured visits at the selected settings appear on this timeline.";
    } else if (onVisit && !playing && visit.length) {
      caption.textContent = "Paused at a published measurement. Select a group to compare its response, or continue to the next visit.";
    } else {
      caption.textContent = "At 1×, the study spans " + seconds + " seconds of playback. The timeline pauses at each measured visit.";
    }
  }
  function pause() {
    playing = false;
    cancelAnimationFrame(frame);
  }
  function tick(now) {
    if (!root.isConnected || !playing) return;
    const next = Math.min(model.day, day + Math.max(0,now-previousTime)*model.day*Number(speed.value)/(1000*seconds));
    previousTime = now;
    const stop = model.visits.find(v => v > day && v <= next);
    day = stop ?? next;
    if (stop !== undefined || day === model.day) pause();
    render();
    if (playing) frame = requestAnimationFrame(tick);
  }
  function play() {
    if (model.day <= 0) return;
    if (day >= model.day) day = 0;
    playing = true;
    previousTime = performance.now();
    render();
    frame = requestAnimationFrame(tick);
  }
  toggle.addEventListener("click",() => {
    if (playing) { pause(); render(); } else play();
  });
  slider.addEventListener("input",() => {
    pause();
    const scrubDay = model.day*slider.valueAsNumber/10000;
    day = model.visits.find(v => Math.abs(v-scrubDay) <= model.day/20000) ?? scrubDay;
    render();
  });
  groupSelect.addEventListener("change",() => {
    group = model.groups[Number(groupSelect.value)];
    pause(); render();
  });
  root.addEventListener("click",e => {
    const visit = e.target.closest("[data-lab-event], [data-result-day]");
    if (visit) {
      pause();
      const resultLink = visit.hasAttribute("data-result-day");
      const requestedDay = Number(visit.dataset.resultDay ?? visit.dataset.labEvent);
      if (resultLink && !observationsAt(group,requestedDay).length) {
        // A different dose or later visit belongs in the source details.
        render();
        const details = calculations.querySelector("details");
        details.open = true;
        details.querySelector("summary").focus();
      } else {
        day = requestedDay;
        render();
        if (resultLink) readout.focus();
      }
    } else if (e.target.closest("[data-beat-toggle]")) { beatEnabled = !beatEnabled; syncBeat(); }
  });
  render();
  if (animateRun) play();
}
