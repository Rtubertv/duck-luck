#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
System Monitor para JARVIS (Linux).

Leitura somente: não encerra processos, não altera configurações e não usa sudo.
Requer psutil. A GPU NVIDIA é consultada pelo comando nvidia-smi, quando disponível.

Integração prevista no jarvis.py:
    system_monitor = _load_optional_skill("system_monitor.py", "system_monitor")

Adicionar *system_monitor.TOOL_DEFINITIONS à lista TOOLS e registrar cada
ferramenta em ChatWorker.handlers usando:
    self.handlers[definition["function"]["name"]] = (
        lambda args, name=definition["function"]["name"]:
            system_monitor.executar(name, args)
    )

Para monitoramento contínuo, criar SystemMonitorWatcher e iniciar/parar junto
com a janela principal. O callback de alerta deve ser ligado a desktop_notify
por um sinal Qt (não chamar widgets diretamente da thread).
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import threading
import time
from datetime import timedelta
from typing import Callable, Any

try:
    import psutil
except ImportError as exc:  # mensagem clara para o autoteste
    raise RuntimeError(
        "A dependência psutil não está instalada. Instale com: "
        "./.venv/bin/pip install psutil"
    ) from exc


# Limites conservadores; podem ser ajustados depois.
DEFAULT_INTERVAL = 15
DEFAULT_ALERT_COOLDOWN = 300
CPU_ALERT_PERCENT = 95
RAM_ALERT_PERCENT = 92
GPU_ALERT_TEMP_C = 85
CPU_ALERT_TEMP_C = 90
DISK_ALERT_PERCENT = 92


def _safe_float(value: Any, digits: int = 1):
    try:
        return round(float(value), digits)
    except (TypeError, ValueError):
        return None


def _bytes_gib(value: int | float) -> float:
    return round(value / (1024 ** 3), 2)


def _run_nvidia_smi() -> dict:
    """Obtém telemetria NVIDIA sem depender de pynvml."""
    if not shutil.which("nvidia-smi"):
        return {"available": False, "reason": "nvidia-smi não encontrado"}

    query = (
        "name,utilization.gpu,memory.total,memory.used,temperature.gpu,"
        "power.draw,power.limit"
    )
    try:
        result = subprocess.run(
            ["nvidia-smi", f"--query-gpu={query}", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if result.returncode != 0:
            return {
                "available": False,
                "reason": (result.stderr.strip() or "nvidia-smi falhou")[:300],
            }

        line = next((x.strip() for x in result.stdout.splitlines() if x.strip()), "")
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 7:
            return {"available": False, "reason": "resposta inesperada do nvidia-smi"}

        def number(index):
            raw = parts[index]
            if raw in ("[N/A]", "N/A", "[Not Supported]"):
                return None
            try:
                return float(raw)
            except ValueError:
                return None

        return {
            "available": True,
            "name": parts[0],
            "usage_percent": number(1),
            "memory_total_mib": number(2),
            "memory_used_mib": number(3),
            "temperature_c": number(4),
            "power_w": number(5),
            "power_limit_w": number(6),
        }
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"available": False, "reason": str(exc)[:300]}


def _cpu_temperature():
    """Retorna a maior temperatura encontrada; None se o sensor não existir."""
    try:
        sensors = psutil.sensors_temperatures(fahrenheit=False)
    except (AttributeError, OSError):
        return None

    values = []
    for entries in sensors.values():
        for entry in entries:
            current = _safe_float(getattr(entry, "current", None))
            if current is not None and -20 <= current <= 150:
                values.append(current)
    return max(values) if values else None


def _disk_usage():
    results = []
    seen = set()
    for part in psutil.disk_partitions(all=False):
        mount = part.mountpoint
        if mount in seen:
            continue
        seen.add(mount)
        try:
            usage = psutil.disk_usage(mount)
        except (PermissionError, OSError):
            continue
        results.append({
            "mount": mount,
            "filesystem": part.fstype,
            "total_gib": _bytes_gib(usage.total),
            "used_gib": _bytes_gib(usage.used),
            "free_gib": _bytes_gib(usage.free),
            "usage_percent": usage.percent,
        })
    return results


def get_system_status() -> dict:
    """Consulta o estado atual do computador."""
    # A primeira chamada de cpu_percent pode retornar 0.0; o intervalo curto
    # permite uma amostra real sem bloquear por muito tempo.
    cpu = psutil.cpu_percent(interval=0.25)
    memory = psutil.virtual_memory()
    swap = psutil.swap_memory()
    boot = psutil.boot_time()
    uptime_seconds = max(0, int(time.time() - boot))
    net = psutil.net_io_counters()
    freq = psutil.cpu_freq()
    gpu = _run_nvidia_smi()

    try:
        load_avg = tuple(round(x, 2) for x in os.getloadavg())
    except (AttributeError, OSError):
        load_avg = None

    try:
        hostname = socket.gethostname()
    except OSError:
        hostname = "desconhecido"

    return {
        "hostname": hostname,
        "platform": f"{psutil.LINUX and 'Linux' or os.name}",
        "uptime": str(timedelta(seconds=uptime_seconds)),
        "cpu": {
            "usage_percent": cpu,
            "physical_cores": psutil.cpu_count(logical=False),
            "logical_cores": psutil.cpu_count(logical=True),
            "frequency_mhz": _safe_float(freq.current) if freq else None,
            "temperature_c": _cpu_temperature(),
            "load_average": load_avg,
        },
        "ram": {
            "total_gib": _bytes_gib(memory.total),
            "used_gib": _bytes_gib(memory.used),
            "available_gib": _bytes_gib(memory.available),
            "usage_percent": memory.percent,
        },
        "swap": {
            "total_gib": _bytes_gib(swap.total),
            "used_gib": _bytes_gib(swap.used),
            "usage_percent": swap.percent,
        },
        "gpu": gpu,
        "disks": _disk_usage(),
        "network": {
            "bytes_sent_mib": _bytes_gib(net.bytes_sent) * 1024,
            "bytes_received_mib": _bytes_gib(net.bytes_recv) * 1024,
        },
    }


def get_top_processes(limit: int = 8) -> list[dict]:
    """Lista processos por uso de CPU/RAM; não expõe argumentos de linha de comando."""
    limit = max(1, min(int(limit), 20))
    processes = []
    for proc in psutil.process_iter(
        attrs=["pid", "name", "username", "memory_percent", "cpu_percent"]
    ):
        try:
            info = proc.info
            processes.append({
                "pid": info.get("pid"),
                "name": info.get("name") or "desconhecido",
                "user": info.get("username") or "desconhecido",
                "cpu_percent": _safe_float(info.get("cpu_percent")),
                "memory_percent": _safe_float(info.get("memory_percent")),
            })
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue

    processes.sort(
        key=lambda p: (p["cpu_percent"] or 0, p["memory_percent"] or 0),
        reverse=True,
    )
    return processes[:limit]


def _format_status(status: dict) -> str:
    cpu = status["cpu"]
    ram = status["ram"]
    swap = status["swap"]
    gpu = status["gpu"]

    lines = [
        f"Computador: {status['hostname']}",
        f"Sistema: {status['platform']}",
        f"Tempo ligado: {status['uptime']}",
        "",
        f"CPU: {cpu['usage_percent']}% de uso; "
        f"{cpu['physical_cores']} núcleos físicos / "
        f"{cpu['logical_cores']} threads.",
        f"Temperatura da CPU: "
        f"{str(cpu['temperature_c']) + ' °C' if cpu['temperature_c'] is not None else 'sensor indisponível'}.",
        f"RAM: {ram['used_gib']} / {ram['total_gib']} GiB "
        f"({ram['usage_percent']}%); disponível: {ram['available_gib']} GiB.",
        f"Swap: {swap['used_gib']} / {swap['total_gib']} GiB "
        f"({swap['usage_percent']}%).",
    ]

    if gpu.get("available"):
        lines.extend([
            "",
            f"GPU: {gpu['name']}",
            f"Uso: {gpu['usage_percent']}%; VRAM: "
            f"{gpu['memory_used_mib']} / {gpu['memory_total_mib']} MiB.",
            f"Temperatura: {gpu['temperature_c']} °C; "
            f"consumo: {gpu['power_w']} W.",
        ])
    else:
        lines.extend(["", f"GPU NVIDIA: dados indisponíveis ({gpu.get('reason', 'motivo desconhecido')})."])

    lines.append("")
    lines.append("Discos:")
    for disk in status["disks"]:
        lines.append(
            f"- {disk['mount']}: {disk['free_gib']} GiB livres de "
            f"{disk['total_gib']} GiB ({disk['usage_percent']}% usado)."
        )

    net = status["network"]
    lines.extend([
        "",
        f"Rede desde a inicialização: {net['bytes_sent_mib']:.1f} MiB enviados; "
        f"{net['bytes_received_mib']:.1f} MiB recebidos.",
    ])
    return "\n".join(lines)


def _format_processes(processes: list[dict]) -> str:
    if not processes:
        return "Não consegui obter a lista de processos."
    lines = ["Processos com maior consumo (CPU/RAM):"]
    for p in processes:
        lines.append(
            f"- {p['name']} (PID {p['pid']}): CPU {p['cpu_percent']}%; "
            f"RAM {p['memory_percent']}%."
        )
    return "\n".join(lines)


TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "get_system_status",
            "description": (
                "Consulta em tempo real o estado do Linux: CPU, temperatura, "
                "RAM, swap, GPU NVIDIA, VRAM, discos, rede e tempo ligado. "
                "Use quando o usuário perguntar como está o computador ou "
                "pedir qualquer uma dessas métricas."
            ),
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_top_processes",
            "description": (
                "Mostra os processos que mais consomem CPU e RAM. "
                "É somente leitura; não encerra nem modifica processos."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "description": "Quantidade de processos (1 a 20; padrão 8).",
                    }
                },
                "required": [],
            },
        },
    },
]


def executar(tool_name: str, arguments: dict | None = None) -> str:
    """Ponto de entrada usado pelo dispatcher de ferramentas do JARVIS."""
    arguments = arguments or {}
    try:
        if tool_name == "get_system_status":
            return _format_status(get_system_status())
        if tool_name == "get_top_processes":
            return _format_processes(get_top_processes(arguments.get("limit", 8)))
        return f"Ferramenta desconhecida: {tool_name}"
    except Exception as exc:
        return f"Não foi possível consultar o sistema: {type(exc).__name__}: {exc}"


class SystemMonitorWatcher:
    """
    Monitor em segundo plano com intervalo configurável e cooldown por alerta.

    O callback recebe uma string. Use um Signal do Qt para encaminhar a mensagem
    até desktop_notify; o callback roda na thread de monitoramento.
    """

    def __init__(
        self,
        on_alert: Callable[[str], None],
        interval: int = DEFAULT_INTERVAL,
        cooldown: int = DEFAULT_ALERT_COOLDOWN,
    ):
        self.on_alert = on_alert
        self.interval = max(5, int(interval))
        self.cooldown = max(30, int(cooldown))
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_alert: dict[str, float] = {}

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="JARVIS-SystemMonitor",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 2.0):
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def _alert(self, key: str, message: str):
        now = time.monotonic()
        previous = self._last_alert.get(key, 0)
        if now - previous < self.cooldown:
            return
        self._last_alert[key] = now
        try:
            self.on_alert(message)
        except Exception:
            # Falha de notificação não pode derrubar o monitor.
            pass

    def check_once(self):
        status = get_system_status()
        cpu = status["cpu"]
        ram = status["ram"]
        gpu = status["gpu"]

        if cpu["usage_percent"] >= CPU_ALERT_PERCENT:
            self._alert(
                "cpu",
                f"Uso elevado de CPU: {cpu['usage_percent']}%.",
            )
        if ram["usage_percent"] >= RAM_ALERT_PERCENT:
            self._alert(
                "ram",
                f"Memória RAM quase cheia: {ram['usage_percent']}% em uso.",
            )
        if cpu["temperature_c"] is not None and cpu["temperature_c"] >= CPU_ALERT_TEMP_C:
            self._alert(
                "cpu_temp",
                f"Temperatura elevada da CPU: {cpu['temperature_c']} °C.",
            )
        if gpu.get("available") and gpu.get("temperature_c") is not None:
            if gpu["temperature_c"] >= GPU_ALERT_TEMP_C:
                self._alert(
                    "gpu_temp",
                    f"Temperatura elevada da GPU: {gpu['temperature_c']} °C.",
                )
        for disk in status["disks"]:
            if disk["usage_percent"] >= DISK_ALERT_PERCENT:
                self._alert(
                    f"disk:{disk['mount']}",
                    f"Pouco espaço em {disk['mount']}: "
                    f"{disk['usage_percent']}% ocupado.",
                )

    def _run(self):
        while not self._stop_event.is_set():
            try:
                self.check_once()
            except Exception:
                # Uma falha pontual de leitura não encerra o monitor.
                pass
            self._stop_event.wait(self.interval)


if __name__ == "__main__":
    print(_format_status(get_system_status()))
    print()
    print(_format_processes(get_top_processes()))
