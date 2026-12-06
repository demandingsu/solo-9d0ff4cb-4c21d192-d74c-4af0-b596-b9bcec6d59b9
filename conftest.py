"""Pytest configuration: make the project root importable.

The test modules import ``app`` and ``layout`` from the repository root.
``python -m pytest`` already puts the current working directory on ``sys.path``;
this conftest makes the same true for the ``pytest`` console entry point and
for test files added to ``tests/`` by the verification harness.
"""

import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
