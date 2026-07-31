"""Título e descrição do vídeo a partir dos metadados do Immich.

Título = nome do arquivo (sem extensão, por padrão).
Descrição = tudo que o Immich souber sobre o vídeo, em blocos que podem ser
ligados ou desligados na interface.
"""
from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Optional

MESES = [
    "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
]

# Ordem em que os blocos aparecem na descrição.
BLOCKS = (
    "description",
    "datetime",
    "location",
    "people",
    "albums",
    "tags",
    "camera",
    "technical",
    "file",
)

DEFAULT_BLOCKS = {
    "description": True,
    "datetime": True,
    "location": True,
    "people": True,
    "albums": True,
    "tags": True,
    "camera": True,
    "technical": False,
    "file": True,
}

LABELS = {
    "description": "Descrição do Immich",
    "datetime": "Data e hora",
    "location": "Local",
    "people": "Pessoas reconhecidas",
    "albums": "Álbuns",
    "tags": "Tags",
    "camera": "Câmera",
    "technical": "Resolução e codec",
    "file": "Arquivo original",
}


def asset_datetime(asset: Dict) -> Optional[datetime]:
    raw = (
        asset.get("localDateTime")
        or (asset.get("exifInfo") or {}).get("dateTimeOriginal")
        or asset.get("fileCreatedAt")
    )
    if not raw:
        return None
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None


def format_datetime(dt: datetime) -> str:
    return f"{dt.day} de {MESES[dt.month - 1]} de {dt.year}, às {dt:%H:%M}"


def format_duration(raw: Optional[str]) -> str:
    if not raw:
        return ""
    parts = raw.split(":")
    try:
        values = [float(p) for p in parts]
    except ValueError:
        return ""
    total = 0.0
    for value in values:
        total = total * 60 + value
    total = int(total)
    horas, resto = divmod(total, 3600)
    minutos, segundos = divmod(resto, 60)
    if horas:
        return f"{horas}h{minutos:02d}min{segundos:02d}s"
    if minutos:
        return f"{minutos}min{segundos:02d}s"
    return f"{segundos}s"


def format_size(num_bytes: Optional[int]) -> str:
    if not num_bytes:
        return ""
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit in ("B", "KB") else f"{size:.1f} {unit}"
        size /= 1024
    return ""


def build_title(asset: Dict, keep_extension: bool = False) -> str:
    filename = asset.get("originalFileName") or asset.get("id", "video")
    if not keep_extension and "." in filename:
        filename = filename.rsplit(".", 1)[0]
    title = filename.strip() or "Vídeo"
    # O YouTube corta em 100 caracteres e rejeita < e >.
    return title.replace("<", "").replace(">", "")[:100]


def people_names(asset: Dict) -> List[str]:
    names = []
    for person in asset.get("people") or []:
        name = (person.get("name") or "").strip()
        if name:
            names.append(name)
    return sorted(dict.fromkeys(names))


def tag_names(asset: Dict) -> List[str]:
    names = []
    for tag in asset.get("tags") or []:
        if isinstance(tag, dict):
            name = (tag.get("value") or tag.get("name") or "").strip()
        else:
            name = str(tag).strip()
        if name:
            names.append(name)
    return sorted(dict.fromkeys(names))


def location_line(exif: Dict) -> str:
    partes = [exif.get("city"), exif.get("state"), exif.get("country")]
    texto = ", ".join([p for p in partes if p])
    if not texto and exif.get("latitude") and exif.get("longitude"):
        return f"{exif['latitude']:.5f}, {exif['longitude']:.5f}"
    return texto


def build_blocks(asset: Dict, albums: Optional[List[Dict]] = None) -> Dict[str, str]:
    """Monta cada bloco da descrição. Blocos sem dado saem como string vazia."""
    exif = asset.get("exifInfo") or {}
    dt = asset_datetime(asset)
    blocks: Dict[str, str] = {}

    blocks["description"] = (exif.get("description") or asset.get("description") or "").strip()

    blocks["datetime"] = f"📅 {format_datetime(dt)}" if dt else ""

    local = location_line(exif)
    blocks["location"] = f"📍 {local}" if local else ""

    nomes = people_names(asset)
    blocks["people"] = f"👥 {', '.join(nomes)}" if nomes else ""

    nomes_albuns = [a.get("albumName", "").strip() for a in (albums or [])]
    nomes_albuns = [n for n in nomes_albuns if n]
    blocks["albums"] = f"📁 {', '.join(nomes_albuns)}" if nomes_albuns else ""

    tags = tag_names(asset)
    blocks["tags"] = f"🏷️ {', '.join(tags)}" if tags else ""

    camera = " ".join(filter(None, [exif.get("make"), exif.get("model")])).strip()
    blocks["camera"] = f"🎥 {camera}" if camera else ""

    tecnico = []
    if exif.get("exifImageWidth") and exif.get("exifImageHeight"):
        tecnico.append(f"{exif['exifImageWidth']}x{exif['exifImageHeight']}")
    duracao = format_duration(asset.get("duration"))
    if duracao:
        tecnico.append(duracao)
    if exif.get("fps"):
        tecnico.append(f"{round(float(exif['fps']))} fps")
    blocks["technical"] = f"⚙️ {' · '.join(tecnico)}" if tecnico else ""

    arquivo = [asset.get("originalFileName", "")]
    tamanho = format_size(exif.get("fileSizeInByte"))
    if tamanho:
        arquivo.append(tamanho)
    arquivo = [a for a in arquivo if a]
    blocks["file"] = f"📦 {' · '.join(arquivo)}" if arquivo else ""

    return blocks


def build_description(
    asset: Dict,
    albums: Optional[List[Dict]] = None,
    enabled: Optional[Dict[str, bool]] = None,
    footer: str = "",
) -> str:
    """Junta os blocos ligados numa descrição pronta para o YouTube."""
    enabled = {**DEFAULT_BLOCKS, **(enabled or {})}
    blocks = build_blocks(asset, albums)

    # A descrição escrita no Immich fica em cima, separada do resto.
    cabecalho = blocks["description"] if enabled.get("description") else ""

    corpo = [
        blocks[name]
        for name in BLOCKS
        if name != "description" and enabled.get(name) and blocks.get(name)
    ]

    partes = []
    if cabecalho:
        partes.append(cabecalho)
    if corpo:
        partes.append("\n".join(corpo))
    if footer.strip():
        partes.append(footer.strip())

    return "\n\n".join(partes)[:5000]


def preview(asset: Dict, albums: Optional[List[Dict]] = None, enabled=None, footer="") -> Dict:
    """Usado pela interface para mostrar como o vídeo vai aparecer no YouTube."""
    return {
        "title": build_title(asset),
        "description": build_description(asset, albums, enabled, footer),
    }
