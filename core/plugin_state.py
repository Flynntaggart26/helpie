"""Serialize changes to plugin connections with checks at action commit."""
import threading

PLUGIN_STATE_LOCK = threading.RLock()
