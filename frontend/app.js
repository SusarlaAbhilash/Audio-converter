const $ = (id) => document.getElementById(id);
const input = $("scriptInput");
const speakerList = $("speakerList");
const segmentsEl = $("segments");
const renderBtn = $("renderBtn");
let parsed = null, voices = [], assignments = {}, currentProject = null, authUser = null;
let saveTimer = null, savedCharacters = [], productionAudioAssets = [];
const activeAudioJobPolls = new Set();

const sample = [
  "INT. COASTAL CONTROL ROOM - NIGHT", "",
  "The room is dark. A warning light flashes across the control panel.", "",
  "KARTHIK", "(quietly)", "The signal is coming back.", "",
  "NILA", "Don't touch that panel.", "",
  "DEVENDRA (V.O.)", "You have no idea what you've started.", "",
  "KARTHIK: Then tell me the truth."
].join("\n");


function uploadToCloudStorage(url, file, contentType, onProgress) {
  const CHUNK_BYTES = 8 * 1024 * 1024;
  const total = file.size;

  function request(method, body, headers = {}) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open(method, url, true);
      xhr.setRequestHeader("Content-Type", contentType || file.type || "application/octet-stream");
      Object.entries(headers).forEach(([key, value]) => xhr.setRequestHeader(key, value));
      xhr.onload = () => {
        const range = xhr.getResponseHeader("Range") || "";
        if (xhr.status === 308) resolve({ complete: false, range });
        else if (xhr.status === 200 || xhr.status === 201) resolve({ complete: true, range });
        else reject(new Error("Cloud Storage upload failed (" + xhr.status + "): " + (xhr.responseText || "Upload not accepted.")));
      };
      xhr.onerror = () => reject(new Error("Network error while uploading to Cloud Storage."));
      xhr.onabort = () => reject(new Error("Cloud Storage upload was cancelled."));
      xhr.send(body);
    });
  }

  async function currentOffset() {
    const result = await request("PUT", new Blob([]), {
      "Content-Range": "bytes */" + total
    });
    if (result.complete) return total;
    const match = result.range.match(/bytes=0-(\d+)/);
    return match ? Number(match[1]) + 1 : 0;
  }

  return (async () => {
    if (!total) throw new Error("Cannot upload an empty file.");
    let offset = 0;
    let lastReported = 0;

    while (offset < total) {
      const end = Math.min(total, offset + CHUNK_BYTES);
      const chunk = file.slice(offset, end);
      let response;
      try {
        response = await request("PUT", chunk, {
          "Content-Range": "bytes " + offset + "-" + (end - 1) + "/" + total
        });
      } catch (error) {
        // Query the server's persisted byte range before retrying; never assume
        // how many bytes were accepted before a network interruption.
        response = null;
        try { offset = await currentOffset(); }
        catch (probeError) {
          throw new Error(error.message + " Could not resume the session: " + probeError.message);
        }
        if (offset >= total) {
          if (onProgress) onProgress(1);
          return;
        }
        continue;
      }

      if (response.complete) {
        offset = total;
      } else {
        const match = response.range.match(/bytes=0-(\d+)/);
        const accepted = match ? Number(match[1]) + 1 : 0;
        if (accepted <= offset && end > offset) {
          // A 308 with no new committed byte can be safely retried after a
          // status query, but avoid a tight retry loop on a broken session.
          const resumed = await currentOffset();
          if (resumed <= offset) throw new Error("Cloud Storage did not acknowledge the next upload chunk.");
          offset = resumed;
        } else {
          offset = accepted;
        }
      }

      if (offset > lastReported) {
        lastReported = offset;
        if (onProgress) onProgress(Math.min(1, offset / total));
      }
    }
    if (onProgress) onProgress(1);
  })();
}
function readCookie(name) {
  const prefix = name + "=";
  const item = document.cookie.split(";").map((part) => part.trim()).find((part) => part.startsWith(prefix));
  return item ? decodeURIComponent(item.slice(prefix.length)) : "";
}

async function api(url, options = {}) {
  const headers = new Headers(options.headers || {});
  const method = String(options.method || "GET").toUpperCase();
  if (!["GET", "HEAD", "OPTIONS"].includes(method)) {
    const csrf = readCookie("sv_csrf");
    if (csrf) headers.set("X-CSRF-Token", csrf);
  }
  const response = await fetch(url, { ...options, headers, credentials: "same-origin" });
  const type = response.headers.get("content-type") || "";
  const body = type.includes("application/json")
    ? await response.json().catch(() => ({}))
    : await response.text().catch(() => "");
  if (!response.ok) {
    const message = typeof body === "object" ? (body.detail || body.message) : body;
    throw new Error(message || ("Request failed (" + response.status + ")"));
  }
  return body;
}

async function fetchBlob(url) {
  const response = await fetch(url, { credentials: "same-origin", cache: "no-store" });
  if (!response.ok) throw new Error("File request failed (" + response.status + ").");
  return response.blob();
}
function status(id, message, error = false) {
  const el = $(id);
  if (!el) return;
  el.textContent = message || "";
  el.hidden = !message;
  el.classList.toggle("error", Boolean(error));
}
function showToast(message, error = false) {
  let el = $("toast");
  if (!el) {
    el = document.createElement("div"); el.id = "toast"; el.className = "toast"; document.body.append(el);
  }
  el.textContent = message; el.classList.toggle("error", error); el.classList.add("visible");
  clearTimeout(el._timer); el._timer = setTimeout(() => el.classList.remove("visible"), 4500);
}
function projectId() { return currentProject?.project_id || $("projectSelect")?.value || "default"; }
function styleChoice() { return document.querySelector('input[name="visualStyle"]:checked')?.value || "realistic"; }
function sourceChoice() { return document.querySelector('input[name="assetSource"]:checked')?.value || "upload"; }

window.addEventListener("studiovoice-auth-ready", onAuthReady);
async function onAuthReady(event) {
  const user = event.detail?.user || window.SVAuth?.currentUser || null;
  const error = event.detail?.error || window.SVAuth?.error || "";
  if (!user) {
    authUser = null; $("authPanel").hidden = false; $("appShell").hidden = true;
    $("signedInUser").hidden = true; $("statusText").textContent = error ? "Sign-in setup required" : "Not signed in";
    $("statusDot").classList.remove("ready");
    if (error) status("authError", error, true);
    return;
  }
  authUser = user; $("authPanel").hidden = true; $("appShell").hidden = false;
  $("signedInUser").hidden = false; $("userLabel").textContent = user.displayName || user.email || "Signed in";
  $("statusText").textContent = "Signed in · cloud workspace"; $("statusDot").classList.add("ready");
  status("authError", "");
  await loadProjects(); await loadVoices(); await loadLexicon(); await checkHealth();
  await loadRendererStatus();
  await loadProductionHistory();
  await loadSubtitleTranslationSettings();
  await loadCinemaDirectorSettings();
}

$("togglePasswordVisibility").addEventListener("click", () => {
  const password = $("authPassword");
  const show = password.type === "password";
  password.type = show ? "text" : "password";
  $("togglePasswordVisibility").textContent = show ? "Hide" : "Show";
  $("togglePasswordVisibility").setAttribute("aria-pressed", String(show));
});

$("emailAuthForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  status("authError", "");
  const button = $("emailAuthBtn");
  const email = $("authEmail").value.trim();
  const password = $("authPassword").value;
  button.disabled = true;
  button.textContent = "Signing in…";
  try {
    if (!window.SVAuth) throw new Error("The sign-in service is still loading. Refresh and try again.");
    await window.SVAuth.signInEmail(email, password);
    $("authPassword").value = "";
  } catch (error) {
    status("authError", error?.message || "Could not sign in. Please try again.", true);
  } finally {
    button.disabled = false;
    button.textContent = "Sign in";
  }
});
$("signOutBtn").addEventListener("click", async () => {
  try { await window.SVAuth.signOut(); $("appShell").hidden = true; $("authPanel").hidden = false; }
  catch (e) { showToast(e.message, true); }
});

let rendererPollTimer = null;
function applyRendererState(info) {
  const bar = $("rendererToolbar");
  if (!bar) return;
  if (!info || info.configured === false) {
    bar.hidden = true;
    return;
  }
  bar.hidden = false;
  const st = String(info.status || "UNKNOWN").toUpperCase();
  const labels = {
    RUNNING: "Running (" + (info.instance || "renderer") + ")",
    TERMINATED: "Stopped (off-duty)",
    STOPPED: "Stopped (off-duty)",
    PROVISIONING: "Starting…",
    STAGING: "Starting…",
    STOPPING: "Stopping…",
    SUSPENDING: "Stopping…",
  };
  $("rendererStatusText").textContent = labels[st] || st;
  const startBtn = $("startRendererBtn");
  const stopBtn = $("stopRendererBtn");
  const isTransition = ["PROVISIONING", "STAGING", "STOPPING", "SUSPENDING"].includes(st);
  if (startBtn) startBtn.disabled = isTransition || st === "RUNNING";
  if (stopBtn) stopBtn.disabled = isTransition || st === "TERMINATED" || st === "STOPPED";
  clearTimeout(rendererPollTimer);
  if (isTransition) {
    rendererPollTimer = setTimeout(async () => {
      await loadRendererStatus();
      await checkHealth();
      await loadProductionHistory();
    }, 5000);
  }
}

async function loadRendererStatus() {
  if (!authUser) return;
  try {
    const info = await api("/api/renderer/status");
    applyRendererState(info);
  } catch (e) {
    const bar = $("rendererToolbar");
    if (bar) bar.hidden = false;
    if ($("rendererStatusText")) $("rendererStatusText").textContent = e.message || "Status unavailable";
  }
}

async function controlRendererServer(action) {
  if (action === "stop" && !window.confirm("Stop the renderer server? Make sure no shot is actively rendering.")) return;
  const startBtn = $("startRendererBtn");
  const stopBtn = $("stopRendererBtn");
  if (startBtn) startBtn.disabled = true;
  if (stopBtn) stopBtn.disabled = true;
  try {
    const info = await api("/api/renderer/" + action, { method: "POST" });
    applyRendererState(info);
    showToast(action === "start" ? "Renderer server starting. Queued jobs will begin shortly." : "Renderer server stopping.");
  } catch (e) {
    showToast(e.message, true);
    await loadRendererStatus();
  }
}

$("startRendererBtn")?.addEventListener("click", () => controlRendererServer("start"));
$("stopRendererBtn")?.addEventListener("click", () => controlRendererServer("stop"));

function setPage(page) {
  const views = {
    "video-studio": "videoStudioView", "audio-studio": "audioStudioView",
    "video-library": "videoLibraryView", "audio-library": "audioLibraryView"
  };
  Object.entries(views).forEach(([key, id]) => { $(id).hidden = key !== page; });
  document.querySelectorAll(".nav-tab").forEach((b) => b.classList.toggle("active", b.dataset.page === page));
  if (page === "video-library") loadLibrary("video");
  if (page === "audio-library") loadLibrary("audio");
  if (page === "video-studio") loadCharacters();
  if (page === "audio-studio") loadAudioRenderJobs();
}
document.querySelectorAll(".nav-tab").forEach((b) => b.addEventListener("click", () => setPage(b.dataset.page)));

async function loadProjects() {
  try {
    let result = await api("/api/projects");
    if (!result.projects?.length) {
      await api("/api/projects", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: "My Studio" }) });
      result = await api("/api/projects");
    }
    const select = $("projectSelect"); select.replaceChildren();
    result.projects.forEach((p) => {
      const opt = document.createElement("option"); opt.value = p.project_id; opt.textContent = p.name; select.append(opt);
    });
    const chosen = result.projects.find((p) => p.project_id === currentProject?.project_id) || result.projects[0];
    select.value = chosen.project_id; await openProject(chosen.project_id);
  } catch (e) { status("projectSaveStatus", e.message, true); }
}
async function openProject(id) {
  try {
    currentProject = await api("/api/projects/" + encodeURIComponent(id));
    input.value = currentProject.script || ""; assignments = currentProject.assignments || {};
    $("charCount").textContent = input.value.length.toLocaleString() + " characters";
    status("projectSaveStatus", "Cloud project loaded");
    updateProjectStorageStatus(currentProject);
    resetParsed();
    await loadCharacters(); await loadCounters(); await loadProductionOptions();
    if (input.value.trim()) await parseScript(false);
    await loadProductionHistory();
    await loadAudioRenderJobs();
  } catch (e) { status("projectSaveStatus", e.message, true); }
}
$("projectSelect").addEventListener("change", async (e) => { await saveProject(); await openProject(e.target.value); });
$("newProjectBtn").addEventListener("click", async () => {
  const name = $("newProjectName").value.trim();
  if (!name) return showToast("Enter a project name.", true);
  try {
    const p = await api("/api/projects", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }) });
    const opt = document.createElement("option"); opt.value = p.project_id; opt.textContent = p.name;
    $("projectSelect").prepend(opt); $("projectSelect").value = p.project_id; $("newProjectName").value = "";
    await openProject(p.project_id); setPage("video-studio");
  } catch (e) { showToast(e.message, true); }
});
function scheduleSave() {
  if (!authUser || !currentProject) return;
  status("projectSaveStatus", "Saving…"); clearTimeout(saveTimer); saveTimer = setTimeout(saveProject, 650);
}
async function saveProject() {
  if (!currentProject || !authUser) return;
  try {
    currentProject = await api("/api/projects/" + encodeURIComponent(projectId()), {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ script: input.value, assignments })
    });
    status("projectSaveStatus", "All changes saved");
  } catch (e) { status("projectSaveStatus", "Save failed: " + e.message, true); }
}
input.addEventListener("input", () => {
  $("charCount").textContent = input.value.length.toLocaleString() + " characters"; scheduleSave();
});
$("sampleBtn").addEventListener("click", () => { input.value = sample; input.dispatchEvent(new Event("input")); });
$("scriptFile").addEventListener("change", importScript);
$("parseBtn").addEventListener("click", () => parseScript(true));
$("renderBtn").addEventListener("click", renderAudio);
$("refreshAudioJobsBtn").addEventListener("click", loadAudioRenderJobs);
$("lexiconForm").addEventListener("submit", saveLexicon);
$("characterDesignForm").addEventListener("submit", submitCharacterDesign);
$("referenceUploadForm").addEventListener("submit", uploadReference);
$("generateVideoBtn").addEventListener("click", generateVideo);
$("videoUpload").addEventListener("change", (e) => uploadMedia(e, "video"));
$("audioUpload").addEventListener("change", (e) => uploadMedia(e, "audio"));
$("sceneImageUpload").addEventListener("change", uploadSceneArtwork);

document.querySelectorAll('input[name="assetSource"]').forEach((radio) => {
  radio.addEventListener("change", () => {
    $("uploadReferencePanel").hidden = sourceChoice() !== "upload";
    $("generateCharacterPanel").hidden = sourceChoice() !== "generate";
  });
});

async function importScript(event) {
  const file = event.target.files?.[0]; if (!file) return;
  const form = new FormData(); form.append("file", file);
  try {
    const data = await api("/api/import-script", { method: "POST", body: form });
    input.value = data.text; input.dispatchEvent(new Event("input")); await saveProject(); await parseScript(true);
  } catch (e) { showToast(e.message, true); }
  finally { event.target.value = ""; }
}
function resetParsed() {
  parsed = null; renderBtn.disabled = true;
  speakerList.className = "empty"; speakerList.innerHTML = '<div class="empty-icon">♫</div><strong>No characters detected yet</strong><p>Parse your screenplay to assign voices.</p>';
  segmentsEl.className = "segments-empty"; segmentsEl.textContent = "Parsed dialogue and narration will appear here.";
  $("speakerCount").textContent = "0 speakers"; $("segmentCount").textContent = "0 segments"; $("parsedCount").textContent = "Not parsed";
}
async function loadVoices() {
  const result = await api("/api/voices"); voices = result.voice_slots || [];
}
async function parseScript(showMessage = true) {
  if (!input.value.trim()) { if (showMessage) showToast("Paste or import a screenplay first.", true); return; }
  const result = await api("/api/parse", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ script: input.value })
  });
  if (!voices.length) await loadVoices();
  parsed = result;
  parsed.speakers.forEach((name) => {
    if (!assignments[name]) assignments[name] = name === "NARRATOR"
      ? { gender: "male", voices: { en: "Anirban", te: "Anirban" } }
      : { gender: "", voices: { en: "", te: "" } };
  });
  renderSpeakers(); renderSegments(); scheduleSave();
  $("speakerCount").textContent = parsed.speakers.length + " speakers";
  $("segmentCount").textContent = parsed.segment_count + " segments";
  $("parsedCount").textContent = parsed.dialogue_count + " dialogue · " + parsed.narration_count + " narration";
  renderBtn.disabled = !parsed.speakers.length;
  if (showMessage) showToast("Screenplay parsed. Assign character voices in Audio Studio.");
}
function voiceOptions(language, gender) {
  if (!gender) return [{ value: "", label: "Choose gender first" }];
  return [{ value: "", label: "Choose voice" }, ...voices.filter((v) => v.gender === gender)
    .map((v) => ({ value: v.id, label: v.name + " · " + (v.trained_languages.includes(language) ? "trained" : "cross-lingual") }))];
}
function defaultVoice(gender, language, speaker) {
  const pool = gender === "male" ? ["Siddhant", "Satvik", "Nakul", "Anirban", "Vasant"] : ["Vaidehi", "Ahana", "Malini", "Charvi", "Jahnavi"];
  const list = pool.filter((id) => voices.some((v) => v.id === id && v.gender === gender && v.trained_languages.includes(language)));
  const used = new Set(Object.entries(assignments).filter(([n, a]) => n !== speaker && a.gender === gender).map(([, a]) => a.voices?.[language]));
  return list.find((id) => !used.has(id)) || list[0] || "";
}
function makeVoiceSelect(title, field, current, options, speaker) {
  const label = document.createElement("label"); label.textContent = title;
  const select = document.createElement("select");
  options.forEach((opt) => { const o = document.createElement("option"); o.value = opt.value; o.textContent = opt.label; o.selected = opt.value === current; select.append(o); });
  if (field === "gender") {
    select.addEventListener("change", () => {
      assignments[speaker].gender = select.value; assignments[speaker].voices = { en: "", te: "" };
      if (select.value) {
        assignments[speaker].voices.en = defaultVoice(select.value, "en", speaker);
        assignments[speaker].voices.te = defaultVoice(select.value, "te", speaker);
      }
      renderSpeakers(); scheduleSave();
    });
    label.append(select); return label;
  }
  const group = document.createElement("div"); group.className = "voice-select-control";
  label.append(select);
  const preview = document.createElement("button"); preview.type = "button"; preview.className = "preview-voice";
  preview.textContent = "Create preview"; preview.disabled = !current;
  preview.addEventListener("click", () => previewVoice(field, select.value, preview));
  select.addEventListener("change", () => { assignments[speaker].voices[field] = select.value; preview.disabled = !select.value; scheduleSave(); });
  group.append(label, preview); return group;
}
function renderSpeakers() {
  speakerList.className = "speaker-list"; speakerList.replaceChildren();
  parsed.speakers.forEach((name) => {
    const config = assignments[name];
    const card = document.createElement("div"); card.className = "speaker-card";
    const top = document.createElement("div"); top.className = "speaker-top";
    const title = document.createElement("strong"); title.className = "speaker-name"; title.textContent = name;
    const kind = document.createElement("span"); kind.className = "speaker-kind"; kind.textContent = name === "NARRATOR" ? "Narration" : "Character";
    top.append(title, kind);
    const controls = document.createElement("div"); controls.className = "voice-controls";
    controls.append(makeVoiceSelect("Gender", "gender", config.gender, [{value:"",label:"Choose gender"},{value:"male",label:"Male"},{value:"female",label:"Female"}], name));
    controls.append(makeVoiceSelect("English voice", "en", config.voices.en, voiceOptions("en",config.gender), name));
    controls.append(makeVoiceSelect("Telugu voice", "te", config.voices.te, voiceOptions("te",config.gender), name));
    card.append(top, controls); speakerList.append(card);
  });
}
function renderSegments() {
  segmentsEl.className = "segment-list"; segmentsEl.replaceChildren();
  parsed.segments.forEach((s) => {
    const row = document.createElement("div"); row.className = "segment";
    const type = document.createElement("span"); type.className = "seg-type"; type.textContent = s.kind.replace("_"," ");
    const speaker = document.createElement("span"); speaker.className = "seg-speaker"; speaker.textContent = s.speaker || "—";
    const body = document.createElement("div"); body.className = "seg-text";
    if (s.delivery) { const note = document.createElement("span"); note.className = "seg-delivery"; note.textContent = "(" + s.delivery + ") "; body.append(note); }
    body.append(document.createTextNode(s.text)); row.append(type,speaker,body); segmentsEl.append(row);
  });
}
async function previewVoice(language, voiceId, button) {
  const old = button.textContent; button.disabled = true; button.textContent = "Preparing…";
  try {
    const result = await api("/api/voices/preview", {
      method:"POST", headers:{"Content-Type":"application/json"},
      body:JSON.stringify({voice_id:voiceId,language,project_id:projectId(),text:$("previewTextInput")?.value.trim() || undefined})
    });
    const previewUrl = await api("/api/projects/" + encodeURIComponent(projectId()) + "/media/" + encodeURIComponent(result.asset_id) + "/signed-url");
    $("voicePreviewPlayer").src = previewUrl.url;
    $("previewVoiceLabel").textContent = result.voice + " · " + language.toUpperCase();
    $("voicePreviewResult").hidden = false; await loadCounters();
  } catch(e) { showToast(e.message,true); }
  finally { button.disabled = false; button.textContent = old; }
}
async function renderAudio() {
  if (!parsed) return showToast("Parse the screenplay first.", true);
  const language = $("outputLanguage").value;
  for (const speaker of parsed.speakers) {
    const has = parsed.segments.some((s) => s.speaker === speaker && (s.kind === "dialogue" || (s.kind === "narration" && $("includeNarration").checked)));
    if (has && !assignments[speaker]?.voices?.[language]) return showToast("Choose a " + language + " voice for " + speaker + ".", true);
  }
  renderBtn.disabled = true;
  renderBtn.textContent = "Submitting…";
  status("renderStatus", "Submitting a durable server-side audio task. You can close StudioVoice after it is accepted.");
  try {
    const result = await api("/api/render", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        script: input.value,
        assignments,
        language,
        project_id: projectId(),
        pause_ms: Number($("pauseMs").value),
        include_narration: $("includeNarration").checked
      })
    });
    status("renderStatus", "Audio task accepted. It will continue on the server if you close this page or switch apps. Job ID: " + result.job_id);
    await loadAudioRenderJobs();
    watchAudioRenderJob(result.job_id);
  } catch (error) {
    status("renderStatus", error.message, true);
  } finally {
    renderBtn.disabled = false;
    renderBtn.textContent = "Generate WAV →";
  }
}

function audioRenderJobCard(job) {
  const card = document.createElement("article");
  card.className = "production-job-card";
  card.id = "audio-render-job-" + job.job_id;
  const top = document.createElement("div");
  top.className = "production-job-top";
  const heading = document.createElement("strong");
  heading.textContent = "Screenplay WAV · " + String(job.language || "").toUpperCase() + " · " + new Date(job.created_at).toLocaleString();
  const state = document.createElement("span");
  state.className = "job-status-pill " + (job.status || "queued");
  state.textContent = job.status || "queued";
  top.append(heading, state);

  const progress = document.createElement("div");
  progress.className = "production-progress-track";
  const bar = document.createElement("div");
  bar.className = "production-progress-bar";
  bar.style.width = Math.max(0, Math.min(100, Number(job.progress || 0))) + "%";
  progress.append(bar);

  const stage = document.createElement("p");
  stage.className = "production-stage";
  stage.textContent = job.stage_detail || job.current_stage || "Waiting for the private speech worker.";
  const details = document.createElement("div");
  details.className = "production-job-meta";
  details.textContent = Number(job.segments_total || 0) + " screenplay segments · Job " + job.job_id;
  card.append(top, progress, stage, details);

  if (job.error) {
    const error = document.createElement("p");
    error.className = "error-text";
    error.textContent = job.error;
    card.append(error);
  }
  const actions = document.createElement("div");
  actions.className = "production-job-actions";
  if (job.status === "completed" && job.output_asset_id) {
    const open = document.createElement("button");
    open.className = "secondary";
    open.type = "button";
    open.textContent = "Open in Audio Library";
    open.addEventListener("click", () => setPage("audio-library"));
    actions.append(open);
  } else if (job.status === "queued" || job.status === "processing") {
    const cancel = document.createElement("button");
    cancel.className = "danger-button";
    cancel.type = "button";
    cancel.textContent = "Cancel manually";
    cancel.addEventListener("click", () => cancelAudioRenderJob(job.job_id, cancel));
    actions.append(cancel);
  }
  if (actions.childElementCount) card.append(actions);
  return card;
}

function replaceAudioRenderJob(job) {
  const old = $("audio-render-job-" + job.job_id);
  const next = audioRenderJobCard(job);
  if (old) old.replaceWith(next);
  else $("audioRenderJobs").prepend(next);
}

async function loadAudioRenderJobs() {
  if (!currentProject || !authUser || !projectId()) return;
  const target = $("audioRenderJobs");
  if (!target) return;
  try {
    const result = await api("/api/audio-jobs?project_id=" + encodeURIComponent(projectId()));
    target.replaceChildren();
    if (!result.items?.length) {
      const empty = document.createElement("div");
      empty.className = "empty";
      empty.textContent = "No audio render tasks yet.";
      target.append(empty);
      return;
    }
    result.items.forEach((job) => {
      target.append(audioRenderJobCard(job));
      if (job.status === "queued" || job.status === "processing") watchAudioRenderJob(job.job_id);
    });
  } catch (error) {
    target.textContent = error.message;
  }
}

async function watchAudioRenderJob(jobId) {
  if (activeAudioJobPolls.has(jobId)) return;
  const watchingProjectId = projectId();
  activeAudioJobPolls.add(jobId);
  try {
    while (authUser && projectId() === watchingProjectId) {
      const result = await api("/api/audio-jobs/" + encodeURIComponent(jobId));
      const job = result.job;
      replaceAudioRenderJob(job);
      if (job.status === "completed" && job.output_asset_id) {
        const mediaBase = "/api/projects/" + encodeURIComponent(job.project_id) + "/media/" + encodeURIComponent(job.output_asset_id) + "/signed-url";
        const [playUrl, downloadUrl] = await Promise.all([
          api(mediaBase),
          api(mediaBase + "?download=true")
        ]);
        $("audioPlayer").src = playUrl.url;
        $("downloadLink").href = downloadUrl.url;
        $("downloadLink").target = "_blank";
        $("downloadLink").rel = "noopener";
        $("audioResult").hidden = false;
        status("renderStatus", "WAV generated and saved permanently to the Audio Library.");
        await loadCounters();
        break;
      }
      if (job.status === "failed" || job.status === "cancelled") break;
      await new Promise((resolve) => window.setTimeout(resolve, 7000));
    }
  } catch (error) {
    status("renderStatus", "The task remains on the server. Could not refresh its status: " + error.message, true);
  } finally {
    activeAudioJobPolls.delete(jobId);
  }
}

async function cancelAudioRenderJob(jobId, button) {
  if (!window.confirm("Cancel this audio task manually? It will stop at the next safe speech boundary.")) return;
  button.disabled = true;
  try {
    await api("/api/audio-jobs/" + encodeURIComponent(jobId) + "/cancel", {method: "POST"});
    showToast("Manual cancellation requested.");
  } catch (error) {
    showToast(error.message, true);
    button.disabled = false;
    button.textContent = "Cancel job";
  }
}

async function pauseProduction(jobId, button) {
  button.disabled = true;
  button.textContent = "Pausing…";
  try {
    const updated = await api("/api/productions/" + encodeURIComponent(jobId) + "/pause", { method: "POST" });
    replaceProductionCard(updated);
    showToast(updated.status === "paused"
      ? "Production paused. Saved checkpoints are preserved."
      : "Pause requested. Will pause after the current shot finishes.");
  } catch (error) {
    showToast(error.message, true);
    button.disabled = false;
    button.textContent = "Pause";
  }
}

async function resumeProductionJob(jobId, button, includeSubtitles = null) {
  button.disabled = true;
  button.textContent = "Resuming…";
  try {
    const body = includeSubtitles === null ? {} : { include_subtitles: includeSubtitles };
    const updated = await api("/api/productions/" + encodeURIComponent(jobId) + "/resume", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    replaceProductionCard(updated);
    showToast("Production resumed from saved checkpoints.");
  } catch (error) {
    showToast(error.message, true);
    button.disabled = false;
    button.textContent = includeSubtitles === false ? "Resume without subtitles" : "Resume";
  }
}

$("productionIncludeSubtitles")?.addEventListener("change", () => {
  const box = $("subtitleOptionsContainer");
  if (box) box.hidden = !$("productionIncludeSubtitles").checked;
});
async function saveLexicon(event) {
  event.preventDefault();
  try {
    await api("/api/lexicon",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({
      term:$("lexTerm").value,language:$("lexLanguage").value,spoken_form:$("lexSpoken").value
    })});
    event.target.reset(); await loadLexicon(); showToast("Pronunciation saved.");
  } catch(e) { showToast(e.message,true); }
}
async function loadLexicon() {
  try {
    const result = await api("/api/lexicon"), list = $("lexiconList"); list.replaceChildren();
    $("lexiconCount").textContent = result.entries.length + " entries";
    result.entries.forEach((entry) => {
      const row=document.createElement("div");row.className="lex-row";
      const text=document.createElement("span");text.textContent=entry.term+" ("+entry.language+") → "+entry.spoken_form;
      const del=document.createElement("button");del.className="text-button";del.textContent="Remove";
      del.addEventListener("click",async()=>{try{await api("/api/lexicon?term="+encodeURIComponent(entry.term)+"&language="+entry.language,{method:"DELETE"});loadLexicon();}catch(e){showToast(e.message,true);}});
      row.append(text,del);list.append(row);
    });
  } catch { $("lexiconCount").textContent="Unavailable"; }
}
async function checkHealth() {
  try {
    const h=await api("/api/health");$("statusText").textContent=h.tts_available?"Speech service ready":"Speech worker unavailable";
    $("statusDot").classList.toggle("ready",Boolean(h.tts_available));
  } catch { $("statusText").textContent="Backend unavailable";$("statusDot").classList.remove("ready"); }
}

async function submitCharacterDesign(event) {
  event.preventDefault();const button=$("characterGenerateBtn"),target=$("characterDesignResults");
  const payload={name:$("characterName").value.trim(),description:$("characterDescription").value.trim(),candidate_count:Number($("characterCandidateCount").value),project_id:projectId(),visual_style:styleChoice()};
  button.disabled=true;target.replaceChildren();status("characterDesignStatus","Submitting original design request to GCP…");
  try {
    const job=await api("/api/characters/design",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
    await pollCharacterJob(job.job_id,button,target);
  } catch(e) { status("characterDesignStatus",e.message,true);button.disabled=false; }
}
async function pollCharacterJob(jobId,button,target) {
  let tries=0;
  const poll=async()=>{
    tries++;
    try {
      const job=await api("/api/media-jobs/"+encodeURIComponent(jobId));
      if(job.status==="queued"||job.status==="processing"){
        status("characterDesignStatus","Generating "+(job.character?.name||"character")+" · "+(job.progress||0)+"%");
        if(tries<720)setTimeout(poll,5000);else{status("characterDesignStatus","Still processing on GCP. Job ID: "+jobId);button.disabled=false;}return;
      }
      if(job.status==="completed"){status("characterDesignStatus","Select your preferred character design.");await renderCandidates(job,target);}
      else status("characterDesignStatus",job.error||"Character generation failed.",true);
      button.disabled=false;
    } catch(e) { if(tries<720)setTimeout(poll,8000);else{status("characterDesignStatus",e.message,true);button.disabled=false;} }
  };
  await poll();
}
async function renderCandidates(job,target) {
  target.replaceChildren();
  job.assets.forEach((asset,index)=>{
    const card=document.createElement("article");card.className="character-candidate";
    const img=document.createElement("img");img.alt=job.character?.name||"Character design";
    const details=document.createElement("div");details.className="character-candidate-details";
    const name=document.createElement("strong");name.textContent=asset.name||("Candidate "+(index+1));
    const meta=document.createElement("span");meta.textContent=(job.visual_style||"realistic")+" · "+(asset.width||1024)+"×"+(asset.height||1024);
    details.append(name,meta);
    const approve=document.createElement("button");approve.className="secondary canonical-approve";approve.textContent="Approve this character";
    approve.addEventListener("click",async()=>{
      approve.disabled=true;approve.textContent="Saving…";
      try{
        const saved=await api("/api/characters/design/"+encodeURIComponent(job.job_id)+"/approve",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({asset_index:index})});
        approve.textContent="Approved ✓";status("characterDesignStatus",saved.name+" saved to your cloud project.");
        target.querySelectorAll("button").forEach(b=>{if(b!==approve){b.disabled=true;b.textContent="Not selected";}});
        await loadCharacters();
      }catch(e){approve.disabled=false;approve.textContent="Approve this character";status("characterDesignStatus",e.message,true);}
    });
    card.append(img,details,approve);target.append(card);
    fetchBlob("/api/media-jobs/"+encodeURIComponent(job.job_id)+"/assets/"+index).then(blob=>img.src=URL.createObjectURL(blob)).catch(e=>meta.textContent=e.message);
  });
}
async function uploadReference(event) {
  event.preventDefault();const file=$("referenceImageFile").files?.[0];if(!file)return showToast("Choose a reference image.",true);
  const form=new FormData();form.append("file",file);form.append("character_name",$("referenceCharacterName").value.trim());
  form.append("description",$("referenceCharacterDescription").value.trim());form.append("visual_style",styleChoice());
  $("uploadReferenceBtn").disabled=true;status("characterDesignStatus","Uploading reference to private project storage…");
  try {
    const result=await api("/api/projects/"+encodeURIComponent(projectId())+"/characters/reference",{method:"POST",body:form});
    event.target.reset();status("characterDesignStatus",result.name+" reference saved to project.");
    await loadCharacters();await loadCounters();
  } catch(e) { status("characterDesignStatus",e.message,true); }
  finally { $("uploadReferenceBtn").disabled=false; }
}
async function loadCharacters() {
  if(!currentProject||!authUser)return;
  try {
    const result=await api("/api/projects/"+encodeURIComponent(projectId())+"/characters");
    savedCharacters=result.characters||[];
    const select=$("videoCharacterSelect"),previous=select.value;select.replaceChildren();
    const empty=document.createElement("option");empty.value="";empty.textContent="No character (text-to-video)";select.append(empty);
    savedCharacters.forEach(c=>{const opt=document.createElement("option");opt.value=c.character_id;opt.textContent=c.name+" · "+c.visual_style+" · "+c.asset_source;select.append(opt);});
    if(savedCharacters.some(c=>c.character_id===previous))select.value=previous;
    const box=$("savedCharacters");box.replaceChildren();
    if(savedCharacters.length){const h=document.createElement("h3");h.textContent="Saved project characters";box.append(h);
      const row=document.createElement("div");row.className="saved-character-row";
      savedCharacters.forEach(c=>{const item=document.createElement("div");item.className="saved-character-chip";const img=document.createElement("img");img.alt=c.name;fetchBlob("/api/projects/"+encodeURIComponent(projectId())+"/characters/"+encodeURIComponent(c.character_id)+"/image").then(blob=>img.src=URL.createObjectURL(blob)).catch(()=>{});const label=document.createElement("span");label.textContent=c.name+" · "+c.visual_style;item.append(img,label);row.append(item);});box.append(row);}
  } catch(e) { status("characterDesignStatus",e.message,true); }
}
async function generateVideo() {
  const prompt=$("videoPrompt").value.trim(),style=styleChoice(),source=sourceChoice(),characterId=$("videoCharacterSelect").value||null;
  if(prompt.length<20)return status("videoJobStatus","Describe your scene in at least 20 characters.",true);
  const character=savedCharacters.find(c=>c.character_id===characterId);
  if(character&&character.visual_style!==style)return status("videoJobStatus","Selected character uses "+character.visual_style+" style. Choose the matching style.",true);
  if(source==="upload"&&!characterId)return status("videoJobStatus","Upload a character reference or select a saved character first.",true);
  $("generateVideoBtn").disabled=true;status("videoJobStatus","Submitting video job to GCP…");
  try{
    const job=await api("/api/video/generate",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({
      project_id:projectId(),prompt,visual_style:style,asset_source:source,character_id:characterId,
      duration_seconds:Number($("videoDuration").value),orientation:$("videoOrientation").value
    })});
    await pollVideoJob(job.job_id);
  }catch(e){status("videoJobStatus",e.message,true);}
  finally{$("generateVideoBtn").disabled=false;}
}
async function pollVideoJob(jobId) {
  let tries=0;
  const poll=async()=>{
    tries++;
    try{
      const job=await api("/api/media-jobs/"+encodeURIComponent(jobId));
      if(job.status==="queued"||job.status==="processing"){
        status("videoJobStatus","Rendering on GCP · "+(job.progress||0)+"% · "+jobId);
        if(tries<720)setTimeout(poll,7000);else status("videoJobStatus","Still processing. Job ID: "+jobId);return;
      }
      if(job.status==="completed"){
        status("videoJobStatus","Video completed and saved in your Video Library.");
        const result=$("videoJobResult");result.replaceChildren();
        const b=document.createElement("button");b.className="secondary";b.textContent="Open Video Library";b.addEventListener("click",()=>setPage("video-library"));result.append(b);
        await loadCounters();
      }else status("videoJobStatus",job.error||"Video render failed.",true);
    }catch(e){if(tries<720)setTimeout(poll,9000);else status("videoJobStatus",e.message,true);}
  };await poll();
}

async function uploadSceneArtwork(event) {
  const file = event.target.files?.[0];
  if (!file) return;
  const inputElement = event.target;
  inputElement.disabled = true;
  status("sceneImageUploadStatus", "Preparing secure scene-art upload…");
  try {
    const session = await api("/api/projects/" + encodeURIComponent(projectId()) + "/media/upload-session", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        filename: file.name,
        content_type: file.type || "application/octet-stream",
        size_bytes: file.size,
        media_type: "image",
        title: file.name
      })
    });
    await uploadToCloudStorage(session.upload_url, file, session.content_type, (fraction) => {
      status("sceneImageUploadStatus", "Uploading scene artwork · " + Math.round(fraction * 100) + "%");
    });
    await api("/api/projects/" + encodeURIComponent(projectId()) + "/media/" +
      encodeURIComponent(session.asset_id) + "/complete-upload", { method: "POST" });
    await loadProductionOptions();
    $("productionBackgroundSelect").value = session.asset_id;
    status("sceneImageUploadStatus", "Original scene artwork saved unchanged. AI Cinema will derive a protected 16:9 source frame before generating expanded cinema coverage.");
    await loadCounters();
  } catch (error) {
    status("sceneImageUploadStatus", error.message, true);
  } finally {
    inputElement.disabled = false;
    inputElement.value = "";
  }
}

async function uploadMedia(event,type) {
  const file=event.target.files?.[0];if(!file)return;
  const scriptText=type==="audio"?$("audioScriptAttachment").value:"";
  const sid=type==="audio"?"audioUploadStatus":"videoUploadStatus";
  status(sid,"Preparing a secure direct upload to Cloud Storage…");event.target.disabled=true;
  try{
    const session=await api("/api/projects/"+encodeURIComponent(projectId())+"/media/upload-session",{
      method:"POST",
      headers:{"Content-Type":"application/json"},
      body:JSON.stringify({
        filename:file.name,
        content_type:file.type||"application/octet-stream",
        size_bytes:file.size,
        media_type:type,
        title:file.name,
        script_text:scriptText
      })
    });
    await uploadToCloudStorage(session.upload_url,file,session.content_type,(fraction)=>{
      status(sid,"Uploading directly to Cloud Storage · "+Math.round(fraction*100)+"%");
    });
    status(sid,"Upload complete. Saving the media record to your project…");
    await api("/api/projects/"+encodeURIComponent(projectId())+"/media/"+encodeURIComponent(session.asset_id)+"/complete-upload",{method:"POST"});
    event.target.value="";
    if(type==="audio")$("audioScriptAttachment").value="";
    status(sid,"Saved to your "+type+" library on the server.");
    await loadLibrary(type);await loadCounters();
  }catch(e){status(sid,e.message,true);}finally{event.target.disabled=false;}
}
async function loadLibrary(type) {
  if(!currentProject||!authUser)return;
  const target=$(type==="audio"?"audioLibrary":"videoLibrary");target.innerHTML='<div class="empty">Loading saved '+type+'…</div>';
  try{
    const result=await api("/api/projects/"+encodeURIComponent(projectId())+"/media?media_type="+type);
    target.replaceChildren();
    if(!result.items?.length){const empty=document.createElement("div");empty.className="empty";empty.textContent="No "+type+" files in this project yet.";target.append(empty);return;}
    result.items.forEach(item=>target.append(renderMediaCard(item)));
  }catch(e){target.textContent=e.message;}
}
function renderMediaCard(item) {
  const card=document.createElement("article");card.className="media-card";
  const head=document.createElement("div");head.className="media-card-head";
  const title=document.createElement("strong");title.textContent=item.title||item.filename;
  const meta=document.createElement("span");meta.textContent=formatBytes(item.size_bytes)+" · "+new Date(item.created_at).toLocaleString();
  head.append(title,meta);card.append(head);
  const player=document.createElement(item.media_type==="video"?"video":"audio");player.controls=true;player.preload="metadata";player.className="media-player";card.append(player);
  const signedUrl="/api/projects/"+encodeURIComponent(projectId())+"/media/"+encodeURIComponent(item.asset_id)+"/signed-url";
  api(signedUrl).then((result)=>{player.src=result.url;}).catch(e=>{const t=document.createElement("p");t.className="error-text";t.textContent="Preview unavailable: "+e.message;card.append(t);});
  const actions=document.createElement("div");actions.className="media-card-actions";
  const download=document.createElement("a");download.className="download";download.textContent="Download";
  download.href="#";download.addEventListener("click",async(event)=>{event.preventDefault();try{const result=await api(signedUrl+"?download=true");window.open(result.url,"_blank","noopener");}catch(e){showToast(e.message,true);}});
  const del=document.createElement("button");del.className="danger-button";del.textContent="Delete from server";
  del.addEventListener("click",async()=>{
    if(!confirm("Delete this file and its attached screenplay from your server library?"))return;
    del.disabled=true;
    try{await api("/api/projects/"+encodeURIComponent(projectId())+"/media/"+encodeURIComponent(item.asset_id),{method:"DELETE"});card.remove();await loadCounters();}
    catch(e){showToast(e.message,true);del.disabled=false;}
  });
  actions.append(download,del);card.append(actions);
  if(item.has_script){
    const toggle=document.createElement("button");toggle.className="text-button";toggle.textContent="Show attached screenplay text";
    const pre=document.createElement("pre");pre.className="attached-script";pre.hidden=true;
    toggle.addEventListener("click",async()=>{pre.hidden=!pre.hidden;if(!pre.hidden&&!pre.textContent){try{const data=await api("/api/projects/"+encodeURIComponent(projectId())+"/media/"+encodeURIComponent(item.asset_id)+"/script");pre.textContent=data.text;}catch(e){pre.textContent=e.message;}}toggle.textContent=pre.hidden?"Show attached screenplay text":"Hide attached screenplay text";});
    card.append(toggle,pre);
  }
  return card;
}
async function refreshProjectStorage() {
  if (!currentProject || !authUser) return;
  try {
    const latest = await api("/api/projects/" + encodeURIComponent(projectId()));
    currentProject.storage_bytes = latest.storage_bytes || 0;
    currentProject.project_quota_bytes = latest.project_quota_bytes || currentProject.project_quota_bytes;
    currentProject.user_storage_bytes = latest.user_storage_bytes || 0;
    currentProject.user_quota_bytes = latest.user_quota_bytes || currentProject.user_quota_bytes;
    updateProjectStorageStatus(currentProject);
  } catch (error) {
    console.warn("Could not refresh storage counters:", error);
  }
}

async function loadCounters() {
  if(!currentProject||!authUser)return;
  try{
    await refreshProjectStorage();
    const [a,v]=await Promise.all([
      api("/api/projects/"+encodeURIComponent(projectId())+"/media?media_type=audio"),
      api("/api/projects/"+encodeURIComponent(projectId())+"/media?media_type=video")
    ]);
    $("audioLibraryCount").textContent=a.items.length;$("videoLibraryCount").textContent=v.items.length;
    currentProject = await api("/api/projects/" + encodeURIComponent(projectId()));
    updateProjectStorageStatus(currentProject);
  }catch{}
}
async function loadCharacterLibraryFallback() {}
async function checkHealth() {
  try{const h=await api("/api/health");$("statusText").textContent=h.tts_available?"Speech service ready":"Speech worker unavailable";$("statusDot").classList.toggle("ready",!!h.tts_available);}
  catch{$("statusText").textContent="Backend unavailable";$("statusDot").classList.remove("ready");}
}
function formatBytes(value) {
  const n=Number(value||0);if(n<1024)return n+" B";if(n<1048576)return(n/1024).toFixed(1)+" KB";if(n<1073741824)return(n/1048576).toFixed(1)+" MB";return(n/1073741824).toFixed(2)+" GB";
}



const activeProductionPolls = new Set();

function formatDuration(seconds) {
  const value = Math.max(0, Math.floor(Number(seconds || 0)));
  if (value < 60) return value + " sec";
  const hours = Math.floor(value / 3600);
  const minutes = Math.floor((value % 3600) / 60);
  if (hours) return hours + " hr " + minutes + " min";
  return minutes + " min";
}

function updateProjectStorageStatus(project) {
  const used = Number(project?.storage_bytes || 0);
  const quota = Number(project?.project_quota_bytes || (12 * 1024 * 1024 * 1024));
  if (!$("projectStorageStatus")) return;
  $("projectStorageStatus").textContent =
    "Storage " + (used / 1024 ** 3).toFixed(2) + " / " + (quota / 1024 ** 3).toFixed(0) + " GiB";
  $("projectStorageStatus").title = "Project media storage. Delete unused assets from Audio or Video Library to free space.";
}

function spatialCuePreset(value) {
  const presets = {
    front_center: { from_azimuth: 0, to_azimuth: 0, mode: "point" },
    rear_center: { from_azimuth: 180, to_azimuth: 180, mode: "point" },
    rear_left: { from_azimuth: -110, to_azimuth: -110, mode: "point" },
    rear_right: { from_azimuth: 110, to_azimuth: 110, mode: "point" },
    bus_left_right: { from_azimuth: -30, to_azimuth: 30, mode: "point" },
    bus_right_left: { from_azimuth: 30, to_azimuth: -30, mode: "point" },
    rain_surround: { from_azimuth: 0, to_azimuth: 0, mode: "ambience" },
    stereo_bed: { from_azimuth: 0, to_azimuth: 0, mode: "stereo_bed" }
  };
  return presets[value] || presets.front_center;
}

function makeSpatialAudioCueRow(saved = {}) {
  const row = document.createElement("div");
  row.className = "spatial-audio-cue-row";
  const sourceLabel = document.createElement("label");
  sourceLabel.textContent = "Audio Library file";
  const source = document.createElement("select");
  source.className = "cue-source";
  const empty = document.createElement("option");
  empty.value = ""; empty.textContent = "Choose dialogue / Foley / ambience";
  source.append(empty);
  (productionAudioAssets || []).forEach((asset) => {
    const option = document.createElement("option");
    option.value = asset.asset_id;
    option.textContent = (asset.title || asset.filename) + " · " + formatBytes(asset.size_bytes);
    source.append(option);
  });
  source.value = saved.asset_id || "";
  sourceLabel.append(source);

  const presetLabel = document.createElement("label");
  presetLabel.textContent = "Spatial movement";
  const preset = document.createElement("select");
  preset.className = "cue-preset";
  [
    ["front_center", "Front centre"],
    ["rear_center", "Rear surround"],
    ["rear_left", "Rear / surround left"],
    ["rear_right", "Rear / surround right"],
    ["bus_left_right", "Move left → right"],
    ["bus_right_left", "Move right → left"],
    ["rain_surround", "Rain / diffuse surround"],
    ["stereo_bed", "Stereo music bed"]
  ].forEach(([value, label]) => {
    const option = document.createElement("option");
    option.value = value; option.textContent = label; preset.append(option);
  });
  preset.value = saved.preset || "front_center";
  presetLabel.append(preset);

  const defaultSpatial = spatialCuePreset(preset.value);
  const fromLabel = document.createElement("label");
  fromLabel.textContent = "From azimuth (−180 to 180)";
  const fromAzimuth = document.createElement("input");
  fromAzimuth.type = "number"; fromAzimuth.className = "cue-from-azimuth";
  fromAzimuth.min = "-180"; fromAzimuth.max = "180"; fromAzimuth.step = "1";
  fromAzimuth.value = saved.from_azimuth ?? defaultSpatial.from_azimuth; fromLabel.append(fromAzimuth);

  const toLabel = document.createElement("label");
  toLabel.textContent = "To azimuth (−180 to 180)";
  const toAzimuth = document.createElement("input");
  toAzimuth.type = "number"; toAzimuth.className = "cue-to-azimuth";
  toAzimuth.min = "-180"; toAzimuth.max = "180"; toAzimuth.step = "1";
  toAzimuth.value = saved.to_azimuth ?? defaultSpatial.to_azimuth; toLabel.append(toAzimuth);

  preset.addEventListener("change", () => {
    const selected = spatialCuePreset(preset.value);
    fromAzimuth.value = selected.from_azimuth;
    toAzimuth.value = selected.to_azimuth;
  });

  const startLabel = document.createElement("label");
  startLabel.textContent = "Start (seconds)";
  const start = document.createElement("input");
  start.type = "number"; start.className = "cue-start";
  start.min = "0"; start.max = "43200"; start.step = "0.1";
  start.value = saved.start_seconds ?? 0; startLabel.append(start);

  const durationLabel = document.createElement("label");
  durationLabel.textContent = "Duration (blank = full file)";
  const duration = document.createElement("input");
  duration.type = "number"; duration.className = "cue-duration";
  duration.min = "0.1"; duration.max = "43200"; duration.step = "0.1";
  duration.placeholder = "Full file";
  duration.value = saved.duration_seconds ?? ""; durationLabel.append(duration);

  const gainLabel = document.createElement("label");
  gainLabel.textContent = "Gain (dB)";
  const gain = document.createElement("input");
  gain.type = "number"; gain.className = "cue-gain";
  gain.min = "-60"; gain.max = "12"; gain.step = "1";
  gain.value = saved.gain_db ?? 0; gainLabel.append(gain);

  const lfeLabel = document.createElement("label");
  lfeLabel.textContent = "LFE send (0–1)";
  const lfe = document.createElement("input");
  lfe.type = "number"; lfe.className = "cue-lfe";
  lfe.min = "0"; lfe.max = "1"; lfe.step = "0.1";
  lfe.value = saved.lfe_send ?? 0; lfeLabel.append(lfe);

  const remove = document.createElement("button");
  remove.type = "button"; remove.className = "danger-button";
  remove.textContent = "Remove";
  remove.addEventListener("click", () => row.remove());
  row.append(sourceLabel, presetLabel, fromLabel, toLabel, startLabel, durationLabel, gainLabel, lfeLabel, remove);
  return row;
}

function renderSpatialAudioCueRows() {
  const container = $("spatialAudioCueList");
  if (!container) return;
  const saved = [...container.querySelectorAll(".spatial-audio-cue-row")].map((row) => ({
    asset_id: row.querySelector(".cue-source")?.value || "",
    preset: row.querySelector(".cue-preset")?.value || "front_center",
    from_azimuth: row.querySelector(".cue-from-azimuth")?.value || 0,
    to_azimuth: row.querySelector(".cue-to-azimuth")?.value || 0,
    start_seconds: row.querySelector(".cue-start")?.value || 0,
    duration_seconds: row.querySelector(".cue-duration")?.value || "",
    gain_db: row.querySelector(".cue-gain")?.value || 0,
    lfe_send: row.querySelector(".cue-lfe")?.value || 0
  }));
  container.replaceChildren();
  saved.forEach((cue) => container.append(makeSpatialAudioCueRow(cue)));
}

function readSpatialAudioCues() {
  return [...$("spatialAudioCueList").querySelectorAll(".spatial-audio-cue-row")]
    .map((row) => {
      const asset_id = row.querySelector(".cue-source").value;
      if (!asset_id) return null;
      const spatial = spatialCuePreset(row.querySelector(".cue-preset").value);
      const durationValue = row.querySelector(".cue-duration").value.trim();
      return {
        asset_id,
        ...spatial,
        from_azimuth: Number(row.querySelector(".cue-from-azimuth").value || 0),
        to_azimuth: Number(row.querySelector(".cue-to-azimuth").value || 0),
        start_seconds: Number(row.querySelector(".cue-start").value || 0),
        duration_seconds: durationValue ? Number(durationValue) : null,
        gain_db: Number(row.querySelector(".cue-gain").value || 0),
        lfe_send: Number(row.querySelector(".cue-lfe").value || 0)
      };
    })
    .filter(Boolean);
}

function updateConventional3DPanel() {
  const visible = $("productionEngine").value === "conventional" && $("productionVisualStyle").value === "3d";
  $("conventional3DPanel").hidden = !visible;
}
function updateProductionEngineNote() {
  const engine = $("productionEngine").value;
  const style = $("productionVisualStyle").value;
  $("productionEngineNote").textContent = engine === "ai"
    ? "AI Cinema uses Wan 2.2 to generate each storyboard shot at 24 fps. It uses approved character references, stable per-shot seeds, saved English/Telugu voice assignments and per-shot TTS audio mixed into the final 5.1/stereo movie. It requires a private GPU worker with at least 24 GiB VRAM and a reachable private TTS service. Review generated shots for identity and scene continuity."
    : style === "3d"
      ? "Conventional Cinema 3D uses Blender to render 3D environments, articulated characters, animation actions, cinematic cameras and lighting. Use procedural actors or upload rigged GLB/glTF/FBX characters. Phoneme-level English/Telugu lip-sync is not yet provided."
      : "Conventional Cinema uses deterministic 2D/2.5D or Blender 3D rendering. Both cinema engines use the same multilingual subtitle pipeline: separate selectable MP4 tracks for English, Telugu and the other selected Indian languages.";
}
function render3DCharacterModelSelectors(models) {
  const container = $("productionCharacterModelMap");
  const previous = {};
  container.querySelectorAll("[data-character-name]").forEach((row) => {
    previous[row.dataset.characterName] = row.querySelector("select")?.value || "";
  });
  container.replaceChildren();
  const active = $("productionEngine").value === "conventional" && $("productionVisualStyle").value === "3d";
  const characters = (savedCharacters || []).filter((character) => character.visual_style === "3d");
  if (!active || !characters.length) {
    const note = document.createElement("p");
    note.className = "audio-format-note";
    note.textContent = active ? "No saved 3D characters yet. Create or upload a 3D character in Character Lab first; procedural lead actors are still available." : "";
    container.append(note);
    return;
  }
  characters.forEach((character) => {
    const row = document.createElement("label");
    row.className = "character-model-row";
    row.dataset.characterName = character.name;
    const title = document.createElement("strong");
    title.textContent = character.name + " · optional rigged model";
    const select = document.createElement("select");
    const generated = document.createElement("option");
    generated.value = "";
    generated.textContent = "Use procedural 3D actor";
    select.append(generated);
    models.forEach((model) => {
      const option = document.createElement("option");
      option.value = model.asset_id;
      option.textContent = (model.title || model.filename) + " · " + formatBytes(model.size_bytes);
      select.append(option);
    });
    if (previous[character.name] && [...select.options].some((option) => option.value === previous[character.name])) {
      select.value = previous[character.name];
    }
    row.append(title, select);
    container.append(row);
  });
}
function readCharacterModelAssignments() {
  const mapping = {};
  $("productionCharacterModelMap").querySelectorAll("[data-character-name]").forEach((row) => {
    const assetId = row.querySelector("select")?.value;
    if (assetId) mapping[row.dataset.characterName] = assetId;
  });
  return mapping;
}
async function uploadCharacterModel(event) {
  const file = event.target.files?.[0];
  if (!file) return;
  const control = event.target;
  control.disabled = true;
  status("characterModelUploadStatus", "Preparing secure model upload…");
  try {
    const session = await api("/api/projects/" + encodeURIComponent(projectId()) + "/media/upload-session", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        filename: file.name,
        content_type: file.type || "application/octet-stream",
        size_bytes: file.size,
        media_type: "model",
        title: file.name
      })
    });
    await uploadToCloudStorage(session.upload_url, file, session.content_type, (fraction) => {
      status("characterModelUploadStatus", "Uploading 3D model · " + Math.round(fraction * 100) + "%");
    });
    await api("/api/projects/" + encodeURIComponent(projectId()) + "/media/" + encodeURIComponent(session.asset_id) + "/complete-upload", { method: "POST" });
    status("characterModelUploadStatus", file.name + " uploaded to this project's private 3D model library.");
    control.value = "";
    await loadProductionOptions();
    await loadCounters();
  } catch (error) {
    status("characterModelUploadStatus", error.message, true);
  } finally {
    control.disabled = false;
  }
}
$("characterModelUpload").addEventListener("change", uploadCharacterModel);

async function loadProductionOptions() {
  if (!currentProject || !authUser) return;
  const base = "/api/projects/" + encodeURIComponent(projectId()) + "/media";
  try {
    const [audio, images, models] = await Promise.all([
      api(base + "?media_type=audio"),
      api(base + "?media_type=image"),
      api(base + "?media_type=model")
    ]);
    productionAudioAssets = audio.items || [];
    renderSpatialAudioCueRows();
    const audioSelect = $("productionAudioSelect");
    const oldAudio = audioSelect.value;
    audioSelect.replaceChildren();
    const noAudio = document.createElement("option");
    noAudio.value = "";
    noAudio.textContent = "No soundtrack selected";
    audioSelect.append(noAudio);
    (audio.items || []).forEach((item) => {
      const option = document.createElement("option");
      option.value = item.asset_id;
      option.textContent = (item.title || item.filename) + " · " + formatBytes(item.size_bytes);
      audioSelect.append(option);
    });
    if ([...audioSelect.options].some((o) => o.value === oldAudio)) audioSelect.value = oldAudio;

    const characterSelect = $("productionCharacterSelect");
    const oldCharacter = characterSelect.value;
    characterSelect.replaceChildren();
    const noCharacter = document.createElement("option");
    noCharacter.value = "";
    noCharacter.textContent = "Use only matched speaker references / no primary character";
    characterSelect.append(noCharacter);
    const productionEngine = $("productionEngine").value;
    const productionStyle = $("productionVisualStyle").value;
    (savedCharacters || [])
      .filter((character) => character.visual_style === productionStyle)
      .filter((character) => productionEngine !== "conventional" || productionStyle === "3d" || character.asset_source === "upload")
      .forEach((character) => {
        const option = document.createElement("option");
        option.value = character.character_id;
        option.textContent = character.name + " · " + character.visual_style + " · " + character.asset_source;
        characterSelect.append(option);
      });
    if ([...characterSelect.options].some((o) => o.value === oldCharacter)) characterSelect.value = oldCharacter;

    render3DCharacterModelSelectors(models.items || []);
    const backgroundSelect = $("productionBackgroundSelect");
    const oldBackground = backgroundSelect.value;
    backgroundSelect.replaceChildren();
    const noBackground = document.createElement("option");
    noBackground.value = "";
    noBackground.textContent = "No background image";
    backgroundSelect.append(noBackground);
    (images.items || []).forEach((item) => {
      const option = document.createElement("option");
      option.value = item.asset_id;
      option.textContent = item.title || item.filename;
      backgroundSelect.append(option);
    });
    if ([...backgroundSelect.options].some((o) => o.value === oldBackground)) backgroundSelect.value = oldBackground;
    updateProjectStorageStatus(currentProject);
  } catch (error) {
    status("productionSubmitStatus", "Could not load project assets: " + error.message, true);
  }
}

function productionCard(job) {
  const card = document.createElement("article");
  card.className = "production-job-card";
  card.id = "production-job-" + job.job_id;

  const top = document.createElement("div");
  top.className = "production-job-top";
  const title = document.createElement("strong");
  title.textContent = (job.engine === "ai" ? "AI Cinema" : "Conventional Cinema") +
    " · " + (job.visual_style || "realistic") + " · " +
    new Date(job.created_at).toLocaleString();
  const badge = document.createElement("span");
  badge.className = "job-status-pill " + (job.status || "queued");
  badge.textContent = (job.status || "queued").replace("_", " ");
  top.append(title, badge);

  const progress = document.createElement("div");
  progress.className = "production-progress-track";
  const bar = document.createElement("div");
  bar.className = "production-progress-bar";
  bar.style.width = Math.max(0, Math.min(100, Number(job.progress || 0))) + "%";
  progress.append(bar);

  const percent = document.createElement("strong");
  percent.className = "production-percent";
  percent.textContent = Math.max(0, Math.min(100, Number(job.progress || 0))) + "%";
  const stage = document.createElement("p");
  stage.className = "production-stage";
  stage.textContent = job.cancel_requested && !["cancelled", "completed", "failed"].includes(job.status)
    ? "Cancellation requested. The current shot will finish safely; the next queued production will start automatically."
    : job.stage_detail || job.current_stage || "Waiting for a worker.";
  const meta = document.createElement("div");
  meta.className = "production-job-meta";
  meta.textContent =
    "Scenes " + Number(job.scenes_completed || 0) + "/" + Number(job.scenes_total || 0) +
    " · Shots " + Number(job.shots_completed || 0) + "/" + Number(job.shots_total || 0) +
    " · Elapsed " + formatDuration(job.elapsed_seconds) +
    " · Estimated remaining " + (job.status === "completed" ? "0 sec" : formatDuration(job.remaining_seconds));

  card.append(top, progress, percent, stage, meta);
  const profile = job.export_profile || {};
  if (profile.width && profile.height) {
    const exportMeta = document.createElement("div");
    exportMeta.className = "production-export-meta";
    exportMeta.textContent = String(profile.width) + " × " + String(profile.height) + " · " +
      String(profile.frame_rate || 24) + " FPS · " + String(profile.aspect_ratio || "16:9") + " · " +
      String(profile.video_codec || "h264").toUpperCase() + " · " + String(profile.audio_profile || "stereo_aac").replaceAll("_", " ");
    card.append(exportMeta);
  }
  if (job.error) {
    const error = document.createElement("p");
    error.className = "error-text";
    error.textContent = job.error;
    card.append(error);
  }

  const actions = document.createElement("div");
  actions.className = "production-job-actions";
  const storyboardButton = document.createElement("button");
  storyboardButton.className = "ghost";
  storyboardButton.type = "button";
  storyboardButton.textContent = "View storyboard / shot status";
  storyboardButton.addEventListener("click", () => toggleProductionStoryboard(job.job_id, card, storyboardButton));
  actions.append(storyboardButton);
  if ((job.status === "queued" || job.status === "processing") && job.current_stage !== "assembling") {
    const pause = document.createElement("button");
    pause.className = "ghost";
    pause.type = "button";
    pause.textContent = job.pause_requested ? "Pausing after shot…" : "Pause";
    pause.disabled = Boolean(job.pause_requested || job.cancel_requested);
    if (!pause.disabled) {
      pause.addEventListener("click", () => pauseProduction(job.job_id, pause));
    }
    actions.append(pause);

    const cancel = document.createElement("button");
    cancel.className = "danger-button";
    cancel.type = "button";
    cancel.textContent = job.cancel_requested ? "Stopping after current shot…" : "Cancel job";
    cancel.disabled = Boolean(job.cancel_requested);
    if (!job.cancel_requested) {
      cancel.addEventListener("click", () => cancelProduction(job.job_id, cancel));
    }
    actions.append(cancel);
  }
  if (["paused", "failed", "cancelled"].includes(job.status)) {
    const resume = document.createElement("button");
    resume.className = "secondary";
    resume.type = "button";
    const needsNoSubs = Boolean(job.error && String(job.error).toLowerCase().includes("sarvam"));
    resume.textContent = needsNoSubs ? "Resume without subtitles" : "Resume";
    resume.addEventListener("click", () => resumeProductionJob(job.job_id, resume, needsNoSubs ? false : null));
    actions.append(resume);
  }
  if (job.status === "completed" && job.output_asset_id) {
    const view = document.createElement("button");
    view.className = "secondary";
    view.type = "button";
    view.textContent = "Open finished movie";
    view.addEventListener("click", () => setPage("video-library"));
    actions.append(view);
  }
  card.append(actions);
  return card;
}

function replaceProductionCard(job) {
  const old = $("production-job-" + job.job_id);
  const next = productionCard(job);
  const openStoryboard = old?.querySelector(".storyboard-details");
  if (openStoryboard && !openStoryboard.hidden) {
    next.append(openStoryboard.cloneNode(true));
    const toggle = next.querySelector(".production-job-actions .ghost");
    if (toggle) toggle.textContent = "Hide storyboard / shot status";
  }
  if (old) old.replaceWith(next);
  else $("productionHistory").prepend(next);
}

async function toggleProductionStoryboard(jobId, card, button) {
  const existing = card.querySelector(".storyboard-details");
  if (existing) {
    existing.remove();
    button.textContent = "View storyboard / shot status";
    return;
  }
  button.disabled = true;
  button.textContent = "Loading storyboard…";
  try {
    const result = await api("/api/productions/" + encodeURIComponent(jobId) + "?details=true");
    const panel = document.createElement("div");
    panel.className = "storyboard-details";
    (result.scenes || []).forEach((scene) => {
      const section = document.createElement("section");
      section.className = "storyboard-scene";
      const heading = document.createElement("strong");
      heading.textContent = "Scene " + scene.scene_index + " · " + scene.heading;
      section.append(heading);
      const list = document.createElement("ol");
      (scene.shots || []).forEach((shot) => {
        const item = document.createElement("li");
        item.className = "storyboard-shot " + (shot.status || "queued");
        const title = (shot.shot_type || "shot").replaceAll("_", " ");
        const speaker = shot.speaker ? shot.speaker + ": " : "";
        item.textContent = "Shot " + shot.shot_index + " · " + title + " · " +
          (shot.status || "queued") + " · " + speaker +
          (shot.dialogue_text || shot.visual_direction || "");
        list.append(item);
      });
      section.append(list);
      panel.append(section);
    });
    card.append(panel);
    button.textContent = "Hide storyboard / shot status";
  } catch (error) {
    showToast("Could not load storyboard: " + error.message, true);
    button.textContent = "View storyboard / shot status";
  } finally {
    button.disabled = false;
  }
}

async function loadProductionHistory() {
  if (!currentProject || !authUser || !projectId()) return;
  const target = $("productionHistory");
  try {
    const result = await api("/api/productions?project_id=" + encodeURIComponent(projectId()));
    target.replaceChildren();
    if (!result.items?.length) {
      const empty = document.createElement("div");
      empty.className = "empty";
      empty.textContent = "No movie productions yet. Start one above.";
      target.append(empty);
      return;
    }
    result.items.forEach((job) => {
      target.append(productionCard(job));
      if (job.status === "queued" || job.status === "processing") watchProduction(job.job_id);
    });
  } catch (error) {
    target.textContent = error.message;
  }
}

async function watchProduction(jobId) {
  if (activeProductionPolls.has(jobId)) return;
  const watchingProjectId = projectId();
  activeProductionPolls.add(jobId);
  try {
    while (authUser && projectId() === watchingProjectId) {
      const result = await api("/api/productions/" + encodeURIComponent(jobId));
      const job = result.job;
      // Job records remain server-side. Polling is only a view; it never owns the work.
      replaceProductionCard(job);
      if (job.status === "completed") {
        await loadCounters();
        await loadProductionOptions();
        break;
      }
      if (job.status === "failed" || job.status === "cancelled") break;
      await new Promise((resolve) => window.setTimeout(resolve, 10000));
    }
  } catch (error) {
    showToast("Could not refresh production " + jobId + ": " + error.message, true);
  } finally {
    activeProductionPolls.delete(jobId);
  }
}

async function loadSubtitleTranslationSettings() {
  const removeButton = $("removeSubtitleTranslationKeyBtn");
  try {
    const settings = await api("/api/settings/subtitle-translation");
    if (removeButton) removeButton.disabled = !settings.configured;
    status(
      "subtitleTranslationKeyStatus",
      settings.configured
        ? "Sarvam Translate key is saved for this account. The key itself is hidden."
        : "No Sarvam key saved yet. Add one to translate subtitle tracks into other languages."
    );
  } catch (error) {
    if (removeButton) removeButton.disabled = true;
    status("subtitleTranslationKeyStatus", error.message, true);
  }
}

async function saveSubtitleTranslationKey(event) {
  event.preventDefault();
  const input = $("sarvamTranslationApiKey");
  const button = $("saveSubtitleTranslationKeyBtn");
  const apiKey = input.value.trim();
  if (!apiKey) return status("subtitleTranslationKeyStatus", "Paste your Sarvam API key first.", true);
  button.disabled = true;
  status("subtitleTranslationKeyStatus", "Saving your key to private account settings…");
  try {
    await api("/api/settings/subtitle-translation", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ api_key: apiKey })
    });
    input.value = "";
    await loadSubtitleTranslationSettings();
    showToast("Sarvam Translate API key saved.");
  } catch (error) {
    status("subtitleTranslationKeyStatus", error.message, true);
  } finally {
    button.disabled = false;
  }
}

async function removeSubtitleTranslationKey() {
  const button = $("removeSubtitleTranslationKeyBtn");
  if (button.disabled) return;
  button.disabled = true;
  try {
    await api("/api/settings/subtitle-translation", { method: "DELETE" });
    $("sarvamTranslationApiKey").value = "";
    await loadSubtitleTranslationSettings();
    showToast("Sarvam Translate API key removed.");
  } catch (error) {
    status("subtitleTranslationKeyStatus", error.message, true);
    button.disabled = false;
  }
}


async function loadCinemaDirectorSettings() {
  const removeButton = $("removeCinemaDirectorKeyBtn");
  const testButton = $("testCinemaDirectorConnectionBtn");
  try {
    const settings = await api("/api/settings/cinema-director");
    if (removeButton) removeButton.disabled = !settings.configured;
    if (testButton) testButton.disabled = !settings.configured;
    status(
      "cinemaDirectorKeyStatus",
      settings.configured
        ? "Gemini AI Director key is saved (" + settings.model + "). Test the connection before starting a movie."
        : "No Gemini key saved. Add one to use AI Director mode. Rule-based mode does not need a key."
    );
  } catch (error) {
    if (removeButton) removeButton.disabled = true;
    if (testButton) testButton.disabled = true;
    status("cinemaDirectorKeyStatus", error.message, true);
  }
}

async function testCinemaDirectorConnection() {
  const button = $("testCinemaDirectorConnectionBtn");
  if (!button || button.disabled) return;
  button.disabled = true;
  status("cinemaDirectorKeyStatus", "Testing the saved Gemini key and structured shot-planning access…");
  try {
    const result = await api("/api/settings/cinema-director/test", { method: "POST" });
    status(
      "cinemaDirectorKeyStatus",
      "Connection successful · " + result.provider + " · " + result.model + ". AI Director is ready for a test production."
    );
    showToast("Gemini AI Director connection verified.");
  } catch (error) {
    status("cinemaDirectorKeyStatus", "Gemini connection test failed: " + error.message, true);
  } finally {
    button.disabled = false;
  }
}

async function saveCinemaDirectorKey(event) {
  event.preventDefault();
  const input = $("cinemaDirectorApiKey");
  const button = $("saveCinemaDirectorKeyBtn");
  const apiKey = input.value.trim();
  if (!apiKey) return status("cinemaDirectorKeyStatus", "Paste your Gemini API key first.", true);
  button.disabled = true;
  status("cinemaDirectorKeyStatus", "Saving the key to private account settings…");
  try {
    await api("/api/settings/cinema-director", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ api_key: apiKey })
    });
    input.value = "";
    await loadCinemaDirectorSettings();
    showToast("Gemini AI Director key saved privately.");
  } catch (error) {
    status("cinemaDirectorKeyStatus", error.message, true);
  } finally {
    button.disabled = false;
  }
}

async function removeCinemaDirectorKey() {
  const button = $("removeCinemaDirectorKeyBtn");
  if (button.disabled) return;
  button.disabled = true;
  try {
    await api("/api/settings/cinema-director", { method: "DELETE" });
    $("cinemaDirectorApiKey").value = "";
    await loadCinemaDirectorSettings();
    showToast("Gemini AI Director key removed.");
  } catch (error) {
    status("cinemaDirectorKeyStatus", error.message, true);
    button.disabled = false;
  }
}

function cinemaExportDimensions() {
  const resolution = $("productionResolution").value;
  const aspect = $("productionAspectRatio").value;
  const heights = { "720p": 720, "1080p": 1080, "2k_dci": 1080, "qhd": 1440, "4k_uhd": 2160, "4k_dci": 2160 };
  const ratios = { "1.43": 1.43, "1.90": 1.90, "2.39": 2.39, "16:9": 16 / 9 };
  const height = heights[resolution] || 720;
  const ratio = ratios[aspect] || (16 / 9);
  let width;
  let outputHeight = height;
  if (resolution === "2k_dci") {
    width = 2048;
    outputHeight = aspect === "1.90" ? 1080 : Math.round((width / ratio) / 2) * 2;
  } else if (resolution === "4k_dci") {
    width = 4096;
    outputHeight = aspect === "1.90" ? 2160 : Math.round((width / ratio) / 2) * 2;
  } else {
    width = Math.max(2, Math.round((height * ratio) / 2) * 2);
  }
  return { width: width, height: outputHeight };
}

function updateCinemaExportPreview() {
  const size = cinemaExportDimensions();
  const frame = $("cinemaExportPreviewFrame");
  const dimensions = $("cinemaExportDimensions");
  const summary = $("cinemaExportSummary");
  const note = $("cinemaExportNote");
  if (!frame || !dimensions || !summary || !note) return;
  frame.style.aspectRatio = String(size.width) + " / " + String(size.height);
  dimensions.textContent = String(size.width) + " × " + String(size.height);
  const resolution = $("productionResolution");
  const resolutionLabel = resolution.options[resolution.selectedIndex].text.split(" · ")[0];
  const fps = $("productionFrameRate").value;
  const fpsLabel = fps === "60" ? "60 FPS (interpolated)" : "24 FPS (native)";
  const aspect = $("productionAspectRatio").value;
  const codec = $("productionVideoCodec").value.toUpperCase();
  const audio = $("productionAudioProfile").selectedOptions[0].text;
  summary.textContent = resolutionLabel + " · " + fpsLabel + " · " + aspect + " · " + codec + " · " + audio;
  const engine = $("productionEngine").value;
  const visualStyle = $("productionVisualStyle").value;
  if (aspect !== "16:9" && engine === "conventional" && visualStyle !== "3d") {
    note.textContent = "Expanded framing requires AI Cinema outpainting or Conventional 3D camera coverage. Conventional 2D/2.5D image plates are limited to 16:9.";
  } else if (aspect !== "16:9") {
    if (aspect === "1.43") {
      note.textContent = "Paired output: preserve a 16:9 source frame, generate extra scene area above and below for the 1.43:1 master, and save a matching 16:9 movie.";
    } else if (aspect === "1.90") {
      note.textContent = "Paired output: preserve a 16:9 source frame, generate extra scene area at the sides for the 1.90:1 master, and save a matching 16:9 movie.";
    } else {
      note.textContent = "Paired output: preserve a 16:9 source frame, generate extra scene area at the sides for the 2.39:1 CinemaScope master, and save a matching 16:9 movie.";
    }
  } else {
    note.textContent = $("productionFitMode").value === "fit"
      ? "16:9 standard output. Fit preserves the complete source image."
      : "16:9 standard output. Fill crops the centre of the source image.";
  }
}

function selectedSubtitleLanguages() {
  return [...document.querySelectorAll('#subtitleLanguageOptions input[name="subtitleLanguages"]:checked')].map((input) => input.value);
}
function setSubtitleLanguages(codes) {
  const selected = new Set(codes);
  document.querySelectorAll('#subtitleLanguageOptions input[name="subtitleLanguages"]').forEach((input) => { input.checked = selected.has(input.value); });
}
async function startProduction() {
  const button = $("startProductionBtn");
  if (!input.value.trim()) return status("productionSubmitStatus", "Import or paste a screenplay before starting a movie.", true);
  const includeSubtitles = Boolean($("productionIncludeSubtitles")?.checked);
  const subtitleLanguages = includeSubtitles ? selectedSubtitleLanguages() : [];
  if (includeSubtitles && !subtitleLanguages.length) return status("productionSubmitStatus", "Select at least one subtitle language.", true);
  await saveProject();
  button.disabled = true;
  status("productionSubmitStatus", "Saving screenplay and creating a persistent storyboard job…");
  try {
    const result = await api("/api/productions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        project_id: projectId(),
        script: input.value,
        engine: $("productionEngine").value,
        visual_style: $("productionVisualStyle").value,
        shot_duration: Number($("productionShotDuration").value),
        orientation: "landscape",
        resolution: $("productionResolution").value,
        frame_rate: Number($("productionFrameRate").value),
        aspect_ratio: $("productionAspectRatio").value,
        fit_mode: $("productionFitMode").value,
        video_codec: $("productionVideoCodec").value,
        audio_profile: $("productionAudioProfile").value,
        subtitle_languages: subtitleLanguages,
        audio_asset_id: $("productionAudioSelect").value || null,
        main_audio_azimuth: Number($("productionMainAudioPosition").value || 0),
        audio_cues: readSpatialAudioCues(),
        character_id: $("productionCharacterSelect").value || null,
        background_asset_id: $("productionBackgroundSelect").value || null,
        character_model_assets: readCharacterModelAssignments(),
        director_mode: $("productionEngine").value === "conventional" && $("productionVisualStyle").value === "3d"
          ? ($("productionDirectorMode")?.value || "rules") : "rules"
      })
    });
    status("productionSubmitStatus",
      "Storyboard saved: " + result.scenes_total + " scenes, " + result.shots_total +
      " shots. Initial estimate: " + formatDuration(result.estimated_total_seconds) + ".");
    await loadProductionHistory();
    watchProduction(result.job_id);
  } catch (error) {
    status("productionSubmitStatus", error.message, true);
  } finally {
    button.disabled = false;
  }
}

async function cancelProduction(jobId, button) {
  if (!window.confirm(
    "Cancel this movie job? If a shot is currently rendering, it will finish at the next safe shot boundary. Remaining shots will be skipped, completed shots will be preserved, and the worker will continue with the next queued production automatically."
  )) return;
  button.disabled = true;
  button.textContent = "Requesting cancellation…";
  try {
    const updated = await api("/api/productions/" + encodeURIComponent(jobId) + "/cancel", { method: "POST" });
    replaceProductionCard(updated);
    showToast(updated.status === "cancelled"
      ? "Production cancelled. The worker will continue with the next queued production."
      : "Cancellation requested. The current shot will finish safely before the next queued production starts.");
  } catch (error) {
    showToast(error.message, true);
    button.disabled = false;
    button.textContent = "Cancel job";
  }
}

async function pauseProduction(jobId, button) {
  button.disabled = true;
  button.textContent = "Pausing…";
  try {
    const updated = await api("/api/productions/" + encodeURIComponent(jobId) + "/pause", { method: "POST" });
    replaceProductionCard(updated);
    showToast(updated.status === "paused"
      ? "Production paused. Saved checkpoints are preserved."
      : "Pause requested. Will pause after the current shot finishes.");
  } catch (error) {
    showToast(error.message, true);
    button.disabled = false;
    button.textContent = "Pause";
  }
}

async function resumeProductionJob(jobId, button, includeSubtitles = null) {
  button.disabled = true;
  button.textContent = "Resuming…";
  try {
    const body = includeSubtitles === null ? {} : { include_subtitles: includeSubtitles };
    const updated = await api("/api/productions/" + encodeURIComponent(jobId) + "/resume", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    replaceProductionCard(updated);
    showToast("Production resumed from saved checkpoints.");
  } catch (error) {
    showToast(error.message, true);
    button.disabled = false;
    button.textContent = includeSubtitles === false ? "Resume without subtitles" : "Resume";
  }
}

$("productionIncludeSubtitles")?.addEventListener("change", () => {
  const box = $("subtitleOptionsContainer");
  if (box) box.hidden = !$("productionIncludeSubtitles").checked;
});

$("startProductionBtn").addEventListener("click", startProduction);
$("subtitleTranslationKeyForm").addEventListener("submit", saveSubtitleTranslationKey);
$("cinemaDirectorKeyForm")?.addEventListener("submit", saveCinemaDirectorKey);
$("testCinemaDirectorConnectionBtn")?.addEventListener("click", testCinemaDirectorConnection);
$("removeCinemaDirectorKeyBtn")?.addEventListener("click", removeCinemaDirectorKey);
$("removeSubtitleTranslationKeyBtn").addEventListener("click", removeSubtitleTranslationKey);
$("selectAllSubtitleLanguages").addEventListener("click", () => {
  setSubtitleLanguages([...document.querySelectorAll('#subtitleLanguageOptions input[name="subtitleLanguages"]')].map((input) => input.value));
});
$("defaultSubtitleLanguages").addEventListener("click", () => setSubtitleLanguages(["en-IN", "te-IN"]));
$("refreshProductionsBtn").addEventListener("click", loadProductionHistory);
$("addSpatialAudioCueBtn").addEventListener("click", () => {
  $("spatialAudioCueList").append(makeSpatialAudioCueRow());
});
document.querySelectorAll('input[name="visualStyle"]').forEach((radio) => {
  radio.addEventListener("change", loadProductionOptions);
});
$("productionEngine").addEventListener("change", () => {
  if ($("productionEngine").value === "conventional" && $("productionVisualStyle").value === "realistic") {
    $("productionVisualStyle").value = "3d";
  }
  loadProductionOptions();
  updateConventional3DPanel();
  updateProductionEngineNote();
  updateCinemaExportPreview();
});
document.querySelectorAll('input[name="productionEngineChoice"]').forEach((radio) => {
  radio.addEventListener("change", () => {
    if (!radio.checked) return;
    $("productionEngine").value = radio.value;
    $("productionEngine").dispatchEvent(new Event("change", { bubbles: true }));
  });
});
$("productionVisualStyle").addEventListener("change", () => {
  loadProductionOptions();
  updateConventional3DPanel();
  updateProductionEngineNote();
  updateCinemaExportPreview();
});

["productionResolution", "productionFrameRate", "productionAspectRatio", "productionFitMode", "productionVideoCodec", "productionAudioProfile"].forEach((id) => {
  $(id).addEventListener("change", updateCinemaExportPreview);
});
const toggleApiKeysPanel = (open) => {
  const panel = $("apiKeysPanel");
  const btn = $("apiKeysBtn");
  if (!panel || !btn) return;
  const nextOpen = typeof open === "boolean" ? open : panel.hidden;
  panel.hidden = !nextOpen;
  btn.setAttribute("aria-expanded", nextOpen ? "true" : "false");
};
if ($("apiKeysBtn")) $("apiKeysBtn").addEventListener("click", () => toggleApiKeysPanel());
if ($("closeApiKeysBtn")) $("closeApiKeysBtn").addEventListener("click", () => toggleApiKeysPanel(false));
updateCinemaExportPreview();
updateConventional3DPanel();
updateProductionEngineNote();
