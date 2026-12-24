from __future__ import annotations

from pathlib import Path

from corretor.application.dto import PendencyFilters
from corretor.domain.enums import PendencyKind, RunStatus
from corretor.infrastructure.container import Container
from corretor.infrastructure.plugins import (
    PluginRegistry,
    RecipeAdapter,
    inspect_plugin_dir,
    onboarding_report_for,
)

RECIPES_ROOT = Path(__file__).parent / "fixtures" / "recipes"
RECIPE_PLUGIN = RECIPES_ROOT / "recipe_porto"
FIXTURE_HTML = (RECIPE_PLUGIN / "parcelas.html").read_text(encoding="utf-8")


def test_loader_carrega_receita_sem_codigo_do_plugin() -> None:
    assert not (RECIPE_PLUGIN / "plugin.py").exists()
    registry = PluginRegistry([RECIPES_ROOT])

    assert registry.errors == []
    manifest = next(item for item in registry.manifests() if item.slug == "porto-recipe")
    assert manifest.mode == "recipe"
    adapter = registry.get("porto-recipe")
    assert isinstance(adapter, RecipeAdapter)
    adapter._html_loader = lambda: FIXTURE_HTML

    result = adapter.fetch_pending_report()

    assert result.completed_kinds == frozenset({PendencyKind.PARCELA})
    assert [item.policy_number for item in result.items] == ["000111-01/2026", "000222-01/2026"]


def test_receita_invalida_nao_derruba_plataforma(tmp_path: Path) -> None:
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "manifest.yaml").write_text(
        "\n".join(
            [
                "slug: broken-recipe",
                "name: Receita Quebrada",
                "version: 0.1.0",
                "mode: recipe",
                "status: discovery",
                "capabilities:",
                "  - read_only",
            ]
        ),
        encoding="utf-8",
    )
    (broken / "recipe.yaml").write_text("version: 99\n", encoding="utf-8")

    registry = PluginRegistry([RECIPES_ROOT, tmp_path])

    assert {manifest.slug for manifest in registry.manifests()} == {"porto-recipe"}
    assert any("recipe.yaml inválido" in error.error for error in registry.errors)
    assert any("versão" in error.error for error in registry.errors)


def test_plugin_check_aceita_receita_valida_e_bloqueia_invalida(tmp_path: Path) -> None:
    report = onboarding_report_for(RECIPE_PLUGIN)
    assert report.ready

    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "manifest.yaml").write_text(
        "\n".join(
            [
                "slug: broken-recipe",
                "name: Receita Quebrada",
                "version: 0.1.0",
                "mode: recipe",
                "status: discovery",
                "capabilities:",
                "  - read_only",
            ]
        ),
        encoding="utf-8",
    )
    (broken / "recipe.yaml").write_text("version: 99\n", encoding="utf-8")

    facts = inspect_plugin_dir(broken)
    assert facts.recipe_file is True
    assert "recipe.yaml inválido" in facts.recipe_error


def test_coleta_por_receita_persiste_e_e_idempotente(settings, monkeypatch) -> None:
    custom = settings.model_copy(update={"plugin_paths": str(RECIPES_ROOT)})
    container = Container(custom)
    container.init_db()
    monkeypatch.setattr(RecipeAdapter, "_read_html", lambda self: FIXTURE_HTML)
    with container.session() as store:
        store.create_insurer("porto-recipe", "Porto Seguro (Receita)", "porto-recipe")
        service = container.collection_service(store)

        first = service.collect("porto-recipe")

        assert first.status is RunStatus.SUCCESS
        assert first.new_count == 2
        views = store.list_pendencies(PendencyFilters(), container.clock.today())
        assert {view.policy_number for view in views} == {"000111-01/2026", "000222-01/2026"}

        second = service.collect("porto-recipe")

        assert second.status is RunStatus.SUCCESS
        assert second.new_count == 0
        assert second.resolved_count == 0
        assert len(store.list_pendencies(PendencyFilters(), container.clock.today())) == 2
