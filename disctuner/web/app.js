"use strict";

const $ = (id) => document.getElementById(id);
const api = () => window.pywebview.api;

/* Text always goes in as text nodes: names can come from a file someone else made. */
function h(tag, props, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}
const button = (text, onclick, kind = "") => h("button", { type: "button", class: `btn ${kind}`, onclick }, text);
const main = (text, onclick) => button(text, onclick, "main");
const link = (text, onclick) => h("button", { type: "button", class: "link", onclick }, text);
const actions = (...items) => h("div", { class: "actions" }, items);

let state = null;
let openAfterDownload = null;
const disc = new DiscView($("disc"));

const FAMILY = { cd: "CD", dvd: "DVD", bd: "Blu-ray" };
const STEP = {
  erase: ["Erase the disc", "Erasing the disc"],
  pattern: ["Prepare the test pattern", "Preparing the test pattern"],
  burn: ["Burn it", "Burning the test pattern"],
  reload: ["Reload the disc", "Reloading the disc"],
  measure: ["Measure the track", "Measuring the track"],
  install: ["Add it to DiscImageStudio", "Adding it to DiscImageStudio"],
};

/* ---------- messages ---------- */

let toastTimer = 0;
function toast(text, bad = false) {
  const node = $("toast");
  node.textContent = text;
  node.classList.toggle("bad", bad);
  node.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { node.hidden = true; }, bad ? 9000 : 5000);
}

function ask(title, text, buttons) {
  const dialog = $("dialog");
  dialog.replaceChildren(
    h("h2", { id: "dialog-title" }, title),
    ...[].concat(text).map((t) => (t instanceof Node ? t : h("p", {}, t))),
    actions(buttons.map(([label, run, kind]) => button(label, () => { dialog.close(); run?.(); }, kind))),
  );
  if (!dialog.open) dialog.showModal();
}

/* Run something once: the control is dead until it answers. */
async function call(event, work) {
  const control = event?.currentTarget;
  if (control) control.disabled = true;
  try {
    const answer = await work();
    if (answer && answer.ok === false) {
      toast(answer.error, true);
      return undefined;
    }
    return answer && "ok" in answer ? answer.value : answer;
  } catch (error) {
    toast(`That did not work: ${error.message || error}`, true);
    return undefined;
  } finally {
    if (control) control.disabled = false;
  }
}

/* ---------- DiscImageStudio ---------- */

async function openStudio(event, id) {
  const outcome = await call(event, () => api().open_in_studio(id));
  if (outcome === "opened") toast("DiscImageStudio is starting. Your project is first in its Recent list.");
  if (outcome === "missing") offerStudio(id);
  if (outcome === "running") {
    ask("Close DiscImageStudio first", "It only picks up new calibrations when it starts. Save your work there, close it, then continue here.", [
      ["Not now"],
      ["I closed it", () => openStudio(null, id), "main"],
    ]);
  }
}

function offerStudio(id = null) {
  ask("Get DiscImageStudio", [
    "It's the free program that puts the picture on the disc. Someone else makes it, so it's a separate download.",
    "DiscTuner fetches the official release from GitHub and checks it against the published checksum.",
  ], [
    ["Not now"],
    ["I have it already", () => api().locate_studio()],
    ["Download", () => { openAfterDownload = id; api().get_studio(); }, "main"],
  ]);
}

function cancelDownload() {
  openAfterDownload = null;
  api().cancel_download();
}

const downloadText = (fraction) => `Downloading DiscImageStudio, ${Math.round(fraction * 100)}%`;

/* ---------- calibrate: what is in the drive ---------- */

function idleScreen(s) {
  const d = s.disc;
  const practice = h("p", { class: "aside soft" }, "Just looking? ", link("Try a practice run"
    , () => api().practice()), " with a simulated disc.");
  const resume = s.resume && h("div", { class: "note" },
    h("p", {}, `Is this the ${s.resume.media} DiscTuner burned earlier? It can be measured without burning another.`),
    actions(button("Measure this disc", () => api().measure_again())));

  if (!s.drives.length) {
    if (s.scanning) return ["Looking for a disc burner", null];
    return ["Connect a disc burner",
      h("p", { class: "soft" }, "DiscTuner needs a CD, DVD or Blu-ray burner. A USB one is fine. It shows up here by itself once it's plugged in."),
      s.probe_error && h("p", { class: "note" }, s.probe_error),
      actions(button("Look again", () => api().rescan())), practice];
  }
  if (s.probe_error) {
    return ["The drive didn't answer",
      h("p", { class: "soft" }, "Unplug it and plug it back in, or close other programs that use it."),
      h("details", {}, h("summary", {}, "What it said"), h("pre", {}, s.probe_error)),
      actions(main("Try again", () => api().rescan()))];
  }
  if (!d || d.state === "LOADING") return ["Reading the disc", h("p", { class: "soft" }, "This takes a few seconds.")];
  if (d.state === "TRAY_OPEN" || d.state === "NO_DISC") {
    const open = d.state === "TRAY_OPEN";
    return ["Put in a blank disc",
      h("p", { class: "soft" }, "Take one from the pack you'll use for your pictures. DiscTuner burns a test pattern on it and measures where the drive puts the track. Every other disc in the pack can then use the result."),
      actions(main(open ? "Close the tray" : "Open the tray", () => api().tray(!open))), practice];
  }
  if (d.state === "BLANK" || d.state === "ERASABLE") {
    const erase = d.state === "ERASABLE";
    const start = () => (erase
      ? ask(`Erase this ${d.media}?`, "Everything on it will be gone. Then the test pattern is burned.", [["Keep it"], ["Erase and calibrate", () => api().start(true), "main"]])
      : api().start(false));
    const time = d.burn_minutes ? `Burning takes about ${d.burn_minutes} minutes. Measuring follows by itself.` : "Burning a full Blu-ray takes a while. Measuring follows by itself.";
    return [erase ? `This ${d.media} can be reused` : `${d.media}, blank and ready`,
      h("p", { class: "soft" }, erase ? "It has something on it. DiscTuner erases it first, after asking you." : "This disc is used up by the test pattern. The rest of the pack then burns pictures that come out straight."),
      d.experimental && h("p", { class: "note" }, "Blu-ray is experimental. It needs 25 GB of free space while it works."),
      resume,
      actions(main(erase ? "Erase and calibrate" : "Calibrate", start), h("span", { class: "small soft" }, time))];
  }
  if (d.state === "WRITTEN") {
    return ["This disc is already burned",
      h("p", { class: "soft" }, `A ${d.media} can only be burned once. Swap it for a blank one from the same pack.`),
      resume, actions(main("Open the tray", () => api().tray(true)))];
  }
  return ["This disc won't work", h("p", { class: "soft" }, d.reason), resume, actions(main("Open the tray", () => api().tray(true)))];
}

function showIdle(s) {
  const panel = $("panel");
  const key = JSON.stringify(["idle", s.scanning, s.drives, s.disc, s.resume, s.notice, s.probe_error]);
  if (panel.dataset.key === key) return;
  const [title, ...body] = idleScreen(s);
  setPanel(key, s.notice && h("p", { class: "notice", role: "status" }, s.notice), h("h1", { tabindex: -1 }, title), ...body);
}

function setPanel(key, ...nodes) {
  const panel = $("panel");
  const hadFocus = panel.contains(document.activeElement);
  panel.dataset.key = key;
  panel.replaceChildren(...nodes.filter(Boolean));
  if (hadFocus) panel.querySelector("h1").focus();
}

/* ---------- calibrate: a run ---------- */

const live = {};

function showRun(s) {
  const run = s.run;
  const panel = $("panel");
  if (panel.dataset.key !== "running") {
    live.title = h("h1", { tabindex: -1, "aria-live": "polite" });
    live.now = h("p", { class: "now" });
    live.bar = h("i");
    live.track = h("div", { class: "track", role: "progressbar", "aria-label": "This step", "aria-valuemin": 0, "aria-valuemax": 100 }, live.bar);
    live.steps = Object.fromEntries(run.stages.map((stage) => {
      const detail = h("span", { class: "detail" });
      return [stage.key, { row: h("li", {}, h("span", { class: "mark" }), STEP[stage.key][0], detail), detail }];
    }));
    setPanel("running",
      h("p", { class: "notice" }, run.practice ? "Practice run: nothing is burned or saved" : `${run.media}${run.mid ? `, ${run.mid}` : ""}`),
      live.title, live.now, live.track,
      h("ol", { class: "steps" }, Object.values(live.steps).map((step) => step.row)),
      actions(button("Stop", stopRun), !run.practice && h("span", { class: "small soft" }, "You can walk away. The PC stays awake.")));
  }
  const active = run.stages.find((stage) => stage.key === run.stage);
  const title = run.pass > 1 && active.key === "measure" ? "Measuring again, at another speed" : STEP[active.key][1];
  if (live.title.textContent !== title) live.title.textContent = title;
  live.now.textContent = active.detail;
  const known = active.fraction !== null;
  live.track.classList.toggle("unknown", !known);
  live.bar.style.width = known ? `${active.fraction * 100}%` : "";
  if (known) live.track.setAttribute("aria-valuenow", Math.round(active.fraction * 100));
  else live.track.removeAttribute("aria-valuenow");
  for (const stage of run.stages) {
    const step = live.steps[stage.key];
    step.row.dataset.status = stage.status;
    step.detail.textContent = stage.status === "done" ? stage.detail || "Done" : "";
  }
}

function stopRun() {
  const { run } = state;
  const burning = !run.practice && (run.stage === "burn" || run.stage === "erase");
  if (run.practice) return void api().cancel();
  ask("Stop the calibration?", burning ? "The disc is being written. Stopping now ruins it." : run.burned
    ? "The test pattern is already on the disc, so you can measure it later without burning another."
    : "Nothing has been burned yet.", [["Keep going", null, "main"], ["Stop", () => api().cancel()]]);
}

const degrees = (value) => `±${value < 0.1 ? value.toFixed(3) : value.toFixed(2)}°`;

function showDone(s) {
  const r = s.result;
  const key = JSON.stringify(["done", r.id, r.practice, s.studio]);
  if ($("panel").dataset.key === key) return;
  const facts = h("dl", { class: "facts" },
    [["Track pitch", `${r.pitch_um.toFixed(4)} µm`], ["Expected angle error", r.angle_sigma_deg === null ? null : degrees(r.angle_sigma_deg)], ["Points measured", r.points]]
      .filter(([, value]) => value !== null)
      .map(([name, value]) => h("div", {}, h("dt", {}, name), h("dd", {}, String(value)))));
  const notes = r.notes.map((note) => h("p", { class: "note" }, note));
  if (r.practice) {
    setPanel(key, h("h1", { tabindex: -1 }, "That's the whole run"),
      h("p", { class: "soft" }, "These numbers come from a simulated disc. With a real one, the result goes into DiscImageStudio here, ready for your picture."),
      facts, actions(main("Done", () => api().home())));
    return;
  }
  const { path, download, error } = s.studio;
  let next;
  if (download !== null) next = [h("span", { role: "status" }, downloadText(download)), button("Cancel", cancelDownload)];
  else if (path) next = [main("Open in DiscImageStudio", (e) => openStudio(e, r.id))];
  else next = [main("Get DiscImageStudio", () => offerStudio(r.id))];
  setPanel(key, h("h1", { tabindex: -1 }, r.radii_only ? "Half way there" : "Calibrated"),
    h("p", { class: "soft" }, r.radii_only
      ? `The radii for ${r.name} are measured and saved.`
      : `${r.name} is ${path ? "in DiscImageStudio" : "saved, and DiscImageStudio will have it when you install it"}. Its project is first in the Recent list there: open it, drop in a picture, and burn a fresh disc from the same pack.`),
    facts, ...notes, error && h("p", { class: "note" }, error),
    actions(next, button("Share", (e) => share(e, r.id)), button("Calibrate another", () => api().home(), "quiet")));
}

function showError(s) {
  const e = s.error;
  const key = JSON.stringify(["error", e]);
  if ($("panel").dataset.key === key) return;
  setPanel(key, h("h1", { tabindex: -1 }, "The calibration stopped"), h("p", { class: "soft", role: "alert" }, e.message),
    e.detail && h("details", {}, h("summary", {}, "Details"), h("pre", {}, e.detail)),
    actions(
      e.can_measure ? main("Measure again", () => api().measure_again()) : main("Start over", () => api().home()),
      e.can_measure && button("Not now", () => api().home()),
      button("Copy log", copyLog), !e.practice && button("Report a problem", () => api().report(), "quiet")));
}

async function copyLog(event) {
  await call(event, async () => {
    await navigator.clipboard.writeText((await api().log()) || "The log is empty.");
    toast("Log copied.");
  });
}

/* ---------- calibrations ---------- */

async function share(event, id) {
  const name = await call(event, () => api().save_calibration(id));
  if (name) toast(`Saved ${name}. Anyone with DiscTuner can import it.`);
}

async function importOne(event) {
  const name = await call(event, () => api().import_calibration());
  if (name) toast(`Added ${name}.`);
}

function describe(c) {
  const day = c.created && new Date(c.created);
  return [FAMILY[c.family], c.drive, day && !isNaN(day) && day.toLocaleDateString(undefined, { dateStyle: "medium" }),
    c.radii_only ? "radii only" : c.angle_sigma_deg !== null && degrees(c.angle_sigma_deg)].filter(Boolean).join("  ·  ");
}

function showLibrary(s) {
  const page = $("library");
  const key = JSON.stringify(s.library);
  if (page.dataset.key === key) return;
  page.dataset.key = key;
  const head = h("div", { class: "head" },
    h("div", {}, h("h1", { tabindex: -1 }, "Calibrations"),
      h("p", { class: "soft" }, "Each one fits a kind of disc in the drive that burned it. A shared one is a good start on the same drive model; check it with a test burn.")),
    button("Import a file", importOne));
  const list = s.library.length
    ? h("ul", { class: "rows" }, s.library.map((c) => h("li", {},
      h("div", {}, h("h2", {}, c.name), h("p", { class: "num" }, describe(c))),
      actions(
        button("Open in DiscImageStudio", (e) => openStudio(e, c.id)),
        button("Share", (e) => share(e, c.id)),
        button("Show project", (e) => call(e, () => api().show_project(c.id)), "quiet"),
        button("Remove", () => ask(`Remove ${c.name}?`, "It's taken out of DiscImageStudio's presets too. Projects you made with it stay.", [
          ["Keep it"], ["Remove", () => call(null, () => api().remove_calibration(c.id)), "main"]]), "quiet")))))
    : h("p", { class: "soft" }, "None yet. Calibrate a disc, or import a file someone shared with you.");
  page.replaceChildren(head, list);
}

/* ---------- setup ---------- */

let patternBytes = 0;

function showSetup(s) {
  const page = $("setup");
  const { path, download, error } = s.studio;
  const key = JSON.stringify([s.studio, patternBytes, s.view === "running"]);
  if (page.dataset.key === key) return;
  page.dataset.key = key;
  const row = (title, ...body) => h("div", { class: "setting" }, h("h2", {}, title), h("div", {}, body));
  page.replaceChildren(
    h("div", { class: "head" }, h("h1", { tabindex: -1 }, "Setup")),
    row("DiscImageStudio",
      h("p", { class: "soft", role: "status" }, download !== null ? downloadText(download) : path || "Not found on this PC. It's the program that burns the picture."),
      error && h("p", { class: "note" }, error),
      actions(download !== null ? button("Cancel", cancelDownload)
        : [!path && main("Get DiscImageStudio", () => offerStudio()), button(path ? "Use another copy" : "I have it already", () => api().locate_studio())])),
    row("Disk space",
      h("p", { class: "soft num" }, patternBytes ? `Test patterns use ${(patternBytes / 1e9).toFixed(1)} GB. They're kept so the next calibration starts sooner.` : "No test patterns are stored right now."),
      patternBytes > 0 && actions(h("button", { type: "button", class: "btn", disabled: s.view === "running", onclick: async (e) => { await call(e, () => api().clear_patterns()); loadStorage(); } }, "Delete test patterns"))),
    row("Help",
      h("p", { class: "soft" }, "The log holds everything the last calibration did."),
      actions(button("Copy log", copyLog), button("Report a problem", () => api().report()), button("Read the guide", () => api().link("guide")))),
    row("About",
      h("p", { class: "soft" }, `DiscTuner ${s.version}, free and open source. The measuring is done by disc-probe, by Ashley-QwQ. The picture burning is done by DiscImageStudio, by JiaFeiMiao-K-Cat.`),
      actions(button("Check for updates", () => api().link("releases")), button("disc-probe", () => api().link("discprobe"), "quiet"), button("DiscImageStudio", () => api().link("studio"), "quiet"))));
}

async function loadStorage() {
  patternBytes = (await call(null, () => api().storage())) || 0;
  if (state) showSetup(state);
}

/* ---------- drawing the state ---------- */

function showDrive(s) {
  const node = $("drive");
  const key = JSON.stringify([s.drives, s.drive, s.view === "running"]);
  if (node.dataset.key === key) return;
  node.dataset.key = key;
  if (s.drives.length < 2) {
    node.replaceChildren(s.drives.length ? `${s.drives[0].letter} ${s.drives[0].name}` : "No drive");
    return;
  }
  node.replaceChildren(h("select", { "aria-label": "Drive", disabled: s.view === "running", onchange: (e) => api().select_drive(e.target.value) },
    s.drives.map((d) => h("option", { value: d.letter, selected: d.letter === s.drive }, `${d.letter} ${d.name}`))));
}

function showDisc(s) {
  const run = s.run;
  if (s.view === "idle") {
    const present = Boolean(s.disc && !["TRAY_OPEN", "NO_DISC", "LOADING"].includes(s.disc.state));
    const burned = present && s.disc.state !== "BLANK" ? 1 : 0;
    disc.set({ present, burned, points: [], spinning: s.scanning && s.drives.length > 0 });
    $("legend").textContent = "";
    return;
  }
  const burn = run.stages.find((stage) => stage.key === "burn");
  const burned = run.burned ? 1 : burn?.fraction || 0;
  disc.set({ present: true, burned, points: run.points, spinning: s.view === "running" });
  $("legend").textContent = run.points.some((p) => p.err !== null)
    ? `Each dot is a measured radius. Its angle error is drawn ${DiscView.ERROR_ZOOM} times larger.` : "";
}

function render(s) {
  state = s;
  showDrive(s);
  showDisc(s);
  ({ idle: showIdle, running: showRun, done: showDone, error: showError })[s.view](s);
  showLibrary(s);
  showSetup(s);
  if (openAfterDownload && s.studio.download === null) {
    const id = openAfterDownload;
    if (s.studio.path) { openAfterDownload = null; openStudio(null, id); }
    else if (s.studio.error) { openAfterDownload = null; toast(s.studio.error, true); }
  }
}

function go(name) {
  for (const node of document.querySelectorAll("nav button")) {
    if (node.dataset.tab === name) node.setAttribute("aria-current", "page");
    else node.removeAttribute("aria-current");
  }
  for (const id of ["calibrate", "library", "setup"]) $(id).hidden = id !== name;
  if (name === "setup") loadStorage();
}
for (const node of document.querySelectorAll("nav button")) node.addEventListener("click", () => go(node.dataset.tab));

async function listen() {
  let rev = -1;
  for (;;) {
    try {
      const next = await api().wait(rev);
      if (next.rev !== rev) render(next);
      rev = next.rev;
    } catch (error) {
      console.error(error);
      await new Promise((resolve) => setTimeout(resolve, 1000));
    }
  }
}
if (window.pywebview?.api?.wait) listen();
else window.addEventListener("pywebviewready", listen, { once: true });
