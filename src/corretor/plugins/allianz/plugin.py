from __future__ import annotations

from corretor.domain.entities import AdapterManifest, PluginContext
from corretor.domain.ports import InsurerAdapter

from .adapter import AllianzAdapter


def create_adapter(manifest: AdapterManifest, context: PluginContext) -> InsurerAdapter:
    return AllianzAdapter(manifest, context)
