"""Descoberta de fornecedores: busca na web + leitura do site para achar contatos."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

EMAIL_RE = re.compile(r"[\w\.\-+]+@[\w\-]+(?:\.[\w\-]+)+")
WA_LINK_RE = re.compile(r"(?:wa\.me/|api\.whatsapp\.com/send\?phone=|whatsapp\.com/send/\?phone=)\+?(\d{10,13})")
CEL_RE = re.compile(r"\(?\b(\d{2})\)?[\s\.-]?(9\d{4})[\s\.-]?(\d{4})\b")
FIXO_RE = re.compile(r"\(?\b(\d{2})\)?[\s\.-]?([2-5]\d{3})[\s\.-]?(\d{4})\b")
EMAIL_LIXO = ("example.", "sentry", "wixpress", "@2x", ".png", ".jpg", ".webp", "domain.com", "seuemail", "email@")
LINKS_CONTATO = re.compile(r"contato|fale|atendimento|sobre|quem-somos|revend|lojista|atacado|cadastro|cat[aá]logo|tabela", re.I)
# links que parecem catálogo/tabela de preços para baixar direto
ARQ_RE = re.compile(r"\.(pdf|xlsx|xlsm|csv)(\?|#|$)", re.I)
DRIVE_RE = re.compile(r"(?:drive|docs)\.google\.com/(?:file/d/|open\?id=|uc\?(?:export=download&)?id=)([\w-]{20,})")
TEXTO_CAT_RE = re.compile(r"cat[aá]logo|tabela|lista de pre[cç]o|pre[cç]os|lan[cç]amentos|price", re.I)
NAO_CAT_RE = re.compile(r"pol[ií]tica|privacidade|termo|manual|garantia|certificado|contrato|regulamento|nota[-_ ]?fiscal|boleto", re.I)
SINAIS = {
    "atacado": 2, "lojista": 2, "revenda": 1.5, "revendedor": 1.5, "cnpj": 1.5, "distribuidora": 1.5,
    "importadora": 2, "pedido mínimo": 2, "pedido minimo": 2, "catálogo": 1, "catalogo": 1,
    "inmetro": 1, "brinquedo": 1, "pelúcia": 1, "pelucia": 1, "tabela de preços": 1,
}
UA = "Mozilla/5.0 (compatible; garimpo/0.1; +pesquisa de fornecedores)"


@dataclass
class Achado:
    nome: str
    dominio: str
    site: str
    fonte: str
    pontuacao: float = 0
    emails: set[str] = field(default_factory=set)
    whatsapps: set[str] = field(default_factory=set)
    telefones: set[str] = field(default_factory=set)
    catalogos: list[str] = field(default_factory=list)


# --- provedores de busca -----------------------------------------------------
def buscar_web(provider: str, query: str, n: int, serpapi_key: str = "", brave_key: str = "") -> list[dict]:
    with httpx.Client(timeout=25) as http:
        if provider == "serpapi":
            r = http.get("https://serpapi.com/search.json", params={
                "engine": "google", "q": query, "gl": "br", "hl": "pt-br", "num": n, "api_key": serpapi_key,
            })
            r.raise_for_status()
            return [{"titulo": o.get("title", ""), "url": o.get("link", "")} for o in r.json().get("organic_results", [])]
        if provider == "brave":
            r = http.get("https://api.search.brave.com/res/v1/web/search",
                         params={"q": query, "country": "BR", "search_lang": "pt-br", "count": n},
                         headers={"X-Subscription-Token": brave_key, "Accept": "application/json"})
            r.raise_for_status()
            return [{"titulo": o.get("title", ""), "url": o.get("url", "")} for o in r.json().get("web", {}).get("results", [])]
    raise ValueError(f"Provedor de busca desconhecido: {provider}")


def dominio(url: str) -> str:
    host = urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def _normaliza_cel(ddd: str, a: str, b: str) -> str:
    return f"55{ddd}{a}{b}"


def extrair_contatos(html: str, texto: str, achado: Achado) -> None:
    for e in EMAIL_RE.findall(texto) + re.findall(r"mailto:([^\"'?>\s]+)", html):
        e = e.strip(".").lower()
        if not any(x in e for x in EMAIL_LIXO):
            achado.emails.add(e)
    for num in WA_LINK_RE.findall(html):
        achado.whatsapps.add(num if num.startswith("55") else "55" + num)
    for ddd, a, b in CEL_RE.findall(texto):
        achado.whatsapps.add(_normaliza_cel(ddd, a, b))
    for ddd, a, b in FIXO_RE.findall(texto):
        achado.telefones.add(f"({ddd}) {a}-{b}")


def links_catalogo(html: str, base: str) -> list[str]:
    """Links de PDF/planilha (ou Google Drive) que parecem catálogo ou tabela de preços."""
    soup = BeautifulSoup(html, "html.parser")
    achados: list[tuple[int, str]] = []
    for a in soup.find_all("a", href=True):
        href = urljoin(base, a["href"].strip())
        texto = f"{a.get_text(' ', strip=True)} {a.get('title', '')} {href.rsplit('/', 1)[-1]}"
        if NAO_CAT_RE.search(texto):
            continue
        drive = DRIVE_RE.search(href)
        if ARQ_RE.search(href) or drive:
            # prioridade para o que diz "catálogo/tabela"; PDF solto entra depois
            achados.append((0 if TEXTO_CAT_RE.search(texto) else 1, href))
    return [h for _, h in sorted(dict.fromkeys(achados), key=lambda x: x[0])]


def links_no_texto(texto: str) -> list[str]:
    """Links de catálogo dentro de um e-mail ou mensagem."""
    urls = re.findall(r"https?://[^\s<>\"')\]]+", texto or "")
    return list(dict.fromkeys(u.rstrip(".,;") for u in urls if ARQ_RE.search(u) or DRIVE_RE.search(u)))


def ler_site(url: str, fonte: str, max_paginas: int = 6) -> Achado | None:
    dom = dominio(url)
    base = f"{urlparse(url).scheme}://{urlparse(url).netloc}"
    with httpx.Client(timeout=15, follow_redirects=True, headers={"User-Agent": UA}) as http:
        try:
            r = http.get(base)
            r.raise_for_status()
        except httpx.HTTPError:
            return None
        soup = BeautifulSoup(r.text, "html.parser")
        og = soup.find("meta", property="og:site_name")
        titulo = (og.get("content") if og else None) or (soup.title.string if soup.title else dom)
        nome = re.split(r"\s[\|\-–—]\s", (titulo or dom).strip())[0][:80]
        achado = Achado(nome=nome, dominio=dom, site=base, fonte=fonte)
        paginas = [(base, r.text)]
        links = []
        for a in soup.find_all("a", href=True):
            href = urljoin(base, a["href"])
            if dominio(href) == dom and LINKS_CONTATO.search(href + " " + a.get_text(" ")):
                links.append(href.split("#")[0])
        for href in list(dict.fromkeys(links))[: max_paginas - 1]:
            try:
                rr = http.get(href)
                if rr.status_code == 200 and "text/html" in rr.headers.get("content-type", ""):
                    paginas.append((href, rr.text))
            except httpx.HTTPError:
                continue
            time.sleep(0.5)
    texto_total = ""
    for _, html in paginas:
        texto = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
        texto_total += " " + texto.lower()
        extrair_contatos(html, texto, achado)
        for link in links_catalogo(html, base):
            if link not in achado.catalogos:
                achado.catalogos.append(link)
    achado.pontuacao = sum(peso for sinal, peso in SINAIS.items() if sinal in texto_total)
    return achado


def descobrir(consultas: list[str], provider: str, n: int, ignorar: list[str],
              ja_conhecidos: set[str], serpapi_key: str = "", brave_key: str = "",
              log=print) -> list[Achado]:
    vistos = set(ja_conhecidos)
    achados: list[Achado] = []
    for q in consultas:
        log(f"buscando: {q}")
        try:
            resultados = buscar_web(provider, q, n, serpapi_key, brave_key)
        except httpx.HTTPError as exc:
            log(f"  erro na busca: {exc}")
            continue
        for res in resultados:
            dom = dominio(res["url"])
            if not dom or dom in vistos or any(dom.endswith(i) for i in ignorar):
                continue
            vistos.add(dom)
            a = ler_site(res["url"], fonte=q)
            if a:
                log(f"  + {a.nome} ({dom}) pontos={a.pontuacao:.1f} e-mails={len(a.emails)} whats={len(a.whatsapps)}")
                achados.append(a)
    return achados
