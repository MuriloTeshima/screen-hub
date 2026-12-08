# Contribuindo com o Screen Hub

Obrigado pelo interesse! Este guia resume como rodar o projeto, testar sem hardware e o que se espera de
uma contribuição.

## Ambiente

```bash
git clone https://github.com/MuriloTeshima/screen-hub.git
cd screen-hub
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python screen-hub.py
```

## Testar sem a tela

- Na aba **Display**, escolha a revisão **SIMU**: a prévia da janela mostra o que iria para a tela.
- Para conferir o visual de uma tela isolada:

  ```python
  from hub.screens.clock import ClockScreen

  screen = ClockScreen()
  screen.configure({"city": "São Paulo"})
  screen.update()                      # chama fetch()
  screen.render(480, 320).save("clock.png")
  ```

- Teste também em retrato (`render(320, 480)`) e num tamanho maior (`render(800, 480)`).

## Criar uma tela nova

O passo a passo está no [README](README.md#criar-uma-tela-nova). Em resumo: uma subclasse de `Screen` em
`hub/screens/`, registrada em `SCREENS`.

## Convenções

- Cabeçalho `# SPDX-License-Identifier: GPL-3.0-or-later` em todo arquivo `.py`.
- Textos da interface e das telas em português do Brasil; comentários e nomes no código em inglês.
- Telas desenham em qualquer tamanho: escale com `s = w / 480` (ou `min(w / 480, h / 320)`).
- A fonte Roboto não tem glifos como setas e símbolos de moeda: desenhe formas com PIL ou use texto.
- Rede e qualquer trabalho lento só em `fetch()` (thread de fundo), nunca em `render()`.
- O código precisa funcionar em Windows, macOS e Linux.
- Evite alterar `library/` (drivers copiados do turing-smart-screen-python); se precisar, mantenha o
  comportamento original.
- Nunca inclua `hub-config.yaml`, `spotify-token.json`, tokens ou chaves em commits.

## Pull requests

1. Crie um branch a partir de `main`.
2. Faça commits pequenos, com mensagem em inglês no imperativo (ex.: `Add weather forecast screen`).
3. Para mudanças visuais, anexe uma captura da tela (`render(480, 320).save(...)`).
4. Confira que o CI passou.

## Bugs e ideias

Abra uma [issue](https://github.com/MuriloTeshima/screen-hub/issues) usando um dos modelos. Para bugs,
informe o sistema operacional, a revisão da tela e o trecho relevante do `log.log`.

## Licença

Ao contribuir, você concorda em licenciar seu código sob a GPL-3.0-or-later, a mesma do projeto.
