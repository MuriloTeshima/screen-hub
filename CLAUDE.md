# CLAUDE.md

Screen Hub: app Python que mostra telas customizadas (relógio + clima, Bitcoin, GitHub, monitor do PC,
Spotify, Pomodoro) numa smart screen USB-C, fixas ou em rotação, controlado por uma janela tkinter e um
ícone na bandeja. Veja `README.md` para uso e lista de telas.

## Arquitetura

- `screen-hub.py`: entrada. Faz `chdir` para a raiz do projeto (a biblioteca usa caminhos relativos).
- `hub/engine.py`: **único dono da porta serial**. Uma thread por tela chama `fetch()` enquanto a tela está
  ativa (fixa, na rotação ou em `takeover()`); uma thread de display escolhe a tela, chama `render()` e envia
  com `DisplayPILImage`. Redesenha quando `screen.version` ou `screen.frame_key()` mudam.
- `hub/gui.py`: janela (abas Exibição, Display e uma aba por tela com `fields`/`actions`) e bandeja
  (pystray, em outra thread: callbacks vão para a fila `self.actions`, processada no `_tick` do Tk).
- `hub/config.py`: `hub-config.yaml` (modos `fixed` / `rotate`, rotação, display, `screens.<id>` com as
  configurações de cada tela).
- `hub/screens/`: uma tela por arquivo, subclasse de `Screen` (`base.py`), registrada em `SCREENS`
  (`hub/screens/__init__.py`).
- `library/`: drivers das telas copiados do projeto turing-smart-screen-python (mathoudebine). Evite alterar;
  se precisar, mantenha o comportamento original.

## Convenções

- Cabeçalho `# SPDX-License-Identifier: GPL-3.0-or-later` em todo `.py` (projeto derivado de código GPL).
- Textos da interface e das telas em **português do Brasil**; comentários e nomes no código em inglês.
- Telas desenham em qualquer tamanho: use o fator `s = w / 480` (ou `min(w/480, h/320)`) para escalar.
- A fonte Roboto não tem glifos como ▲▼↑↓₿: desenhe formas com PIL ou use texto.
- Trabalhos de rede/lentos só dentro de `fetch()` (thread de fundo), nunca em `render()`.
- Tem que funcionar em Windows, macOS e Linux (código específico de plataforma só quando necessário).
- Nunca versionar `hub-config.yaml` nem `spotify-token.json` (configurações e login locais).

## Hardware do usuário

- Tela revisão **A** (Turing 3,5"), paisagem 480×320. Na revisão A, brilho acima de 50% esquenta a tela.
- A revisão A é lenta para frames inteiros (~1 s): telas que redesenham a cada segundo (Pomodoro, Spotify)
  são as mais pesadas.
- GPU NVIDIA RTX 3070 Ti (lida via `nvidia-smi`). Temperatura da CPU no Windows exige admin: não suportada.

## Como testar

- Use a revisão `SIMU` (sem hardware). O hub do usuário pode estar rodando e ocupando a porta serial:
  **não abra a tela real em testes**.
- Para testar a janela sem sobrescrever as configurações do usuário, substitua `hub.config.save` antes de
  criar a janela (ex.: `hc.save = lambda cfg: None`).
- Para conferir o visual de uma tela: instancie a classe, `configure({...})`, `update()`, depois
  `render(480, 320).save(...)` e abra a imagem.
- Scripts de teste vão para uma pasta temporária, não para o projeto.
