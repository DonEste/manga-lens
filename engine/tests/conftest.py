"""pytest configuration: tests under tests/gpu need a GPU and the models, so they are opt-in."""
import pytest


def pytest_addoption(parser):
    parser.addoption("--gpu", action="store_true", default=False, help="run tests that need a GPU and models")


def pytest_collection_modifyitems(config, items):
    for item in items:
        if "gpu" in item.path.parts:
            item.add_marker(pytest.mark.gpu)
    if config.getoption("--gpu"):
        return
    skip = pytest.mark.skip(reason="needs a GPU and models; run with --gpu")
    for item in items:
        if "gpu" in item.keywords:
            item.add_marker(skip)
