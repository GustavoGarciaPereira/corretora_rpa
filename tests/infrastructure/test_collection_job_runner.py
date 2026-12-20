from __future__ import annotations

import threading

from corretor.application.dto import CollectionOutcome
from corretor.domain.enums import CollectionJobStatus, RunStatus
from corretor.infrastructure.jobs import CollectionJobRunner


class FakeHost:
    def __init__(
        self,
        insurers: list[tuple[str, str]],
        outcomes: dict[str, RunStatus] | None = None,
    ) -> None:
        self.insurers = insurers
        self.outcomes = outcomes or {}
        self.calls: list[tuple] = []
        self.origins: list[str] = []

    def collectable_insurers(self, *, include_discovery: bool = False) -> list[tuple[str, str]]:
        self.calls.append(("collectable", include_discovery))
        return list(self.insurers)

    def collect(
        self,
        slug: str,
        *,
        auto_renew: bool = True,
        wait_for_renewal: bool = True,
        origin: str = "web",
    ):
        self.origins.append(origin)
        self.calls.append((slug, auto_renew, wait_for_renewal))
        status = self.outcomes.get(slug, RunStatus.SUCCESS)
        return CollectionOutcome(
            insurer_slug=slug,
            insurer_name=slug.title(),
            status=status,
            error="falha de teste" if status is not RunStatus.SUCCESS else "",
        )


def test_runner_coleta_tudo_e_termina_com_sucesso() -> None:
    host = FakeHost([("alfa", "Alfa"), ("beta", "Beta")])
    runner = CollectionJobRunner(host)
    try:
        job = runner.submit_all(include_discovery=True)
        finished = runner.wait(job.id, timeout=5)

        assert finished is not None
        assert finished.status is CollectionJobStatus.SUCCESS
        assert finished.total == 2
        assert finished.completed == 2
        assert [outcome.insurer_slug for outcome in finished.outcomes] == ["alfa", "beta"]
        assert ("collectable", True) in host.calls
        assert ("alfa", True, True) in host.calls
        assert ("beta", True, True) in host.calls
    finally:
        runner.shutdown()


def test_runner_marca_parcial_quando_uma_falha() -> None:
    host = FakeHost(
        [("alfa", "Alfa"), ("beta", "Beta")],
        outcomes={"beta": RunStatus.FAILED},
    )
    runner = CollectionJobRunner(host)
    try:
        job = runner.submit_all(include_discovery=True)
        finished = runner.wait(job.id, timeout=5)

        assert finished is not None
        assert finished.status is CollectionJobStatus.PARTIAL
        assert finished.has_failures is True
    finally:
        runner.shutdown()


def test_runner_marca_reconexao_pendente() -> None:
    host = FakeHost(
        [("alfa", "Alfa")],
        outcomes={"alfa": RunStatus.NEEDS_ATTENTION},
    )
    runner = CollectionJobRunner(host)
    try:
        job = runner.submit_all(include_discovery=True)
        finished = runner.wait(job.id, timeout=5)

        assert finished is not None
        assert finished.status is CollectionJobStatus.NEEDS_ATTENTION
        assert finished.summary == "A atualização precisa de reconexão."
    finally:
        runner.shutdown()


def test_runner_sem_seguradoras_falha_com_mensagem_amigavel() -> None:
    host = FakeHost([])
    runner = CollectionJobRunner(host)
    try:
        job = runner.submit_all(include_discovery=True)
        finished = runner.wait(job.id, timeout=5)

        assert finished is not None
        assert finished.status is CollectionJobStatus.FAILED
        assert "nenhuma seguradora" in finished.error
    finally:
        runner.shutdown()


def test_runner_nao_cria_job_duplicado_enquanto_roda() -> None:
    started = threading.Event()
    release = threading.Event()

    class BlockingHost(FakeHost):
        def collect(
            self,
            slug: str,
            *,
            auto_renew: bool = True,
            wait_for_renewal: bool = True,
            origin: str = "web",
        ):
            started.set()
            release.wait(timeout=5)
            return super().collect(
                slug,
                auto_renew=auto_renew,
                wait_for_renewal=wait_for_renewal,
            )

    host = BlockingHost([("alfa", "Alfa")])
    runner = CollectionJobRunner(host)
    try:
        first = runner.submit_all(include_discovery=True)
        assert started.wait(timeout=5)
        second = runner.submit_all(include_discovery=True)

        assert second.id == first.id

        release.set()
        finished = runner.wait(first.id, timeout=5)
        assert finished is not None
        assert finished.status is CollectionJobStatus.SUCCESS
    finally:
        release.set()
        runner.shutdown()


def test_runner_enfileira_pedido_diferente_em_vez_de_descartar() -> None:
    started = threading.Event()
    release = threading.Event()

    class BlockingHost(FakeHost):
        def collect(
            self,
            slug: str,
            *,
            auto_renew: bool = True,
            wait_for_renewal: bool = True,
            origin: str = "web",
        ):
            if slug == "alfa":
                started.set()
                release.wait(timeout=5)
            return super().collect(
                slug,
                auto_renew=auto_renew,
                wait_for_renewal=wait_for_renewal,
            )

    host = BlockingHost([("alfa", "Alfa"), ("beta", "Beta")])
    runner = CollectionJobRunner(host)
    try:
        first = runner.submit_one("alfa", name="Alfa")
        assert started.wait(timeout=5)
        second = runner.submit_one("beta", name="Beta")

        assert second.id != first.id
        assert second.status is CollectionJobStatus.QUEUED
        assert runner.queued_count() == 1

        release.set()
        assert runner.wait(first.id, timeout=5) is not None
        finished = runner.wait(second.id, timeout=5)
        assert finished is not None
        assert finished.status is CollectionJobStatus.SUCCESS
        assert [outcome.insurer_slug for outcome in finished.outcomes] == ["beta"]
        assert [call[0] for call in host.calls if call[0] in {"alfa", "beta"}] == [
            "alfa",
            "beta",
        ]
    finally:
        release.set()
        runner.shutdown()


def test_runner_timeout_marca_falha_e_aborta_coleta() -> None:
    started = threading.Event()
    release = threading.Event()
    aborted: list[str] = []

    class StuckHost(FakeHost):
        def collect(
            self,
            slug: str,
            *,
            auto_renew: bool = True,
            wait_for_renewal: bool = True,
            origin: str = "web",
        ):
            started.set()
            release.wait(timeout=5)
            return super().collect(
                slug,
                auto_renew=auto_renew,
                wait_for_renewal=wait_for_renewal,
            )

        def abort_collection(self, slug: str) -> None:
            aborted.append(slug)

    host = StuckHost([("alfa", "Alfa")])
    runner = CollectionJobRunner(host, timeout_s=0.1)
    try:
        job = runner.submit_one("alfa", name="Alfa")
        assert started.wait(timeout=5)
        finished = runner.wait(job.id, timeout=5)

        assert finished is not None
        assert finished.status is CollectionJobStatus.FAILED
        assert "tempo limite" in finished.error
        assert finished.outcomes[0].status is RunStatus.FAILED
        assert "tempo limite" in finished.outcomes[0].error
        assert aborted == ["alfa"]
    finally:
        release.set()
        runner.shutdown()


def test_runner_shutdown_falha_jobs_na_fila() -> None:
    started = threading.Event()
    release = threading.Event()

    class BlockingHost(FakeHost):
        def collect(
            self,
            slug: str,
            *,
            auto_renew: bool = True,
            wait_for_renewal: bool = True,
            origin: str = "web",
        ):
            started.set()
            release.wait(timeout=5)
            return super().collect(
                slug,
                auto_renew=auto_renew,
                wait_for_renewal=wait_for_renewal,
            )

    host = BlockingHost([("alfa", "Alfa"), ("beta", "Beta")])
    runner = CollectionJobRunner(host)
    try:
        first = runner.submit_one("alfa", name="Alfa")
        assert started.wait(timeout=5)
        queued = runner.submit_one("beta", name="Beta")
        runner.shutdown()

        pending = runner.get(queued.id)
        assert pending is not None
        assert pending.status is CollectionJobStatus.FAILED
        assert "desligamento" in pending.error
        assert first.id != queued.id
    finally:
        release.set()


def test_runner_submit_one_coleta_apenas_um() -> None:
    host = FakeHost([("alfa", "Alfa"), ("beta", "Beta")])
    runner = CollectionJobRunner(host)
    try:
        job = runner.submit_one("beta", name="Beta")
        finished = runner.wait(job.id, timeout=5)

        assert finished is not None
        assert finished.status is CollectionJobStatus.SUCCESS
        assert [outcome.insurer_slug for outcome in finished.outcomes] == ["beta"]
        assert ("beta", True, True) in host.calls
        assert ("alfa", True, True) not in host.calls
    finally:
        runner.shutdown()


def test_runner_respeita_auto_renew_false() -> None:
    host = FakeHost([("alfa", "Alfa")])
    runner = CollectionJobRunner(host)
    try:
        job = runner.submit_one("alfa", name="Alfa", auto_renew=False)
        finished = runner.wait(job.id, timeout=5)

        assert finished is not None
        assert finished.status is CollectionJobStatus.SUCCESS
        assert ("alfa", False, True) in host.calls
    finally:
        runner.shutdown()


def test_runner_descarta_jobs_antigos_e_preserva_os_recentes(monkeypatch) -> None:
    host = FakeHost([("alfa", "Alfa")])
    runner = CollectionJobRunner(host)
    monkeypatch.setattr(runner, "MAX_RETAINED_JOBS", 3)
    try:
        ids = []
        for _ in range(6):
            job = runner.submit_one("alfa", name="Alfa")
            finished = runner.wait(job.id, timeout=5)
            assert finished is not None
            ids.append(job.id)

        kept = [job_id for job_id in ids if runner.get(job_id) is not None]
        assert ids[-1] in kept
        assert len(kept) <= 3
        assert ids[0] not in kept
    finally:
        runner.shutdown()


def test_runner_converte_excecao_em_resultado_falho() -> None:
    class BrokenHost(FakeHost):
        def collect(
            self,
            slug: str,
            *,
            auto_renew: bool = True,
            wait_for_renewal: bool = True,
            origin: str = "web",
        ):
            raise RuntimeError("portal caiu")

    host = BrokenHost([("alfa", "Alfa")])
    runner = CollectionJobRunner(host)
    try:
        job = runner.submit_all(include_discovery=True)
        finished = runner.wait(job.id, timeout=5)

        assert finished is not None
        assert finished.status is CollectionJobStatus.FAILED
        assert finished.outcomes[0].status is RunStatus.FAILED
        assert "portal caiu" in finished.outcomes[0].error
    finally:
        runner.shutdown()
