import os

import pytest

if os.getenv("TF_INTEGRATION") != "1":
    pytest.skip("tests d'intégration : lancez `make test-integration` (pile démarrée)", allow_module_level=True)
