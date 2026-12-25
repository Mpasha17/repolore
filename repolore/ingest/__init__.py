"""Ingestion of real GitHub repository history (API + local git clone) into SQLite."""
from .sync import SyncStats, sync

__all__ = ["sync", "SyncStats"]
