import os

import pytest

# Tests never call the real API: force mock mode before the app module is imported.
os.environ["APP_MODE"] = "mock"

from offerte_assistent.catalog import load_catalog  # noqa: E402


@pytest.fixture(scope="session")
def catalog():
    return load_catalog()
