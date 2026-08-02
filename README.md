<div align="center">

<img src="app/web/assets/icon.svg" width="76" alt="">

# Immich → YouTube

**Envia os vídeos da sua biblioteca [Immich](https://immich.app) para o YouTube, sozinho.**

Acha o Immich rodando na mesma máquina, mostra tudo que vai acontecer e trabalha em segundo plano
respeitando a cota da API. Feito para rodar em NAS caseiro — ZimaOS, CasaOS, Unraid, Synology ou
qualquer lugar com Docker.

[Instalação](#instalação) · [Como funciona](#como-funciona) · [Limites do YouTube](#dois-limites-do-youtube-que-você-precisa-saber) · [Configuração](#configuração) · [Dúvidas](#dúvidas-frequentes)

<img src="docs/img/painel.jpg" width="820" alt="Painel mostrando o envio em andamento, progresso da biblioteca e cota do dia">

</div>

---

## Por que existe

Backup de fotos em casa é problema resolvido pelo Immich. Vídeo de família é diferente: ocupa espaço,
ninguém assiste no celular e compartilhar com a tia exige mandar arquivo de 2 GB pelo WhatsApp.

O YouTube resolve isso de graça — mas subir centenas de vídeos na mão, um por um, com título e
descrição decentes, ninguém faz. Este app faz.

## O que ele faz

- **Acha o Immich sozinho.** Procura pelo Docker, por nomes de host conhecidos e pelo IP do host.
  Sem Immich no ambiente, o app fica parado e diz exatamente por quê.
- **Assistente para o YouTube.** Passo a passo do Google Cloud dentro da tela e autorização por
  código — você digita um código no celular, sem precisar de navegador no servidor.
- **Título e descrição prontos.** Título é o nome do arquivo. A descrição leva tudo que o Immich
  sabe: álbuns, pessoas reconhecidas, local, data, câmera e tags.
- **Nunca envia o mesmo vídeo duas vezes.** O que subiu fica registrado em SQLite.
- **Respeita a cota da API.** Para antes de tomar erro e volta sozinho no dia seguinte.
- **Aguenta desligar no meio.** Upload resumível com retentativa; pode reiniciar o container à vontade.
- **Mostra o que está fazendo.** Velocidade, tempo restante, posição na fila, previsão de término e
  log ao vivo.

## Instalação

### ZimaOS / CasaOS

**App Store → ⋯ → Install a customized app → Import**, e cole o conteúdo do
[`docker-compose.yml`](docker-compose.yml). Ajuste o caminho dos dados se o seu não for o padrão.

### Qualquer Docker

```bash
git clone https://github.com/GuiMartins/immich-videos-to-youtube.git
cd immich-videos-to-youtube
docker compose up -d
```

Abra **`http://IP-DO-SERVIDOR:8099`** e siga o assistente. Não precisa criar `.env` nem editar nada.

Duas variáveis opcionais, se os padrões não servirem:

| Variável | Padrão | Para quê |
|---|---|---|
| `APP_DATA` | `./data` | Onde ficam banco, credenciais e temporários. No ZimaOS costuma ser `/DATA/AppData/immich2youtube`. |
| `WEBUI_PORT` | `8099` | Porta da interface no host. |

O compose monta `/var/run/docker.sock` **em somente leitura** — é assim que o app encontra o
container do Immich. Sem isso ele ainda tenta pelos nomes de host e pelo IP do host, e você sempre
pode digitar o endereço na tela.

## Como funciona

### 1. Ele acha o Immich

<img src="docs/img/assistente-immich.jpg" width="620" alt="Assistente encontrando o Immich na rede">

Você só cola a chave de API (Immich → Configurações da conta → Chaves de API).

### 2. Você libera o YouTube

<img src="docs/img/assistente-youtube.jpg" width="620" alt="Assistente com o passo a passo do Google Cloud">

O Google exige que cada pessoa use a própria credencial. O assistente mostra os passos com links
diretos, e a autorização é por código — nada de navegador no servidor.

> **Publique o projeto no Google.** Na tela de permissão OAuth, em *Público-alvo*, clique em
> **Publicar app**. Projetos que ficam em modo de teste bloqueiam quem não está na lista de
> testadores (*403 access_denied*) e, pior, **derrubam a autorização a cada 7 dias** — o app pararia
> toda semana pedindo para você autorizar de novo. Publicado, o Google mostra um aviso de "app não
> verificado" na hora de autorizar: **Avançado → Acessar**.

### 3. Você escolhe o que vai na descrição

<img src="docs/img/descricao.jpg" width="620" alt="Interruptores dos blocos da descrição com prévia ao vivo">

Cada bloco tem um interruptor e a prévia usa um vídeo real da sua biblioteca. O resultado:

```
Ceia na casa da vó                 ← descrição escrita no Immich

📅 15 de janeiro de 2024, às 19:30
📍 Curitiba, Paraná, Brasil
👥 Ana, Pedro                       ← rostos reconhecidos pelo Immich
📁 Natal 2024, Família              ← álbuns em que o vídeo está
🏷️ natal, ceia
🎥 Google Pixel 8
📦 PXL_20240115_natal.mp4 · 142 MB

Enviado automaticamente do Immich.  ← rodapé configurável
```

### 4. E ele trabalha

```
Immich  ──/api/search/metadata──►  lista de vídeos
                                        │  ignora o que já subiu (SQLite)
                                        ▼
        ──/api/assets/{id}/original──►  baixa um por vez em /data/tmp
                                        ▼
                    videos.insert  ──►  YouTube (upload resumível)
                                        ▼
                                   grava o id do vídeo, gasta a cota
                                   e apaga o temporário
```

O disco só precisa comportar um vídeo por vez, e o app confere o espaço livre antes de baixar.

## Dois limites do YouTube que você precisa saber

Não são limitações deste projeto — valem para qualquer app que use a API.

| Limite | O que acontece |
|---|---|
| Cota de **10.000 unidades/dia**, cada envio custa **1.600** | Cerca de **6 vídeos por dia**. Dá para pedir aumento no Google Cloud e ajustar o valor nos Ajustes. |
| Projetos OAuth **sem verificação do Google** | Todo vídeo enviado fica **privado e travado** até o Google auditar o projeto. |

Uma biblioteca de 600 vídeos leva uns 100 dias no ritmo padrão. O app mostra essa previsão na tela e
segue trabalhando sozinho — envia o que cabe, dorme, continua no dia seguinte.

## As telas

| | |
|---|---|
| <img src="docs/img/videos.jpg" alt="Grade de vídeos"> | **Vídeos** — grade com as miniaturas do Immich e o estado de cada um: na fila, enviado, falhou ou ignorado pelos filtros. |
| <img src="docs/img/detalhe.jpg" alt="Detalhe de um vídeo"> | **Detalhe** — clique em qualquer vídeo para ver o título e a descrição exatos que serão publicados, os metadados do Immich e o erro, se houver. |
| <img src="docs/img/ajustes.jpg" alt="Tela de ajustes"> | **Ajustes** — tudo é editável aqui, sem reiniciar nada. |

<div align="center">
<img src="docs/img/celular.jpg" width="240" alt="Interface no celular">

*Funciona bem no celular.*
</div>

## Configuração

Nada precisa de arquivo: tudo abaixo está na tela de **Ajustes**.

**Immich** — endereço, chave de API e se deve procurar o servidor sozinho.

**Quais vídeos enviar** — biblioteca inteira (padrão), álbuns específicos, só favoritos, incluir
arquivados, intervalo de datas, duração mínima, tamanho máximo e ordem (mais antigos ou mais recentes
primeiro).

**Publicação** — privacidade, categoria, idioma, playlist, tags fixas, manter ou não a extensão no
título, marcação de conteúdo infantil, rodapé e quais blocos entram na descrição.

**Ritmo e cota** — intervalo entre as verificações, cota diária, máximo por rodada e tentativas por
vídeo antes de desistir.

**Avançado** — tempo limite do Immich, tamanho do bloco de envio e nível de log (vale na hora).

Quem preferir deixar tudo pronto antes da primeira execução pode usar variáveis de ambiente — veja
[`.env.example`](.env.example). Elas servem apenas como valor inicial: depois disso vale o que foi
salvo na interface.

## Linha de comando

O container também responde a comandos, úteis para diagnóstico:

```bash
docker compose run --rm immich2youtube detect   # procura o Immich e mostra o que achou
docker compose run --rm immich2youtube status   # resumo dos envios e da cota
docker compose run --rm immich2youtube list     # lista os vídeos e seus estados
docker compose run --rm immich2youtube run      # roda uma sincronização e sai
docker compose run --rm immich2youtube auth     # autoriza o YouTube pelo terminal
```

## Dúvidas frequentes

**O app não acha meu Immich.**
Rode `docker compose run --rm immich2youtube detect`. Sem o socket do Docker montado ele só consegue
tentar nomes de host e o IP do host — nesse caso digite o endereço na tela, o mesmo que você usa no
navegador (porta 2283).

**Um vídeo falhou.**
São 3 tentativas antes de marcar como falha. O motivo aparece no detalhe do vídeo, e o botão
*Tentar as falhas de novo* devolve todas para a fila.

**"Acesso bloqueado: o app não concluiu o processo de verificação" (403 access_denied).**
Seu projeto está em modo de teste e a conta não está na lista de testadores. Vá em *Tela de permissão
OAuth → Público-alvo* e clique em **Publicar app** — é melhor do que adicionar testador, porque em
modo de teste a autorização vence em 7 dias. Depois gere um código novo na interface.

**Funcionou, mas uma semana depois parou e pede autorização de novo.**
Mesma causa: o projeto continua em modo de teste. Publique-o e reautorize uma última vez.

**Os vídeos ficam privados mesmo escolhendo público.**
É o bloqueio de projeto não verificado descrito acima. Só sai disso com a auditoria do Google, e é
independente de publicar o projeto.

**Dá para acelerar?**
Peça aumento de cota no Google Cloud (*YouTube Data API → Quotas*). Aprovado, ajuste a cota diária
nos Ajustes.

**Quero recomeçar do zero.**
Apague `state.db` da pasta de dados. O token do YouTube fica em `credentials.json`, na mesma pasta.

**Meus vídeos são apagados do Immich depois de subir?**
Não. O app só lê. O arquivo temporário é apagado logo após o envio.

## Desenvolvimento

```bash
pip install -r requirements.txt -r requirements-dev.txt
STATE_DIR=./data python -m app serve      # interface em http://localhost:8099
python tests/test_smoke.py                # 25 testes, sem tocar em YouTube nem Immich real
```

Os testes sobem um Immich falso e exercitam a API inteira, então dá para mexer à vontade sem uma
instância de verdade por perto.

Estrutura:

```
app/
  detect.py    descoberta do Immich no ambiente
  immich.py    cliente da API do Immich
  describe.py  título e descrição a partir dos metadados
  youtube.py   OAuth por código e upload resumível
  worker.py    laço de sincronização com progresso
  server.py    API HTTP e entrega da interface
  settings.py  configuração persistida, editável pela tela
  state.py     SQLite: envios, cota, log
  web/         interface (sem framework, sem etapa de build)
```

## Contribuindo

Issues e PRs são bem-vindos. Se for mexer em código, rode os testes antes e conte no PR o que você
testou de verdade — principalmente se tiver uma instância real do Immich, que é o que falta na
suíte automatizada.

```bash
pip install -r requirements.txt -r requirements-dev.txt
PYTHONPATH=. python tests/test_smoke.py
```

Coisas que fariam diferença: suporte a mais idiomas na interface e envio para outros destinos além
do YouTube.

## Licença

[MIT](LICENSE) — use, altere e distribua à vontade.
