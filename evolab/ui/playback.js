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

function virtualMouseIllustration(heart) {
  return '<div class="sim-illustration" data-heart-activity="still"><svg viewBox="0 0 360 208" role="img" ' +
    'aria-label="' + (heart ? 'Schematic mouse with the heart highlighted' : 'Illustrated mouse') + '">' +
    '<ellipse class="sim-mouse-shadow" cx="186" cy="171" rx="127" ry="12"/>' +
    '<path class="sim-mouse-tail" d="M118 134 C73 154 31 147 26 119 C20 86 65 74 62 59 C59 49 42 53 39 61"/>' +
    '<path class="sim-mouse-fur" d="M108 147C88 137 84 118 96 97C109 72 158 57 195 70C218 77 230 92 240 100' +
    'C249 90 263 86 275 90C287 94 295 108 305 115L326 127C329 130 325 135 320 136L302 140C291 144 283 150 266 149' +
    'L253 164C248 170 225 170 223 164L229 153C193 160 153 166 123 160C113 160 107 156 108 147Z"/>' +
    '<path class="sim-mouse-ear" d="M251 105C233 99 221 85 224 70C226 57 241 55 251 64C262 74 264 89 260 96"/>' +
    '<path class="sim-mouse-earline" d="M246 89C237 84 233 76 237 71C240 67 246 73 249 81"/>' +
    '<path class="sim-mouse-line" d="M126 150C127 135 139 130 151 132M279 123Q284 120 289 122' +
    'M294 133L314 123M297 136L322 140M294 140L310 150M228 154L237 157"/>' +
    '<circle class="sim-mouse-ink" cx="286" cy="111" r="5"/><circle cx="287" cy="109.5" r="1.5" fill="#fff"/>' +
    '<circle class="sim-mouse-ink" cx="325" cy="127" r="4"/>' +
    (heart ? '<g class="sim-mouse-organ" aria-hidden="true">' +
      '<circle class="sim-heart-range" cx="230" cy="128" r="24"/><circle class="sim-heart-halo" cx="230" cy="128" r="17"/>' +
      '<path class="sim-mouse-heart" d="M230 140C226 137 216 130 219 123C220 118 226 117 230 122' +
      'C234 117 240 118 242 123C244 130 234 137 230 140Z"/></g>' : '') +
    '</svg></div>';
}

function mountVirtualMouse(root, preview, version, frame) {
  const heart = playbackEF(preview);
  const mouse = /^(?:mouse|mice|mus musculus)$/i.test(version.design.species);
  const prediction = preview.prediction;
  const matched = forecastState(prediction) === "available";
  const caption = mouse ? 'Schematic mouse' + (heart ? ' · heart highlighted' : '') : '';
  const visits = matched ? [{day: preview.day, effect: prediction.effect, interval: prediction.prediction_interval, mode: prediction.case},
    ...(preview.options || []).filter(option => option.kind === "forecast" && option.dose === prediction.query.dose_mg_kg &&
      Number.isFinite(option.effect) && option.prediction_interval?.every(Number.isFinite))
      .map(option => ({day: option.day, effect: option.effect, interval: option.prediction_interval, mode: option.case}))] : [];
  visits.sort((a, b) => a.day - b.day);
  root.innerHTML = (mouse ? '<figure>' + virtualMouseIllustration(heart) + '<figcaption>' + caption + '</figcaption></figure>' : '') +
    (visits.length > 1 || visits.length && mouse && heart ?
      '<div class="sim-replay"><button class="secondary" type="button" data-sim-replay>Replay forecast</button>' +
      (visits.length > 1 ? '<label>Forecast visit <input type="range" min="0" max="' + (visits.length - 1) +
        '" step="1"></label><output></output>' : '') + '</div>' : '');
  if (!matched || !frame) return;
  const replay = root.querySelector("[data-sim-replay]");
  if (!replay) return;
  const illustration = root.querySelector(".sim-illustration");
  const slider = root.querySelector('input[type="range"]');
  const day = root.querySelector("output");
  const scale = (measurementScales[prediction.scale] || prediction.scale || "").toLowerCase();
  const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const initial = visits.findIndex(visit => visit.day === preview.day);
  const magnitude = Math.max(1, ...visits.flatMap(visit => [Math.abs(visit.effect), ...visit.interval.map(Math.abs)]));
  let index = initial, timer = 0, playing = false;
  if (motion.matches && !slider) {
    replay.hidden = true;
    return;
  }
  if (motion.matches) replay.textContent = "Next forecast visit";

  function show() {
    const visit = visits[index];
    frame.innerHTML = (visits.length > 1 ? '<p>Forecast on day ' + mouseNumber(visit.day) + '</p>' : '') +
      simForecastBars(visit.effect, visit.interval, scale, visit.mode);
    if (slider) {
      slider.value = String(index);
      day.textContent = "Day " + mouseNumber(visit.day);
      slider.setAttribute("aria-valuetext", day.textContent);
    }
    if (illustration) {
      illustration.dataset.heartActivity = playing ? "playing" : "still";
      illustration.style.setProperty("--heart-glow", Math.abs(visit.effect) / magnitude);
      illustration.style.setProperty("--heart-range", (visit.interval[1] - visit.interval[0]) / (2 * magnitude));
    }
  }
  function stop() {
    window.clearTimeout(timer);
    playing = false;
    replay.textContent = motion.matches ? "Next forecast visit" : "Replay forecast";
    show();
  }
  function next() {
    if (!replay.isConnected) return;
    if (index === visits.length - 1) {
      stop();
      return;
    }
    index++;
    show();
    timer = window.setTimeout(next, 1200);
  }
  slider?.addEventListener("input", () => {
    index = slider.valueAsNumber;
    stop();
  });
  replay.addEventListener("click", () => {
    if (motion.matches) {
      index = (index + 1) % visits.length;
      show();
      return;
    }
    if (playing) {
      stop();
      return;
    }
    playing = true;
    index = 0;
    replay.textContent = "Pause replay";
    show();
    timer = window.setTimeout(next, slider ? 1200 : 2600);
  });
  show();
}
