import os
import psutil
from pathlib import Path
from fastmcp import FastMCP

mcp = FastMCP("MiniPC-Local-Tools")
WORKSPACE = Path(os.getenv("WORKSPACE_DIR", "/workspace")).resolve()

@mcp.tool()
def list_workspace_files() -> list[str]:
    """Lista archivos disponibles dentro del directorio seguro /workspace."""
    if not WORKSPACE.exists():
        return []
    return [str(p.relative_to(WORKSPACE)) for p in WORKSPACE.rglob("*") if p.is_file()]

@mcp.tool()
def read_workspace_file(relative_path: str) -> str:
    """Lee un archivo de texto dentro de /workspace (protegido contra path traversal)."""
    target = (WORKSPACE / relative_path).resolve()
    if not str(target).startswith(str(WORKSPACE)) or not target.is_file():
        return "Error: archivo no permitido o inexistente."
    return target.read_text(encoding="utf-8", errors="replace")[:16000]

@mcp.tool()
def get_host_health() -> dict:
    """Devuelve métricas rápidas de CPU y RAM para diagnóstico del agente."""
    mem = psutil.virtual_memory()
    return {
        "cpu_percent": psutil.cpu_percent(interval=0.2),
        "ram_used_gb": round(mem.used / (1024**3), 2),
        "ram_total_gb": round(mem.total / (1024**3), 2),
        "ram_percent": mem.percent,
    }

if __name__ == "__main__":
    mcp.run(transport="sse", host="0.0.0.0", port=8000)
