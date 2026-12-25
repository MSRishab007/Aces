"""Runs before any test."""

import os

# Tests must never touch the real database, so replace its address before the app loads.
# Nothing listens on port 1, so any test that tries to connect fails straight away.
os.environ["DATABASE_URL"] = "postgresql://test:secret-password@127.0.0.1:1/test"
