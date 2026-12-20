from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SessionConfig:
    state_path: str = ""
    login_url: str = ""
    renewal_script: str = ""
    auto_login_script: str = ""
    worker_markers: tuple[str, ...] = ()
    manual_command: str = ""
    manual_hint: str = ""
    credential_provider: str = "generic"
    credential_two_step: bool = False
    credential_source: str = "keyring"
    credential_env_keys: tuple[str, ...] = ()
    keyring_service: str = "corretor-rpa"
    keyring_username: str = ""
    auto_login_enabled: bool = False
    auto_login_timeout_s: int = 120
    auto_login_manual_fallback_s: int = 0
    auto_login_cooldown_s: int = 300

    def __post_init__(self) -> None:
        if self.worker_markers and not isinstance(self.worker_markers, tuple):
            object.__setattr__(self, "worker_markers", tuple(self.worker_markers))
        if self.credential_env_keys and not isinstance(self.credential_env_keys, tuple):
            object.__setattr__(self, "credential_env_keys", tuple(self.credential_env_keys))
