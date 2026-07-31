# Immich → YouTube

App para **ZimaOS** que acha o [Immich](https://immich.app) rodando na mesma máquina,
lista todos os vídeos da biblioteca e envia para o seu canal do YouTube.

Tem interface web própria — instalação, configuração do Google e acompanhamento
acontecem todos pela tela, sem editar arquivo nenhum.

- **Acha o Immich sozinho.** Sem Immich no ambiente, o app fica parado e diz o porquê.
- **Assistente do YouTube.** Passo a passo do Google Cloud e autorização por código,
  sem precisar de navegador no servidor.
- **Título = nome do arquivo. Descrição = tudo que o Immich sabe:** álbuns, pessoas
  reconhecidas, cidade, data, câmera e tags — com prévia ao vivo do que vai ser publicado.
- **Nunca repete um vídeo.** O que já subiu fica registrado em SQLite.
- **Respeita a cota do YouTube.** Para antes de tomar erro e retoma no dia seguinte.
- Envio resumível com retentativa: pode reiniciar o container no meio de um upload.

---

## Instalação no ZimaOS

**App Store → ⋯ → Install a customized app → Import**, e cole o conteúdo do
[`docker-compose.yml`](docker-compose.yml). Ou pelo terminal:

```bash
git clone https://github.com/GuiMartins/immich-videos-to-youtube.git
cd immich-videos-to-youtube
docker compose up -d
```

Abra **http://IP-DO-SEU-ZIMA:8099** e siga o assistente. Não precisa de `.env`.

O compose monta `/var/run/docker.sock` em somente leitura — é assim que o app
encontra o container do Immich e descobre o endereço certo. Sem isso ele ainda
tenta pelos nomes de host usuais e pelo IP do host, e sempre dá para digitar o
endereço na mão.

### O assistente, em três telas

| Passo | O que acontece |
|---|---|
| **1. Immich** | Procura sozinho e mostra o que achou. Você só cola a chave de API (Immich → Configurações da conta → Chaves de API). |
| **2. YouTube** | Instruções numeradas para criar a credencial no Google Cloud, e a autorização por código — você abre um endereço no celular e digita o código que aparece na tela. |
| **3. Preferências** | Privacidade, o que entra na descrição (com prévia de um vídeo real seu) e de quanto em quanto tempo verificar. |

---

## Dois limites do YouTube que valem para qualquer app

| Limite | Efeito |
|---|---|
| Cota de 10.000 unidades/dia; cada envio custa 1.600 | **~6 vídeos por dia.** Dá para pedir aumento no Google Cloud e ajustar a cota nos Ajustes. |
| Projetos OAuth sem verificação do Google | Todo vídeo enviado fica **privado e travado** até o Google auditar o projeto. |

Não é limitação deste projeto — é como a API do YouTube funciona. Uma biblioteca
de 600 vídeos leva uns 100 dias no ritmo padrão. O app trabalha sozinho nesse
meio tempo: envia o que cabe, dorme, e continua no dia seguinte.

---

## As telas

**Painel** — o que está sendo enviado agora com barra de progresso, quantos foram,
quantos faltam, quanto de cota ainda cabe hoje, log ao vivo e os botões de
sincronizar/pausar.

**Vídeos** — grade com as miniaturas vindas do Immich, estado de cada vídeo
(na fila, enviado, falhou, ignorado) e link direto para o vídeo no YouTube.

**Ajustes** — tudo configurável sem reiniciar: conexão com o Immich, privacidade,
playlist, tags, blocos da descrição, filtros de seleção e ritmo.

---

## Como a descrição é montada

Título: o nome do arquivo, sem a extensão (dá para manter, se quiser).

```
Ceia na casa da vó                 ← descrição escrita no Immich

📅 15 de janeiro de 2024, às 19:30
📍 Curitiba, Paraná, Brasil
👥 Ana, Pedro                       ← rostos que o Immich reconheceu
📁 Natal 2024, Família              ← álbuns em que o vídeo está
🏷️ natal, ceia
🎥 Google Pixel 8
📦 PXL_20240115_natal.mp4 · 142 MB

Enviado automaticamente do Immich.  ← rodapé configurável
```

Cada bloco tem um interruptor nos Ajustes e a prévia atualiza na hora. Bloco sem
dado simplesmente não aparece.

---

## Filtros disponíveis

Por padrão vai a biblioteca inteira. Nos Ajustes dá para restringir por:
álbuns específicos, só favoritos, incluir ou não arquivados, intervalo de datas,
duração mínima e tamanho máximo de arquivo.

## Linha de comando

O container também responde a comandos, útil para diagnóstico:

```bash
docker compose run --rm immich2youtube detect   # procura o Immich e mostra o que achou
docker compose run --rm immich2youtube status   # resumo dos envios e da cota
docker compose run --rm immich2youtube list     # lista os vídeos e seus estados
docker compose run --rm immich2youtube run      # roda uma sincronização e sai
docker compose run --rm immich2youtube auth     # autoriza o YouTube pelo terminal
```

## Perguntas frequentes

**O app não acha meu Immich.**
Rode `docker compose run --rm immich2youtube detect`. Se o socket do Docker não
estiver montado, ele só consegue tentar nomes de host e o IP do host — nesse caso
digite o endereço na tela (o mesmo que você usa no navegador, porta 2283).

**Um vídeo falhou.**
São 3 tentativas antes de marcar como falha. O motivo aparece na tela de Vídeos, e
o botão *Tentar as falhas de novo* no Painel devolve todas para a fila.

**Quero recomeçar do zero.**
Apague `/DATA/AppData/immich2youtube/state.db`. O token do YouTube fica em
`credentials.json`, na mesma pasta.

**Os vídeos ficam privados mesmo escolhendo público.**
É o bloqueio de app não verificado citado acima.

**Onde ficam os arquivos enquanto sobem?**
Em `/data/tmp`, um por vez, apagados logo após o envio. O app confere se há espaço
livre antes de baixar.

## Desenvolvimento

```bash
pip install -r requirements.txt -r requirements-dev.txt
STATE_DIR=./data python -m app serve      # interface em http://localhost:8099
python tests/test_smoke.py                # 19 testes, sem tocar em YouTube nem Immich real
```

## Licença

MIT
