"""Download de catálogos publicados em sites, Google Drive ou links enviados por e-mail."""
from __future__ import annotations

import re
from urllib.parse import unquote, urlparse

import httpx

from .discovery import DRIVE_RE, UA

LIMITE_BYTES = 40 * 1024 * 1024
ASSINATURAS = {b"%PDF": ".pdf", b"PK\x03\x04": ".xlsx"}


def _url_direta(url: str) -> str:
    m = DRIVE_RE.search(url)
    return f"https://drive.google.com/uc?export=download&id={m.group(1)}" if m else url


def _nome(resp: httpx.Response, url: str, ext: str) -> str:
    cd = resp.headers.get("content-disposition", "")
    m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", cd, re.I)
    nome = unquote(m.group(1)) if m else unquote(urlparse(url).path.rsplit("/", 1)[-1]) or "catalogo"
    nome = nome.strip() or "catalogo"
    return nome if nome.lower().endswith((".pdf", ".xlsx", ".xlsm", ".csv")) else f"{nome.rsplit('.', 1)[0]}{ext}"


def baixar(url: str, timeout: float = 60) -> tuple[str, bytes] | None:
    """Baixa o arquivo se for PDF, planilha ou CSV de tamanho razoável; senão None."""
    alvo = _url_direta(url)
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True, headers={"User-Agent": UA}) as http:
            with http.stream("GET", alvo) as r:
                if r.status_code != 200:
                    return None
                if int(r.headers.get("content-length") or 0) > LIMITE_BYTES:
                    return None
                dados = bytearray()
                for parte in r.iter_bytes():
                    dados.extend(parte)
                    if len(dados) > LIMITE_BYTES:
                        return None
                tipo = r.headers.get("content-type", "").lower()
                ext = next((e for sig, e in ASSINATURAS.items() if dados.startswith(sig)), None)
                if not ext and ("csv" in tipo or alvo.lower().split("?")[0].endswith(".csv")) and b"<html" not in dados[:500].lower():
                    ext = ".csv"
                if not ext or len(dados) < 2000:
                    return None  # página HTML (login, aviso do Drive) ou arquivo vazio
                return _nome(r, alvo if "drive.google" not in alvo else url, ext), bytes(dados)
    except httpx.HTTPError:
        return None
