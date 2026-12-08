# Screen Hub

Telas customizadas para smart screens USB-C (Turing Smart Screen, XuanFang, Kipye, WeAct): relógio e clima,
Bitcoin, GitHub, monitor do PC, Spotify e Pomodoro, fixas ou em rotação. Controlado por uma janela com
prévia ao vivo e por um ícone na bandeja do sistema.

## Instalação

```bash
pip install -r requirements.txt
```

## Uso

```bash
python screen-hub.py          # abre a janela
python screen-hub.py --tray   # começa escondido na bandeja
```

- Fechar a janela no X só esconde; para sair use **Sair** no menu do ícone da bandeja.
- As mudanças na aba **Exibição** valem na hora; as outras abas usam o botão **Aplicar**.
- As preferências ficam em `hub-config.yaml` (local, não versionado).
- Sem a tela conectada, use a revisão **SIMU** na aba Display: a prévia da janela continua funcionando.

## Telas

| Tela            | Fonte dos dados                | Atualização                    | Requisitos |
|-----------------|--------------------------------|--------------------------------|------------|
| Relógio + clima | Open-Meteo (sem chave)         | 15 min (relógio a cada minuto) | Cidade na aba da tela |
| Bitcoin         | API pública da Binance         | 5 s                            | — |
| GitHub          | API do GitHub (GraphQL + REST) | 60 s                           | Variável `GITHUB_TOKEN` (token classic, escopos `notifications` e `repo` para repos privados) |
| Monitor do PC   | psutil + `nvidia-smi`          | 2 s                            | GPU só NVIDIA por enquanto |
| Spotify         | Spotify Web API                | 3 s                            | App em developer.spotify.com com redirect `http://127.0.0.1:8888/callback` + Client ID na aba da tela |
| Pomodoro        | local                          | 1 s                            | — (toma a tela enquanto roda, se marcado) |

O login do Spotify fica em `spotify-token.json` (local, não versionado). No Windows, o `GITHUB_TOKEN` salvo
com `setx` é lido mesmo sem reiniciar o terminal.

## Telas suportadas (revisão)

| Revisão         | Modelos |
|-----------------|---------|
| A               | Turing Smart Screen 3,5" e UsbPCMonitor 3,5"/5" |
| B               | XuanFang 3,5" (versão B / flagship) |
| C               | Turing Smart Screen 5" |
| D               | Kipye Qiye 3,5" |
| TUR_USB         | Turing 4,6"/5,2"/8"/8,8"/9,2" (no Windows precisa da `libusb-1.0.dll`) |
| WEACT_A/WEACT_B | WeAct Studio 3,5" / 0,96" |
| SIMU            | Tela simulada, para testar sem hardware |

## Estrutura

```text
screen-hub.py        ponto de entrada
hub/config.py        leitura/gravação do hub-config.yaml
hub/engine.py        único dono da tela: busca dados, escolhe a tela, desenha e envia
hub/gui.py           janela (tkinter + sv-ttk) e ícone na bandeja (pystray)
hub/screens/         uma tela por arquivo
library/             drivers das telas (do projeto turing-smart-screen-python)
res/                 fontes e ícone
```

- Uma thread por tela busca os dados (`fetch()`) só enquanto a tela está em uso.
- Uma thread de display escolhe a tela (fixa/rotação), desenha (`render()`) e envia para o display.
- Se a tela for desconectada, o hub tenta reconectar a cada 5 s.

## Criar uma tela nova

1. Crie `hub/screens/minha_tela.py` com uma subclasse de `Screen` (veja `hub/screens/base.py`):
   - `id`, `name`, `refresh_s`
   - `fetch()`: busca os dados e retorna (lance exceção em caso de erro)
   - `render(width, height)`: desenha `self.data` numa imagem PIL do tamanho pedido
   - opcional: `led_color()`, `describe_error()`, `frame_key()` (redesenhar sem dados novos, ex.: relógio),
     `takeover()` (tomar a tela, ex.: timer rodando)
   - configurações: `fields = [Field(...)]` viram campos numa aba da janela (salvos em `hub-config.yaml`)
   - ações: `actions = [(id, rótulo)]` viram botões na aba e um submenu na bandeja (`run_action()`)
2. Adicione a classe na lista `SCREENS` em `hub/screens/__init__.py`.

## Créditos e licença

Os drivers das telas em `library/` vêm do projeto
[turing-smart-screen-python](https://github.com/mathoudebine/turing-smart-screen-python), de Matthieu Houdebine
e colaboradores. Licença GPL-3.0-or-later (veja `LICENSE`). Fontes: Roboto (Apache 2.0) e JetBrains Mono
(OFL 1.1). Ícone: veja `res/icons/app/AUTHOR.md`.
