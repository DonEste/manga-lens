"""Tests that need a CUDA GPU and the downloaded models.

Under pytest they are collected always and skipped by ``conftest.py`` unless ``--gpu`` is given. Under plain
``unittest`` they only run when ``MANGA_LENS_GPU_TESTS=1``.
"""
import os
import sys


def gpu_tests_enabled(environ=None, modules=None) -> bool:
    environ = os.environ if environ is None else environ
    modules = sys.modules if modules is None else modules
    return environ.get("MANGA_LENS_GPU_TESTS") == "1" or "pytest" in modules


ENABLED = gpu_tests_enabled()
