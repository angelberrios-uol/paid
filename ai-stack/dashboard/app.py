import os
from pathlib import Path
import docker
import httpx
import psutil
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse

app = FastAPI(title="AI Mini-PC Control Panel")
client = docker.from_env()

MANAGED_CONTAINERS = ["llama-server", "openclaw", "mcp-server", "npm"]
MODELS_DIR = Path("/models")
LLAMA_URL = os.getenv("LLAMA_URL", "http://llama-server:8080")


def get_cpu_temp():
    try:
        temps = psutil.sensors_temperatures()
        for key in ("coretemp", "acpitz", "k10temp"):
            if key in temps and temps[key]:
                return round(temps[key][0].current, 1)
    except Exception:
        pass
    return None


@app.get("/api/status")
async def get_status():
    mem = psutil.virtual_memory()
    services = []
    for name in MANAGED_CONTAINERS:
        try:
            c = client.containers.get(name)
            services.append({"name": name, "status": c.status})
        except docker.errors.NotFound:
            services.append({"name": name, "status": "not_found"})

    llama_health = "offline"
    try:
        async with httpx.AsyncClient(timeout=1.5) as hc:
            r = await hc.get(f"{LLAMA_URL}/health")
            llama_health = r.json().get("status", "ok") if r.status_code == 200 else f"http {r.status_code}"
    except Exception:
        pass

    models = sorted([p.name for p in MODELS_DIR.glob("*.gguf")]) if MODELS_DIR.exists() else []

    return {
        "cpu_percent": psutil.cpu_percent(interval=0.1),
        "cpu_cores_logical": psutil.cpu_count(logical=True),
        "cpu_temp_c": get_cpu_temp(),
        "ram_used_gb": round(mem.used / (1024**3), 2),
        "ram_total_gb": round(mem.total / (1024**3), 2),
        "ram_percent": mem.percent,
        "llama_health": llama_health,
        "models": models,
        "services": services,
    }


@app.post("/api/container/{name}/{action}")
def control_container(name: str, action: str):
    if name not in MANAGED_CONTAINERS or action not in ("start", "stop", "restart"):
        raise HTTPException(status_code=400, detail="Acción o contenedor no permitido")
    try:
        c = client.containers.get(name)
        getattr(c, action)()
        return {"ok": True, "container": name, "action": action}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/container/{name}/logs")
def container_logs(name: str):
    if name not in MANAGED_CONTAINERS:
        raise HTTPException(status_code=400, detail="Contenedor no permitido")
    try:
        c = client.containers.get(name)
        return {"logs": c.logs(tail=80).decode("utf-8", errors="replace")}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/", response_class=HTMLResponse)
def index():
    return """<!doctype html>
<html lang="es">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>AI Mini-PC Admin</title>
  <style>
    :root { --bg:#0f172a; --card:#1e293b; --accent:#3b82f6; --ok:#22c55e; --warn:#f59e0b; --err:#ef4444; --txt:#f1f5f9; --mut:#94a3b8; }
    body { margin:0; font-family:system-ui,sans-serif; background:var(--bg); color:var(--txt); padding:24px; }
    h1 { margin:0 0 6px; font-size:1.5rem; }
    .sub { color:var(--mut); margin-bottom:20px; font-size:.9rem; }
    .grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(220px,1fr)); gap:14px; margin-bottom:20px; }
    .card { background:var(--card); border-radius:10px; padding:16px; border:1px solid #334155; }
    .metric { font-size:1.6rem; font-weight:700; margin-top:6px; }
    .bar { height:8px; background:#0f172a; border-radius:4px; overflow:hidden; margin-top:8px; }
    .fill { height:100%; background:var(--accent); transition:width .3s; }
    table { width:100%; border-collapse:collapse; }
    th, td { text-align:left; padding:10px; border-bottom:1px solid #334155; font-size:.9rem; }
    .badge { padding:3px 8px; border-radius:999px; font-size:.75rem; font-weight:600; }
    .running { background:#14532d; color:#86efac; }
    .exited, .not_found { background:#7f1d1d; color:#fca5a5; }
    button, a.btn { background:#334155; color:var(--txt); border:0; padding:6px 10px; border-radius:6px; cursor:pointer; font-size:.8rem; text-decoration:none; margin-right:4px; }
    button:hover, a.btn:hover { background:var(--accent); }
    pre { background:#020617; padding:12px; border-radius:8px; overflow:auto; max-height:260px; font-size:.8rem; color:#cbd5e1; white-space:pre-wrap; }
  </style>
</head>
<body>
  <h1>Intel Core Ultra 185H — AI Control Panel</h1>
  <div class="sub">Infraestructura local: llama.cpp (Intel Arc Vulkan) · OpenClaw · MCP · NPM</div>

  <div class="grid">
    <div class="card"><div>CPU (<span id="cores">-</span> hilos)</div><div class="metric" id="cpu">-</div><div class="bar"><div id="cpuBar" class="fill"></div></div></div>
    <div class="card"><div>RAM Unificada</div><div class="metric" id="ram">-</div><div class="bar"><div id="ramBar" class="fill"></div></div></div>
    <div class="card"><div>Temperatura CPU</div><div class="metric" id="temp">-</div></div>
    <div class="card"><div>Salud llama-server</div><div class="metric" id="llama">-</div></div>
  </div>

  <div class="card" style="margin-bottom:20px;">
    <strong>Accesos Rápidos (LAN):</strong>
    <span style="margin-left:10px;">
      <a class="btn" id="lnkLlama" target="_blank">Llama Web UI (:8080)</a>
      <a class="btn" id="lnkClaw" target="_blank">OpenClaw (:18789)</a>
      <a class="btn" id="lnkNpm" target="_blank">Nginx Proxy Manager (:81)</a>
    </span>
  </div>

  <div class="card" style="margin-bottom:20px;">
    <h3 style="margin-top:0;">Servicios Docker</h3>
    <table>
      <thead><tr><th>Servicio</th><th>Estado</th><th>Acciones</th></tr></thead>
      <tbody id="svcBody"></tbody>
    </table>
  </div>

  <div class="grid">
    <div class="card">
      <h3 style="margin-top:0;">Modelos GGUF en /models</h3>
      <ul id="models" style="padding-left:18px; color:var(--mut); margin:0;"></ul>
    </div>
    <div class="card">
      <h3 style="margin-top:0;">Logs: <span id="logTitle">Selecciona un servicio</span></h3>
      <pre id="logs">Haz clic en "Logs" en cualquier contenedor...</pre>
    </div>
  </div>

  <script>
    const h = location.hostname;
    document.getElementById('lnkLlama').href = `http://${h}:8080`;
    document.getElementById('lnkClaw').href  = `http://${h}:18789`;
    document.getElementById('lnkNpm').href   = `http://${h}:81`;

    async function refresh() {
      const r = await fetch('/api/status');
      const d = await r.json();
      document.getElementById('cores').textContent = d.cpu_cores_logical;
      document.getElementById('cpu').textContent = d.cpu_percent + '%';
      document.getElementById('cpuBar').style.width = d.cpu_percent + '%';
      document.getElementById('ram').textContent = `${d.ram_used_gb} / ${d.ram_total_gb} GB`;
      document.getElementById('ramBar').style.width = d.ram_percent + '%';
      document.getElementById('temp').textContent = d.cpu_temp_c ? d.cpu_temp_c + ' °C' : 'N/A';
      document.getElementById('llama').textContent = d.llama_health;

      document.getElementById('models').innerHTML = d.models.length
        ? d.models.map(m => `<li>${m}</li>`).join('')
        : '<li>Sin archivos .gguf en /opt/ai-stack/models</li>';

      document.getElementById('svcBody').innerHTML = d.services.map(s => `
        <tr>
          <td><strong>${s.name}</strong></td>
          <td><span class="badge ${s.status}">${s.status}</span></td>
          <td>
            <button onclick="act('${s.name}','start')">Start</button>
            <button onclick="act('${s.name}','restart')">Restart</button>
            <button onclick="act('${s.name}','stop')">Stop</button>
            <button onclick="viewLogs('${s.name}')">Logs</button>
          </td>
        </tr>`).join('');
    }

    async function act(name, action) {
      await fetch(`/api/container/${name}/${action}`, { method: 'POST' });
      setTimeout(refresh, 800);
    }

    async function viewLogs(name) {
      document.getElementById('logTitle').textContent = name;
      const r = await fetch(`/api/container/${name}/logs`);
      const d = await r.json();
      document.getElementById('logs').textContent = d.logs || '(sin logs)';
    }

    refresh();
    setInterval(refresh, 5000);
  </script>
</body>
</html>"""
