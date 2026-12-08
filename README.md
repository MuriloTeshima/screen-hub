# Screen Hub

![Licença: GPL-3.0-or-later](https://img.shields.io/badge/licen%C3%A7a-GPL--3.0--or--later-blue)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)
![Windows, macOS e Linux](https://img.shields.io/badge/plataformas-Windows%20%7C%20macOS%20%7C%20Linux-555)

Telas customizadas para smart screens USB-C (Turing Smart Screen, XuanFang, Kipye, WeAct): relógio e clima,
Bitcoin, GitHub, monitor do PC, Spotify e Pomodoro, fixas ou em rotação. Controlado por uma janela com
prévia ao vivo e por um ícone na bandeja do sistema.

| | | |
|:-:|:-:|:-:|
| ![Relógio e clima](docs/screenshots/clock.png) | ![Bitcoin](docs/screenshots/bitcoin.png) | ![GitHub](docs/screenshots/github.png) |
| Relógio + clima | Bitcoin | GitHub |
| ![Monitor do PC](docs/screenshots/pc.png) | ![Spotify](docs/screenshots/spotify.png) | ![Pomodoro](docs/screenshots/pomodoro.png) |
| Monitor do PC | Spotify | Pomodoro |

## Recursos

- Seis telas prontas, desenhadas para qualquer resolução e orientação.
- Modo fixo (uma tela) ou rotação, com tempo e ordem por tela.
- Janela com prévia ao vivo e uma aba de configurações por tela; ícone na bandeja para o dia a dia.
- O Pomodoro toma a tela enquanto roda e devolve quando termina.
- Reconexão automática se a tela for desconectada.
- Revisão `SIMU` para usar e desenvolver sem hardware.
- Criar uma tela nova é um arquivo só (veja [Criar uma tela nova](#criar-uma-tela-nova)).

## Instalação

Requer Python 3.10 ou mais novo (com tkinter, que já vem na instalação padrão do Windows e do macOS; no
Linux pode ser o pacote `python3-tk`).

```bash
git clone https://github.com/MuriloTeshima/screen-hub.git
cd screen-hub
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
docs/screenshots/    capturas das telas usadas neste README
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

## Contribuir

Ideias, bugs e telas novas são bem-vindos: veja [CONTRIBUTING.md](CONTRIBUTING.md).

## Créditos e licença

Os drivers das telas em `library/` vêm do projeto
[turing-smart-screen-python](https://github.com/mathoudebine/turing-smart-screen-python), de Matthieu Houdebine
e colaboradores. Licença GPL-3.0-or-later (veja `LICENSE`). Fontes: Roboto (Apache 2.0) e JetBrains Mono
(OFL 1.1). Ícone: veja `res/icons/app/AUTHOR.md`.
