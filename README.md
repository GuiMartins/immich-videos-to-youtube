# Immich → YouTube

Container que varre a biblioteca do [Immich](https://immich.app), baixa os vídeos e
envia cada um para o YouTube. Feito para rodar no **ZimaOS** ao lado da stack do Immich.

- Guarda em SQLite o que já foi enviado — nada é duplicado entre execuções.
- Respeita a cota da YouTube Data API (para sozinho antes de tomar erro 403).
- Upload resumível com retry exponencial; o container pode reiniciar à vontade.
- Filtros por álbum, favoritos, data e duração.
- Título e descrição por template, com data, local e câmera do EXIF.

---

## 1. Antes de começar

### Chave de API do Immich
Immich → **Configurações da conta → Chaves de API → Nova chave**. Guarde o valor.

### Credenciais do Google
1. [Google Cloud Console](https://console.cloud.google.com) → crie um projeto.
2. **APIs e Serviços → Biblioteca** → ative a **YouTube Data API v3**.
3. **Tela de permissão OAuth** → tipo **Externo** → preencha o básico → em
   *Usuários de teste* adicione a sua conta do Google (a dona do canal).
4. **Credenciais → Criar credenciais → ID do cliente OAuth** → tipo
   **TVs e dispositivos com entrada limitada**. Anote `client_id` e `client_secret`.

> O tipo "TV" é o que permite autorizar sem navegador no servidor — você digita um
> código no celular. Se preferir criar um cliente do tipo *Desktop app*, use
> `auth --mode manual`.

**Dois limites importantes do YouTube que não dá para contornar por código:**

| Limite | Efeito |
|---|---|
| Cota de 10.000 unidades/dia; cada upload custa 1.600 | ~6 vídeos por dia. Dá para pedir aumento de cota ao Google. |
| Projetos OAuth não verificados | Todo vídeo enviado fica **privado e travado** — só sai de privado depois que o Google verifica o app (formulário de *API Compliance Audit*). |

Ou seja: por padrão os vídeos vão como privados e o serviço envia ~6 por dia.
Uma biblioteca de 600 vídeos leva uns 100 dias. É assim para todo mundo que usa
a API — não é limitação deste projeto.

---

## 2. Instalação no ZimaOS

```bash
git clone https://github.com/GuiMartins/immich-videos-to-youtube.git
cd immich-videos-to-youtube
cp .env.example .env
nano .env        # preencha IMMICH_API_KEY, GOOGLE_CLIENT_ID e GOOGLE_CLIENT_SECRET
```

Pela interface do ZimaOS: **App Store → ⋯ → Install a customized app → Import**
e cole o conteúdo do `docker-compose.yml`.

### Enxergando o Immich

O container precisa alcançar o Immich. Duas opções:

**a) Mesma rede docker** (recomendado) — descubra a rede da stack do Immich e
aponte o compose para ela:

```bash
docker network ls | grep immich
```

```yaml
networks:
  immich2youtube:
    external: true
    name: immich_default        # o nome que apareceu acima
```

Aí `IMMICH_URL=http://immich-server:2283`.

**b) Pelo IP do ZimaOS** — mais simples, sem mexer em rede:
`IMMICH_URL=http://192.168.1.10:2283`.

---

## 3. Autorizar o canal (uma vez só)

```bash
docker compose run --rm immich2youtube auth
```

Aparece um endereço e um código. Abra no celular, entre com a conta do canal e
digite o código. O token fica salvo em `/DATA/AppData/immich2youtube/credentials.json`
e é renovado sozinho daí em diante.

## 4. Conferir o que seria enviado

```bash
docker compose run --rm immich2youtube list
```

Nada é enviado — só lista os vídeos, o estado de cada um e o título que seria usado.

## 5. Subir o serviço

```bash
docker compose up -d
docker compose logs -f
```

Ele roda uma passada, envia o que couber na cota do dia, dorme
`INTERVAL_MINUTES` (padrão: 6 horas) e repete.

```bash
docker compose run --rm immich2youtube status   # quanto já foi, quanto falta, cota do dia
```

---

## Configuração

Tudo por variável de ambiente no `.env` (a lista completa comentada está em
`.env.example`).

### Immich
| Variável | Padrão | O que faz |
|---|---|---|
| `IMMICH_URL` | — | URL do servidor, ex.: `http://immich-server:2283` |
| `IMMICH_API_KEY` | — | Chave de API do Immich |

### Quais vídeos
| Variável | Padrão | O que faz |
|---|---|---|
| `IMMICH_ALBUM_NAMES` | vazio | Só os vídeos desses álbuns (separados por vírgula) |
| `IMMICH_ALBUM_IDS` | vazio | Idem, por UUID |
| `ONLY_FAVORITES` | `false` | Só favoritos |
| `INCLUDE_ARCHIVED` | `false` | Inclui arquivados |
| `TAKEN_AFTER` / `TAKEN_BEFORE` | vazio | Recorte por data (`AAAA-MM-DD`) |
| `MIN_DURATION_SECONDS` | `0` | Ignora clipes curtinhos |
| `MAX_FILE_SIZE_GB` | `100` | Ignora arquivos gigantes |
| `OLDEST_FIRST` | `true` | Começa pelos mais antigos |

### YouTube
| Variável | Padrão | O que faz |
|---|---|---|
| `YOUTUBE_PRIVACY_STATUS` | `private` | `private`, `unlisted` ou `public` |
| `YOUTUBE_CATEGORY_ID` | `22` | 22 = People & Blogs |
| `YOUTUBE_PLAYLIST_ID` | vazio | Adiciona cada vídeo a uma playlist |
| `YOUTUBE_TAGS` | vazio | Tags fixas, separadas por vírgula |
| `YOUTUBE_TITLE_TEMPLATE` | `{basename} ({date})` | Template do título |
| `YOUTUBE_DESCRIPTION_TEMPLATE` | ver `.env.example` | Template da descrição (`\n` vira quebra de linha) |
| `YOUTUBE_MADE_FOR_KIDS` | `false` | Marca como conteúdo infantil |

Placeholders disponíveis nos templates: `{filename}` `{basename}` `{date}`
`{date_iso}` `{time}` `{datetime}` `{year}` `{month}` `{description}` `{city}`
`{state}` `{country}` `{camera}` `{duration}` `{id}`. Placeholder sem valor vira
string vazia — não quebra o envio.

### Ritmo
| Variável | Padrão | O que faz |
|---|---|---|
| `YOUTUBE_DAILY_QUOTA` | `10000` | Orçamento diário de unidades; aumente se o Google aprovar mais cota |
| `MAX_UPLOADS_PER_RUN` | `0` (sem limite extra) | Teto por execução |
| `INTERVAL_MINUTES` | `360` | Espera entre as passadas |
| `RUN_ONCE` | `false` | Roda uma vez e sai (bom para cron) |
| `DRY_RUN` | `false` | Simula tudo sem enviar nada |
| `MAX_ATTEMPTS` | `3` | Tentativas por vídeo antes de desistir |

---

## Como funciona

```
Immich  ──/api/search/metadata──►  lista de vídeos
                                        │  ignora o que já está no SQLite
                                        ▼
        ──/api/assets/{id}/original──►  baixa em /data/tmp
                                        ▼
                    videos.insert  ──►  YouTube (upload resumível)
                                        ▼
                                   grava id do vídeo + cota gasta
                                   apaga o temporário
```

O arquivo temporário é apagado logo depois do envio, então o disco só precisa
comportar um vídeo por vez (o serviço confere o espaço livre antes de baixar).

## Perguntas frequentes

**Reenviei sem querer, como reiniciar o estado?**
Apague `/DATA/AppData/immich2youtube/state.db`. Na próxima passada tudo volta a
ser considerado pendente.

**Um vídeo falhou. E agora?**
Ele é tentado `MAX_ATTEMPTS` vezes e depois marcado como `failed` — o motivo
aparece em `status`. Para tentar de novo, apague a linha:
`sqlite3 state.db "delete from uploads where status='failed'"`.

**Dá para não travar em 6 vídeos/dia?**
Peça aumento de cota no Google Cloud (*YouTube Data API → Quotas → solicitar
aumento*). Aprovado o aumento, ajuste `YOUTUBE_DAILY_QUOTA`.

**Os vídeos ficam privados mesmo com `public`.**
É o bloqueio de app não verificado descrito lá em cima. Vale para uploads via
API de qualquer projeto sem auditoria do Google.

## Licença

MIT
