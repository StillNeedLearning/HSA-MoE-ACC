"""Keep test inventory outside the operator's running scenario."""
import os
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from operations import ROOT


@contextmanager
def isolated():
    parent = ROOT/'scenarios'
    parent.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix='check-',dir=parent) as temp:
        with patch.dict(os.environ,HSA_SCENARIO=Path(temp).name):
            yield
