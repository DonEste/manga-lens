"""GPU helpers that need torch. Importing this module without torch raises ImportError."""
from __future__ import annotations

import torch


def limit_vram(mib: float, device: int = 0) -> None:
    """Cap this process's CUDA allocations so the models cannot starve the rest of the desktop."""
    if not torch.cuda.is_available():
        return
    total = torch.cuda.get_device_properties(device).total_memory
    torch.cuda.set_per_process_memory_fraction(min(mib * 2**20 / total, 1.0), device)
