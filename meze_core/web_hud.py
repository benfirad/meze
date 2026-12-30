"""MEZE Control Panel & Live Operator Console (English-first, Warm Ivory / Matte Obsidian).

Zero external fonts/CDNs, zero AI-slop gradients. Allows live switching of:
1. Live Duplex Voice Engine (`gemini-3.8-live` native Bidi audio vs `hybrid_universal` STT -> Any AI -> 24kHz TTS)
2. Universal Brain & Echo Satellite AI (`gemini`, `anthropic`, `openai`, `mistral`, `ollama`, `antigravity`, `custom_openai`)
3. 1-Click Live Latency Benchmark, Live Voice/Text Operator Console, Smart Home Tester, and Self-Healing Incident Drawer.
"""

from __future__ import annotations

from .config import MezeConfig


def render_web_hud(cfg: MezeConfig) -> str:
    title = f"{cfg.persona_name} Control Panel"
    return f"""<!doctype html>
<html lang="en" data-theme="dark">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{title}</title>
  <style>
    :root {{
      --bg: #0f0e0d;
      --surface: #171513;
      --surface-2: #1f1c19;
      --border: #2c2723;
      --text: #f3efe9;
      --muted: #9d948a;
      --accent: #e46828;
      --accent-soft: rgba(228, 104, 40, 0.14);
      --ok: #30a46c;
      --warn: #e59934;
      --danger: #e5484d;
    }}
    [data-theme="light"] {{
      --bg: #f6f3ee;
      --surface: #ffffff;
      --surface-2: #efeae2;
      --border: #ded6ca;
      --text: #181512;
      --muted: #6c635a;
      --accent: #d45517;
      --accent-soft: rgba(212, 85, 23, 0.11);
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      background: var(--bg);
      color: var(--text);
      font: 13px/1.48 -apple-system, BlinkMacSystemFont, "SF Pro Text", "Inter", system-ui, sans-serif;
      -webkit-font-smoothing: antialiased;
    }}
    .wrap {{ max-width: 1300px; margin: 0 auto; padding: 20px 24px 36px; }}
    header {{
      display: flex; align-items: center; justify-content: space-between;
      gap: 16px; padding-bottom: 16px; border-bottom: 1px solid var(--border); flex-wrap: wrap;
    }}
    .brand {{ display: flex; align-items: center; gap: 12px; }}
    .fox-badge {{
      width: 36px; height: 36px; border-radius: 9px; background: var(--accent-soft);
      border: 1px solid var(--border); display: grid; place-items: center;
    }}
    .brand h1 {{ margin: 0; font-size: 16px; font-weight: 650; letter-spacing: -0.01em; }}
    .brand p {{ margin: 1px 0 0; font-size: 12px; color: var(--muted); }}
    .top-actions {{ display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }}
    button, select, input {{ font: inherit; color: var(--text); }}
    .btn {{
      height: 33px; padding: 0 13px; border-radius: 7px; border: 1px solid var(--border);
      background: var(--surface); cursor: pointer; font-weight: 550; display: inline-flex;
      align-items: center; gap: 7px;
    }}
    .btn:hover {{ background: var(--surface-2); }}
    .btn-primary {{ background: var(--accent); border-color: var(--accent); color: #fff; }}
    .btn-primary:hover {{ opacity: 0.92; background: var(--accent); }}
    .btn-live {{ background: var(--text); color: var(--bg); border-color: var(--text); font-weight: 650; }}
    .btn-danger {{ border-color: rgba(229,72,77,0.45); color: var(--danger); }}
    .stats {{
      display: grid; grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 10px; margin-top: 16px;
    }}
    .stat {{
      background: var(--surface); border: 1px solid var(--border);
      border-radius: 10px; padding: 12px 14px;
    }}
    .stat-k {{ font-size: 11px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }}
    .stat-v {{ margin-top: 4px; font-size: 15px; font-weight: 650; font-variant-numeric: tabular-nums; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
    .grid {{
      display: grid; grid-template-columns: 420px minmax(0, 1fr);
      gap: 16px; margin-top: 16px; align-items: start;
    }}
    @media (max-width: 980px) {{
      .grid {{ grid-template-columns: 1fr; }}
      .stats {{ grid-template-columns: repeat(2, 1fr); }}
    }}
    .card {{
      background: var(--surface); border: 1px solid var(--border);
      border-radius: 11px; padding: 16px; display: flex; flex-direction: column; gap: 12px;
    }}
    .card-hd {{ display: flex; align-items: center; justify-content: space-between; gap: 8px; }}
    .card-title {{ font-size: 11.5px; font-weight: 650; letter-spacing: 0.05em; text-transform: uppercase; color: var(--muted); }}
    .pill {{
      font-size: 11px; padding: 2px 8px; border-radius: 999px;
      border: 1px solid var(--border); background: var(--surface-2); color: var(--muted);
    }}
    .pill.ok {{ color: var(--ok); border-color: rgba(48,164,108,0.38); }}
    label {{ display: flex; flex-direction: column; gap: 5px; font-size: 12px; color: var(--muted); }}
    select, input[type="text"] {{
      height: 34px; padding: 0 10px; border-radius: 7px; border: 1px solid var(--border);
      background: var(--surface-2); width: 100%; outline: none;
    }}
    select:focus, input[type="text"]:focus {{ border-color: var(--accent); }}
    .row2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }}
    .chk {{
      display: flex; flex-direction: row; align-items: center; justify-content: space-between;
      padding: 8px 10px; border-radius: 7px; border: 1px solid var(--border);
      background: var(--surface-2); color: var(--text); font-size: 12.5px;
    }}
    .bench {{
      padding: 9px 11px; border-radius: 8px; border: 1px solid var(--border);
      background: var(--surface-2); font-size: 12px; color: var(--muted);
    }}
    .feed {{
      height: 250px; overflow-y: auto; border: 1px solid var(--border);
      border-radius: 8px; background: var(--bg); padding: 11px;
      display: flex; flex-direction: column; gap: 7px;
      font-family: "SF Mono", ui-monospace, Menlo, monospace; font-size: 12px;
    }}
    .msg {{ padding: 6px 9px; border-radius: 6px; background: var(--surface); border: 1px solid var(--border); }}
    .msg.user {{ border-left: 3px solid var(--accent); }}
    .msg.meze {{ border-left: 3px solid var(--ok); }}
    .bar {{ display: flex; gap: 8px; }}
    .inc-list {{ display: flex; flex-direction: column; gap: 7px; max-height: 190px; overflow-y: auto; }}
    .inc {{
      padding: 8px 10px; border-radius: 7px; border: 1px solid var(--border);
      background: var(--surface-2); font-size: 12px;
    }}
    .inc-top {{ display: flex; justify-content: space-between; color: var(--muted); font-size: 11px; margin-bottom: 3px; }}
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <div class="brand">
        <div class="fox-badge" aria-hidden="true">
          <svg width="22" height="22" viewBox="0 0 64 64" fill="none">
            <polygon points="10,11 25,24 14,34" fill="#e46828"/>
            <polygon points="54,11 39,24 50,34" fill="#e46828"/>
            <polygon points="14,34 25,24 39,24 50,34 32,54" fill="#e46828"/>
            <polygon points="14,34 25,38 32,54" fill="#f7e7d3"/>
            <polygon points="50,34 39,38 32,54" fill="#f7e7d3"/>
            <circle cx="24.5" cy="34" r="2.2" fill="#181512"/>
            <circle cx="39.5" cy="34" r="2.2" fill="#181512"/>
          </svg>
        </div>
        <div>
          <h1>MEZE Control Panel</h1>
          <p id="subStatus">3-Tailed Kitsune Desktop &amp; Voice Satellite Hub · 0-Token Standby</p>
        </div>
      </div>
      <div class="top-actions">
        <button class="btn btn-live" id="btnVoice">Start Live Voice (⌥Space)</button>
        <button class="btn btn-danger" id="btnStop">Emergency Stop (Esc×2)</button>
        <button class="btn" id="btnShield">PrivacyShield: Auto</button>
        <button class="btn" id="btnTheme">Light / Dark</button>
      </div>
    </header>

    <section class="stats">
      <div class="stat">
        <div class="stat-k">Live Duplex Voice Engine</div>
        <div class="stat-v" id="stLiveModel">{cfg.live_model}</div>
      </div>
      <div class="stat">
        <div class="stat-k">Multi-AI Brain &amp; Echo Satellite</div>
        <div class="stat-v" id="stBrainModel">gemini / gemini-2.5-flash</div>
      </div>
      <div class="stat">
        <div class="stat-k">Skydive Vision Frames Saved</div>
        <div class="stat-v" id="stSaved">100% (Event-Driven AX+OCR)</div>
      </div>
      <div class="stat">
        <div class="stat-k">24h Self-Healed / Incidents</div>
        <div class="stat-v" id="stHeal">0 / 0</div>
      </div>
    </section>

    <div class="grid">
      <div style="display:flex;flex-direction:column;gap:14px;">
        <section class="card">
          <div class="card-hd">
            <span class="card-title">1 · Live Voice Engine (macOS HUD &amp; Duplex)</span>
            <span class="pill ok">Sub-Second</span>
          </div>
          <label>
            Voice Architecture
            <select id="selLiveMode">
              <option value="gemini_live">Gemini Live Native Duplex (&lt;0.8s Bidi Audio)</option>
              <option value="hybrid_universal">Universal Hybrid Voice (Use Selected Brain AI: Claude / GPT / Ollama)</option>
            </select>
          </label>
          <div class="row2">
            <label>
              Live Model ID
              <input type="text" id="inpLiveModel" value="{cfg.live_model}" />
            </label>
            <label>
              24kHz Voice
              <select id="selVoice">
                <option value="Puck">Puck</option>
                <option value="Aoede">Aoede</option>
                <option value="Charon">Charon</option>
                <option value="Fenrir">Fenrir</option>
                <option value="Kore">Kore</option>
              </select>
            </label>
          </div>
          <label>
            Thinking Budget Policy
            <select id="selThinking">
              <option value="OFF">OFF — Maximum Speed (~505–766ms first action)</option>
              <option value="MINIMAL">MINIMAL</option>
              <option value="LOW">LOW</option>
              <option value="MEDIUM">MEDIUM</option>
            </select>
          </label>
        </section>

        <section class="card">
          <div class="card-hd">
            <span class="card-title">2 · Multi-AI Engine (Use Any AI Provider)</span>
            <span class="pill ok" id="pillKey">Ready</span>
          </div>
          <label>
            AI Provider (Brain, Hybrid Voice &amp; Echo Show Satellite)
            <select id="selProvider"></select>
          </label>
          <label>
            Model ID (Pick Preset or Type Any Model Name)
            <div class="bar">
              <input type="text" id="inpBrainModel" value="gemini-2.5-flash" />
              <select id="selModelPreset" style="width:145px;"><option value="">Presets...</option></select>
            </div>
          </label>
          <div id="customBox" style="display:none;flex-direction:column;gap:8px;">
            <label>Custom OpenAI-Compatible Base URL<input type="text" id="inpCustomUrl" placeholder="https://openrouter.ai/api/v1" /></label>
            <label>Hermes Secret Key Env Name<input type="text" id="inpCustomEnv" placeholder="OPENROUTER_API_KEY" /></label>
          </div>
          <div class="chk">
            <span>&lt;25ms Zero-Token Home Reflex on Satellites</span>
            <input type="checkbox" id="chkReflex" checked />
          </div>
          <div class="chk">
            <span>Automatic Multi-Provider Failover (24/7 Uptime)</span>
            <input type="checkbox" id="chkFailover" checked />
          </div>
          <div class="bar">
            <button class="btn btn-primary" id="btnSaveAi" style="flex:1;">Save &amp; Hot-Swap AI</button>
            <button class="btn" id="btnBench">Run Latency Test</button>
          </div>
          <div class="bench" id="benchBox">Select any AI model (Gemini, Claude, GPT-4.1, Mistral, or Local Ollama) and click Run Latency Test.</div>
        </section>
      </div>

      <div style="display:flex;flex-direction:column;gap:14px;">
        <section class="card">
          <div class="card-hd">
            <span class="card-title">Live Operator Console (macOS Skydive · Multi-AI · Echo Satellite)</span>
            <span class="pill" id="pillScreen">Screen: Standby</span>
          </div>
          <div class="feed" id="feed">
            <div class="msg meze">MEZE ready. Press ⌥Space on macOS for the 3-tailed Kitsune overlay, or send a live command below using your selected AI model.</div>
          </div>
          <form class="bar" id="chatForm">
            <input type="text" id="chatInput" placeholder="Ask or command MEZE (e.g. Open Finder and search passport, check smart-home status)..." />
            <button class="btn btn-primary" type="submit">Execute</button>
          </form>
        </section>

        <section class="card">
          <div class="card-hd">
            <span class="card-title">Self-Healing &amp; Unanswered-Turn Incident Ledger</span>
            <div style="display:flex;gap:6px;">
              <button class="btn" id="btnHealNow" style="height:27px;font-size:11.5px;">Run Health Probe</button>
              <button class="btn" id="btnRefreshInc" style="height:27px;font-size:11.5px;">Refresh</button>
            </div>
          </div>
          <div class="inc-list" id="incList">
            <div class="inc">No unanswered turns or unhealed errors recorded.</div>
          </div>
        </section>
      </div>
    </div>
  </div>

  <script>
    let aiCatalog = [];
    let availMap = {{}};
    const $ = (id) => document.getElementById(id);

    function logMsg(cls, text) {{
      const d = document.createElement('div');
      d.className = 'msg ' + cls;
      d.textContent = text;
      $('feed').appendChild(d);
      $('feed').scrollTop = $('feed').scrollHeight;
    }}

    function populatePresets(pid) {{
      const p = aiCatalog.find(x => x.id === pid);
      const sel = $('selModelPreset');
      sel.innerHTML = '<option value="">Presets...</option>';
      if (p) {{
        (p.models || []).forEach(m => {{
          const o = document.createElement('option');
          o.value = m; o.textContent = m;
          sel.appendChild(o);
        }});
      }}
      $('customBox').style.display = (pid === 'custom_openai') ? 'flex' : 'none';
      const ok = availMap[pid] !== false;
      $('pillKey').textContent = ok ? 'Key Scoped ✓' : 'Set Key in Hermes';
      $('pillKey').className = 'pill ' + (ok ? 'ok' : '');
    }}

    async function loadAiConfig() {{
      const r = await fetch('/api/ai/config');
      const d = await r.json();
      if (!d.ok) return;
      aiCatalog = d.providers || [];
      availMap = d.provider_availability || {{}};
      const sp = $('selProvider');
      sp.innerHTML = '';
      aiCatalog.forEach(p => {{
        const o = document.createElement('option');
        o.value = p.id;
        o.textContent = p.label + (availMap[p.id] ? ' ✓' : '');
        sp.appendChild(o);
      }});
      $('selLiveMode').value = d.live_mode || 'gemini_live';
      $('inpLiveModel').value = d.live_model || 'gemini-3.8-live';
      $('selVoice').value = d.voice_name || 'Puck';
      $('selThinking').value = d.thinking_level || 'OFF';
      sp.value = d.brain_provider || 'gemini';
      $('inpBrainModel').value = d.brain_model || 'gemini-2.5-flash';
      $('inpCustomUrl').value = d.custom_base_url || '';
      $('inpCustomEnv').value = d.custom_api_key_env || '';
      $('chkReflex').checked = d.echo_fast_reflex !== false;
      $('chkFailover').checked = d.auto_failover !== false;
      populatePresets(sp.value);
      $('stLiveModel').textContent = d.live_mode === 'hybrid_universal' ? ('Hybrid · ' + d.brain_model) : d.live_model;
      $('stBrainModel').textContent = d.brain_provider + ' / ' + d.brain_model;
    }}

    async function loadStatus() {{
      try {{
        const r = await fetch('/api/status');
        const d = await r.json();
        if (!d.ok) return;
        $('btnShield').textContent = 'PrivacyShield: ' + (d.manual_shield_lock ? 'LOCKED' : 'Auto');
        const scr = d.screen || {{}};
        $('pillScreen').textContent = scr.sensitive ? 'PrivacyShield Active' : (scr.app ? ('Screen: ' + scr.app) : 'Screen: Ready');
      }} catch (_) {{}}
    }}

    async function loadIncidents() {{
      try {{
        const r = await fetch('/api/incidents?limit=15');
        const d = await r.json();
        if (!d.ok) return;
        const s = d.summary || {{}};
        $('stHeal').textContent = (s.healed_24h || 0) + ' healed / ' + (s.last_24h || 0) + ' events';
        const items = d.incidents || [];
        const box = $('incList');
        if (!items.length) {{
          box.innerHTML = '<div class="inc">0 unanswered turns · All subsystems nominal.</div>';
          return;
        }}
        box.innerHTML = '';
        items.forEach(it => {{
          const el = document.createElement('div');
          el.className = 'inc';
          const badge = it.healed ? 'HEALED ✓' : (it.category || 'EVENT').toUpperCase();
          el.innerHTML = `<div class="inc-top"><span>${{badge}} · ${{it.device || 'meze'}}</span><span>${{it.elapsed_ms ? it.elapsed_ms + ' ms' : (it.iso || '')}}</span></div><div>${{it.heal_detail || it.error || ''}}</div>`;
          box.appendChild(el);
        }});
      }} catch (_) {{}}
    }}

    $('selProvider').addEventListener('change', (e) => {{
      const pid = e.target.value;
      populatePresets(pid);
      const p = aiCatalog.find(x => x.id === pid);
      if (p && p.models && p.models[0]) $('inpBrainModel').value = p.models[0];
    }});
    $('selModelPreset').addEventListener('change', (e) => {{
      if (e.target.value) $('inpBrainModel').value = e.target.value;
    }});

    $('btnSaveAi').addEventListener('click', async () => {{
      const payload = {{
        live_mode: $('selLiveMode').value,
        live_model: $('inpLiveModel').value.trim(),
        voice_name: $('selVoice').value,
        thinking_level: $('selThinking').value,
        brain_provider: $('selProvider').value,
        brain_model: $('inpBrainModel').value.trim(),
        custom_base_url: $('inpCustomUrl').value.trim(),
        custom_api_key_env: $('inpCustomEnv').value.trim(),
        echo_fast_reflex: $('chkReflex').checked,
        auto_failover: $('chkFailover').checked,
      }};
      const r = await fetch('/api/ai/config', {{method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify(payload)}});
      const d = await r.json();
      if (d.ok) {{
        $('benchBox').textContent = `Active AI updated: ${{d.brain_provider}} / ${{d.brain_model}} (Live: ${{d.live_mode}}).`;
        await loadAiConfig();
      }}
    }});

    $('btnBench').addEventListener('click', async () => {{
      const prov = $('selProvider').value;
      const mdl = $('inpBrainModel').value.trim();
      $('benchBox').textContent = `Benchmarking ${{prov}} / ${{mdl}} ...`;
      const r = await fetch('/api/ai/test', {{
        method:'POST',
        headers:{{'Content-Type':'application/json'}},
        body:JSON.stringify({{provider: prov, model: mdl, prompt: 'Confirm in one crisp sentence that MEZE is online.'}})
      }});
      const d = await r.json();
      $('benchBox').textContent = d.ok
        ? `✓ ${{d.provider}}/${{d.model}} replied in ${{d.elapsed_ms}} ms: "${{d.text}}"`
        : `✕ ${{d.error}}`;
    }});

    $('chatForm').addEventListener('submit', async (e) => {{
      e.preventDefault();
      const txt = $('chatInput').value.trim();
      if (!txt) return;
      $('chatInput').value = '';
      logMsg('user', '> ' + txt);
      const r = await fetch('/api/ai/chat', {{method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{text: txt}})}});
      const d = await r.json();
      logMsg('meze', d.ok ? `[${{d.provider || 'fastpath'}}/${{d.model || '0-tok'}}] ${{d.reply}}` : ('Error: ' + d.error));
    }});

    $('btnShield').addEventListener('click', async () => {{
      const locked = !$('btnShield').textContent.includes('LOCKED');
      await fetch('/api/shield', {{method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{locked}})}});
      await loadStatus();
    }});
    $('btnStop').addEventListener('click', async () => {{
      await fetch('/api/command', {{method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{text:'emergency stop'}})}});
      logMsg('meze', 'Emergency stop dispatched.');
    }});
    $('btnHealNow').addEventListener('click', async () => {{
      await fetch('/api/self-heal', {{method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{device:'all'}})}});
      await loadIncidents();
    }});
    $('btnRefreshInc').addEventListener('click', loadIncidents);
    $('btnTheme').addEventListener('click', () => {{
      const cur = document.documentElement.getAttribute('data-theme');
      document.documentElement.setAttribute('data-theme', cur === 'light' ? 'dark' : 'light');
    }});

    loadAiConfig();
    loadStatus();
    loadIncidents();
    setInterval(loadStatus, 5000);
  </script>
</body>
</html>"""
