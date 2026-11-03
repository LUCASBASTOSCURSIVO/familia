#!/usr/bin/env python3
"""
photo_audit.py - auditoria SOMENTE LEITURA de fotos/miniaturas num backup local
(não criptografado) do iPhone feito pelo Finder no macOS.

Uso (no Mac, no Terminal):
    python3 photo_audit.py                       # backup mais recente, saída em ~/Desktop/photo_audit
    python3 photo_audit.py --backup-dir PATH     # uma pasta de backup específica (<UDID>)
    python3 photo_audit.py --out PATH            # outra pasta de saída
    python3 photo_audit.py --dry-run             # só lista e resume, não copia nada
    python3 photo_audit.py --todos-backups       # analisa TODOS os backups (inclusive antigos)
    python3 photo_audit.py --outros-apps         # também fotos/vídeos de outros apps
                                                 # (WhatsApp, Mensagens, Telegram...)

Para fotos apagadas há muito tempo, o script também procura:
  * arquivos "sem registro": mídia no backup que não consta mais no Photos.sqlite;
  * nomes residuais: nomes de arquivos que sobraram em áreas livres do
    Photos.sqlite (só o nome, não a imagem) -> nomes_residuais.txt;
  * backups antigos (--todos-backups), que podem ter a foto de quando ela existia.

Garantia: o backup nunca é modificado. Os bancos (Manifest.db,
Photos.sqlite + -wal/-shm) são COPIADOS para uma pasta temporária antes de
serem abertos, e os arquivos só são lidos (shutil.copy2) para a pasta de saída.

Nota: o Terminal precisa de "Acesso Total ao Disco"
(Ajustes do Sistema > Privacidade e Segurança > Acesso Total ao Disco) para ler
~/Library/Application Support/MobileSync/Backup.
"""
import argparse
import collections
import datetime as dt
import os
import re
import plistlib
import shutil
import sqlite3
import sys
import tempfile

BACKUP_ROOT = os.path.expanduser("~/Library/Application Support/MobileSync/Backup")
KEYWORDS = ("PhotoData", "Thumbnails", "DCIM", "Photos.sqlite")
MEDIA_EXT = {".jpg", ".jpeg", ".heic", ".heif", ".png", ".gif", ".tif", ".tiff",
             ".dng", ".webp", ".mov", ".mp4", ".m4v", ".3gp", ".avi"}
VIDEO_EXT = {".mov", ".mp4", ".m4v", ".3gp", ".avi"}
THUMB_RAW_EXT = {".ithmb"}  # "tabelas" de miniaturas (formato antigo), copiadas como estão
APPLE_EPOCH = dt.datetime(2001, 1, 1, tzinfo=dt.timezone.utc)


def apple_ts(v):
    if v is None:
        return None
    try:
        return APPLE_EPOCH + dt.timedelta(seconds=float(v))
    except (OverflowError, ValueError, TypeError):
        return None


def fmt(d):
    return d.astimezone().strftime("%Y-%m-%d %H:%M:%S") if d else "-"


# ---------------------------------------------------------------- passo 1
def find_backups():
    if not os.path.isdir(BACKUP_ROOT):
        sys.exit(f"Pasta de backups não encontrada: {BACKUP_ROOT}\n"
                 "Faça o backup no Finder e dê Acesso Total ao Disco ao Terminal.")
    cands = []
    for name in os.listdir(BACKUP_ROOT):
        p = os.path.join(BACKUP_ROOT, name)
        if os.path.isfile(os.path.join(p, "Manifest.db")):
            cands.append((backup_date(p), p))
    if not cands:
        sys.exit(f"Nenhum backup com Manifest.db em {BACKUP_ROOT}")
    cands.sort()
    print(f"Backups encontrados: {len(cands)}")
    for d, p in cands:
        print(f"  {fmt(d)}  {os.path.basename(p)}")
    return [p for _, p in cands]  # do mais antigo para o mais recente


def backup_date(path):
    info = os.path.join(path, "Info.plist")
    try:
        with open(info, "rb") as f:
            d = plistlib.load(f).get("Last Backup Date")
        if isinstance(d, dt.datetime):
            return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    except Exception:
        pass
    ts = os.path.getmtime(os.path.join(path, "Manifest.db"))
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc)


def check_not_encrypted(path):
    with open(os.path.join(path, "Manifest.plist"), "rb") as f:
        m = plistlib.load(f)
    enc = bool(m.get("IsEncrypted", False))
    lockdown = m.get("Lockdown", {})
    print(f"\nBackup: {path}")
    print(f"  Aparelho: {lockdown.get('DeviceName', '?')}  iOS {lockdown.get('ProductVersion', '?')}")
    print(f"  Data: {fmt(backup_date(path))}")
    print(f"  IsEncrypted: {enc}")
    return not enc


def require_not_encrypted(path):
    if not check_not_encrypted(path):
        sys.exit("O backup está CRIPTOGRAFADO. Faça outro no Finder com "
                 "'Criptografar backup local' desmarcado.")


# ---------------------------------------------------------------- auxiliares
def copy_db_readonly(src, tmpdir, name):
    """Copia um banco SQLite (+ -wal/-shm) para tmpdir; ele é aberto lá."""
    dst = os.path.join(tmpdir, name)
    shutil.copyfile(src, dst)
    return dst


def physical_path(backup, file_id):
    return os.path.join(backup, file_id[:2], file_id)


def manifest_mtime(blob):
    """LastModified do blob NSKeyedArchiver da tabela Files."""
    try:
        objs = plistlib.loads(blob)["$objects"]
        for o in objs:
            if isinstance(o, dict) and "LastModified" in o:
                return dt.datetime.fromtimestamp(o["LastModified"], dt.timezone.utc)
    except Exception:
        pass
    return None


def folder_key(rel):
    d = os.path.dirname(rel)
    # Thumbnails/V2/DCIM/100APPLE/IMG_0001.HEIC/5005.JPG -> uma pasta por imagem; agrupa numa só
    if "/Thumbnails/V2/" in rel:
        d = os.path.dirname(d)
    return d


# ---------------------------------------------------------------- passo 2
def list_photo_files(backup, tmpdir):
    db = copy_db_readonly(os.path.join(backup, "Manifest.db"), tmpdir, "Manifest.db")
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    where = " OR ".join("relativePath LIKE ?" for _ in KEYWORDS)
    rows = con.execute(
        f"SELECT fileID, domain, relativePath, flags, file FROM Files WHERE {where}",
        [f"%{k}%" for k in KEYWORDS]).fetchall()
    con.close()
    files = [r for r in rows if r[3] == 1]  # flags 1 = arquivo, 2 = pasta, 4 = link simbólico

    print(f"\n=== Manifest.db: {len(rows)} entradas ({len(files)} arquivos) com "
          f"{', '.join(KEYWORDS)} ===")
    by_kw = collections.Counter()
    for r in files:
        for k in KEYWORDS:
            if k in r[2]:
                by_kw[k] += 1
    print("Por palavra-chave (um arquivo pode casar com mais de uma):")
    for k in KEYWORDS:
        print(f"  {k:<15} {by_kw[k]:>7}")
    by_dir = collections.Counter(f"{r[1]}:{folder_key(r[2])}" for r in files)
    print("Por pasta:")
    for d, n in sorted(by_dir.items()):
        print(f"  {n:>7}  {d}")
    return files


def list_app_media(backup, tmpdir):
    """Fotos/vídeos de outros apps (fora do CameraRollDomain)."""
    con = sqlite3.connect(f"file:{os.path.join(tmpdir, 'Manifest.db')}?mode=ro", uri=True)
    where = " OR ".join("lower(relativePath) LIKE ?" for _ in MEDIA_EXT)
    rows = con.execute(
        f"SELECT fileID, domain, relativePath, flags, file FROM Files "
        f"WHERE flags = 1 AND domain != 'CameraRollDomain' AND ({where})",
        [f"%{e}" for e in MEDIA_EXT]).fetchall()
    con.close()
    print(f"\n=== Outros apps: {len(rows)} fotos/vídeos ===")
    for d, n in collections.Counter(r[1] for r in rows).most_common():
        print(f"  {n:>7}  {d}")
    return rows


CLEAN_RE = re.compile(r"(?:IMG_E?|VID_|MVI_|DSCN?_?|PHOTO_|RPReplay_|FullSizeRender|"
                      r"[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12})"
                      r"[\w\-]*\.\w+$", re.I)
NAME_RE = re.compile(rb"[A-Za-z0-9_\-]{3,60}\.(?:heic|heif|jpe?g|png|gif|mov|mp4|m4v|dng)\b", re.I)


def residual_names(raw_paths, live):
    """Procura nomes de arquivo nos BYTES brutos do Photos.sqlite e do -wal
    (inclusive páginas livres) que não pertencem a nenhum item atual."""
    live_l = {n.lower() for n in live}
    found = collections.Counter()
    for p in raw_paths:
        with open(p, "rb") as f:  # somente leitura
            data = f.read()
        for m in NAME_RE.finditer(data):
            n = m.group().decode("ascii", "replace")
            # no SQLite os textos ficam colados (ex.: "100APPLEIMG_0001.HEIC"):
            # recorta o nome no padrão do iPhone quando possível
            c = CLEAN_RE.search(n)
            n = c.group() if c else n
            nl = n.lower()
            if nl in live_l or any(nl.endswith(x) for x in live_l):
                continue
            found[n] += 1
    return sorted(found)


# ---------------------------------------------------------------- passo 3
def query_trashed(backup, files, tmpdir):
    main = [r for r in files if r[2].endswith("PhotoData/Photos.sqlite")]
    if not main:
        print("\nPhotos.sqlite não encontrado no backup "
              "(comum quando Fotos do iCloud está ativado).")
        return {}, [], []
    src = main[0]
    ids = {r[2]: r[0] for r in files}
    db = copy_db_readonly(physical_path(backup, src[0]), tmpdir, "Photos.sqlite")
    raw = [db + ".bruto"]
    shutil.copyfile(db, raw[0])  # cópia intacta para a busca de nomes residuais
    for suf in ("-wal", "-shm"):
        fid = ids.get(src[2] + suf)
        if fid and os.path.exists(physical_path(backup, fid)):
            shutil.copyfile(physical_path(backup, fid), db + suf)
            if suf == "-wal":
                raw.append(db + "-wal.bruto")
                shutil.copyfile(db + suf, raw[-1])

    con = sqlite3.connect(db)  # cópia temporária; o WAL pode ser aplicado só nela
    tables = {t for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    table = "ZASSET" if "ZASSET" in tables else "ZGENERICASSET"  # iOS <= 13
    cols = {c[1] for c in con.execute(f"PRAGMA table_info({table})")}
    if "ZTRASHEDSTATE" not in cols:
        print(f"\n{table} não tem a coluna ZTRASHEDSTATE; pulando o passo 3.")
        con.close()
        return {}, [], []

    orig = "NULL"
    join = ""
    if "ZADDITIONALASSETATTRIBUTES" in tables:
        acols = {c[1] for c in con.execute("PRAGMA table_info(ZADDITIONALASSETATTRIBUTES)")}
        if {"ZORIGINALFILENAME", "ZASSET"} <= acols:
            orig = "AA.ZORIGINALFILENAME"
            join = "LEFT JOIN ZADDITIONALASSETATTRIBUTES AA ON AA.ZASSET = A.Z_PK"
    tdate = "A.ZTRASHEDDATE" if "ZTRASHEDDATE" in cols else "NULL"

    q = f"""SELECT A.ZDIRECTORY, A.ZFILENAME, {orig}, A.ZDATECREATED, {tdate},
                   A.ZKIND, A.ZTRASHEDSTATE
            FROM {table} A {join}"""
    assets = {}
    trashed = []
    for d, fn, ofn, created, tdel, kind, ts in con.execute(q):
        if not fn:
            continue
        info = {
            "dir": d or "", "file": fn, "orig": ofn or fn,
            "created": apple_ts(created), "trashed_at": apple_ts(tdel),
            "kind": "vídeo" if kind == 1 else "foto", "trashed": ts == 1,
        }
        assets[f"Media/{info['dir']}/{fn}"] = info
        if ts == 1:
            trashed.append(info)
    con.close()

    trashed.sort(key=lambda a: a["created"] or APPLE_EPOCH)
    print(f"\n=== {table}: {len(assets)} itens, {len(trashed)} em "
          "Recentemente eliminados (ZTRASHEDSTATE = 1) ===")
    if trashed:
        print(f"  {'Nome original':<28} {'Arquivo':<22} {'Tipo':<6} "
              f"{'Criado':<19}  {'Eliminado':<19}")
        for a in trashed:
            print(f"  {a['orig'][:28]:<28} {a['file'][:22]:<22} {a['kind']:<6} "
                  f"{fmt(a['created']):<19}  {fmt(a['trashed_at']):<19}")

    live = {a["file"] for a in assets.values()} | {a["orig"] for a in assets.values()}
    residual = residual_names(raw, live)
    print(f"\n=== Nomes residuais no Photos.sqlite (fotos que não existem mais): "
          f"{len(residual)} ===")
    for n in residual[:50]:
        print(f"  {n}")
    if len(residual) > 50:
        print(f"  ... e mais {len(residual) - 50} (lista completa em nomes_residuais.txt)")
    return assets, trashed, residual


# ---------------------------------------------------------------- passo 4
def asset_for(rel, assets):
    """Liga um relativePath (original ou miniatura V2) ao seu registro em ZASSET."""
    if rel in assets:
        return assets[rel], False
    marker = "Media/PhotoData/Thumbnails/V2/"
    if rel.startswith(marker):
        key = "Media/" + os.path.dirname(rel[len(marker):])
        if key in assets:
            return assets[key], True
    return None, "/Thumbnails/" in rel


def unique(path):
    base, ext = os.path.splitext(path)
    i = 1
    while os.path.exists(path):
        path = f"{base}_{i}{ext}"
        i += 1
    return path


def copy_media(backup, files, assets, out, dry, stats=None, app_media=False):
    if stats is None:
        stats = {"found": 0, "copied": 0, "missing": 0, "thumbs": 0,
                 "trashed_files": 0, "orphans": 0, "apps": 0, "dates": []}
    for fid, domain, rel, flags, blob in files:
        ext = os.path.splitext(rel)[1].lower()
        if ext not in MEDIA_EXT and ext not in THUMB_RAW_EXT:
            continue
        stats["found"] += 1
        a, is_thumb = (None, False) if app_media else asset_for(rel, assets)
        is_thumb = is_thumb or ext in THUMB_RAW_EXT
        if is_thumb:
            stats["thumbs"] += 1
        orphan = (not app_media and a is None and bool(assets)
                  and ext not in THUMB_RAW_EXT)
        if orphan:
            stats["orphans"] += 1
        if app_media:
            stats["apps"] += 1
        trashed = bool(a and a["trashed"])
        if trashed:
            stats["trashed_files"] += 1
        when = (a and a["created"]) or manifest_mtime(blob)
        if when:
            stats["dates"].append(when)

        src = physical_path(backup, fid)
        if not os.path.exists(src):
            stats["missing"] += 1
            continue
        if dry:
            continue
        sub = ("recentemente_eliminados" if trashed else "biblioteca") + ("/miniaturas" if is_thumb else "/originais")
        if orphan:
            sub = "sem_registro" + ("/miniaturas" if is_thumb else "/originais")
        if ext in THUMB_RAW_EXT and not a:
            sub = "miniaturas_ithmb"
        if app_media:
            sub = "outros_apps/" + domain.replace("/", "_")
        name = a["orig"] if a else os.path.basename(rel)
        if is_thumb and ext not in THUMB_RAW_EXT:
            # IMG_0001.HEIC + 5005.JPG -> IMG_0001.HEIC__thumb_5005.JPG
            name = f"{os.path.splitext(name)[0]}__thumb_{os.path.basename(rel)}"
        dst_dir = os.path.join(out, sub)
        os.makedirs(dst_dir, exist_ok=True)
        dst = unique(os.path.join(dst_dir, name))
        shutil.copy2(src, dst)  # apenas lê do backup
        if when:
            t = when.timestamp()
            os.utime(dst, (t, t))
        stats["copied"] += 1
    return stats


# ---------------------------------------------------------------- principal
def audit_one(backup, out, args):
    with tempfile.TemporaryDirectory(prefix="photo_audit_") as tmp:
        files = list_photo_files(backup, tmp)
        assets, trashed, residual = query_trashed(backup, files, tmp)
        apps = list_app_media(backup, tmp) if args.outros_apps else []
    print(f"\n=== Copiando mídia para {out} {'(dry-run: nada copiado)' if args.dry_run else ''} ===")
    s = copy_media(backup, files, assets, out, args.dry_run)
    if apps:
        copy_media(backup, apps, {}, out, args.dry_run, stats=s, app_media=True)
    if residual and not args.dry_run:
        os.makedirs(out, exist_ok=True)
        with open(os.path.join(out, "nomes_residuais.txt"), "w") as f:
            f.write("\n".join(residual) + "\n")

    d = s["dates"]
    print(f"\n================ RESUMO ({os.path.basename(backup)}) ================")
    print(f"Arquivos no Manifest (PhotoData/Thumbnails/DCIM): {len(files)}")
    print(f"Arquivos de mídia/miniatura encontrados:   {s['found']}")
    print(f"  copiados para {out}: {s['copied']}")
    print(f"  ausentes no backup (fileID não existe):   {s['missing']}")
    print(f"Itens em Recentemente eliminados:          {len(trashed)}")
    print(f"  arquivos deles no backup (orig.+miniat.): {s['trashed_files']}")
    print(f"Miniaturas:                                {s['thumbs']}")
    print(f"Sem registro no Photos.sqlite (vestígios): {s['orphans']}")
    print(f"Nomes residuais de fotos apagadas:         {len(residual)}")
    if args.outros_apps:
        print(f"Fotos/vídeos de outros apps:               {s['apps']}")
    print(f"Data mais antiga:                          {fmt(min(d)) if d else '-'}")
    print(f"Data mais recente:                         {fmt(max(d)) if d else '-'}")
    return s


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--backup-dir", help="pasta de um backup específico (<UDID>)")
    ap.add_argument("--out", default=os.path.expanduser("~/Desktop/photo_audit"),
                    help="pasta de saída")
    ap.add_argument("--dry-run", action="store_true", help="só lista, não copia")
    ap.add_argument("--todos-backups", action="store_true",
                    help="analisa todos os backups, não só o mais recente")
    ap.add_argument("--outros-apps", action="store_true",
                    help="inclui fotos/vídeos de outros apps (WhatsApp, Mensagens...)")
    args = ap.parse_args()

    if args.backup_dir:
        backups = [os.path.abspath(args.backup_dir)]
    else:
        backups = find_backups()
        if not args.todos_backups:
            backups = backups[-1:]
    out = os.path.abspath(args.out)
    for b in backups:
        if out.startswith(os.path.abspath(os.path.dirname(b))):
            sys.exit("A pasta de saída não pode ficar dentro da pasta de backups.")

    if len(backups) == 1:
        require_not_encrypted(backups[0])
        audit_one(backups[0], out, args)
    else:
        for b in backups:
            if not check_not_encrypted(b):
                print("  -> criptografado, pulando.")
                continue
            sub = f"{fmt(backup_date(b))[:10]}_{os.path.basename(b)[:12]}"
            audit_one(b, os.path.join(out, sub), args)
    print("\nO backup não foi modificado.")


if __name__ == "__main__":
    main()
