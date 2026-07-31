"""Descoberta automática do Immich no mesmo ambiente.

Ordem das tentativas, da mais confiável para a menos:

1. Socket do Docker (se montado): acha o container do Immich e usa tanto o IP
   dele na rede quanto a porta publicada no host.
2. Nomes de host usuais das stacks do Immich (mesma rede docker).
3. Gateway do host (funciona mesmo em redes docker separadas, desde que o
   Immich publique a porta).

Cada candidato é validado com GET /api/server/ping — sem precisar de chave.
"""
from __future__ import annotations

import http.client
import json
import logging
import os
import re
import socket
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from typing import Dict, List, Optional
from urllib.parse import urlsplit, urlunsplit

import requests

log = logging.getLogger(__name__)

DOCKER_SOCKET = "/var/run/docker.sock"
IMMICH_PORTS = (2283, 3001, 8080)
PROBE_TIMEOUT = 2.5

# Nomes de container/serviço usados pelas instalações mais comuns do Immich.
KNOWN_HOSTNAMES = (
    "immich-server",
    "immich_server",
    "immich",
    "immich-immich-server-1",
    "immich_immich-server_1",
    "immich-proxy",
    "immich_proxy",
)


@dataclass
class Candidate:
    url: str
    source: str  # docker | hostname | gateway | manual
    container: str = ""

    def to_dict(self) -> Dict:
        return asdict(self)


@dataclass
class Discovery:
    url: str
    source: str
    container: str = ""
    version: str = ""

    def to_dict(self) -> Dict:
        return asdict(self)


# --------------------------------------------------------------- socket docker
def _docker_get(path: str, timeout: float = 3.0) -> Optional[list]:
    """GET no socket UNIX do Docker sem depender do SDK."""
    if not os.path.exists(DOCKER_SOCKET):
        return None
    try:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        sock.connect(DOCKER_SOCKET)
        conn = http.client.HTTPConnection("localhost", timeout=timeout)
        conn.sock = sock
        conn.request("GET", path, headers={"Host": "docker"})
        resp = conn.getresponse()
        body = resp.read()
        conn.close()
        if resp.status != 200:
            log.debug("Docker respondeu %s em %s", resp.status, path)
            return None
        return json.loads(body)
    except (OSError, ValueError) as exc:
        log.debug("Socket do Docker indisponível: %s", exc)
        return None


def _looks_like_immich(container: Dict) -> bool:
    image = (container.get("Image") or "").lower()
    names = " ".join(container.get("Names") or []).lower()
    if "immich" not in image and "immich" not in names:
        return False
    # Descarta os componentes que não expõem a API.
    for skip in ("redis", "postgres", "database", "machine-learning", "valkey", "typesense"):
        if skip in image or skip in names:
            return False
    return True


def candidates_from_docker() -> List[Candidate]:
    containers = _docker_get("/v1.41/containers/json")
    if not containers:
        return []

    found: List[Candidate] = []
    gateway = host_gateway()
    for container in containers:
        if not _looks_like_immich(container):
            continue
        name = (container.get("Names") or ["?"])[0].lstrip("/")

        # Porta publicada no host: atravessa redes docker distintas.
        for port in container.get("Ports") or []:
            public = port.get("PublicPort")
            if public and gateway:
                found.append(
                    Candidate(f"http://{gateway}:{public}", "docker", name)
                )

        # IP direto do container: só funciona se compartilharmos a rede.
        networks = ((container.get("NetworkSettings") or {}).get("Networks") or {}).values()
        for net in networks:
            ip = net.get("IPAddress")
            if not ip:
                continue
            for port in IMMICH_PORTS:
                found.append(Candidate(f"http://{ip}:{port}", "docker", name))

        # Pelo nome, caso estejamos na mesma rede.
        for port in IMMICH_PORTS:
            found.append(Candidate(f"http://{name}:{port}", "docker", name))

    return found


# ------------------------------------------------------------------- gateway
def host_gateway() -> Optional[str]:
    """IP do host visto de dentro do container (normalmente 172.17.0.1)."""
    try:
        with open("/proc/net/route", "r", encoding="utf-8") as fh:
            for line in fh.readlines()[1:]:
                fields = line.split()
                if len(fields) > 2 and fields[1] == "00000000":  # rota padrão
                    raw = int(fields[2], 16)
                    return ".".join(str((raw >> (8 * i)) & 0xFF) for i in range(4))
    except OSError:
        pass
    try:
        return socket.gethostbyname("host.docker.internal")
    except OSError:
        return None


def candidates_from_network() -> List[Candidate]:
    found = [
        Candidate(f"http://{host}:{port}", "hostname")
        for host in KNOWN_HOSTNAMES
        for port in IMMICH_PORTS
    ]
    gateway = host_gateway()
    if gateway:
        found.extend(Candidate(f"http://{gateway}:{port}", "gateway") for port in IMMICH_PORTS)
    found.extend(Candidate(f"http://host.docker.internal:{port}", "gateway") for port in IMMICH_PORTS)
    return found


# --------------------------------------------------------------------- probe
def probe(url: str, timeout: float = PROBE_TIMEOUT) -> bool:
    """Confirma que existe um Immich atendendo nessa URL."""
    for path in ("/api/server/ping", "/api/server-info/ping"):
        try:
            resp = requests.get(f"{url.rstrip('/')}{path}", timeout=timeout)
        except requests.RequestException:
            continue
        if resp.status_code == 200 and "pong" in resp.text.lower():
            return True
    return False


def server_version(url: str, timeout: float = PROBE_TIMEOUT) -> str:
    for path in ("/api/server/version", "/api/server-info/version"):
        try:
            resp = requests.get(f"{url.rstrip('/')}{path}", timeout=timeout)
            if resp.status_code == 200:
                data = resp.json()
                return f"{data.get('major')}.{data.get('minor')}.{data.get('patch')}"
        except (requests.RequestException, ValueError):
            continue
    return ""


def discover(extra_urls: Optional[List[str]] = None) -> Optional[Discovery]:
    """Devolve o primeiro Immich que responder, ou None."""
    candidates: List[Candidate] = []
    for url in extra_urls or []:
        if url:
            candidates.append(Candidate(url.rstrip("/"), "manual"))
    candidates.extend(candidates_from_docker())
    candidates.extend(candidates_from_network())

    # Remove duplicados preservando a ordem de prioridade.
    unique: List[Candidate] = []
    seen = set()
    for cand in candidates:
        if cand.url in seen:
            continue
        seen.add(cand.url)
        unique.append(cand)

    if not unique:
        return None

    log.info("Procurando o Immich em %d endereço(s) possíveis...", len(unique))
    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(lambda c: (c, probe(c.url)), unique))

    for cand, ok in results:
        if ok:
            log.info("Immich encontrado em %s (via %s)", cand.url, cand.source)
            return Discovery(
                url=cand.url,
                source=cand.source,
                container=cand.container,
                version=server_version(cand.url),
            )

    log.warning("Nenhum Immich encontrado no ambiente.")
    return None


def docker_socket_available() -> bool:
    return os.path.exists(DOCKER_SOCKET) and _docker_get("/v1.41/version") is not None


def normalize_url(raw: str) -> str:
    """Aceita '192.168.1.10', '192.168.1.10:2283' ou a URL completa."""
    url = (raw or "").strip().rstrip("/")
    if not url:
        return ""
    if not re.match(r"^https?://", url, re.IGNORECASE):
        url = f"http://{url}"
    parts = urlsplit(url)
    netloc = parts.netloc
    if ":" not in netloc and parts.scheme == "http":
        netloc = f"{netloc}:2283"
    return urlunsplit((parts.scheme.lower(), netloc, parts.path.rstrip("/"), "", ""))
