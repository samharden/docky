"""Hosted entry point. For local SQLite use studio.api:app instead."""

import os

os.environ["DOCKY_HOSTED"] = "1"
from studio.api import app  # noqa: F401
