#!/usr/bin/env python3
"""
photo_audit.py - auditoria SOMENTE LEITURA de fotos/miniaturas num backup local
(não criptografado) do iPhone feito pelo Finder no macOS.

Uso (no Mac, no Terminal):
    python3 photo_audit.py                       # backup mais recente, saída em ~/Desktop/photo_audit
    python3 photo_audit.py --backup-dir PATH     # uma pasta de backup específica (<UDID>)
    python3 photo_audit.py --out PATH            # outra pasta de saída
    python3 photo_audit.py --dry-run             # só lista e resume, não copia nada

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
def find_latest_backup():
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
    return cands[-1][1]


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
    if enc:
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


# ---------------------------------------------------------------- passo 3
def query_trashed(backup, files, tmpdir):
    main = [r for r in files if r[2].endswith("PhotoData/Photos.sqlite")]
    if not main:
        print("\nPhotos.sqlite não encontrado no backup "
              "(comum quando Fotos do iCloud está ativado).")
        return {}, []
    src = main[0]
    ids = {r[2]: r[0] for r in files}
    db = copy_db_readonly(physical_path(backup, src[0]), tmpdir, "Photos.sqlite")
    for suf in ("-wal", "-shm"):
        fid = ids.get(src[2] + suf)
        if fid and os.path.exists(physical_path(backup, fid)):
            shutil.copyfile(physical_path(backup, fid), db + suf)

    con = sqlite3.connect(db)  # cópia temporária; o WAL pode ser aplicado só nela
    tables = {t for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    table = "ZASSET" if "ZASSET" in tables else "ZGENERICASSET"  # iOS <= 13
    cols = {c[1] for c in con.execute(f"PRAGMA table_info({table})")}
    if "ZTRASHEDSTATE" not in cols:
        print(f"\n{table} não tem a coluna ZTRASHEDSTATE; pulando o passo 3.")
        con.close()
        return {}, []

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
    return assets, trashed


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


def copy_media(backup, files, assets, out, dry):
    stats = {"found": 0, "copied": 0, "missing": 0, "thumbs": 0,
             "trashed_files": 0, "dates": []}
    for fid, domain, rel, flags, blob in files:
        ext = os.path.splitext(rel)[1].lower()
        if ext not in MEDIA_EXT and ext not in THUMB_RAW_EXT:
            continue
        stats["found"] += 1
        a, is_thumb = asset_for(rel, assets)
        is_thumb = is_thumb or ext in THUMB_RAW_EXT
        if is_thumb:
            stats["thumbs"] += 1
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
        if ext in THUMB_RAW_EXT and not a:
            sub = "miniaturas_ithmb"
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
def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--backup-dir")
    ap.add_argument("--out", default=os.path.expanduser("~/Desktop/photo_audit"))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    backup = os.path.abspath(args.backup_dir) if args.backup_dir else find_latest_backup()
    check_not_encrypted(backup)

    with tempfile.TemporaryDirectory(prefix="photo_audit_") as tmp:
        files = list_photo_files(backup, tmp)
        assets, trashed = query_trashed(backup, files, tmp)
    out = os.path.abspath(args.out)
    if out.startswith(os.path.abspath(backup)):
        sys.exit("A pasta de saída não pode ficar dentro do backup.")
    print(f"\n=== Copiando mídia para {out} {'(dry-run: nada copiado)' if args.dry_run else ''} ===")
    s = copy_media(backup, files, assets, out, args.dry_run)

    d = s["dates"]
    print("\n================ RESUMO ================")
    print(f"Arquivos no Manifest (PhotoData/Thumbnails/DCIM): {len(files)}")
    print(f"Arquivos de mídia/miniatura encontrados:   {s['found']}")
    print(f"  copiados para {out}: {s['copied']}")
    print(f"  ausentes no backup (fileID não existe):   {s['missing']}")
    print(f"Itens em Recentemente eliminados:          {len(trashed)}")
    print(f"  arquivos deles no backup (orig.+miniat.): {s['trashed_files']}")
    print(f"Miniaturas:                                {s['thumbs']}")
    print(f"Data mais antiga:                          {fmt(min(d)) if d else '-'}")
    print(f"Data mais recente:                         {fmt(max(d)) if d else '-'}")
    print("O backup não foi modificado.")


if __name__ == "__main__":
    main()
