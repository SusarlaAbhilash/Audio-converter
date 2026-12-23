const input = document.getElementById('scriptInput');
const speakerList = document.getElementById('speakerList');
const segmentsEl = document.getElementById('segments');
const charCount = document.getElementById('charCount');
const renderBtn = document.getElementById('renderBtn');
let parsed = null;
let voices = [];
let assignments = {};

const sample = `INT. COASTAL CONTROL ROOM - NIGHT

The room is dark. A warning light flashes across the control panel.

KARTHIK
(quietly)
The signal is coming back.

NILA
Don't touch that panel.

DEVENDRA (V.O.)
You have no idea what you've started.

KARTHIK: Then tell me the truth.`;

input.addEventListener('input', () => { charCount.textContent = `${input.value.length.toLocaleString()} characters`; saveLocalState(); });
document.getElementById('sampleBtn').addEventListener('click', () => { input.value = sample; input.dispatchEvent(new Event('input')); });
document.getElementById('scriptFile').addEventListener('change', importScriptFile);
document.getElementById('parseBtn').addEventListener('click', parseScript);
document.getElementById('renderBtn').addEventListener('click', renderAudio);
document.getElementById('lexiconForm').addEventListener('submit', savePronunciation);

async function api(url, options={}) {
  const response = await fetch(url, options);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `Request failed (${response.status})`);
  return body;
}

async function checkHealth() {
  try {
    const h = await api('/api/health');
    const dot = document.getElementById('statusDot');
    const label = document.getElementById('statusText');
    const notice = document.getElementById('engineNotice');
    dot.classList.toggle('ready', h.tts_available);
    label.textContent = h.tts_available ? 'Local speech engine ready' : 'Local app ready · speech model offline';
    notice.hidden = h.tts_available;
    if (!h.tts_available) notice.innerHTML = '<strong>Speech model server is not running.</strong> Parsing and voice assignment work locally. Run install-local-tts.bat once, then start start-local-tts.bat and keep its terminal open before rendering audio.';
  } catch (error) {
    document.getElementById('statusText').textContent = 'Backend unavailable';
  }
}

async function importScriptFile(event) {
  const file=event.target.files?.[0];
  if(!file) return;
  const form=new FormData();
  form.append('file',file);
  showStatus(`Importing ${file.name}…`);
  try{
    const result=await api('/api/import-script',{method:'POST',body:form});
    input.value=result.text;
    input.dispatchEvent(new Event('input'));
    parsed=null;
    assignments={};
    renderBtn.disabled=true;
    speakerList.className='empty';
    speakerList.innerHTML='<div class="empty-icon">♫</div><strong>Script imported</strong><p>Parse the screenplay to detect characters and assign voices.</p>';
    segmentsEl.className='segments-empty';
    segmentsEl.textContent='Parse the imported screenplay to inspect dialogue and narration.';
    document.getElementById('speakerCount').textContent='Not parsed';
    document.getElementById('segmentCount').textContent='0 segments';
    document.getElementById('parsedCount').textContent='Not parsed';
    showStatus(`Imported ${result.filename} · ${result.characters.toLocaleString()} characters. Review the script and select Parse screenplay.`);
  }catch(error){showStatus(error.message,true);}
  finally{event.target.value='';}
}

async function parseScript() {
  const script = input.value.trim();
  if (!script) return showStatus('Paste a screenplay first.', true);
  try {
    parsed = await api('/api/parse', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({script})});
    const response = await api('/api/voices');
    voices = response.voice_slots;
    parsed.speakers.forEach(name => {
      if (!assignments[name]) assignments[name] = name === 'NARRATOR'
        ? {gender:'male', voices:{en:'Anirban',te:'Anirban'}}
        : {gender:'', voices:{en:'',te:''}};
    });
    renderSpeakers(); renderSegments(); saveLocalState();
    document.getElementById('speakerCount').textContent = `${parsed.speakers.length} speakers`;
    document.getElementById('segmentCount').textContent = `${parsed.segment_count} segments`;
    document.getElementById('parsedCount').textContent = `${parsed.dialogue_count} dialogue · ${parsed.narration_count} narration`;
    renderBtn.disabled = !parsed.speakers.length;
    showStatus('Screenplay parsed. Assign each character a voice for the language you want to render.');
  } catch (error) { showStatus(error.message, true); }
}

function renderSpeakers() {
  if (!parsed?.speakers.length) { speakerList.className='empty'; speakerList.textContent='No character cues detected.'; return; }
  speakerList.className='speaker-list'; speakerList.replaceChildren();
  parsed.speakers.forEach(name => {
    const config = assignments[name];
    const card = document.createElement('div'); card.className='speaker-card';
    const top = document.createElement('div'); top.className='speaker-top';
    const title = document.createElement('span'); title.className='speaker-name'; title.textContent=name;
    const kind = document.createElement('span'); kind.className='speaker-kind'; kind.textContent=name==='NARRATOR'?'Action narration':'Character';
    top.append(title,kind);
    const controls = document.createElement('div'); controls.className='voice-controls';
    controls.append(makeSelect('Gender / voice type','gender',config.gender,[{value:'',label:'Choose gender'},{value:'male',label:'Male'},{value:'female',label:'Female'}],name));
    controls.append(makeSelect('English voice','en',config.voices.en,voiceOptions('en',config.gender),name));
    controls.append(makeSelect('Telugu voice','te',config.voices.te,voiceOptions('te',config.gender),name));
    card.append(top,controls); speakerList.append(card);
  });
}
function voiceOptions(language, gender) {
  if (!gender) return [{value:'',label:'Choose gender first'}];
  return [{value:'',label:'Choose voice'}, ...voices.filter(v => v.gender===gender).map(v=>({value:v.id,label:`${v.name} · ${v.description} · ${v.trained_languages.includes(language) ? 'trained' : 'cross-lingual'}`}))];
}
function chooseDefaultVoice(gender, language, speaker) {
  const preferred = gender==='male'
    ? ['Siddhant','Satvik','Nakul','Anirban','Vasant','Sreekar']
    : ['Vaidehi','Ahana','Malini','Charvi','Jahnavi'];
  const available = preferred.filter(id => voices.some(v => v.id===id && v.gender===gender && v.trained_languages.includes(language)));
  const used = new Set(Object.entries(assignments)
    .filter(([name,config]) => name!==speaker && config.gender===gender)
    .map(([,config]) => config.voices?.[language]).filter(Boolean));
  return available.find(id => !used.has(id)) || available[0] || '';
}

function makeSelect(labelText, field, current, options, speaker) {
  const label=document.createElement('label'); label.textContent=labelText;
  const select=document.createElement('select');
  options.forEach(opt=>{const o=document.createElement('option');o.value=opt.value;o.textContent=opt.label;o.selected=opt.value===current;select.append(o);});
  if(field==='gender'){
    select.addEventListener('change',()=>{
      assignments[speaker].gender=select.value;
      assignments[speaker].voices={en:'',te:''};
      if(select.value==='male'){assignments[speaker].voices.en=chooseDefaultVoice('male','en',speaker);assignments[speaker].voices.te=chooseDefaultVoice('male','te',speaker);}
      if(select.value==='female'){assignments[speaker].voices.en=chooseDefaultVoice('female','en',speaker);assignments[speaker].voices.te=chooseDefaultVoice('female','te',speaker);}
      renderSpeakers();
      saveLocalState();
    });
    label.append(select);
    return label;
  }
  const group=document.createElement('div'); group.className='voice-select-control';
  label.append(select);
  const preview=document.createElement('button');
  preview.type='button'; preview.className='preview-voice';
  preview.textContent='Create preview'; preview.disabled=!current;
  preview.addEventListener('click',()=>createVoicePreview(field,select.value,preview));
  select.addEventListener('change',()=>{
    assignments[speaker].voices[field]=select.value;
    preview.disabled=!select.value;
    saveLocalState();
  });
  group.append(label,preview);
  return group;
}

async function createVoicePreview(language, voiceId, button) {
  if(!voiceId) return showStatus('Choose a voice before creating a preview.',true);
  const previous=button.textContent;
  button.disabled=true; button.textContent='Preparing…';
  try{
    const result=await api('/api/voices/preview',{
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({voice_id:voiceId,language,text:document.getElementById('previewTextInput')?.value.trim() || undefined})
    });
    const player=document.getElementById('voicePreviewPlayer');
    player.src=result.file;
    document.getElementById('previewVoiceLabel').textContent=
      `${result.voice} · ${language==='en'?'English':'Telugu'}${result.cross_lingual?' · cross-lingual':''}`;
    document.getElementById('voicePreviewResult').hidden=false;
    showStatus('Voice preview is ready. Use the player above to listen before rendering the screenplay.');
  }catch(error){showStatus(error.message,true);}
  finally{button.disabled=false;button.textContent=previous;}
}

function renderSegments() {
  segmentsEl.className='segment-list'; segmentsEl.replaceChildren();
  parsed.segments.forEach(segment=>{
    const row=document.createElement('div');row.className='segment';
    const type=document.createElement('span');type.className='seg-type';type.textContent=segment.kind.replace('_',' ');
    const speaker=document.createElement('span');speaker.className='seg-speaker';speaker.textContent=segment.speaker||'—';
    const content=document.createElement('div');content.className='seg-text';
    if(segment.delivery){const note=document.createElement('span');note.className='seg-delivery';note.textContent=`(${segment.delivery}) `;content.append(note);}
    content.append(document.createTextNode(segment.text));row.append(type,speaker,content);segmentsEl.append(row);
  });
}
async function renderAudio() {
  if(!parsed) return showStatus('Parse the screenplay first.',true);
  const language=document.getElementById('outputLanguage').value;
  for(const speaker of parsed.speakers){
    const hasSpeech=parsed.segments.some(s=>s.speaker===speaker && (s.kind==='dialogue' || (s.kind==='narration' && document.getElementById('includeNarration').checked)));
    if(!hasSpeech) continue;
    const assigned=assignments[speaker]?.voices?.[language];
    if(!assigned) return showStatus(`Choose a ${language==='en'?'English':'Telugu'} voice for ${speaker}.`,true);
  }
  renderBtn.disabled=true;renderBtn.textContent='Generating…';showStatus('Sending dialogue blocks to the local speech model. Long scripts may take time.');
  try{
    const result=await api('/api/render',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({script:input.value,assignments,language,pause_ms:Number(document.getElementById('pauseMs').value),include_narration:document.getElementById('includeNarration').checked})});
    const player=document.getElementById('audioPlayer');player.src=result.file;
    const download=document.getElementById('downloadLink');download.href=result.download;download.download=`studiovoice-${language}.wav`;
    document.getElementById('audioResult').hidden=false;
    const crossNote = result.cross_lingual_voices?.length ? ` Cross-lingual voices: ${result.cross_lingual_voices.map(item=>`${item.speaker} (${item.voice})`).join(', ')} — listen carefully for accent/pronunciation differences.` : '';
    showStatus(`Audio generated successfully · ${result.segments} speech blocks · ${(result.bytes/1024/1024).toFixed(1)} MB WAV.${crossNote}`);
  }catch(error){showStatus(error.message,true);}
  finally{renderBtn.disabled=false;renderBtn.innerHTML='Generate WAV <span>→</span>';}
}
function saveLocalState(){
  try{localStorage.setItem('studiovoice-workspace',JSON.stringify({script:input.value,assignments}));}catch(error){/* storage may be unavailable in private browsing */}
}
function restoreLocalState(){
  try{const saved=JSON.parse(localStorage.getItem('studiovoice-workspace')||'null');if(saved){input.value=saved.script||'';assignments=saved.assignments||{};input.dispatchEvent(new Event('input'));}}catch(error){/* ignore corrupt local state */}
}
function showStatus(message,error=false){const el=document.getElementById('renderStatus');el.textContent=message;el.classList.toggle('error',error);}
async function loadLexicon(){
  try{const data=await api('/api/lexicon');const list=document.getElementById('lexiconList');list.replaceChildren();
    document.getElementById('lexiconCount').textContent=`${data.entries.length} entries`;
    data.entries.forEach(entry=>{const row=document.createElement('div');row.className='lex-row';const term=document.createElement('span');term.textContent=`${entry.term} (${entry.language}) → ${entry.spoken_form}`;const del=document.createElement('button');del.className='text-button';del.textContent='Remove';del.addEventListener('click',async()=>{await api(`/api/lexicon?term=${encodeURIComponent(entry.term)}&language=${entry.language}`,{method:'DELETE'});loadLexicon();});row.append(term,del);list.append(row);});
  }catch(error){document.getElementById('lexiconCount').textContent='Unavailable';}
}
async function savePronunciation(event){event.preventDefault();
  try{await api('/api/lexicon',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({term:document.getElementById('lexTerm').value,language:document.getElementById('lexLanguage').value,spoken_form:document.getElementById('lexSpoken').value})});event.target.reset();loadLexicon();showStatus('Pronunciation saved to the local dictionary.');}
  catch(error){showStatus(error.message,true);}
}
restoreLocalState();checkHealth();setInterval(checkHealth,10000);loadLexicon();
