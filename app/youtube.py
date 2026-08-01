"""Autenticação OAuth (device flow) e upload resumível para o YouTube."""
from __future__ import annotations

import http.client
import json
import logging
import os
import random
import socket
import ssl
import time
from typing import Callable, Dict, List, Optional

import requests
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

log = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube"]
TOKEN_URI = "https://oauth2.googleapis.com/token"
DEVICE_CODE_URI = "https://oauth2.googleapis.com/device/code"
AUTH_URI = "https://accounts.google.com/o/oauth2/auth"

# Custo em unidades de cota da YouTube Data API v3.
COST_VIDEO_INSERT = 1600
COST_PLAYLIST_INSERT = 50

RETRIABLE_STATUS = (500, 502, 503, 504)
RETRIABLE_EXCEPTIONS = (
    socket.error,
    socket.timeout,
    ssl.SSLError,
    http.client.NotConnected,
    http.client.IncompleteRead,
    http.client.ImproperConnectionState,
    http.client.CannotSendRequest,
    http.client.CannotSendHeader,
    http.client.ResponseNotReady,
    http.client.BadStatusLine,
    ConnectionError,
)


class AuthError(RuntimeError):
    pass


class QuotaExceeded(RuntimeError):
    pass


class UploadError(RuntimeError):
    pass


# --------------------------------------------------------------------- OAuth
def _save_credentials(creds: Credentials, path: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(creds.to_json())
    os.chmod(path, 0o600)


def load_credentials(path: str, client_id: str, client_secret: str) -> Credentials:
    if not os.path.exists(path):
        raise AuthError(
            f"Nenhuma credencial em {path}. Rode o comando `auth` uma vez para autorizar o canal."
        )
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    creds = Credentials(
        token=data.get("token"),
        refresh_token=data.get("refresh_token"),
        token_uri=data.get("token_uri", TOKEN_URI),
        client_id=data.get("client_id") or client_id,
        client_secret=data.get("client_secret") or client_secret,
        scopes=data.get("scopes", SCOPES),
    )
    # Sem refresh_token o app só funcionaria por uma hora — trate como não autorizado.
    if not creds.refresh_token:
        raise AuthError(
            "A credencial salva não tem refresh_token. Autorize o canal de novo."
        )
    if not creds.valid:
        try:
            creds.refresh(GoogleRequest())
        except RefreshError as exc:
            raise AuthError(
                f"O Google recusou renovar a autorização ({exc}). Autorize o canal de novo."
            ) from exc
        _save_credentials(creds, path)
    return creds


def start_device_flow(client_id: str) -> Dict:
    """Primeiro passo do fluxo para dispositivos: devolve o código do usuário."""
    resp = requests.post(
        DEVICE_CODE_URI,
        data={"client_id": client_id, "scope": " ".join(SCOPES)},
        timeout=30,
    )
    if resp.status_code != 200:
        detail = resp.text[:300]
        if "invalid_client" in detail:
            detail = (
                "o Google não reconheceu esse Client ID. Confirme que ele foi criado "
                "como 'TVs e dispositivos com entrada limitada'."
            )
        raise AuthError(f"Falha ao iniciar a autorização: {detail}")
    return resp.json()


def poll_device_flow(client_id: str, client_secret: str, device_code: str, path: str) -> Dict:
    """Consulta uma vez se o usuário já autorizou.

    Devolve {"status": "pending"|"slow_down"|"authorized", ...}.
    """
    resp = requests.post(
        TOKEN_URI,
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "device_code": device_code,
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
        },
        timeout=30,
    )
    payload = resp.json()
    if resp.status_code == 200:
        creds = Credentials(
            token=payload["access_token"],
            refresh_token=payload.get("refresh_token"),
            token_uri=TOKEN_URI,
            client_id=client_id,
            client_secret=client_secret,
            scopes=SCOPES,
        )
        _save_credentials(creds, path)
        return {"status": "authorized"}

    error = payload.get("error", "")
    if error == "authorization_pending":
        return {"status": "pending"}
    if error == "slow_down":
        return {"status": "slow_down"}
    if error == "access_denied":
        raise AuthError("Autorização negada na tela do Google.")
    if error == "expired_token":
        raise AuthError("O código expirou. Gere um novo.")
    raise AuthError(f"Erro do Google: {payload.get('error_description') or error or payload}")


def device_flow(client_id: str, client_secret: str, path: str) -> Credentials:
    """Fluxo 'TVs and Limited Input devices' — ideal para o ZimaOS (sem browser)."""
    data = start_device_flow(client_id)
    interval = int(data.get("interval", 5))
    expires_in = int(data.get("expires_in", 1800))

    print("\n" + "=" * 62)
    print("  Abra este endereço em qualquer aparelho com navegador:")
    print(f"    {data['verification_url']}")
    print(f"  E informe o código: {data['user_code']}")
    print("=" * 62 + "\n", flush=True)

    deadline = time.time() + expires_in
    while time.time() < deadline:
        time.sleep(interval)
        result = poll_device_flow(client_id, client_secret, data["device_code"], path)
        if result["status"] == "authorized":
            print(f"Autorizado. Credenciais salvas em {path}")
            return load_credentials(path, client_id, client_secret)
        if result["status"] == "slow_down":
            interval += 5
    raise AuthError("Tempo esgotado esperando a autorização.")


def manual_flow(client_id: str, client_secret: str, path: str, port: int = 8080) -> Credentials:
    """Alternativa para OAuth Client tipo 'Desktop app': copia e cola o código."""
    from urllib.parse import urlencode, urlparse, parse_qs

    redirect_uri = f"http://localhost:{port}"
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",
        "prompt": "consent",
    }
    print("\n" + "=" * 62)
    print("  1) Abra esta URL no seu computador:\n")
    print(f"  {AUTH_URI}?{urlencode(params)}\n")
    print("  2) Autorize. O navegador vai falhar em abrir localhost — tudo bem.")
    print("  3) Cole aqui a URL COMPLETA da barra de endereço depois do redirect.")
    print("=" * 62 + "\n", flush=True)
    raw = input("URL de redirect: ").strip()
    code = raw
    if raw.startswith("http"):
        query = parse_qs(urlparse(raw).query)
        if "code" not in query:
            raise AuthError(f"A URL colada não tem o parâmetro `code`: {raw[:120]}")
        code = query["code"][0]

    resp = requests.post(
        TOKEN_URI,
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        },
        timeout=30,
    )
    if resp.status_code != 200:
        raise AuthError(f"Troca de código falhou ({resp.status_code}): {resp.text[:300]}")
    payload = resp.json()
    creds = Credentials(
        token=payload["access_token"],
        refresh_token=payload.get("refresh_token"),
        token_uri=TOKEN_URI,
        client_id=client_id,
        client_secret=client_secret,
        scopes=SCOPES,
    )
    _save_credentials(creds, path)
    print(f"Autorizado. Credenciais salvas em {path}")
    return creds


# -------------------------------------------------------------------- uploads
class YouTubeUploader:
    def __init__(self, credentials: Credentials, chunk_size_mb: int = 16) -> None:
        self.service = build(
            "youtube", "v3", credentials=credentials, cache_discovery=False
        )
        self.chunk_size = max(1, chunk_size_mb) * 1024 * 1024

    def channel_title(self) -> str:
        resp = self.service.channels().list(part="snippet", mine=True).execute()
        items = resp.get("items", [])
        return items[0]["snippet"]["title"] if items else "(canal desconhecido)"

    def upload(
        self,
        file_path: str,
        *,
        title: str,
        description: str,
        tags: List[str],
        category_id: str,
        privacy_status: str,
        made_for_kids: bool = False,
        default_language: str = "pt-BR",
        recording_date: Optional[str] = None,
        max_retries: int = 8,
        on_progress: Optional[Callable[[float], None]] = None,
    ) -> str:
        body: Dict = {
            "snippet": {
                "title": title[:100],
                "description": description[:5000],
                "tags": tags[:500],
                "categoryId": category_id,
                "defaultLanguage": default_language,
            },
            "status": {
                "privacyStatus": privacy_status,
                "selfDeclaredMadeForKids": made_for_kids,
            },
        }
        parts = "snippet,status"
        if recording_date:
            body["recordingDetails"] = {"recordingDate": recording_date}
            parts += ",recordingDetails"

        media = MediaFileUpload(
            file_path, chunksize=self.chunk_size, resumable=True, mimetype="video/*"
        )
        request = self.service.videos().insert(part=parts, body=body, media_body=media)

        response = None
        attempt = 0
        last_progress = -1
        while response is None:
            try:
                status, response = request.next_chunk()
                if status:
                    if on_progress:
                        on_progress(status.progress())
                    if int(status.progress() * 100) // 10 > last_progress:
                        last_progress = int(status.progress() * 100) // 10
                        log.info("  upload %d%%", int(status.progress() * 100))
                attempt = 0
            except HttpError as exc:
                if _is_quota_error(exc):
                    raise QuotaExceeded(str(exc)) from exc
                if exc.resp.status in RETRIABLE_STATUS:
                    attempt += 1
                    self._backoff(attempt, max_retries, exc)
                    continue
                raise UploadError(f"Erro HTTP {exc.resp.status}: {exc}") from exc
            except RefreshError as exc:
                raise AuthError(
                    f"A autorização do YouTube perdeu a validade no meio do envio ({exc})."
                ) from exc
            except RETRIABLE_EXCEPTIONS as exc:
                attempt += 1
                self._backoff(attempt, max_retries, exc)

        if not response or "id" not in response:
            raise UploadError(f"Resposta inesperada do YouTube: {response}")
        return response["id"]

    def add_to_playlist(self, video_id: str, playlist_id: str) -> None:
        try:
            self.service.playlistItems().insert(
                part="snippet",
                body={
                    "snippet": {
                        "playlistId": playlist_id,
                        "resourceId": {"kind": "youtube#video", "videoId": video_id},
                    }
                },
            ).execute()
        except HttpError as exc:
            if _is_quota_error(exc):
                raise QuotaExceeded(str(exc)) from exc
            log.warning("Não consegui adicionar %s à playlist %s: %s", video_id, playlist_id, exc)

    @staticmethod
    def _backoff(attempt: int, max_retries: int, exc: Exception) -> None:
        if attempt > max_retries:
            raise UploadError(f"Desisti após {max_retries} tentativas: {exc}")
        sleep_for = min(60.0, (2 ** attempt) + random.random())
        log.warning("Falha temporária (%s). Nova tentativa em %.1fs", exc, sleep_for)
        time.sleep(sleep_for)


def _is_quota_error(exc: HttpError) -> bool:
    if exc.resp.status != 403:
        return False
    text = str(exc).lower()
    return "quota" in text or "uploadlimitexceeded" in text or "ratelimit" in text
