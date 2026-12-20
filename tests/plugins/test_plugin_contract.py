from __future__ import annotations

from pathlib import Path

import pytest

import corretor.plugins
from corretor.infrastructure.plugins import (
    default_script_dirs,
    inspect_plugin_dir,
    onboarding_report_for,
)

BUILTIN_ROOT = Path(corretor.plugins.__file__).resolve().parent


def _plugin_dirs() -> list[Path]:
    return sorted(
        path for path in BUILTIN_ROOT.iterdir() if path.is_dir() and not path.name.startswith("_")
    )


@pytest.mark.parametrize("plugin_dir", _plugin_dirs(), ids=lambda path: path.name)
def test_plugin_do_pacote_cumpre_o_contrato_de_onboarding(plugin_dir: Path) -> None:
    facts = inspect_plugin_dir(plugin_dir, scripts_dirs=default_script_dirs())

    assert facts.manifest_error == ""
    assert facts.plugin_module
    assert facts.create_adapter
    assert facts.fetch_pending
    assert facts.read_only
    assert facts.forbidden_imports == ()

    report = onboarding_report_for(plugin_dir, scripts_dirs=default_script_dirs())
    assert report.ready, [check.detail for check in report.blockers]
