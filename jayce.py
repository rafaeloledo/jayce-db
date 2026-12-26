#!/usr/bin/env python3
"""jayce-db: base SQLite minimalista de imagens (tab, runas, spells, build) por matchup."""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB = Path(os.environ.get("JAYCE_DB", BASE_DIR / "jayce.db"))

CATEGORIAS = ("tab", "runas", "spells", "build")
ALIASES = {
    "t": "tab",
    "tab": "tab",
    "m": "tab",
    "matchup": "tab",
    "r": "runas",
    "runa": "runas",
    "runas": "runas",
    "s": "spells",
    "spell": "spells",
    "spells": "spells",
    "b": "build",
    "build": "build",
    "builds": "build",
    "i": "build",
    "itens": "build",
}

DEFAULT_SIZES = {
    "tab": "110x32",
    "runas": "72x28",
    "spells": "28x10",
    "build": "110x34",
}

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS matchups (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    campeao   TEXT NOT NULL DEFAULT 'jayce' COLLATE NOCASE,
    inimigo   TEXT NOT NULL COLLATE NOCASE,
    criado_em TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_matchups_inimigo ON matchups(inimigo);

CREATE TABLE IF NOT EXISTS categorias (
    codigo TEXT PRIMARY KEY,
    ordem  INTEGER NOT NULL
);

INSERT OR IGNORE INTO categorias (codigo, ordem) VALUES
    ('tab',    1),
    ('runas',  2),
    ('spells', 3),
    ('build',  4);

CREATE TABLE IF NOT EXISTS imagens (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    matchup_id INTEGER NOT NULL REFERENCES matchups(id) ON DELETE CASCADE,
    categoria  TEXT NOT NULL REFERENCES categorias(codigo),
    ordem      INTEGER NOT NULL DEFAULT 1,
    ext        TEXT NOT NULL,
    sha256     TEXT NOT NULL,
    dados      BLOB NOT NULL,
    UNIQUE(matchup_id, categoria, ordem)
);

CREATE INDEX IF NOT EXISTS idx_imagens_matchup_cat
    ON imagens(matchup_id, categoria, ordem);
"""


def connect(db_path: Path = DEFAULT_DB) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_SQL)
    return conn


def detect_ext(data: bytes, fallback: str = ".png") -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return ".webp"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if data.startswith(b"BM"):
        return ".bmp"
    ext = fallback.lower() if fallback else ".png"
    return ext if ext.startswith(".") else f".{ext}"


def normalize_categoria(raw: str) -> str:
    key = raw.strip().lower()
    if key not in ALIASES:
        raise SystemExit(
            f"Categoria inválida: '{raw}'. Use: {', '.join(CATEGORIAS)} (ou t/r/s/b)."
        )
    return ALIASES[key]


def detect_terminal_format() -> str | None:
    env_fmt = os.environ.get("JAYCE_FORMAT", "").strip().lower()
    if env_fmt and env_fmt != "auto":
        return env_fmt

    term = os.environ.get("TERM", "").lower()
    term_program = os.environ.get("TERM_PROGRAM", "").lower()

    if (
        os.environ.get("KITTY_WINDOW_ID")
        or "kitty" in term
        or term_program in ("ghostty", "wezterm")
    ):
        return "kitty"
    if term_program == "iterm.app" or os.environ.get("LC_TERMINAL", "").lower() == "iterm2":
        return "iterm"
    if (
        os.environ.get("WT_SESSION")
        or os.environ.get("KONSOLE_VERSION")
        or term in ("foot", "foot-extra", "mlterm", "yaft-256color")
    ):
        return "sixels"
    # None -> deixa o próprio chafa autodetectar (sixels/kitty/iterm/symbols)
    return None


def read_clipboard_image() -> bytes:
    if sys.platform == "win32":
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            tmp_path = Path(tmp.name)
        ps_script = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$img = [System.Windows.Forms.Clipboard]::GetImage(); "
            "if ($null -eq $img) { exit 2 }; "
            f"$img.Save('{str(tmp_path).replace(chr(39), chr(39)*2)}', "
            "[System.Drawing.Imaging.ImageFormat]::Png)"
        )
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-STA", "-Command", ps_script],
                capture_output=True,
                text=True,
            )
            if proc.returncode == 2:
                raise SystemExit("Nenhuma imagem encontrada no clipboard.")
            if proc.returncode != 0:
                raise SystemExit(f"Falha ao ler clipboard: {proc.stderr.strip()}")
            return tmp_path.read_bytes()
        finally:
            tmp_path.unlink(missing_ok=True)

    if sys.platform == "darwin":
        if shutil.which("pngpaste"):
            proc = subprocess.run(["pngpaste", "-"], capture_output=True)
            if proc.returncode == 0 and proc.stdout:
                return proc.stdout
            raise SystemExit("Nenhuma imagem encontrada no clipboard.")
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            tmp_path = Path(tmp.name)
        osa = (
            f'set f to open for access POSIX file "{tmp_path}" with write permission\n'
            "try\n"
            "  write (the clipboard as «class PNGf») to f\n"
            "  close access f\n"
            "on error\n"
            "  close access f\n"
            "  error number -1\n"
            "end try"
        )
        try:
            proc = subprocess.run(["osascript", "-e", osa], capture_output=True, text=True)
            if proc.returncode != 0:
                raise SystemExit("Nenhuma imagem encontrada no clipboard (ou instale pngpaste).")
            return tmp_path.read_bytes()
        finally:
            tmp_path.unlink(missing_ok=True)

    # Linux / BSD: Wayland (wl-paste) -> X11 (xclip)
    mimes = ("image/png", "image/jpeg", "image/webp")
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
        for mime in mimes:
            proc = subprocess.run(
                ["wl-paste", "--no-newline", "--type", mime],
                capture_output=True,
            )
            if proc.returncode == 0 and proc.stdout:
                return proc.stdout
        raise SystemExit("Nenhuma imagem encontrada no clipboard (Wayland).")

    if shutil.which("xclip"):
        for mime in mimes:
            proc = subprocess.run(
                ["xclip", "-selection", "clipboard", "-t", mime, "-o"],
                capture_output=True,
            )
            if proc.returncode == 0 and proc.stdout:
                return proc.stdout
        raise SystemExit("Nenhuma imagem encontrada no clipboard (X11).")

    raise SystemExit(
        "Leitura de clipboard requer wl-paste (Wayland) ou xclip (X11). "
        "Alternativamente, passe a imagem via stdin com '-'."
    )


def open_external_file(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        opener = shutil.which("xdg-open")
        if not opener:
            raise SystemExit(f"xdg-open não encontrado. Imagem extraída em: {path}")
        subprocess.Popen([opener, str(path)])


def insert_image(
    conn: sqlite3.Connection,
    matchup_id: int,
    categoria: str,
    data: bytes,
    fallback_ext: str = ".png",
) -> tuple[bool, int]:
    digest = hashlib.sha256(data).hexdigest()
    dup = conn.execute(
        "SELECT ordem FROM imagens WHERE matchup_id = ? AND categoria = ? AND sha256 = ?",
        (matchup_id, categoria, digest),
    ).fetchone()
    if dup is not None:
        return False, int(dup["ordem"])

    row = conn.execute(
        "SELECT COALESCE(MAX(ordem), 0) AS max_ordem FROM imagens WHERE matchup_id = ? AND categoria = ?",
        (matchup_id, categoria),
    ).fetchone()
    next_ordem = int(row["max_ordem"]) + 1
    ext = detect_ext(data, fallback_ext)
    conn.execute(
        "INSERT INTO imagens (matchup_id, categoria, ordem, ext, sha256, dados) VALUES (?, ?, ?, ?, ?, ?)",
        (matchup_id, categoria, next_ordem, ext, digest, sqlite3.Binary(data)),
    )
    return True, next_ordem


def get_or_create_matchup(
    conn: sqlite3.Connection,
    inimigo: str,
    matchup_id: int | None = None,
    force_new: bool = False,
) -> int:
    inimigo = inimigo.strip().lower()
    if matchup_id is not None:
        row = conn.execute(
            "SELECT id, inimigo FROM matchups WHERE id = ?", (matchup_id,)
        ).fetchone()
        if not row:
            raise SystemExit(f"Matchup ID {matchup_id} não encontrado.")
        return int(row["id"])

    if not force_new:
        row = conn.execute(
            "SELECT id FROM matchups WHERE inimigo = ? ORDER BY id DESC LIMIT 1",
            (inimigo,),
        ).fetchone()
        if row:
            return int(row["id"])

    cur = conn.execute("INSERT INTO matchups (inimigo) VALUES (?)", (inimigo,))
    return int(cur.lastrowid)


def render_image(
    data: bytes,
    categoria: str,
    ext: str,
    size: str | None = None,
    fmt: str = "auto",
    open_external: bool = False,
) -> None:
    if open_external:
        with tempfile.NamedTemporaryFile(
            prefix=f"jayce_{categoria}_", suffix=ext, delete=False
        ) as tmp:
            tmp.write(data)
            tmp_path = Path(tmp.name)
        open_external_file(tmp_path)
        return

    chafa = shutil.which("chafa")
    if not chafa:
        raise SystemExit(
            "chafa não encontrado no PATH. Instale o pacote 'chafa' no seu sistema (ou use --open)."
        )

    resolved_fmt = detect_terminal_format() if fmt == "auto" else fmt
    target_size = size or DEFAULT_SIZES.get(categoria, "90x30")
    cmd = [chafa, "--size", target_size, "--animate=off"]
    if resolved_fmt:
        cmd.extend(["-f", resolved_fmt])
        if resolved_fmt in ("sixel", "sixels"):
            cmd.append("--polite=on")

    proc = subprocess.run(cmd, input=data)
    if proc.returncode != 0:
        raise SystemExit(f"chafa retornou erro ({proc.returncode}).")
    sys.stdout.write("\n")
    sys.stdout.flush()


def resolve_matchups(
    conn: sqlite3.Connection, inimigo: str, matchup_id: int | None
) -> list[sqlite3.Row]:
    if matchup_id is not None:
        return conn.execute(
            "SELECT * FROM matchups WHERE id = ? ORDER BY id", (matchup_id,)
        ).fetchall()

    term = inimigo.strip().lower()
    rows = conn.execute(
        "SELECT * FROM matchups WHERE inimigo = ? ORDER BY id", (term,)
    ).fetchall()
    if rows:
        return rows

    rows = conn.execute(
        "SELECT * FROM matchups WHERE inimigo LIKE ? ORDER BY inimigo, id",
        (f"%{term}%",),
    ).fetchall()
    distinct = sorted({r["inimigo"] for r in rows})
    if len(distinct) > 1:
        raise SystemExit(
            f"Matchup ambíguo '{inimigo}': {', '.join(distinct)}. Especifique o nome."
        )
    return rows


def cmd_show(args: argparse.Namespace) -> None:
    conn = connect(Path(args.db))
    inimigo = args.inimigo

    if not inimigo and args.id is None:
        inimigo = pick_with_fzf(conn)
        if not inimigo:
            return

    matchups = resolve_matchups(conn, inimigo or "", args.id)
    if not matchups:
        raise SystemExit(f"Nenhum matchup encontrado para '{inimigo or args.id}'.")

    cats = [normalize_categoria(c) for c in args.categorias] if args.categorias else list(CATEGORIAS)

    for m in matchups:
        placeholders = ",".join("?" for _ in cats)
        rows = conn.execute(
            f"""
            SELECT i.categoria, i.ordem, i.ext, i.dados
            FROM imagens i
            JOIN categorias c ON c.codigo = i.categoria
            WHERE i.matchup_id = ? AND i.categoria IN ({placeholders})
            ORDER BY c.ordem, i.ordem
            """,
            (m["id"], *cats),
        ).fetchall()

        print(f"=== JAYCE vs {m['inimigo'].upper()} (#{m['id']}) ===")
        if not rows:
            print("(sem imagens para as categorias selecionadas)\n")
            continue

        for row in rows:
            print(f"[{row['categoria'].upper()} #{row['ordem']}]", flush=True)
            render_image(
                bytes(row["dados"]),
                categoria=row["categoria"],
                ext=row["ext"],
                size=args.size,
                fmt=args.format,
                open_external=args.open,
            )


def pick_with_fzf(conn: sqlite3.Connection) -> str | None:
    rows = conn.execute(
        """
        SELECT m.id, m.inimigo,
               SUM(CASE WHEN i.categoria='tab' THEN 1 ELSE 0 END) AS n_tab,
               SUM(CASE WHEN i.categoria='runas' THEN 1 ELSE 0 END) AS n_runas,
               SUM(CASE WHEN i.categoria='spells' THEN 1 ELSE 0 END) AS n_spells,
               SUM(CASE WHEN i.categoria='build' THEN 1 ELSE 0 END) AS n_build
        FROM matchups m
        LEFT JOIN imagens i ON i.matchup_id = m.id
        GROUP BY m.id
        ORDER BY m.inimigo, m.id
        """
    ).fetchall()
    if not rows:
        print("Base vazia. Adicione um matchup com: jayce add <inimigo> --runas <img...>")
        return None

    fzf = shutil.which("fzf")
    if not fzf:
        cmd_ls_rows(rows)
        return None

    lines = [
        f"{r['inimigo']}\t#{r['id']}  tab:{r['n_tab']} runas:{r['n_runas']} spells:{r['n_spells']} build:{r['n_build']}"
        for r in rows
    ]
    proc = subprocess.run(
        [fzf, "--prompt=Jayce vs > ", "--height=40%", "--reverse", "--with-nth=1,2"],
        input="\n".join(lines),
        text=True,
        stdout=subprocess.PIPE,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    return proc.stdout.strip().split("\t", 1)[0]


def cmd_ls_rows(rows: list[sqlite3.Row]) -> None:
    if not rows:
        print("(vazio)")
        return
    print(f"{'ID':>3}  {'INIMIGO':<14}  {'TAB':>3}  {'RUNAS':>5}  {'SPELLS':>6}  {'BUILD':>5}")
    print("-" * 46)
    for r in rows:
        print(
            f"{r['id']:>3}  {r['inimigo']:<14}  {r['n_tab']:>3}  {r['n_runas']:>5}  {r['n_spells']:>6}  {r['n_build']:>5}"
        )


def cmd_ls(args: argparse.Namespace) -> None:
    conn = connect(Path(args.db))
    rows = conn.execute(
        """
        SELECT m.id, m.inimigo,
               SUM(CASE WHEN i.categoria='tab' THEN 1 ELSE 0 END) AS n_tab,
               SUM(CASE WHEN i.categoria='runas' THEN 1 ELSE 0 END) AS n_runas,
               SUM(CASE WHEN i.categoria='spells' THEN 1 ELSE 0 END) AS n_spells,
               SUM(CASE WHEN i.categoria='build' THEN 1 ELSE 0 END) AS n_build
        FROM matchups m
        LEFT JOIN imagens i ON i.matchup_id = m.id
        GROUP BY m.id
        ORDER BY m.inimigo, m.id
        """
    ).fetchall()
    cmd_ls_rows(rows)


def cmd_add(args: argparse.Namespace) -> None:
    conn = connect(Path(args.db))
    mid = get_or_create_matchup(conn, args.inimigo, matchup_id=args.id, force_new=args.new)

    added = 0
    skipped = 0

    with conn:
        for cat in CATEGORIAS:
            paths = getattr(args, cat) or []
            for p_str in paths:
                if p_str == "-":
                    data = sys.stdin.buffer.read()
                    if not data:
                        raise SystemExit("stdin vazio.")
                    src_name = "stdin"
                    fallback_ext = ".png"
                else:
                    p = Path(p_str)
                    if not p.is_file():
                        raise SystemExit(f"Arquivo não encontrado: {p}")
                    data = p.read_bytes()
                    src_name = p.name
                    fallback_ext = p.suffix

                ok, ordem = insert_image(conn, mid, cat, data, fallback_ext)
                if ok:
                    added += 1
                    print(f"+ #{mid} {args.inimigo.lower()} [{cat} #{ordem}] <- {src_name}")
                else:
                    skipped += 1
                    print(f"= #{mid} {args.inimigo.lower()} [{cat} #{ordem}] duplicada ignorada ({src_name})")

        if args.clip:
            cat = normalize_categoria(args.clip)
            data = read_clipboard_image()
            ok, ordem = insert_image(conn, mid, cat, data, ".png")
            if ok:
                added += 1
                print(f"+ #{mid} {args.inimigo.lower()} [{cat} #{ordem}] <- clipboard")
            else:
                skipped += 1
                print(f"= #{mid} {args.inimigo.lower()} [{cat} #{ordem}] duplicada ignorada (clipboard)")

    if added == 0 and skipped == 0:
        raise SystemExit(
            "Nenhuma imagem informada. Use --tab/--runas/--spells/--build <arquivos ou -> ou --clip <categoria>."
        )


def cmd_rm(args: argparse.Namespace) -> None:
    conn = connect(Path(args.db))
    with conn:
        if args.categoria:
            cat = normalize_categoria(args.categoria)
            cur = conn.execute(
                "DELETE FROM imagens WHERE matchup_id = ? AND categoria = ?",
                (args.id, cat),
            )
            print(f"Removidas {cur.rowcount} imagem(ns) [{cat}] do matchup #{args.id}.")
        else:
            cur = conn.execute("DELETE FROM matchups WHERE id = ?", (args.id,))
            if cur.rowcount == 0:
                raise SystemExit(f"Matchup #{args.id} não encontrado.")
            print(f"Matchup #{args.id} removido.")


def cmd_sql(args: argparse.Namespace) -> None:
    conn = connect(Path(args.db))
    cur = conn.execute(args.query)
    if cur.description:
        cols = [d[0] for d in cur.description]
        print(" | ".join(cols))
        for row in cur.fetchall():
            vals = [
                f"<BLOB {len(v)}B>" if isinstance(v, (bytes, bytearray)) else str(v)
                for v in row
            ]
            print(" | ".join(vals))
    else:
        conn.commit()
        print(f"OK ({cur.rowcount} linha(s))")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="jayce",
        description="Consulta rápida em SQLite de imagens (tab, runas, spells, build) por matchup de Jayce.",
    )
    p.add_argument("--db", default=str(DEFAULT_DB), help=argparse.SUPPRESS)
    sub = p.add_subparsers(dest="cmd")

    p_show = sub.add_parser("show", help="Exibir imagens de um matchup no terminal")
    p_show.add_argument("inimigo", nargs="?", help="Campeão inimigo (vazio abre fzf)")
    p_show.add_argument("categorias", nargs="*", help="Filtro: tab, runas, spells, build (ou t/r/s/b)")
    p_show.add_argument("--id", type=int, help="ID específico do matchup")
    p_show.add_argument("-s", "--size", help="Tamanho WxH para o chafa (ex: 100x30)")
    p_show.add_argument(
        "-f",
        "--format",
        default="auto",
        choices=("auto", "sixels", "sixel", "kitty", "iterm", "symbols"),
        help="Protocolo gráfico do chafa (padrão: auto)",
    )
    p_show.add_argument("--open", action="store_true", help="Abrir no visualizador padrão do sistema")
    p_show.set_defaults(func=cmd_show)

    p_add = sub.add_parser("add", help="Inserir imagens em um matchup")
    p_add.add_argument("inimigo", help="Campeão inimigo (ex: akshan)")
    p_add.add_argument("--id", type=int, help="Adicionar a um matchup ID existente")
    p_add.add_argument("--new", action="store_true", help="Criar novo registro mesmo se inimigo já existir")
    p_add.add_argument("--tab", nargs="+", metavar="IMG", help="Imagem(ns) do TAB / matchup (ou '-')")
    p_add.add_argument("--runas", nargs="+", metavar="IMG", help="Imagem(ns) das runas (ou '-')")
    p_add.add_argument("--spells", nargs="+", metavar="IMG", help="Imagem(ns) das spells (ou '-')")
    p_add.add_argument("--build", nargs="+", metavar="IMG", help="Imagem(ns) da build em sequência (ou '-')")
    p_add.add_argument("--clip", metavar="CAT", help="Ler imagem do clipboard para a categoria")
    p_add.set_defaults(func=cmd_add)

    p_ls = sub.add_parser("ls", help="Listar matchups cadastrados")
    p_ls.set_defaults(func=cmd_ls)

    p_rm = sub.add_parser("rm", help="Remover matchup ou categoria")
    p_rm.add_argument("id", type=int, help="ID do matchup")
    p_rm.add_argument("categoria", nargs="?", help="Opcional: remover apenas esta categoria")
    p_rm.set_defaults(func=cmd_rm)

    p_sql = sub.add_parser("sql", help="Executar SQL direto no jayce.db")
    p_sql.add_argument("query", help="Instrução SQL")
    p_sql.set_defaults(func=cmd_sql)

    return p


def main(argv: list[str] | None = None) -> None:
    argv = list(sys.argv[1:] if argv is None else argv)
    subcommands = {"show", "add", "ls", "rm", "sql", "-h", "--help"}

    if not argv:
        argv = ["show"]
    else:
        idx = 2 if len(argv) >= 2 and argv[0] == "--db" else 0
        if idx >= len(argv) or argv[idx] not in subcommands:
            argv.insert(idx, "show")

    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
