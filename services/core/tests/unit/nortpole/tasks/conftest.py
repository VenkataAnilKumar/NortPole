"""These tests run without a database, where spend limits are kept. The limits have their own tests in
`tests/nortpole_integration/test_model_use.py`."""

from collections.abc import Generator
from unittest.mock import patch

import pytest

from nortpole.work import model_use


@pytest.fixture(autouse=True)
def _no_spend_limits() -> Generator[None, None, None]:
    with patch.object(model_use, "check_token_rate_limits"), patch.object(model_use, "check_model_spend_limits"):
        yield
