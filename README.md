# jayce-db

Base SQLite minimalista (`jayce.db`) com interface via shell multiplataforma (Linux, macOS e Windows) para armazenar e consultar imagens (`BLOB`) de **tab**, **runas**, **spells** e **build** de Jayce por matchup, renderizadas inline no terminal via `chafa`.

## Requisitos

- Python 3.10+ (apenas biblioteca padrão / `sqlite3` embutido)
- `chafa` no `PATH` (detecta automaticamente protocolo **Kitty**, **iTerm2**, **Sixels** ou fallback **Unicode symbols**)
- Opcional: `fzf` (seletor interativo) e `wl-paste`/`xclip` (Linux) ou `pngpaste` (macOS) para `--clip`

## Execução / Instalação

- Linux/macOS: `./jayce ...` (ou `chmod +x jayce jayce.py`)
- Windows: `.\jayce.cmd ...`
- Qualquer SO (expõe comando `jayce` no `PATH`): `pip install -e .`

## Uso

```sh
# Consulta rápida (renderiza inline no terminal com protocolo detectado automaticamente)
jayce akshan

# Filtrar categorias (atalhos: t, r, s, b) ou prefixo do campeão
jayce aks r s
jayce akshan build

# Seletor interativo via fzf
jayce

# Forçar tamanho, protocolo gráfico ou abrir no visualizador do sistema
jayce akshan -s 120x36
jayce akshan -f kitty
jayce akshan --open

# Inserir por arquivos (build aceita sequência ordenada) ou via stdin ('-')
jayce add aatrox --tab tab.jpg --runas runas.jpg --spells spells.png --build b1.jpg b2.jpg
wl-paste --type image/png | jayce add aatrox --runas -

# Inserir direto do clipboard (Wayland/X11, macOS ou Windows)
jayce add aatrox --clip runas
jayce add aatrox --clip build

# Novo jogo/variação para um inimigo já cadastrado
jayce add akshan --new --tab tab2.jpg --runas runas2.jpg

# Listar, remover ou executar SQL direto
jayce ls
jayce rm 1 build
jayce rm 1
jayce sql "SELECT m.id, m.inimigo, i.categoria, i.ordem, length(i.dados) FROM matchups m JOIN imagens i ON i.matchup_id = m.id"
```

Variáveis opcionais: `JAYCE_DB` (caminho do `.db`) e `JAYCE_FORMAT` (`auto`, `kitty`, `iterm`, `sixels`, `symbols`).

## Schema SQLite

- `matchups(id, campeao, inimigo, criado_em)`
- `categorias(codigo, ordem)` — `tab`, `runas`, `spells`, `build`
- `imagens(id, matchup_id, categoria, ordem, ext, sha256, dados BLOB)`
