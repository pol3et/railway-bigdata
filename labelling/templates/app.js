"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const clone = value => JSON.parse(JSON.stringify(value));
  const template = document.documentElement.cloneNode(true);
  const wire = JSON.parse($("bundle-data").textContent);
  const {bundle, mode, issued_sha256: issuedHash} = wire;
  const items = bundle.items;
  const blind = bundle.mode === "blind";
  const reviewer = bundle.assignee_role === "reviewer";
  const contract = (name, value) => validateContract(name, value, wire.schemas);
  function proposal(item) {
    if (blind || !item.prelabel || item.prelabel.abstained) return null;
    const fields = item.prelabel.proposed_labels;
    const label = fields.find(row => row.field === "label")?.label || "";
    if (!item.label_space.includes(label)) return null;
    const annotation = clone(item.payload.data);
    for (const field of fields) if (field.field !== "label" && Object.hasOwn(annotation, field.field) && typeof annotation[field.field] === "string") annotation[field.field] = field.label;
    return {label, annotation};
  }
  const key = `railway-label:${issuedHash}:${bundle.bundle_sha256}:${mode}`;
  const initial = {index: 0, labels: {}, drafts: {}, history: [], claim_votes: {}, generation: 0};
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
  function options(item = current()) { return item.label_space; }
  function persist() {
    state.generation += 1;
    try { localStorage.setItem(key, JSON.stringify({bundle_sha256: issuedHash, display_sha256: bundle.bundle_sha256, mode, state})); }
    catch (_) { storageOK = false; }
    status("Saved");
  }
  function defaultLabel(item) {
    return proposal(item)?.label || "";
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
      label: $("label").value, note: $("note").value, problem: $("problem").value, unsure_reason: $("reason").value,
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
      const button = setText($("items"), "button", `${label ? unsure ? "?" : "✓" : "○"} ${reviewer ? `Statement ${index + 1}` : item.item_id}`);
      button.setAttribute("aria-current", String(index === state.index));
      button.addEventListener("click", () => navigate(index));
    });
    $("count").textContent = `${completed} / ${items.length} saved`;
  }
  function renderSource(item) {
    const source = $("source"), payload = item.payload.data;
    source.replaceChildren(); $("page-view").replaceChildren();
    const context = item.payload.review_context;
    if (context) {
      const cardData = reviewer ? wire.reviewer_cards[item.item_id] : context.case_card;
      const card = document.createElement("section"); card.id = "case-card"; source.append(card);
      setText(card, "h2", cardData.project);
      setText(card, "p", cardData.claim);
      setText(card, "p", `${cardData.publisher} · ${cardData.document_title} · page ${cardData.page}`);
      setText(card, "p", cardData.decision);
      for (const [index, passage] of context.passages.entries()) {
        if (reviewer && index > 0) setText(source, "h2", "Page context the system used to link the statement to the project");
        const columns = document.createElement("div"); columns.className = "pair"; source.append(columns);
        const original = document.createElement("section"); columns.append(original);
        setText(original, "h3", `Original (${passage.language})`);
        setText(original, "blockquote", passage.original);
        if (passage.english) {
          const english = document.createElement("section"); columns.append(english);
          setText(english, "h3", passage.english.origin === "machine" ? "English · machine translation, for reading only" : "English · publisher");
          setText(english, "p", passage.english.text);
        }
      }
    }
    if (!context && (payload.subject_label || payload.object_label)) {
      const pair = document.createElement("div"); pair.className = "pair"; source.append(pair);
      for (const [name, record] of [["Left", {id: payload.subject_id, label: payload.subject_label}], ["Right", {id: payload.object_id, label: payload.object_label}]]) {
        const column = document.createElement("section"); pair.append(column);
        setText(column, "h2", name); setText(column, "pre", reviewer ? record.label : record || {});
      }
    }
    if (payload.answer) { setText(source, "h2", "Candidate answer"); setText(source, "pre", payload.answer); }
    for (const [index, claim] of (payload.claims || []).entries()) {
      const section = document.createElement("section"); section.tabIndex = -1;
      section.dataset.claim = claim.id; source.append(section);
      const claimName = reviewer ? String(index + 1) : claim.id;
      const focus = setText(section, "button", `Review claim ${claimName}`);
      focus.onclick = () => section.focus();
      setText(section, "blockquote", claim.text);
      const wrapper = document.createElement("label"); wrapper.htmlFor = `claim-${claim.id}`;
      wrapper.textContent = `Claim ${claimName} judgement`; section.append(wrapper);
      const select = document.createElement("select"); select.id = `claim-${claim.id}`;
      select.add(new Option("Choose a claim label", ""));
      for (const label of ["supports", "not_supported", "cannot_tell", "partial"]) select.add(new Option(label.replaceAll("_", " "), label));
      state.claim_votes[current().item_id] ??= {};
      const proposed = current().prelabel?.proposed_labels.find(field => field.field === `claim:${claim.id}`)?.label;
      select.value = state.claim_votes[current().item_id][claim.id] || (blind ? "" : proposed || "");
      if (select.value) state.claim_votes[current().item_id][claim.id] = select.value;
      select.onchange = () => { state.claim_votes[current().item_id][claim.id] = select.value; persist(); };
      section.append(select);
      if (!reviewer && claim.evidence_ids.length) setText(section, "pre", {evidence_ids: claim.evidence_ids, quote_refs: claim.quote_refs});
    }
    for (const evidence of payload.evidence || []) {
      const section = document.createElement("details");
      section.open = true;
      source.append(section);
      setText(section, "summary", reviewer ? "Evidence" : evidence.id || "Evidence");
      setText(section, "blockquote", evidence.text || evidence);
      if (!reviewer && evidence.locator) setText(section, "pre", evidence.locator);
      if (evidence.id) evidenceOpened.add(evidence.id);
    }
    const ids = new Set([...(payload.evidence_ids || []), ...(payload.claims || []).flatMap(claim => claim.evidence_ids)]);
    for (const id of ids) {
      const section = document.createElement("details"); section.open = true; source.append(section);
      const resolution = wire.evidence[id];
      const page = resolution?.viewer_payload.locator?.page;
      setText(section, "summary", reviewer ? "Source document" : `Evidence ${id}`);
      if (!resolution) { setText(section, "p", "Source not included in this offline packet. Use unsure if the source is needed."); continue; }
      const title = reviewer ? wire.reviewer_source_titles[id] : resolution.source.title;
      if (reviewer) setText(section, "h2", `${resolution.source.publisher_label} · ${title}${page ? ` · page ${page}` : ""}`);
      else {
        setText(section, "h2", title);
        setText(section, "p", `${resolution.source.publisher_label} · captured ${resolution.known_from}`);
        setText(section, "span", resolution.strength.replaceAll("_", " "), "badge");
        setText(section, "pre", resolution.selector);
      }
      setText(section, "p", resolution.publisher_url);
      const viewer = resolution.viewer_payload;
      if (resolution.display === "link_only") { setText(section, "p", "Display is limited to the publisher link."); continue; }
      if (viewer.kind === "unavailable") { setText(section, "p", `Unavailable: ${viewer.reason}`); continue; }
      if (!context) {
      if (resolution.quote_exact !== null) {
        setText(section, "blockquote", resolution.quote_exact);
        const english = context?.passages.find(p => p.original === resolution.quote_exact)?.english;
        if (english) {
          setText(section, "h3", english.origin === "machine" ? "English · machine translation, for reading only" : "English · publisher");
          setText(section, "p", english.text);
        }
      }
        else if (viewer.kind === "news") setText(section, "blockquote", viewer.text);
      }
      if (viewer.kind === "cell_window") {
        const table = document.createElement("table"); section.append(table);
        const header = document.createElement("tr"); table.append(header);
        viewer.header.forEach(text => setText(header, "th", text));
        viewer.rows.forEach((values, r) => {
          const row = document.createElement("tr"); table.append(row);
          values.forEach((text, c) => setText(row, "td", text, r === viewer.focus.r && c === viewer.focus.c ? "focus-cell" : ""));
        });
      }
      if (viewer.kind === "document" && resolution.display === "full" && wire.images[viewer.image_sha_view]) {
        const img = document.createElement("img"); img.className = "source-image"; img.alt = title; img.src = wire.images[viewer.image_sha_view]; section.append(img);
      }
      evidenceOpened.add(id);
    }
    const shown = new Set(["question", "left", "right", "answer", "claims", "evidence", "image_data"]);
    const rest = Object.fromEntries(Object.entries(payload).filter(([name]) => !shown.has(name)));
    if (bundle.assignee_role !== "reviewer" && Object.keys(rest).length) setText(source, "pre", rest);
    if (mode === "pages") {
      const image = wire.images[payload.image_sha_view];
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
        annotation.cells[selectedCell].bbox_norm = box; syncAnnotation(); renderCellFields(); drawBoxes(); draftChange();
      });
    }
  }
  function drawBoxes() {
    const canvas = document.querySelector(".page-canvas");
    if (!canvas) return;
    canvas.querySelectorAll(".box").forEach(node => node.remove());
    (annotation.cells || []).forEach((cell, index) => {
      if (!Array.isArray(cell.bbox_norm) || cell.bbox_norm.length !== 4) return;
      const [left, top, right, bottom] = cell.bbox_norm;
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
    cells.forEach((entry, index) => picker.add(new Option(`Cell ${index + 1}: row ${entry.r}, column ${entry.c}`, index)));
    picker.value = String(selectedCell);
    picker.onchange = () => { selectedCell = Number(picker.value); renderCellFields(); drawBoxes(); };
    tools.append(picker);
    function update(name, value) { cell[name] = value; syncAnnotation(); draftChange(); }
    const grid = document.createElement("div"); grid.className = "cell-grid"; tools.append(grid);
    for (const [label, name] of [["Row", "r"], ["Column", "c"]]) {
      field(grid, label, cell[name] ?? 0, value => update(name, value === "" ? null : Number(value)), "number");
    }
    field(tools, "Table ID", cell.table_id, value => update("table_id", value));
    field(tools, "Numeric value (decimal text)", cell.value_num, value => update("value_num", value || null));
    field(tools, "Printed value", cell.text, value => update("text", value));
    field(tools, "Unit", cell.unit, value => update("unit", value || null));
    field(tools, "Row headers (one per line)", (cell.row_header || []).join("\n"), value => update("row_header", value.split("\n").filter(Boolean)));
    field(tools, "Column headers (one per line)", (cell.col_header || []).join("\n"), value => update("col_header", value.split("\n").filter(Boolean)));
    field(tools, "Year", cell.year, value => update("year", value === "" ? null : Number(value)), "number");
    const yearLabel = document.createElement("label"); yearLabel.textContent = "Year required";
    const yearRequired = document.createElement("input"); yearRequired.type = "checkbox"; yearRequired.checked = cell.year_required !== false;
    yearRequired.onchange = () => update("year_required", yearRequired.checked); yearLabel.append(yearRequired); tools.append(yearLabel);
    const boxes = document.createElement("div"); boxes.className = "cell-grid"; tools.append(boxes);
    ["Left", "Top", "Right", "Bottom"].forEach((label, index) => field(boxes, label, cell.bbox_norm?.[index], value => {
      cell.bbox_norm ??= [null, null, null, null]; cell.bbox_norm[index] = value === "" ? null : Number(value);
      syncAnnotation(); drawBoxes(); draftChange();
    }, "number"));
    const remove = setText(tools, "button", "Remove cell"); remove.type = "button";
    remove.onclick = () => { cells.splice(selectedCell, 1); selectedCell = Math.min(selectedCell, cells.length - 1); syncAnnotation(); renderCellFields(); drawBoxes(); draftChange(); };
    editable(editing);
  }
  function renderModeFields() {
    const area = $("mode-fields"); area.replaceChildren();
    if (mode === "cases") {
      for (const [label, name] of [["Intent", "intent"], ["Answer type", "answer_type"]]) {
        const wrapper = document.createElement("label"); wrapper.htmlFor = `case-${name}`; wrapper.textContent = label; area.append(wrapper);
        const select = document.createElement("select"); select.id = `case-${name}`;
        const schema = wire.schemas["https://railway.invalid/contracts/schema/golden-case.schema.json"];
        for (const value of schema.properties[name].enum) select.add(new Option(value.replaceAll("_", " "), value));
        select.value = annotation[name]; select.onchange = () => { annotation[name] = select.value; syncAnnotation(); draftChange(); }; area.append(select);
      }
    }
    if (mode === "pages") {
      const regionTools = document.createElement("div"); area.append(regionTools);
      setText(regionTools, "h2", "Regions and reading order");
      const addRegion = setText(regionTools, "button", "Add region"); addRegion.type = "button";
      addRegion.onclick = () => {
        annotation.regions ??= [];
        const id = "region-" + (annotation.regions.length + 1);
        annotation.regions.push({id, kind: "text", block_kind: "paragraph", text: "", bbox_norm: [0, 0, 1, 1]});
        annotation.reading_order ??= []; annotation.reading_order.push(id);
        syncAnnotation(); draftChange(); renderModeFields(); editable(editing);
      };
      field(regionTools, "Reading order", (annotation.reading_order || []).join(","), value => {
        annotation.reading_order = value.split(",").map(s => s.trim()).filter(Boolean); syncAnnotation(); draftChange();
      });
      for (const region of annotation.regions || []) {
        const holder = document.createElement("fieldset"); regionTools.append(holder);
        setText(holder, "legend", region.id);
        field(holder, "Region text", region.text, value => { region.text = value; syncAnnotation(); draftChange(); });
        const label = document.createElement("label"); label.textContent = "Region block kind";
        const kind = document.createElement("select"); kind.setAttribute("aria-label", "Region block kind");
        for (const name of ["heading", "paragraph", "table", "caption", "footnote", "figure", "list_item", "header", "footer"]) kind.add(new Option(name, name));
        kind.value = region.block_kind || "paragraph";
        kind.onchange = () => { region.block_kind = kind.value; region.kind = kind.value === "table" ? "table" : kind.value === "figure" ? "figure" : "text"; syncAnnotation(); draftChange(); };
        label.append(kind); holder.append(label);
        ["Region left", "Region top", "Region right", "Region bottom"].forEach((name, index) => field(holder, name, region.bbox_norm[index], value => { region.bbox_norm[index] = Number(value); syncAnnotation(); draftChange(); }, "number"));
      }
      const tools = document.createElement("div"); tools.id = "cell-tools"; area.append(tools);
      setText(tools, "h2", "Table cells and normalized regions");
      const add = setText(tools, "button", "Add cell"); add.type = "button";
      add.onclick = () => {
        try { readAnnotation(); annotation.cells ??= []; if (!Array.isArray(annotation.cells)) throw new Error("cells must be an array"); }
        catch (cause) { error(cause.message); return; }
        annotation.cells.push({table_id: "table-1", r: 0, c: 0, text: "", value_num: null, unit: null, bbox_norm: null, row_header: [], col_header: [], year: null, year_required: true});
        selectedCell = annotation.cells.length - 1; syncAnnotation(); renderCellFields(); drawBoxes(); draftChange();
      };
      setText(tools, "p", "Choose a cell, then drag its rectangle on the page or enter 0–1 coordinates.", "hint");
      const fields = document.createElement("div"); fields.id = "cell-fields"; tools.append(fields); renderCellFields();
    }
    $("annotation-hint").textContent = mode === "pages" ? "Regions and reading_order describe page structure. Cells keep printed text, exact decimal strings and normalized rectangles." : mode === "answers" ? "Focus a claim and use 1/2/3/P. Claim judgements are preserved as readable notes in the canonical return." : "Edit the structured annotation only when a correction is needed.";
  }
  function render() {
    ready = false; error(""); opened = performance.now(); evidenceOpened = new Set();
    const item = current(), saved = state.labels[item.item_id], draft = state.drafts[item.item_id];
    selectedCell = -1;
    annotation = clone(saved?.annotation || proposal(item)?.annotation || item.payload.data);
    $("question").textContent = item.payload.review_context ? "Review this statement" : item.payload.data.question || item.payload.data.subject_label || (mode === "pages" ? `Source page ${item.payload.data.page_no}` : "Baseline answer review");
    $("label").replaceChildren(new Option("Choose a label", ""), ...options().map(value => new Option(value.replaceAll("_", " "), value)));
    $("label").value = saved?.label || defaultLabel(item);
    $("note").value = saved?.note || ""; $("reason").value = saved?.unsure_reason || "";
    $("problem").value = saved?.problem || "";
    syncAnnotation();
    editing = !proposal(item) || blind || Boolean(saved);
    if (draft) {
      $("label").value = draft.label; $("note").value = draft.note; $("reason").value = draft.unsure_reason;
      $("problem").value = draft.problem || "";
      $("annotation").value = draft.annotation_text;
      try { readAnnotation(); } catch (_) { /* Keep invalid unfinished text in the draft. */ }
      editing = draft.editing;
    }
    selectedCell = annotation.cells?.length ? 0 : -1;
    const assisted = !blind && Boolean(proposal(item));
    $("correct").hidden = !assisted;
    $("assistance").textContent = assisted ? "Assisted review · check the source, then confirm or correct." : reviewer ? "Read the statement and source, then choose your label." : "Blind / manual review · enter your independent label.";
    renderSource(item); renderModeFields(); editable(reviewer || editing); renderList(); drawBoxes();
    $("previous").disabled = state.index === 0; $("next").disabled = state.index === items.length - 1;
    ready = true;
  }
  function navigate(index) {
    if (!ready || index < 0 || index >= items.length) return;
    captureDraft(); state.index = index; persist(); render();
  }
  function validateAnnotation(value) {
    const schema = {pages: "page-gold", cases: "golden-case", answers: "answer"}[mode];
    const original = current().payload.data;
    if (mode === "pages" && ["page_id", "artifact_sha256", "page_no", "image_sha_view"].some(key => value[key] !== original[key]) || mode === "cases" && value.case_id !== original.case_id) throw new Error("Source identity is immutable");
    if (mode === "pages") {
      for (const entry of [...(value.cells || []), ...(value.regions || [])]) {
        const box = entry.bbox_norm;
        if (!Array.isArray(box) || box.length !== 4 || box.some(n => typeof n !== "number" || n < 0 || n > 1) || box[0] >= box[2] || box[1] >= box[3]) throw new Error("Cell box needs left < right and top < bottom");
      }
    }
    if (schema) contract(schema, value);
  }
  async function save(confirmedCorrect = false) {
    if (!ready) return;
    try {
      readAnnotation(); validateAnnotation(annotation);
      const label = $("label").value;
      if (!options().includes(label)) throw new Error("Choose a label before saving");
      if (["unsure", "cannot_tell"].includes(label) && !$("reason").value) throw new Error("Choose an unsure reason");
      const item = current(), previous = state.labels[item.item_id];
      if (confirmedCorrect && label !== proposal(item)?.label) throw new Error("Use Save and next for a changed label");
      let note = $("note").value.split("\n\nClaim reviews:\n")[0];
      if (mode === "answers" && item.payload.data.claims.length) {
        const votes = state.claim_votes[item.item_id] || {};
        const lines = item.payload.data.claims.map(claim => {
          if (confirmedCorrect && !votes[claim.id]) votes[claim.id] = label;
          if (!votes[claim.id]) throw new Error(`Review claim ${claim.id} before saving`);
          return `${claim.id}: ${votes[claim.id]}`;
        });
        note += "\n\nClaim reviews:\n" + lines.join("\n");
      }
      if (mode === "pages" || mode === "cases") {
        annotation.pool = ["unsure", "cannot_tell"].includes(label) ? "dev" : bundle.pool;
        if (["golden_core", "golden_ext"].includes(annotation.pool) && !wire.reviewer_id) throw new Error("A real --reviewer-id is required to confirm golden content");
        annotation.human_confirmed = !["unsure", "cannot_tell"].includes(label);
        annotation.confirmed_by = annotation.human_confirmed ? wire.reviewer_id : null;
        annotation.confirmed_at = annotation.human_confirmed ? new Date().toISOString() : null;
        if (mode === "pages") annotation.revision = previous ? previous.revision + 1 : item.revision;
        validateAnnotation(annotation);
      }
      const row = {item_id: item.item_id, revision: previous ? previous.revision + 1 : item.revision, label, unsure_reason: $("reason").value || null, related_kind: null, note, problem: $("problem").value || null, evidence_opened: [...evidenceOpened], time_spent_ms: (previous?.time_spent_ms || 0) + Math.round(performance.now() - opened), blind, confirmation: ["unsure", "cannot_tell"].includes(label) ? "unsure" : confirmedCorrect ? "correct" : "needs_change", human_confirmed: true, annotation: clone(annotation)};
      if (mode === "pages") row.annotation_sha256 = await hash(row.annotation);
      const wireRow = clone(row); delete wireRow.annotation;
      contract("label-return", {schema_version: "railway-label-return-v1", bundle_sha256: issuedHash, labeller: bundle.assignee, exported_utc: new Date().toISOString(), sessions: [{kind: mode, input_sha256: issuedHash, labels: [wireRow]}], conflicts: []});
      state.labels[item.item_id] = row; state.history.push(clone(row)); delete state.drafts[item.item_id];
      if (state.index < items.length - 1) state.index += 1;
      persist(); render();
    } catch (cause) { error(cause.message); }
  }
  const download = downloadPortable;
  function returnEnvelope() {
    return {schema_version: "railway-label-return-v1", bundle_sha256: issuedHash, labeller: bundle.assignee, exported_utc: new Date().toISOString(), sessions: [{kind: mode, input_sha256: issuedHash, labels: items.filter(item => state.labels[item.item_id]).map(item => {
      const row = clone(state.labels[item.item_id]); delete row.annotation; return row;
    })}], conflicts: []};
  }
  function exportReturn() {
    captureDraft(); persist();
    const value = returnEnvelope();
    // Empty sessions are not legal returns. A blank session is still useful for
    // checking progress; export is unavailable until the first human save.
    if (!value.sessions[0].labels.length) { error("Save a human label before exporting"); return; }
    try { contract("label-return", value); }
    catch (cause) { error(cause.message); return; }
    download(JSON.stringify(value, null, 2), "application/json", `labels-${mode}.json`);
  }
  function correctedPayload() {
    const saved = state.labels[current().item_id];
    if (!saved) throw new Error("Save this item before exporting its corrected payload");
    const value = clone(saved.annotation);
    validateAnnotation(value);
    return value;
  }
  const engineering = bundle.assignee_role !== "reviewer";
  for (const id of ["assignment", "mode", "return-import-label", "change"]) $(id).hidden = reviewer;
  if (reviewer) document.querySelector("footer").textContent = (blind ? "" : "C confirm suggestion · ") + "1/2/3 label · E evidence · N note · J/K next/previous · Ctrl/Cmd+Enter save and next · Ctrl/Cmd+S resume · X export";
  $("export-payload").hidden = !engineering || !["pages", "cases"].includes(mode);
  $("payload-import-label").hidden = !engineering || !["pages", "cases"].includes(mode);
  $("annotation-label").hidden = !engineering || !["pages", "cases"].includes(mode);
  $("annotation-hint").hidden = !engineering;
  $("export-payload").onclick = () => {
    try { download(JSON.stringify(correctedPayload(), null, 2), "application/json", `corrected-${current().item_id}.json`); }
    catch (cause) { error(cause.message); }
  };
  $("import-payload").onchange = async event => {
    try {
      const value = JSON.parse(await event.target.files[0].text());
      validateAnnotation(value);
      const original = current().payload.data;
      if (mode === "pages" && ["page_id", "artifact_sha256", "page_no", "image_sha_view"].some(key => value[key] !== original[key]) || mode === "cases" && value.case_id !== original.case_id) throw new Error("Corrected payload belongs to another item");
      annotation = value; syncAnnotation(); editable(true); captureDraft(); persist(); renderModeFields(); drawBoxes();
      status("Imported corrected payload; save to confirm");
    } catch (cause) { error(cause.message); }
    event.target.value = "";
  };
  function resume() {
    captureDraft(); persist();
    const copy = template.cloneNode(true);
    copy.querySelector("#resume-data").textContent = JSON.stringify({bundle_sha256: issuedHash, display_sha256: bundle.bundle_sha256, mode, state}).replace(/</g, "\\u003c").replace(/&/g, "\\u0026");
    download("<!doctype html>\n" + copy.outerHTML, "text/html", `resume-${mode}.html`);
    status("Resume page downloaded");
  }
  function validateReturn(value, allowEmpty = false) {
    if (value.schema_version !== "railway-label-return-v1" || value.bundle_sha256 !== issuedHash) throw new Error("Return bundle hash mismatch or unsupported version");
    if (value.labeller !== bundle.assignee) throw new Error("Return assignment mismatch");
    if (!Array.isArray(value.sessions) || !Array.isArray(value.conflicts)) throw new Error("Invalid return sessions");
    if (!allowEmpty || value.sessions.some(session => session.labels.length)) contract("label-return", value);
    const rows = [], seen = new Set();
    for (const session of value.sessions) {
      if (session.kind !== mode || session.input_sha256 !== issuedHash || !Array.isArray(session.labels)) throw new Error("Return session or input hash mismatch");
      for (const row of session.labels) {
        const item = items.find(item => item.item_id === row.item_id);
        if (!item || seen.has(row.item_id)) throw new Error("Unknown or repeated return item");
        seen.add(row.item_id);
        const fields = ["item_id", "revision", "label", "unsure_reason", "related_kind", "note", "problem", "evidence_opened", "time_spent_ms", "blind", "confirmation", "human_confirmed"];
        if (Object.keys(row).some(key => !fields.includes(key))) throw new Error("Unknown return label field");
        if (!Number.isInteger(row.revision) || row.revision < item.revision || !options(item).includes(row.label) || row.blind !== blind) throw new Error("Invalid return label or revision");
        if (["unsure", "cannot_tell"].includes(row.label) && !row.unsure_reason) throw new Error("Return label needs an unsure reason");
        if (row.note !== null && typeof row.note !== "string" || !Number.isInteger(row.time_spent_ms) || row.time_spent_ms < 0 || !Array.isArray(row.evidence_opened)) throw new Error("Invalid return metadata");
        const prior = state.labels[row.item_id];
        if (prior && (row.revision < prior.revision || row.revision === prior.revision && stable(row) !== stable(Object.fromEntries(Object.entries(prior).filter(([key]) => key !== "annotation"))))) throw new Error("Revision conflict; existing labels were preserved");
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
      for (const row of rows) { row.annotation = state.labels[row.item_id]?.annotation || clone(items.find(item => item.item_id === row.item_id).payload.data); state.labels[row.item_id] = row; delete state.drafts[row.item_id]; }
      persist(); render(); status(`Imported ${rows.length} labels`);
    } catch (cause) { error(cause.message); }
    event.target.value = "";
  });
  $("correct").onclick = () => { if (!$("correct").hidden) save(true); };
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
    const claim = event.target.closest("[data-claim]");
    const claimLabel = {"1": "supports", "2": "not_supported", "3": "cannot_tell", p: "partial"}[key];
    if (claim && claimLabel) {
      event.preventDefault();
      state.claim_votes[current().item_id][claim.dataset.claim] = claimLabel;
      claim.querySelector("select").value = claimLabel; persist(); return;
    }
    const actions = {
      c: () => { if (!$("correct").hidden) save(true); }, m: () => { if (!$("change").hidden) $("change").click(); },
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
      const unsigned = clone(bundle); delete unsigned.bundle_sha256;
      if (await hash(unsigned) !== bundle.bundle_sha256) throw new Error("Embedded bundle hash mismatch");
      contract("review-bundle", bundle);
      if (await hash(wire.evidence) !== wire.evidence_sha256) throw new Error("Embedded evidence hash mismatch");
      for (const item of items) if (await hash(item.payload) !== item.payload_sha256) throw new Error("Embedded payload hash mismatch");
      for (const [sha, image] of Object.entries(wire.images)) {
        const binary = atob(image.split(",")[1]);
        const data = Uint8Array.from(binary, char => char.charCodeAt(0));
        const digest = await crypto.subtle.digest("SHA-256", data);
        const actual = Array.from(new Uint8Array(digest), value => value.toString(16).padStart(2, "0")).join("");
        if (actual !== sha) throw new Error("Embedded page asset hash mismatch");
      }
      const embedded = JSON.parse($("resume-data").textContent);
      if (embedded) {
        if (embedded.bundle_sha256 !== issuedHash || embedded.display_sha256 !== bundle.bundle_sha256 || embedded.mode !== mode) throw new Error("Resume bundle hash mismatch");
        state = embedded.state;
      } else {
        try {
          const saved = JSON.parse(localStorage.getItem(key));
          if (saved?.bundle_sha256 === issuedHash && saved.display_sha256 === bundle.bundle_sha256 && saved.mode === mode) state = saved.state;
        } catch (_) { storageOK = false; }
      }
      if (!state || !Number.isInteger(state.index) || state.index < 0 || state.index >= items.length) throw new Error("Invalid resume state");
      state.claim_votes ??= {};
      validateReturn({schema_version: "railway-label-return-v1", bundle_sha256: issuedHash, labeller: bundle.assignee, exported_utc: new Date().toISOString(), sessions: [{kind: mode, input_sha256: issuedHash, labels: Object.values(state.labels).map(row => { const wire = clone(row); delete wire.annotation; return wire; })}], conflicts: []}, true);
      $("assignment").textContent = `Assignment ${bundle.assignee} · ${bundle.bundle_id} · ${issuedHash.slice(0, 10)}`;
      $("mode").textContent = mode;
      render(); status("Ready");
    } catch (cause) {
      ready = false; error(cause.message); status("Cannot open bundle");
      document.querySelectorAll("button,input,select,textarea").forEach(node => node.disabled = true);
    }
  }
  start();
})();
