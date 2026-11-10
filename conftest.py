# conftest.py (Repository Root)
# Ensures all test runs, including those executed from releases/ or other subdirectories,
# inherit the global test isolation harness and cannot touch production resources.

import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
TESTS_DIR = os.path.join(PROJECT_ROOT, "tests")

if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

# Import full test isolation harness from tests/conftest.py
from tests.conftest import *
