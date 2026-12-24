from __future__ import annotations

import ctypes
import json
import math
import os
import platform
import shutil
import socket
import subprocess
from dataclasses import dataclass
from typing import Literal

import psutil

GpuVendor = Literal["nvidia", "amd", "intel", "cpu"]
BackendType = Literal["cuda", "vulkan", "cpu"]


@dataclass
class GpuInfo:
    name: str
    vendor: GpuVendor
    backend: BackendType
    vram_total_mb: int
    vram_free_mb: int


@dataclass
class OffloadPlan:
    ngl: int
    ctx: int
    threads: int


def get_lan_ip(gateway_host: str | None = None) -> str:
    target = (gateway_host or "8.8.8.8", 80)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(0.5)
            s.connect(target)
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    return "127.0.0.1"


def get_idle_seconds() -> int:
    """Return exact seconds since last keyboard/mouse input via Win32 GetLastInputInfo."""
    if platform.system() != "Windows":
        return 0
    try:
        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

        lii = LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
            # GetTickCount matches dwTime's 32-bit unsigned millisecond counter cleanly
            tick = ctypes.windll.kernel32.GetTickCount()
            elapsed_ms = (tick - lii.dwTime) & 0xFFFFFFFF
            return max(0, int(elapsed_ms // 1000))
    except Exception:
        pass
    return 0


def _detect_nvidia_gpu() -> GpuInfo | None:
    if not shutil.which("nvidia-smi"):
        return None
    try:
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,memory.free",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=4,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        best: GpuInfo | None = None
        for line in proc.stdout.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 3:
                name = parts[0]
                tot = int(float(parts[1]))
                free = int(float(parts[2]))
                cand = GpuInfo(name=name, vendor="nvidia", backend="cuda", vram_total_mb=tot, vram_free_mb=free)
                if best is None or cand.vram_total_mb > best.vram_total_mb:
                    best = cand
        return best
    except Exception:
        return None


def _detect_windows_registry_gpu() -> GpuInfo | None:
    """
    Query Windows registry HardwareInformation.qwMemorySize (64-bit QWORD) + Win32_VideoController
    so AMD RX and Intel Arc GPUs with 8GB-24GB VRAM report accurately (avoiding WMI 4GB cap).
    """
    if platform.system() != "Windows":
        return None
    ps_script = r"""
$results = @()
$regPath = 'HKLM:\SYSTEM\ControlSet001\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}'
Get-ChildItem $regPath -ErrorAction SilentlyContinue | Where-Object { $_.PSChildName -match '^\d{4}$' } | ForEach-Object {
    $props = Get-ItemProperty $_.PSPath -ErrorAction SilentlyContinue
    if ($props -and $props.DriverDesc) {
        $mem = 0
        if ($props.'HardwareInformation.qwMemorySize') {
            $mem = [int64]$props.'HardwareInformation.qwMemorySize'
        } elseif ($props.'HardwareInformation.MemorySize') {
            $raw = $props.'HardwareInformation.MemorySize'
            if ($raw -is [byte[]]) {
                if ($raw.Length -ge 8) { $mem = [BitConverter]::ToInt64($raw, 0) }
                elseif ($raw.Length -ge 4) { $mem = [BitConverter]::ToUInt32($raw, 0) }
            } else {
                $mem = [int64]$raw
            }
        }
        $results += [PSCustomObject]@{ Name = [string]$props.DriverDesc; Bytes = $mem }
    }
}
if ($results.Count -eq 0) {
    Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue | ForEach-Object {
        $results += [PSCustomObject]@{ Name = [string]$_.Name; Bytes = [int64]$_.AdapterRAM }
    }
}
$results | ConvertTo-Json -Compress
"""
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=6,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        parsed = json.loads(proc.stdout.strip())
        items = parsed if isinstance(parsed, list) else [parsed]
        best: GpuInfo | None = None
        for item in items:
            name = str(item.get("Name") or "").strip()
            mem_bytes = int(item.get("Bytes") or 0)
            if not name or "microsoft basic" in name.lower() or "virtual" in name.lower():
                continue
            vram_mb = max(0, mem_bytes // (1024 * 1024))
            lname = name.lower()
            if "nvidia" in lname:
                vendor: GpuVendor = "nvidia"
                backend: BackendType = "cuda"
            elif "amd" in lname or "radeon" in lname:
                vendor = "amd"
                backend = "vulkan"
            elif "intel" in lname or "arc" in lname:
                vendor = "intel"
                backend = "vulkan"
            else:
                continue
            # Estimate free VRAM conservatively as 85% of total when vendor API unavailable
            cand = GpuInfo(
                name=name,
                vendor=vendor,
                backend=backend,
                vram_total_mb=vram_mb,
                vram_free_mb=int(vram_mb * 0.85),
            )
            if best is None or cand.vram_total_mb > best.vram_total_mb:
                best = cand
        if best and best.vram_total_mb >= 1024:
            return best
        return None
    except Exception:
        return None


def detect_gpu() -> GpuInfo:
    nv = _detect_nvidia_gpu()
    if nv is not None:
        return nv
    reg = _detect_windows_registry_gpu()
    if reg is not None:
        return reg
    return GpuInfo(name="CPU (No Discrete GPU)", vendor="cpu", backend="cpu", vram_total_mb=0, vram_free_mb=0)


def calculate_offload_plan(
    *,
    vram_total_mb: int,
    vram_free_mb: int,
    ram_free_mb: int,
    backend: BackendType,
    model_size_mb: int = 4500,
    total_layers: int = 36,
    ram_reserve_mb: int = 4096,
) -> OffloadPlan:
    """
    Auto -ngl offloading calculator.
    Reserves 4096 MB RAM for Windows and 768 MB VRAM for desktop compositor.
    """
    phys_cores = psutil.cpu_count(logical=False) or os.cpu_count() or 4
    threads = max(2, phys_cores - 1)

    usable_ram = max(0, ram_free_mb - ram_reserve_mb)
    usable_vram = max(0, (vram_free_mb or vram_total_mb) - 768)

    if backend == "cpu" or usable_vram < 512:
        ngl = 0
    elif usable_vram >= int(model_size_mb * 1.15):
        ngl = 99
    else:
        ratio = usable_vram / max(1.0, float(model_size_mb))
        ngl = max(0, min(total_layers, math.floor(total_layers * ratio)))

    total_usable = usable_ram + usable_vram
    if total_usable >= 18000:
        ctx = 16384
    elif total_usable >= 10000:
        ctx = 8192
    elif total_usable >= 5000:
        ctx = 4096
    else:
        ctx = 2048

    return OffloadPlan(ngl=ngl, ctx=ctx, threads=threads)


def collect_hardware_snapshot(
    *,
    gateway_host: str | None = None,
    cached_gpu: GpuInfo | None = None,
    ram_reserve_mb: int = 4096,
) -> dict[str, object]:
    gpu = cached_gpu or detect_gpu()
    # Refresh NVIDIA free VRAM dynamically if CUDA
    if gpu.vendor == "nvidia":
        fresh_nv = _detect_nvidia_gpu()
        if fresh_nv:
            gpu = fresh_nv

    vm = psutil.virtual_memory()
    ram_total_mb = int(vm.total // (1024 * 1024))
    ram_free_mb = int(vm.available // (1024 * 1024))
    cpu_pct = float(psutil.cpu_percent(interval=0.1))

    try:
        disk = psutil.disk_usage(os.path.abspath(os.sep))
        disk_free_gb = round(disk.free / (1024 ** 3), 2)
    except Exception:
        disk_free_gb = 0.0

    plan = calculate_offload_plan(
        vram_total_mb=gpu.vram_total_mb,
        vram_free_mb=gpu.vram_free_mb,
        ram_free_mb=ram_free_mb,
        backend=gpu.backend,
        ram_reserve_mb=ram_reserve_mb,
    )

    return {
        "hostname": socket.gethostname(),
        "lan_ip": get_lan_ip(gateway_host),
        "gpu_name": gpu.name,
        "gpu_vendor": gpu.vendor,
        "backend": gpu.backend,
        "vram_total_mb": gpu.vram_total_mb,
        "vram_free_mb": gpu.vram_free_mb,
        "ram_total_mb": ram_total_mb,
        "ram_free_mb": ram_free_mb,
        "cpu_percent": round(cpu_pct, 1),
        "disk_free_gb": disk_free_gb,
        "idle_seconds": get_idle_seconds(),
        "recommended_ngl": plan.ngl,
        "recommended_ctx": plan.ctx,
        "recommended_threads": plan.threads,
    }
