from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DATA_DIR = Path(os.environ.get("GARIMPO_DATA", "data"))


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass
class Config:
    raw: dict[str, Any]
    path: Path

    def section(self, name: str) -> dict[str, Any]:
        return self.raw.get(name, {})

    @property
    def empresa(self) -> dict[str, Any]:
        return self.section("empresa")

    @property
    def margem(self) -> dict[str, Any]:
        return self.section("margem")

    @property
    def nichos(self) -> dict[str, dict[str, Any]]:
        return self.section("nichos")

    @staticmethod
    def secret(name: str, required: bool = False) -> str:
        value = os.environ.get(name, "")
        if required and not value:
            raise RuntimeError(f"Defina {name} no arquivo .env")
        return value

    @property
    def data_dir(self) -> Path:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        return DATA_DIR


def _env_overrides(raw: dict[str, Any]) -> None:
    """Permite rodar sem config.toml (ex.: GitHub Actions), só com variáveis de ambiente."""
    env = os.environ.get
    sb = raw.setdefault("supabase", {})
    if env("GARIMPO_EMPRESA_ID"):
        sb["empresa_id"] = env("GARIMPO_EMPRESA_ID")
    if env("SUPABASE_URL"):
        sb["url"] = env("SUPABASE_URL")
    em = raw.setdefault("email", {})
    for chave, var in (("usuario", "EMAIL_USUARIO"), ("smtp_host", "EMAIL_SMTP_HOST"), ("imap_host", "EMAIL_IMAP_HOST")):
        if env(var):
            em[chave] = env(var)
    busca = raw.setdefault("busca", {})
    if env("GARIMPO_BUSCA"):
        busca["provider"] = env("GARIMPO_BUSCA")
    elif env("BRAVE_KEY") and not env("SERPAPI_KEY"):
        busca["provider"] = "brave"
    wa = raw.setdefault("whatsapp", {})
    if env("WHATSAPP_PHONE_NUMBER_ID"):
        wa["phone_number_id"], wa["modo"] = env("WHATSAPP_PHONE_NUMBER_ID"), "cloud_api"
    if env("ANTHROPIC_API_KEY"):
        raw.setdefault("llm", {})["habilitado"] = True


def load_config(path: str | Path = "config.toml") -> Config:
    path = Path(path)
    _load_dotenv(path.parent / ".env")
    example = Path(__file__).resolve().parent.parent / "config.example.toml"
    if not path.exists():
        if not os.environ.get("GARIMPO_EMPRESA_ID"):
            raise FileNotFoundError(
                f"{path} não encontrado. Rode `garimpo init` ou copie {example.name}."
            )
        path = example  # modo agendado: tudo vem das variáveis de ambiente
    with path.open("rb") as fh:
        raw = tomllib.load(fh)
    _env_overrides(raw)
    return Config(raw, path)
