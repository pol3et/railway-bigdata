"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const clone = value => JSON.parse(JSON.stringify(value));
  const template = document.documentElement.cloneNode(true);
  const wire = JSON.parse($("bundle-data").textContent);
  const {bundle, mode, issued_sha256: issuedHash} = wire;
  const items = bundle.items;
  const key = `railway-label:${issuedHash}:${mode}`;
  const initial = {index: 0, labels: {}, drafts: {}, history: [], generation: 0};
  let state = clone(initial), opened = performance.now(), storageOK = true, selectedCell = -1;
  let annotation = {}, editing = false, evidenceOpened = new Set(), ready = false;

  function error(message) { $("error").textContent = message; $("error").hidden = !message; }
  function status(message) { $("status").textContent = message + (storageOK ? "" : " · memory only; save a resume page"); }
  function stable(value) {
    if (Array.isArray(value)) return `[${value.map(stable).join(",")}]`;
    if (value && typeof value === "object") return `{${Object.keys(value).sort().map(k => `${JSON.stringify(k)}:${stable(value[k])}`).join(",")}}`;
    return JSON.stringify(value);
  }
  async function hash(value) {
    const bytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(stable(value)));
    return Array.from(new Uint8Array(bytes), v => v.toString(16).padStart(2, "0")).join("");
  }
  function current() { return items[state.index]; }
  function options() {
    if (mode === "pages") return ["confirmed", "unsure"];
    if (mode === "cases") return ["confirmed", "unsure"];
    if (mode === "answers") return ["supports", "not_supported", "cannot_tell", "partial"];
    return ["yes", "no", "unsure", "related"];
  }
  function persist() {
    state.generation += 1;
    try { localStorage.setItem(key, JSON.stringify({bundle_sha256: issuedHash, mode, state})); }
    catch (_) { storageOK = false; }
    status("Saved");
  }
  function defaultLabel(item) {
    return item.proposal?.label && options().includes(item.proposal.label) ? item.proposal.label : "";
  }
  function setText(parent, tag, text, className) {
    const node = document.createElement(tag);
    node.textContent = typeof text === "string" ? text : JSON.stringify(text, null, 2);
    if (className) node.className = className;
    parent.append(node);
    return node;
  }
  function field(parent, label, value, oninput, type = "text") {
    const wrapper = document.createElement("label");
    wrapper.append(document.createTextNode(label));
    const control = document.createElement("input");
    control.type = type;
    control.value = value ?? "";
    if (type === "number") control.step = "any";
    control.addEventListener("input", () => oninput(control.value));
    wrapper.append(control); parent.append(wrapper);
    return control;
  }
  function readAnnotation() {
    const value = JSON.parse($("annotation").value);
    if (!value || Array.isArray(value) || typeof value !== "object") throw new Error("Annotation must be a JSON object");
    annotation = value;
    return value;
  }
  function syncAnnotation() { $("annotation").value = JSON.stringify(annotation, null, 2); }
  function captureDraft() {
    if (!ready) return;
    state.drafts[current().item_id] = {
      label: $("label").value, note: $("note").value, unsure_reason: $("reason").value,
      annotation_text: $("annotation").value, editing,
    };
  }
  function draftChange() { captureDraft(); persist(); }
  function editable(enabled) {
    editing = enabled;
    $("label").disabled = !enabled;
    $("reason").disabled = !enabled;
    $("annotation").readOnly = !enabled;
    $("mode-fields").querySelectorAll("input,button,select").forEach(node => node.disabled = !enabled);
  }
  function renderList() {
    $("items").replaceChildren();
    const filter = $("filter").value;
    let completed = 0;
    items.forEach((item, index) => {
      const label = state.labels[item.item_id];
      const unsure = ["unsure", "cannot_tell"].includes(label?.label);
      if (label) completed += 1;
      if (filter === "done" && !label || filter === "todo" && label || filter === "unsure" && !unsure) return;
      const button = setText($("items"), "button", `${label ? unsure ? "?" : "✓" : "○"} ${item.item_id}`);
      button.setAttribute("aria-current", String(index === state.index));
      button.addEventListener("click", () => navigate(index));
    });
    $("count").textContent = `${completed} / ${items.length} saved`;
  }
  function renderSource(item) {
    const source = $("source"), payload = item.payload;
    source.replaceChildren(); $("page-view").replaceChildren();
    if (payload.left || payload.right) {
      const pair = document.createElement("div"); pair.className = "pair"; source.append(pair);
      for (const [name, record] of [["Left", payload.left], ["Right", payload.right]]) {
        const column = document.createElement("section"); pair.append(column);
        setText(column, "h2", name); setText(column, "pre", record || {});
      }
    }
    if (payload.answer) { setText(source, "h2", "Candidate answer"); setText(source, "pre", payload.answer); }
    for (const claim of payload.claims || []) setText(source, "blockquote", claim.text || claim);
    for (const evidence of payload.evidence || []) {
      const section = document.createElement("details");
      section.open = true;
      source.append(section);
      setText(section, "summary", evidence.id || "Evidence");
      setText(section, "blockquote", evidence.text || evidence);
      if (evidence.locator) setText(section, "pre", evidence.locator);
      if (evidence.id) evidenceOpened.add(evidence.id);
    }
    const shown = new Set(["question", "left", "right", "answer", "claims", "evidence", "image_data"]);
    const rest = Object.fromEntries(Object.entries(payload).filter(([name]) => !shown.has(name)));
    if (Object.keys(rest).length) setText(source, "pre", rest);
    if (mode === "pages") {
      const image = payload.image_data;
      if (typeof image !== "string" || !/^data:image\/(png|jpeg|webp);base64,[A-Za-z0-9+/=\s]+$/.test(image)) {
        setText($("page-view"), "p", "No embedded raster page. Source regions can still be entered numerically.");
        return;
      }
      const canvas = document.createElement("div"); canvas.className = "page-canvas";
      const img = document.createElement("img"); img.src = image; img.alt = `Source page ${payload.page_no || 1}`;
      canvas.append(img); $("page-view").append(canvas);
      let start = null;
      function point(event) {
        const rect = canvas.getBoundingClientRect();
        return [Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width)), Math.max(0, Math.min(1, (event.clientY - rect.top) / rect.height))];
      }
      canvas.addEventListener("pointerdown", event => {
        if (!editing || selectedCell < 0) return;
        start = point(event); canvas.setPointerCapture(event.pointerId); event.preventDefault();
      });
      canvas.addEventListener("pointerup", event => {
        if (!start) return;
        const end = point(event);
        const box = [Math.min(start[0], end[0]), Math.min(start[1], end[1]), Math.max(start[0], end[0]), Math.max(start[1], end[1])].map(n => Math.round(n * 1000000) / 1000000);
        start = null;
        if (box[0] === box[2] || box[1] === box[3]) return;
        annotation.cells[selectedCell].box = box; syncAnnotation(); renderCellFields(); drawBoxes(); draftChange();
      });
    }
  }
  function drawBoxes() {
    const canvas = document.querySelector(".page-canvas");
    if (!canvas) return;
    canvas.querySelectorAll(".box").forEach(node => node.remove());
    (annotation.cells || []).forEach((cell, index) => {
      if (!Array.isArray(cell.box) || cell.box.length !== 4) return;
      const [left, top, right, bottom] = cell.box;
      const box = document.createElement("div"); box.className = "box";
      Object.assign(box.style, {left: `${left * 100}%`, top: `${top * 100}%`, width: `${(right - left) * 100}%`, height: `${(bottom - top) * 100}%`, borderWidth: index === selectedCell ? "3px" : "1px"});
      canvas.append(box);
    });
  }
  function renderCellFields() {
    const tools = $("cell-fields"); if (!tools) return;
    tools.replaceChildren();
    const cells = annotation.cells || [];
    const cell = cells[selectedCell]; if (!cell) return;
    const picker = document.createElement("select");
    picker.setAttribute("aria-label", "Selected cell");
    cells.forEach((entry, index) => picker.add(new Option(`Cell ${index + 1}: row ${entry.row}, column ${entry.column}`, index)));
    picker.value = String(selectedCell);
    picker.onchange = () => { selectedCell = Number(picker.value); renderCellFields(); drawBoxes(); };
    tools.append(picker);
    function update(name, value) { cell[name] = value; syncAnnotation(); draftChange(); }
    const grid = document.createElement("div"); grid.className = "cell-grid"; tools.append(grid);
    for (const [label, name] of [["Row", "row"], ["Column", "column"], ["Row span", "rowspan"], ["Column span", "colspan"]]) {
      field(grid, label, cell[name] ?? 1, value => update(name, value === "" ? null : Number(value)), "number");
    }
    field(tools, "Printed value", cell.value_printed, value => update("value_printed", value));
    field(tools, "Unit", cell.unit, value => update("unit", value));
    const boxes = document.createElement("div"); boxes.className = "cell-grid"; tools.append(boxes);
    ["Left", "Top", "Right", "Bottom"].forEach((label, index) => field(boxes, label, cell.box?.[index], value => {
      cell.box ??= [null, null, null, null]; cell.box[index] = value === "" ? null : Number(value);
      syncAnnotation(); drawBoxes(); draftChange();
    }, "number"));
    const remove = setText(tools, "button", "Remove cell"); remove.type = "button";
    remove.onclick = () => { cells.splice(selectedCell, 1); selectedCell = Math.min(selectedCell, cells.length - 1); syncAnnotation(); renderCellFields(); drawBoxes(); draftChange(); };
    editable(editing);
  }
  function renderModeFields() {
    const area = $("mode-fields"); area.replaceChildren();
    if (mode === "cases") {
      for (const [label, name] of [["Intent", "intent"], ["Answer type", "answer_type"]]) field(area, label, annotation[name], value => { annotation[name] = value; syncAnnotation(); draftChange(); });
    }
    if (mode === "pages") {
      const tools = document.createElement("div"); tools.id = "cell-tools"; area.append(tools);
      setText(tools, "h2", "Table cells and normalized regions");
      const add = setText(tools, "button", "Add cell"); add.type = "button";
      add.onclick = () => {
        try { readAnnotation(); annotation.cells ??= []; if (!Array.isArray(annotation.cells)) throw new Error("cells must be an array"); }
        catch (cause) { error(cause.message); return; }
        annotation.cells.push({row: 1, column: 1, rowspan: 1, colspan: 1, value_printed: "", unit: "", box: null});
        selectedCell = annotation.cells.length - 1; syncAnnotation(); renderCellFields(); drawBoxes(); draftChange();
      };
      setText(tools, "p", "Choose a cell, then drag its rectangle on the page or enter 0–1 coordinates.", "hint");
      const fields = document.createElement("div"); fields.id = "cell-fields"; tools.append(fields); renderCellFields();
    }
    $("annotation-hint").textContent = mode === "pages" ? "Preserve blocks in reading order (kind and anchors), numbers, dates, cells and chart_readings. Cell values stay exactly as printed." : mode === "answers" ? "Record per-claim labels and reasons in the annotation; system identities and reference answers are omitted in blind bundles." : "Edit the structured annotation only when a correction is needed.";
  }
  function render() {
    ready = false; error(""); opened = performance.now(); evidenceOpened = new Set();
    const item = current(), saved = state.labels[item.item_id], draft = state.drafts[item.item_id];
    selectedCell = -1;
    annotation = clone(saved?.annotation || item.proposal?.annotation || {});
    $("question").textContent = item.payload.question || item.item_id;
    $("label").replaceChildren(new Option("Choose a label", ""), ...options().map(value => new Option(value.replaceAll("_", " "), value)));
    $("label").value = saved?.label || defaultLabel(item);
    $("note").value = saved?.note || ""; $("reason").value = saved?.unsure_reason || "";
    syncAnnotation();
    editing = !item.proposal || item.blind || Boolean(saved);
    if (draft) {
      $("label").value = draft.label; $("note").value = draft.note; $("reason").value = draft.unsure_reason;
      $("annotation").value = draft.annotation_text;
      try { readAnnotation(); } catch (_) { /* Keep invalid unfinished text in the draft. */ }
      editing = draft.editing;
    }
    selectedCell = annotation.cells?.length ? 0 : -1;
    const assisted = !item.blind && Boolean(item.proposal);
    $("correct").hidden = !assisted;
    $("assistance").textContent = assisted ? "Assisted review · check the source, then confirm or correct." : "Blind / manual review · enter your independent label.";
    renderSource(item); renderModeFields(); editable(editing); renderList(); drawBoxes();
    $("previous").disabled = state.index === 0; $("next").disabled = state.index === items.length - 1;
    ready = true;
  }
  function navigate(index) {
    if (!ready || index < 0 || index >= items.length) return;
    captureDraft(); state.index = index; persist(); render();
  }
  function validateAnnotation(value) {
    if (mode === "pages") {
      for (const cell of value.cells || []) {
        for (const name of ["row", "column", "rowspan", "colspan"]) if (!Number.isInteger(cell[name]) || cell[name] < 1) throw new Error("Cell rows, columns and spans must be positive integers");
        if (typeof cell.value_printed !== "string") throw new Error("Cell printed value must be text");
        if (!Array.isArray(cell.box) || cell.box.length !== 4 || cell.box.some(v => typeof v !== "number" || !Number.isFinite(v) || v < 0 || v > 1) || cell.box[0] >= cell.box[2] || cell.box[1] >= cell.box[3]) throw new Error("Cell box needs left < right and top < bottom within 0–1");
      }
    }
  }
  function save() {
    if (!ready) return;
    try {
      readAnnotation(); validateAnnotation(annotation);
      const label = $("label").value;
      if (!options().includes(label)) throw new Error("Choose a label before saving");
      if (["unsure", "cannot_tell"].includes(label) && !$("reason").value) throw new Error("Choose an unsure reason");
      const item = current(), previous = state.labels[item.item_id];
      const row = {item_id: item.item_id, revision: (previous?.revision || 0) + 1, label, unsure_reason: $("reason").value || null, related_kind: null, note: $("note").value, evidence_opened: [...evidenceOpened], time_spent_ms: (previous?.time_spent_ms || 0) + Math.round(performance.now() - opened), blind: Boolean(item.blind), annotation: clone(annotation)};
      state.labels[item.item_id] = row; state.history.push(clone(row)); delete state.drafts[item.item_id];
      if (state.index < items.length - 1) state.index += 1;
      persist(); render();
    } catch (cause) { error(cause.message); }
  }
  function download(content, type, filename) {
    const url = URL.createObjectURL(new Blob([content], {type}));
    const anchor = document.createElement("a"); anchor.href = url; anchor.download = filename;
    document.body.append(anchor); anchor.click(); anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  function exportReturn() {
    captureDraft(); persist();
    const value = {schema_version: "railway-label-return-v1", bundle_sha256: issuedHash, labeller: bundle.assignee_role, exported_utc: new Date().toISOString(), sessions: [{kind: mode, input_sha256: issuedHash, labels: items.filter(item => state.labels[item.item_id]).map(item => state.labels[item.item_id])}], conflicts: []};
    download(JSON.stringify(value, null, 2), "application/json", `labels-${mode}.json`);
  }
  function resume() {
    captureDraft(); persist();
    const copy = template.cloneNode(true);
    copy.querySelector("#resume-data").textContent = JSON.stringify({bundle_sha256: issuedHash, mode, state}).replace(/</g, "\\u003c").replace(/&/g, "\\u0026");
    download("<!doctype html>\n" + copy.outerHTML, "text/html", `resume-${mode}.html`);
    status("Resume page downloaded");
  }
  function validateReturn(value) {
    if (value.schema_version !== "railway-label-return-v1" || value.bundle_sha256 !== issuedHash) throw new Error("Return bundle hash mismatch or unsupported version");
    if (value.labeller !== bundle.assignee_role) throw new Error("Return assignment mismatch");
    if (!Array.isArray(value.sessions) || !Array.isArray(value.conflicts)) throw new Error("Invalid return sessions");
    const rows = [], seen = new Set();
    for (const session of value.sessions) {
      if (session.kind !== mode || session.input_sha256 !== issuedHash || !Array.isArray(session.labels)) throw new Error("Return session or input hash mismatch");
      for (const row of session.labels) {
        const item = items.find(item => item.item_id === row.item_id);
        if (!item || seen.has(row.item_id)) throw new Error("Unknown or repeated return item");
        seen.add(row.item_id);
        const fields = ["item_id", "revision", "label", "unsure_reason", "related_kind", "note", "evidence_opened", "time_spent_ms", "blind", "annotation"];
        if (Object.keys(row).some(key => !fields.includes(key))) throw new Error("Unknown return label field");
        if (!Number.isInteger(row.revision) || row.revision < 1 || !options().includes(row.label) || row.blind !== Boolean(item.blind)) throw new Error("Invalid return label or revision");
        if (["unsure", "cannot_tell"].includes(row.label) && !row.unsure_reason) throw new Error("Return label needs an unsure reason");
        if (typeof row.note !== "string" || !Number.isInteger(row.time_spent_ms) || row.time_spent_ms < 0 || !Array.isArray(row.evidence_opened)) throw new Error("Invalid return metadata");
        if (!row.annotation || Array.isArray(row.annotation) || typeof row.annotation !== "object") throw new Error("Invalid return annotation");
        validateAnnotation(row.annotation);
        const prior = state.labels[row.item_id];
        if (prior && (row.revision < prior.revision || row.revision === prior.revision && stable(row) !== stable(prior))) throw new Error("Revision conflict; existing labels were preserved");
        rows.push(clone(row));
      }
    }
    if (value.conflicts.length) throw new Error("Resolve return conflicts before importing");
    return rows;
  }
  $("import").addEventListener("change", async event => {
    try {
      const value = JSON.parse(await event.target.files[0].text());
      const rows = validateReturn(value);
      for (const row of rows) { state.labels[row.item_id] = row; delete state.drafts[row.item_id]; }
      persist(); render(); status(`Imported ${rows.length} labels`);
    } catch (cause) { error(cause.message); }
    event.target.value = "";
  });
  $("correct").onclick = () => { if (!$("correct").hidden) save(); };
  $("change").onclick = () => { editable(true); captureDraft(); $("label").focus(); };
  $("editor").onsubmit = event => { event.preventDefault(); save(); };
  $("previous").onclick = () => navigate(state.index - 1); $("next").onclick = () => navigate(state.index + 1);
  $("filter").onchange = renderList; $("export").onclick = exportReturn; $("resume").onclick = resume;
  $("editor").addEventListener("input", draftChange);
  $("editor").addEventListener("change", draftChange);
  $("annotation").addEventListener("change", () => {
    try { readAnnotation(); renderModeFields(); drawBoxes(); } catch (cause) { error(cause.message); }
  });
  document.addEventListener("keydown", event => {
    if (!ready || event.isComposing || event.repeat) return;
    const key = event.key.toLowerCase(), command = event.ctrlKey || event.metaKey;
    if (command && key === "s") { event.preventDefault(); resume(); return; }
    if (command && key === "enter") { event.preventDefault(); save(); return; }
    if (command || event.altKey || event.target.isContentEditable || event.target.closest("input,textarea,select")) return;
    const actions = {
      c: () => { if (!$("correct").hidden) save(); }, m: () => $("change").click(),
      j: () => navigate(state.index + 1), k: () => navigate(state.index - 1),
      x: exportReturn, n: () => $("note").focus(),
      e: () => { $("evidence").focus(); $("source").querySelectorAll("details").forEach(node => node.open = !node.open); },
      "1": () => { editable(true); $("label").value = options()[0]; },
      "2": () => { editable(true); $("label").value = options()[1]; },
      "3": () => { editable(true); $("label").value = options()[2] || "unsure"; },
      p: () => { if (mode === "answers") { editable(true); $("label").value = "partial"; } },
      r: () => { if (mode === "pairs") { editable(true); $("label").value = "related"; } },
      i: () => $("reason").value = "insufficient_information", f: () => $("reason").value = "conflicting_evidence", o: () => $("reason").value = "other",
    };
    if (actions[key]) { event.preventDefault(); actions[key](); if (ready) captureDraft(); }
  });
  async function start() {
    try {
      const unsigned = clone(bundle); delete unsigned.sha256;
      if (await hash(unsigned) !== bundle.sha256) throw new Error("Embedded bundle hash mismatch");
      for (const item of items) if (await hash(item.payload) !== item.payload_sha256) throw new Error("Embedded payload hash mismatch");
      const embedded = JSON.parse($("resume-data").textContent);
      if (embedded) {
        if (embedded.bundle_sha256 !== issuedHash || embedded.mode !== mode) throw new Error("Resume bundle hash mismatch");
        state = embedded.state;
      } else {
        try {
          const saved = JSON.parse(localStorage.getItem(key));
          if (saved?.bundle_sha256 === issuedHash && saved.mode === mode) state = saved.state;
        } catch (_) { storageOK = false; }
      }
      if (!state || !Number.isInteger(state.index) || state.index < 0 || state.index >= items.length) throw new Error("Invalid resume state");
      validateReturn({schema_version: "railway-label-return-v1", bundle_sha256: issuedHash, labeller: bundle.assignee_role, sessions: [{kind: mode, input_sha256: issuedHash, labels: Object.values(state.labels)}], conflicts: []});
      $("assignment").textContent = `Assignment ${bundle.assignee_role} · ${bundle.bundle_id} · ${issuedHash.slice(0, 10)}`;
      $("mode").textContent = mode;
      render(); status("Ready");
    } catch (cause) {
      ready = false; error(cause.message); status("Cannot open bundle");
      document.querySelectorAll("button,input,select,textarea").forEach(node => node.disabled = true);
    }
  }
  start();
})();
