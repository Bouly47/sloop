#!/usr/bin/env python3
"""Sloop : une interface locale simple pour enregistrer et envoyer son travail.

Créé par Nordily (Alain Boily). © 2026 Nordily.

Lancer :  double-clic sur Sloop.pyw (sans terminal)
Requis :  Python 3.8+ et Git 2.26+. Aucun paquet à installer.
"""
import base64
import filecmp
import html
import json
import os
import re
import secrets
import shutil
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

VERSION = "1.10.38"
AUTONOME = bool(getattr(sys, "frozen", False))    # application fabriquée avec PyInstaller
CONFIG = Path(os.environ.get("DEPOT_GIT_CONFIG", Path.home() / ".depot-git.json"))
CORBEILLE = CONFIG.parent / "Corbeille Depot Git"
PORT = int(os.environ.get("DEPOT_GIT_PORT", "8765"))
TOKEN = (os.environ.get("DEPOT_GIT_JETON") or "") if len(os.environ.get("DEPOT_GIT_JETON") or "") >= 32 else secrets.token_urlsafe(24)
LOCK = threading.Lock()
MAX_DIFF = 200_000
BIG_FILE = 50 * 1024 * 1024


class Erreur(Exception):
    pass


# ---------- Git ----------

def git(cwd, *args, data=None, check=True, timeout=300, index=None, muet=False, extra=None):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_LITERAL_PATHSPECS="1",
               GIT_EDITOR="true", LC_ALL="C", LANGUAGE="C")
    if index:
        env["GIT_INDEX_FILE"] = index
    if extra:
        env.update(extra)
    if muet:    # aucune fenêtre de connexion
        env.update(GCM_INTERACTIVE="never", GIT_ASKPASS="", SSH_ASKPASS="")
        args = ("-c", "credential.interactive=false", *args)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    kw = {"input": data} if data is not None else {"stdin": subprocess.DEVNULL}
    commande = next((a for a in args if not a.startswith("-") and "=" not in a), "")
    if commande in RESEAU:
        return _git_arretable(cwd, args, data, check, timeout, env, flags)
    try:
        r = subprocess.run(["git", "-c", "core.quotepath=false",
                            "-c", "user.useConfigOnly=true", *args], cwd=cwd,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           env=env, timeout=timeout, creationflags=flags, **kw)
    except FileNotFoundError:
        raise Erreur("Git n'est pas installé, ou ce dossier n'existe plus.")
    except subprocess.TimeoutExpired:
        raise Erreur("Git n'a pas répondu à temps. Vérifiez votre connexion et votre authentification.")
    out = r.stdout.decode("utf-8", "replace")
    err = r.stderr.decode("utf-8", "replace")
    if check and r.returncode:
        raise Erreur(expliquer((err + "\n" + out).strip()))
    return out if check else (r.returncode, out, err)


RESEAU = ("fetch", "pull", "push", "clone", "ls-remote", "submodule")
EN_COURS = set()
VERROU_ARRET = threading.Lock()
ARRET = {"demande": False}
NON_SAUVES = {"quand": 0.0, "fichiers": []}   # fichiers ouverts dans VS Code avec des changements pas encore sauvegardés
MSG_ARRET = "Vous avez arrêté l'opération. Rien n'est abîmé : vous pouvez la recommencer quand vous voulez."


def _git_arretable(cwd, args, data, check, timeout, env, flags):
    """Comme git(), pour les commandes qui passent par internet : le bouton « Arrêter » peut les interrompre."""
    if ARRET["demande"]:
        raise Erreur(MSG_ARRET)
    try:
        p = subprocess.Popen(["git", "-c", "core.quotepath=false", "-c", "user.useConfigOnly=true", *args], cwd=cwd,
                             stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, creationflags=flags,
                             start_new_session=os.name != "nt")
    except FileNotFoundError:
        raise Erreur("Git n'est pas installé, ou ce dossier n'existe plus.")
    with VERROU_ARRET:
        EN_COURS.add(p)
    try:
        sortie, erreur = p.communicate(data, timeout=timeout)
    except subprocess.TimeoutExpired:
        _tuer(p)
        try:
            p.communicate(timeout=20)
        except subprocess.TimeoutExpired:
            pass
        raise Erreur("Git n'a pas répondu à temps. Vérifiez votre connexion et votre authentification.")
    finally:
        with VERROU_ARRET:
            EN_COURS.discard(p)
    if getattr(p, "arrete", False):
        raise Erreur(MSG_ARRET)
    out = sortie.decode("utf-8", "replace")
    err = erreur.decode("utf-8", "replace")
    if check and p.returncode:
        raise Erreur(expliquer((err + "\n" + out).strip()))
    return out if check else (p.returncode, out, err)


def _tuer(p):
    """Arrête le programme et tout ce qu'il a lancé (sous Windows, Git lance d'autres programmes pour internet)."""
    fait = False
    try:
        if os.name == "nt":
            fait = subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=20,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode == 0
        else:
            os.killpg(p.pid, 9)
            fait = True
    except (OSError, ProcessLookupError, subprocess.SubprocessError):
        pass
    if not fait:
        try:
            p.kill()
        except OSError:
            pass


def _cloner(parent, url, nom):
    """Copie un dépôt ; si la copie est arrêtée ou échoue, le dossier à moitié rempli est retiré."""
    cible = Path(parent, nom)
    neuf = not os.path.lexists(cible)
    try:
        git(parent, "clone", "--recurse-submodules", "--", url, nom, timeout=1800)
    except Erreur:
        if neuf and cible.is_dir():
            shutil.rmtree(cible, ignore_errors=True)
        raise


def arreter():
    """Interrompt les envois, récupérations et copies en cours."""
    ARRET["demande"] = True
    with VERROU_ARRET:
        liste = list(EN_COURS)
    for p in liste:
        p.arrete = True
        _tuer(p)
    return {"stopped": len(liste)}


def expliquer(msg):
    m = msg.lower()
    cas = [
        (("fetch first", "non-fast-forward"),
         "Le serveur contient des changements que vous n'avez pas. Cliquez sur « Récupérer », puis sur « Envoyer »."),
        (("could not read username", "authentication failed", "permission denied (publickey", "terminal prompts disabled"),
         "Connexion refusée par le serveur. Connectez-vous une première fois dans un terminal avec « git push » (ou « gh auth login » pour GitHub), puis réessayez."),
        (("please tell me who you are", "no email was given", "no name was given", "unable to auto-detect email", "empty ident name"),
         "Git ne connaît pas encore votre nom. Ouvrez « Réglages » et indiquez votre nom et votre courriel."),
        (("could not resolve host", "unable to access", "connection timed out"),
         "Serveur injoignable. Vérifiez votre connexion internet et l'adresse distante."),
        (("repository not found", "does not appear to be a git repository"),
         "Dépôt distant introuvable. Vérifiez l'adresse dans « Réglages » et vos droits d'accès."),
        (("would be overwritten",),
         "Des fichiers non enregistrés seraient écrasés. Enregistrez-les d'abord, puis recommencez."),
        (("automatic merge failed", "conflict ("),
         "Les deux versions modifient les mêmes lignes. Corrigez les fichiers marqués « Conflit », puis enregistrez."),
        (("refusing to merge unrelated histories",),
         "Le dépôt distant et votre dossier n'ont pas d'historique commun. Vérifiez que l'adresse distante est la bonne."),
    ]
    for cles, texte in cas:
        if any(c in m for c in cles):
            return texte + "\n\nDétail de Git :\n" + msg
    return msg or "Git a signalé une erreur sans détail."


def racine(path):
    p = Path(path).expanduser()
    if not p.is_dir():
        raise Erreur("Ce dossier n'existe pas : " + str(p))
    code, out, _ = git(p, "rev-parse", "--show-toplevel", check=False)
    return str(Path(out.rstrip("\r\n"))) if code == 0 and out.strip() else None


def sans_option(v, nom):
    v = (v or "").strip()
    if not v or v.startswith("-"):
        raise Erreur(nom + " : valeur invalide.")
    return v


def branche(repo):
    code, out, _ = git(repo, "symbolic-ref", "--short", "-q", "HEAD", check=False)
    return out.strip() if code == 0 else None


def a_commit(repo):
    return git(repo, "rev-parse", "--verify", "-q", "HEAD", check=False)[0] == 0


def en_fusion(repo):
    return git(repo, "rev-parse", "--verify", "-q", "MERGE_HEAD", check=False)[0] == 0


def distant(repo):
    noms = git(repo, "remote").split()
    if not noms:
        return None, ""
    nom = "origin" if "origin" in noms else noms[0]
    return nom, git(repo, "remote", "get-url", nom).strip()


SENSIBLES = (".pem", ".key", ".p12", ".pfx", ".keystore")


def alerte(repo, p):
    if p.endswith("/"):
        return "Ce dossier contient son propre dépôt Git"
    n = os.path.basename(p).lower()
    if ((n == ".env" or n.startswith(".env.")) and not n.endswith((".example", ".sample", ".template"))) \
            or n.endswith(SENSIBLES) or n in ("id_rsa", "id_ed25519", "credentials.json"):
        return "Peut contenir un secret"
    try:
        if os.path.getsize(os.path.join(repo, p)) > BIG_FILE:
            return "Fichier de plus de 50 Mo"
    except OSError:
        pass
    return ""


def revenir(repo, h):
    """Remet tout le projet comme il était à un enregistrement passé.
    Rien n'est effacé de l'historique : le retour en arrière apparaît dans « Changements »,
    à enregistrer et envoyer comme n'importe quel changement."""
    if not isinstance(h, str) or not re.fullmatch(r"[0-9a-f]{4,40}", h):
        raise Erreur("Enregistrement inconnu.")
    if en_fusion(repo):
        raise Erreur("Terminez d'abord la fusion en cours.")
    if fichiers(repo):
        raise Erreur("Enregistrez ou retirez d'abord vos changements en cours (y compris ceux retirés de la liste) : ils seraient remplacés.")
    code, out, _ = git(repo, "rev-parse", "--verify", "--quiet", h + "^{commit}", check=False)
    if code != 0:
        raise Erreur("Enregistrement inconnu.")
    cible, tete = out.strip(), git(repo, "rev-parse", "HEAD").strip()
    if cible == tete:
        raise Erreur("Le projet est déjà à cette version.")
    ajoutes = [p for p in git(repo, "diff", "--name-only", "-z", "--no-renames", "--diff-filter=A", cible, "HEAD").split("\0") if p]
    git(repo, "restore", "--source=" + cible, "--worktree", "--", ".")
    res = {"trash": ""}
    if ajoutes:
        res = supprimer(repo, ajoutes)
    e = etat(repo)
    return {"state": e, "removed": len(ajoutes), "trash": res.get("trash", "")}


def fichiers(repo):
    parts = git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all").split("\0")
    res, i = [], 0
    while i < len(parts):
        e = parts[i]
        i += 1
        if not e:
            continue
        xy, p, ancien = e[:2], e[3:], None
        if "R" in xy or "C" in xy:
            ancien = parts[i]
            i += 1
        if "U" in xy or xy in ("AA", "DD"):
            etat = "conflit"
        elif xy == "??" or "A" in xy:
            etat = "nouveau"
        elif "R" in xy:
            etat = "renomme"
        elif "D" in xy:
            etat = "supprime"
        else:
            etat = "modifie"
        res.append({"path": p, "old": ancien, "state": etat, "warn": alerte(repo, p)})
    return res


def etat(repo):
    tous = fichiers(repo)
    masques = set(lire_masques(repo))
    utiles = masques & {f["path"] for f in tous if f["state"] != "conflit"}
    if utiles != masques:
        ecrire_masques(repo, utiles)
    b = branche(repo)
    nom, url = distant(repo)
    avance = retard = 0
    suivi = False
    code, out, _ = git(repo, "rev-list", "--left-right", "--count", "HEAD...@{upstream}", check=False)
    if code == 0:
        suivi = True
        avance, retard = map(int, out.split())
    elif a_commit(repo):
        avance = int(git(repo, "rev-list", "--count", "HEAD", *(["--not", "--remotes=" + nom] if nom else [])))
    journal = []
    if a_commit(repo):
        out = git(repo, "log", "-60", "-z", "--topo-order", "--date=format:%Y-%m-%d %H:%M", "--decorate-refs=refs/tags",
                  "--decorate-refs=refs/heads", "--decorate-refs=refs/remotes", "--decorate-refs-exclude=refs/remotes/*/HEAD",
                  "--format=%h%x1f%H%x1f%P%x1f%an%x1f%ad%x1f%D%x1f%s%x1f%B")
        for l in out.split("\0"):
            if l:
                h, full, par, a, d, deco, s, corps = l.strip("\n").split("\x1f", 7)
                refs = [x.strip() for x in deco.split(",") if x.strip()]
                tags = [x[5:] for x in refs if x.startswith("tag: ")]
                heads = [x.replace("HEAD -> ", "") for x in refs if not x.startswith("tag: ") and x != "HEAD"]
                journal.append({"hash": h, "full": full, "parents": par.split(), "author": a, "date": d, "subject": s,
                                "body": corps.strip(), "tags": tags, "heads": heads})
    return {
        "repo": repo, "title": titre(repo), "branch": b, "remote": url, "tracking": suivi,
        "ahead": avance, "behind": retard, "log": journal, "backup": dossier_sauvegarde(repo),
        "files": [f for f in tous if f["path"] not in utiles], "hidden": sorted(utiles),
        "branches": git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads").splitlines(),
        "merging": en_fusion(repo), "bisect": recherche_etat(repo), "unsaved": _non_sauves(repo),
        "name": git(repo, "config", "user.name", check=False)[1].strip(),
        "email": git(repo, "config", "user.email", check=False)[1].strip(),
        "ghuser": compte_du_depot(repo),
    }


def _vue(espaces, contexte):
    """Options d'affichage des changements : ignorer les espaces, nombre de lignes autour (-1 = tout le fichier)."""
    try:
        n = int(contexte if contexte is not None else 3)
    except (TypeError, ValueError):
        n = 3
    if n < 0 or n > 100000:
        n = 100000
    return (["--ignore-all-space"] if espaces else []) + ["-U%d" % n]


def voir(repo, path, espaces=False, contexte=3):
    f = next((x for x in fichiers(repo) if x["path"] == path), None)
    if not f:
        raise Erreur("Ce fichier n'a plus de changement.")
    if f["state"] == "nouveau":
        plein = Path(repo, path)
        if plein.is_symlink() or not plein.is_file():
            return "(lien ou dossier : aperçu non disponible)"
        with open(plein, "rb") as h:
            brut = h.read(MAX_DIFF)
        if b"\0" in brut:
            return "(fichier binaire : aperçu non disponible)"
        return "\n".join("+" + l for l in brut.decode("utf-8", "replace").splitlines()) or "(fichier vide)"
    chemins = [path] + ([f["old"]] if f["old"] else [])
    base = ["HEAD"] if a_commit(repo) else ["--cached"]
    d = git(repo, "diff", "--no-color", "--no-ext-diff", "-M", *_vue(espaces, contexte), *base, "--", *chemins)
    if espaces and "@@" not in d and "Binary files" not in d:
        return "(Seuls des espaces ont changé dans ce fichier.)"
    return d[:MAX_DIFF] or "(aucune différence de contenu)"


def enregistrer(repo, paths, message, parties=None):
    message = (message or "").strip()
    if not message:
        raise Erreur("Écrivez un message qui décrit vos changements.")
    actuels = {f["path"]: f for f in fichiers(repo)}
    choisis = [p for p in paths if p in actuels]
    fusion = en_fusion(repo)
    if fusion:
        choisis += [p for p, f in actuels.items() if f["state"] == "conflit" and p not in choisis]
    if not choisis and not fusion:
        raise Erreur("Cochez au moins un fichier.")
    for p in choisis:
        if actuels[p]["state"] == "conflit":
            try:
                contenu = Path(repo, p).read_bytes()
            except OSError:
                continue
            if any(l.startswith(b"<<<<<<< ") for l in contenu.splitlines()):
                raise Erreur("Le conflit n'est pas encore corrigé dans : " + p)
    parties = {p: v for p, v in (parties or {}).items() if p in choisis and actuels[p]["state"] == "modifie"} if isinstance(parties, dict) and not fusion else {}
    if parties:
        return _enregistrer_lignes(repo, choisis, actuels, parties, message)
    tous = choisis + [actuels[p]["old"] for p in choisis if actuels[p]["old"]]
    index = set(git(repo, "ls-files", "-z").split("\0"))
    ajout = [p for p in tous if p in index or os.path.lexists(os.path.join(repo, p))]
    liste = ["--pathspec-from-file=-", "--pathspec-file-nul"]
    if ajout:
        git(repo, "add", "-A", *liste, data="\0".join(ajout).encode())
    if fusion:
        git(repo, "commit", "-m", message)
    else:
        git(repo, "commit", "-m", message, "--only", *liste, data="\0".join(tous).encode())


def _enregistrer_lignes(repo, choisis, actuels, parties, message):
    """Enregistre les fichiers cochés ; pour ceux de « parties », seulement les lignes cochées."""
    b = branche(repo)
    if not b or not a_commit(repo):
        raise Erreur("Vous n'êtes sur aucune branche. Choisissez-en une d'abord.")
    entiers = [p for p in choisis if p not in parties]
    entiers += [actuels[p]["old"] for p in entiers if actuels[p]["old"]]
    ancien = git(repo, "rev-parse", "HEAD").strip()
    tmp = str(_gitdir(repo) / "sloop-index-tmp")
    vides = []
    try:
        git(repo, "read-tree", "HEAD", index=tmp)
        if entiers:
            git(repo, "add", "-A", "--pathspec-from-file=-", "--pathspec-file-nul", data="\0".join(entiers).encode(), index=tmp)
        for p, lignes in parties.items():
            tete, m = _morceaux(repo, p)
            patch = _patch_lignes(tete, m, lignes)
            if not patch:
                vides.append(p)
                continue
            code = git(repo, "apply", "--cached", "--recount", "--whitespace=nowarn", "-", data=patch.encode("utf-8", "surrogateescape"), index=tmp, check=False)[0]
            if code:
                raise Erreur("Les lignes cochées de « %s » ne peuvent pas être enregistrées seules. Cochez toute la partie, ou enregistrez le fichier entier." % p)
        arbre = git(repo, "write-tree", index=tmp).strip()
    finally:
        Path(tmp).unlink(missing_ok=True)
    if arbre == git(repo, "rev-parse", "HEAD^{tree}").strip():
        raise Erreur("Cochez au moins une ligne.")
    neuf = git(repo, "commit-tree", arbre, "-p", ancien, "-F", "-", data=message.encode()).strip()
    git(repo, "update-ref", "-m", "sloop: lignes", "refs/heads/" + b, neuf, ancien)
    tous = entiers + list(parties)
    git(repo, "reset", "-q", "--pathspec-from-file=-", "--pathspec-file-nul", data="\0".join(tous).encode(), check=False)


def suivis(repo):
    return sorted({p for p in git(repo, "ls-files", "-z").split("\0") if p}, key=str.lower)


def details_suivis(repo):
    res = []
    for p in suivis(repo):
        try:
            st = os.lstat(os.path.join(repo, p))
            res.append({"path": p, "size": st.st_size, "mtime": st.st_mtime})
        except OSError:
            res.append({"path": p, "size": None, "mtime": None})
    return res


def apercu(repo, path):
    if path not in suivis(repo):
        raise Erreur("Ce fichier n'est plus dans le projet.")
    plein = Path(repo, path)
    if not plein.exists():
        return "(ce fichier n'est plus sur votre ordinateur)"
    if plein.is_symlink() or not plein.is_file():
        return "(lien ou dossier : aperçu non disponible)"
    with open(plein, "rb") as h:
        brut = h.read(MAX_DIFF)
    if b"\0" in brut:
        return "(image ou fichier binaire : aperçu non disponible)"
    return brut.decode("utf-8", "replace") or "(fichier vide)"


def retirer_du_depot(repo, paths):
    """Cesse de suivre des fichiers, sans les effacer de l'ordinateur, et l'enregistre."""
    connus = set(suivis(repo))
    paths = [p for p in paths if p in connus]
    if not paths:
        raise Erreur("Cochez au moins un fichier.")
    if en_fusion(repo) or any(f["state"] == "conflit" for f in fichiers(repo)):
        raise Erreur("Terminez d'abord la fusion en cours.")
    data = "\0".join(paths).encode()
    rm = ["rm", "-q", "-f", "--cached", "--ignore-unmatch", "--pathspec-from-file=-", "--pathspec-file-nul"]
    if a_commit(repo):
        # Index temporaire : les autres changements en cours ne sont pas touchés.
        with tempfile.TemporaryDirectory() as tmp:
            ix = os.path.join(tmp, "index")
            git(repo, "read-tree", "HEAD", index=ix)
            git(repo, *rm, data=data, index=ix)
            if git(repo, "diff", "--cached", "--quiet", check=False, index=ix)[0]:
                titre = T("Retire ") + (paths[0] if len(paths) == 1 else T("%d fichiers") % len(paths))
                git(repo, "commit", "-m", titre, index=ix)
    git(repo, *rm, data=data)
    ecrire_masques(repo, set(lire_masques(repo)) | set(paths))


def supprimer(repo, paths):
    """Déplace des fichiers dans la corbeille de l'application : rien n'est effacé pour de bon."""
    actuels = {f["path"]: f["state"] for f in fichiers(repo)}
    suivi = set(suivis(repo))
    ignores = set(git(repo, "ls-files", "-z", "--others", "--ignored", "--exclude-standard").split("\0"))
    paths = [p for p in paths if p in actuels or p in suivi or p in ignores]
    if not paths:
        raise Erreur("Cochez au moins un fichier.")
    if en_fusion(repo) or "conflit" in actuels.values():
        raise Erreur("Terminez d'abord la fusion en cours.")
    base = CORBEILLE / (time.strftime("%Y-%m-%d %Hh%M %S") + " " + secrets.token_hex(2)) / Path(repo).name
    n = 0
    for p in paths:
        src = Path(repo, p)
        if not os.path.lexists(src) or (src.is_dir() and not src.is_symlink()):
            continue
        cible = base / p
        cible.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.move(str(src), str(cible))
        except OSError as e:
            raise Erreur("Impossible de supprimer « %s ». Il est peut-être ouvert dans un autre programme.\n"
                         "%d fichier(s) déjà déplacé(s) dans : %s\n%s" % (p, n, base, e))
        n += 1
    # Un fichier jamais enregistré ne doit pas rester annoncé dans l'index.
    tete = set(git(repo, "ls-tree", "-r", "-z", "--name-only", "HEAD").split("\0")) if a_commit(repo) else set()
    neufs = [p for p in paths if p in suivi and p not in tete]
    if neufs:
        git(repo, "rm", "-q", "-f", "--cached", "--ignore-unmatch", "--pathspec-from-file=-",
            "--pathspec-file-nul", data="\0".join(neufs).encode())
    return {"state": etat(repo), "trashed": n, "trash": str(base)}


def annuler_fichiers(repo, paths):
    """Remet des fichiers comme au dernier enregistrement. Votre version est d'abord copiée dans la corbeille."""
    actuels = {f["path"]: f for f in fichiers(repo)}
    paths = [p for p in (paths or []) if isinstance(p, str) and p in actuels]
    if not paths:
        raise Erreur("Choisissez au moins un fichier modifié.")
    if en_fusion(repo) or any(actuels[p]["state"] == "conflit" for p in paths):
        raise Erreur("Ce fichier est en conflit : utilisez plutôt « Régler ce conflit… ».")
    base = CORBEILLE / (time.strftime("%Y-%m-%d %Hh%M %S") + " " + secrets.token_hex(2)) / Path(repo).name
    copies = 0
    for p in paths:
        src = Path(repo, p)
        if src.is_file() or src.is_symlink():
            cible = base / p
            cible.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(src), str(cible), follow_symlinks=False)
            copies += 1
    neufs = [p for p in paths if actuels[p]["state"] == "nouveau"]
    suivis_ = [p for p in paths if actuels[p]["state"] != "nouveau"]
    anciens = [actuels[p]["old"] for p in suivis_ if actuels[p].get("old")]
    if a_commit(repo) and (suivis_ or anciens):
        tete = set(git(repo, "ls-tree", "-r", "-z", "--name-only", "HEAD").split("\0"))
        dans = [p for p in suivis_ + anciens if p in tete]
        hors = [p for p in suivis_ if p not in tete]
        if dans:
            git(repo, "restore", "--source=HEAD", "--staged", "--worktree", "--pathspec-from-file=-", "--pathspec-file-nul",
                data="\0".join(dans).encode())
        neufs += hors
    for p in neufs:
        git(repo, "rm", "-q", "-f", "--cached", "--ignore-unmatch", "--", p, check=False)
        f = Path(repo, p)
        try:
            if f.is_file() or f.is_symlink():
                f.unlink()
        except OSError as e:
            raise Erreur("Impossible de retirer « %s ». Il est peut-être ouvert dans un autre programme.\n%s" % (p, e))
    return {"state": etat(repo), "trash": str(base) if copies else "", "count": len(paths)}


def _garder_inverse(morceau, garder):
    """Le même morceau, vu depuis le fichier actuel : seules les lignes choisies (+ ou -) seront remises comme avant."""
    lignes = morceau.rstrip("\n").split("\n")
    sortie, change, garde_prec = [lignes[0]], False, True
    for i, l in enumerate(lignes[1:]):
        if l.startswith("+"):
            sortie.append(l if i in garder else " " + l[1:])
            change = change or i in garder
            garde_prec = True
        elif l.startswith("-"):
            if i in garder:
                sortie.append(l)
                change = True
                garde_prec = True
            else:
                garde_prec = False
        elif l.startswith("\\"):
            if garde_prec:
                sortie.append(l)
        else:
            sortie.append(l)
            garde_prec = True
    return ("\n".join(sortie) + "\n") if change else ""


def _remettre_morceaux(donnees, corps):
    """Applique les morceaux à l'envers sur le fichier, sans « git apply » : les fins de ligne du fichier
    (\\n ou \\r\\n de Windows) sont gardées, et les lignes remises prennent les mêmes."""
    lignes = donnees.splitlines(keepends=True)
    fin = b"\r\n" if b"\r\n" in donnees else b"\n"
    nu = lambda b: b.rstrip(b"\r\n")
    morceaux, cur = [], None
    for l in corps.split("\n"):
        m = re.match(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", l)
        if m:
            cur = [int(m.group(1)) - (0 if m.group(2) == "0" else 1), []]
            morceaux.append(cur)
        elif cur is not None and l[:1] in (" ", "+", "-", "\\"):
            cur[1].append(l)
    for debut, corps_m in sorted(morceaux, key=lambda x: -x[0]):   # du bas vers le haut : les numéros restent bons
        i, sortie = debut, []
        for n, l in enumerate(corps_m):
            if l[:1] == "\\":
                continue
            sans_fin = n + 1 < len(corps_m) and corps_m[n + 1][:1] == "\\"
            if l[:1] in (" ", "+"):
                if i >= len(lignes) or nu(lignes[i]) != nu(l[1:].encode("utf-8", "surrogateescape")):
                    raise ValueError("le fichier ne correspond plus")
                if l[:1] == " ":
                    sortie.append(lignes[i])
                i += 1
            else:   # « - » : ligne d'avant, à remettre
                sortie.append(nu(l[1:].encode("utf-8", "surrogateescape")) + (b"" if sans_fin else fin))
        if sortie and not sortie[-1].endswith(b"\n") and i < len(lignes):
            sortie[-1] += fin
        if i >= len(lignes) and sortie and corps_m and corps_m[-1][:1] != "\\" and lignes and not lignes[-1].endswith(b"\n") and sortie[-1].endswith(b"\n") and nu(sortie[-1]) == nu(lignes[-1]):
            sortie[-1] = nu(sortie[-1])
        lignes[debut:i] = sortie
    return b"".join(lignes)


def annuler_lignes(repo, chemin, lignes):
    """Remet seulement les lignes choisies comme au dernier enregistrement. Le fichier est d'abord copié dans la corbeille."""
    chemin = _chemin(repo, chemin)
    actuels = {f["path"]: f for f in fichiers(repo)}
    if chemin not in actuels or actuels[chemin]["state"] != "modifie":
        raise Erreur("Choisissez une ligne d'un fichier modifié.")
    tete, m = _morceaux(repo, chemin)
    par = {}
    for x in lignes if isinstance(lignes, list) else []:
        if isinstance(x, list) and len(x) == 2 and all(isinstance(v, int) and v >= 0 for v in x) and x[0] < len(m):
            par.setdefault(x[0], set()).add(x[1])
    corps = "".join(_garder_inverse(m[h], par[h]) for h in sorted(par))
    if not corps:
        raise Erreur("Aucune ligne à remettre.")
    base = CORBEILLE / (time.strftime("%Y-%m-%d %Hh%M %S") + " " + secrets.token_hex(2)) / Path(repo).name
    cible = base / chemin
    cible.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(str(Path(repo, chemin)), str(cible))
    f = Path(repo, chemin)
    try:
        nouveau = _remettre_morceaux(f.read_bytes(), corps)
    except ValueError:
        raise Erreur("Ces lignes ne peuvent pas être remises seules. Choisissez toute la partie, ou « Annuler mes changements ».")
    f.write_bytes(nouveau)
    _toucher(f)
    return {"state": etat(repo), "trash": str(base)}


def ouvrir_fichier(repo, chemin, mode):
    """Ouvre un fichier du projet dans son programme habituel, ou le montre dans l'explorateur de fichiers."""
    if not isinstance(chemin, str) or not chemin:
        raise Erreur("Fichier inconnu.")
    racine = Path(repo).resolve()
    cible = (racine / chemin).resolve()
    if racine != cible and racine not in cible.parents:
        raise Erreur("Ce fichier n'est pas dans le projet.")
    if mode == "edit" and not cible.is_file():
        raise Erreur("Ce fichier n'est plus sur votre ordinateur.")
    if mode == "reveal" and not cible.exists():
        cible = cible.parent
    if os.environ.get("DEPOT_GIT_SANS_OUVRIR"):
        return {"opened": str(cible), "mode": mode}
    try:
        if sys.platform == "win32":
            if mode == "reveal":
                subprocess.Popen(["explorer", "/select," + str(cible)] if cible.is_file() else ["explorer", str(cible)])
            elif cible.suffix.lower() in (".bat", ".cmd", ".ps1", ".py", ".pyw", ".vbs", ".js", ".wsf", ".exe", ".msi", ".com", ".scr", ".lnk", ".reg", ".hta"):
                try:
                    os.startfile(str(cible), "edit")
                except OSError:
                    subprocess.Popen(["notepad.exe", str(cible)])
            else:
                os.startfile(str(cible))
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(cible)] if mode == "reveal" else ["open", "-t", str(cible)]
                             if cible.suffix.lower() in (".sh", ".command", ".py", ".app") else ["open", str(cible)])
        else:
            subprocess.Popen(["xdg-open", str(cible.parent if mode == "reveal" and cible.is_file() else cible)])
    except OSError as e:
        raise Erreur("Impossible d'ouvrir ce fichier : " + str(e))
    return {"opened": str(cible), "mode": mode}


# --- Co-auteurs ---

def avec_coauteurs(message, liste):
    """Ajoute à la fin du message les lignes « Co-authored-by » que GitHub reconnaît."""
    message = (message or "").rstrip()
    lignes = []
    for c in liste if isinstance(liste, list) else []:
        nom = " ".join(str((c or {}).get("name") or "").split())[:100]
        mail = str((c or {}).get("email") or "").strip()[:200]
        if not nom or not re.fullmatch(r"[^\s<>@]+@[^\s<>@]+", mail) or any(x in nom for x in "<>"):
            raise Erreur("Co-auteur invalide : indiquez un nom et un courriel, par exemple « Marie Tremblay <marie@exemple.com> ».")
        l = "Co-authored-by: %s <%s>" % (nom, mail)
        if l not in lignes:
            lignes.append(l)
    if not lignes or not message:
        return message
    return message + "\n\n" + "\n".join(lignes)


def personnes(repo):
    """Les personnes qui ont déjà enregistré dans ce dépôt (pour choisir des co-auteurs)."""
    moi = git(repo, "config", "--get", "user.email", check=False)[1].strip().lower()
    vus, res = set(), []
    if a_commit(repo):
        for l in git(repo, "log", "-800", "--format=%aN%x1f%aE%n%(trailers:key=Co-authored-by,valueonly,separator=%x0a)").splitlines():
            if "\x1f" in l:
                nom, mail = l.split("\x1f", 1)
            else:
                m = re.fullmatch(r"\s*(.+?)\s*<([^<>]+)>\s*", l)
                if not m:
                    continue
                nom, mail = m[1], m[2]
            k = mail.strip().lower()
            if k and k != moi and k not in vus and "noreply" not in k.split("@")[0]:
                vus.add(k)
                res.append({"name": nom.strip(), "email": mail.strip()})
    return {"people": res[:60]}


# --- Images : l'ancienne et la nouvelle version ---

IMAGES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
          ".bmp": "image/bmp", ".ico": "image/x-icon", ".svg": "image/svg+xml", ".avif": "image/avif"}


def image(repo, path, ref):
    path = _chemin(repo, path)
    genre = IMAGES.get(Path(path).suffix.lower())
    if not genre:
        raise Erreur("Ce fichier n'est pas une image.")
    if ref:
        code, _, _ = git(repo, "cat-file", "-e", "%s:%s" % (_commit(repo, ref), path), check=False)
        if code:
            return {"missing": True}
        r = subprocess.run(["git", "cat-file", "blob", "%s:%s" % (_commit(repo, ref), path)], cwd=repo,
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        contenu = r.stdout
    else:
        f = Path(repo, path)
        if not f.is_file():
            return {"missing": True}
        contenu = f.read_bytes() if f.stat().st_size <= 20 * 1024 * 1024 else None
    if contenu is None or len(contenu) > 20 * 1024 * 1024:
        return {"toobig": True}
    return {"data": "data:%s;base64,%s" % (genre, base64.b64encode(contenu).decode()), "size": len(contenu)}


# --- Annuler la dernière action (Ctrl + Z) ---

ANNULABLES = ("commit", "commitparts", "amend", "undolast", "undo", "pick", "reorder", "brmerge", "pull", "branch",
              "tag", "brdelete", "brpurge", "brrename", "tagdelete", "switch", "discard", "trash", "drop", "stash", "stashdrop")
DOUX = ("commit", "commitparts", "amend", "undolast")     # les changements reviennent dans « Changements »
NOUVEAUX = ("commit", "commitparts", "amend", "undo", "pick", "reorder", "brmerge")


def _journal(repo):
    return Path(repo, git(repo, "rev-parse", "--git-dir").strip(), "sloop-annuler.json")


def _lire_journal(repo):
    try:
        j = json.loads(_journal(repo).read_text("utf-8"))
        return j if isinstance(j, dict) else {}
    except (OSError, ValueError):
        return {}


def _ecrire_journal(repo, j):
    j["undo"], j["redo"] = (j.get("undo") or [])[-30:], (j.get("redo") or [])[-30:]
    _journal(repo).write_text(json.dumps(j, ensure_ascii=False), "utf-8")


def _photo(repo):
    refs = {}
    for l in git(repo, "for-each-ref", "--format=%(refname)%00%(objectname)").splitlines():
        n, _, o = l.partition("\0")
        if n.startswith(("refs/heads/", "refs/tags/")):
            refs[n] = o
    sym = git(repo, "symbolic-ref", "-q", "HEAD", check=False)[1].strip()
    head = git(repo, "rev-parse", "-q", "--verify", "HEAD", check=False)[1].strip()
    pile = git(repo, "rev-parse", "-q", "--verify", "refs/stash", check=False)[1].strip()
    return {"refs": refs, "sym": sym, "head": head, "stash": pile}


def _court(t, n=60):
    t = " ".join(str(t or "").split("\n")[0].split())
    return t if len(t) <= n else t[:n - 1] + "…"


def _libelle(action, d, res):
    n = lambda k: len(d.get(k) or [])
    return {
        "commit": "l'enregistrement « %s »" % _court(d.get("message")),
        "commitparts": "l'enregistrement « %s »" % _court(d.get("message")),
        "amend": "la correction du dernier enregistrement",
        "undolast": "l'annulation du dernier enregistrement",
        "undo": "l'annulation d'un changement de l'historique",
        "pick": "la prise d'un enregistrement d'une autre branche",
        "reorder": "la réorganisation des enregistrements",
        "brmerge": "la fusion de la branche « %s »" % _court(d.get("branch")),
        "pull": "la récupération depuis GitHub",
        "branch": "la création de la branche « %s »" % _court(d.get("branch")),
        "tag": "la création de l'étiquette « %s »" % _court(d.get("name")),
        "brdelete": "la suppression de la branche « %s »" % _court(d.get("branch")),
        "brpurge": "la suppression de %d branche(s) déjà fusionnée(s)" % len(res.get("deleted") or []),
        "brrename": "le renommage de la branche « %s »" % _court(d.get("branch")),
        "tagdelete": "la suppression de l'étiquette « %s »" % _court(d.get("name")),
        "switch": "le passage à la branche « %s »" % _court(d.get("branch")),
        "discard": "l'annulation des changements de %d fichier(s)" % n("paths"),
        "trash": "la suppression de %d fichier(s)" % n("paths"),
        "drop": "l'ajout de %d fichier(s) glissé(s)" % len(res.get("select") or []),
        "stash": "la mise de côté de vos changements",
        "stashdrop": "la suppression de changements mis de côté",
    }[action]


def noter_action(repo, action, d, avant, res):
    """Après une action réussie, garde de quoi la défaire."""
    if not isinstance(res, dict) or res.get("error") or (action == "drop" and d.get("check")):
        return res
    apres = _photo(repo)
    e = {"action": action, "label": _libelle(action, d, res), "t": time.time(), "avant": avant, "apres": apres,
         "d": {k: d.get(k) for k in ("paths", "branch", "branches", "to", "name", "hash", "message", "remote", "force") if k in d}}
    if action in ("discard", "trash"):
        e["trash"] = res.get("trash") or ""
        e["etats"] = avant.get("etats") or {}
    elif action == "drop":
        if not res.get("count"):
            return res
        e["trash"], e["files"] = res.get("trash") or "", res.get("select") or []
    elif action == "stash":
        if apres["stash"] == avant["stash"]:
            return res
    elif action == "stashdrop":
        e["dropped"] = avant.get("dropped")
        if not e["dropped"]:
            return res
    elif apres["refs"] == avant["refs"] and apres["sym"] == avant["sym"] and apres["head"] == avant["head"]:
        return res      # rien n'a changé (par exemple une fusion arrêtée par un conflit)
    j = _lire_journal(repo)
    j.setdefault("undo", []).append(e)
    j["redo"] = []
    _ecrire_journal(repo, j)
    res["undo"] = e["label"]
    return res


def _sur_github(repo, sha):
    return bool(sha) and bool(git(repo, "branch", "-r", "--contains", sha, check=False)[1].strip())


def _remettre_refs(repo, depuis, vers, mode):
    """Remet les branches et étiquettes de « depuis » à leur état « vers » ; la branche ouverte avec reset."""
    ici = _photo(repo)
    if ici["sym"] != depuis["sym"] or ici["head"] != depuis["head"] or any(
            ici["refs"].get(r) != depuis["refs"].get(r) for r in set(depuis["refs"]) | set(vers["refs"])
            if depuis["refs"].get(r) != vers["refs"].get(r)):
        raise Erreur("D'autres changements ont eu lieu depuis cette action : elle ne peut plus être défaite ainsi. "
                     "Utilisez l'Historique, ou Outils › Retrouver un travail perdu.")
    if en_fusion(repo):
        raise Erreur("Terminez d'abord la fusion en cours.")
    if ici["sym"] != vers["sym"] and vers["sym"].startswith("refs/heads/"):
        cible = vers["sym"][len("refs/heads/"):]
        if vers["sym"] in ici["refs"]:
            git(repo, "switch", "-q", cible)
        elif vers["refs"].get(vers["sym"]):
            git(repo, "switch", "-q", "-c", cible, vers["refs"][vers["sym"]])
    courante = vers["sym"] if vers["sym"] else ""
    for r in sorted(set(depuis["refs"]) | set(vers["refs"])):
        a, b = depuis["refs"].get(r), vers["refs"].get(r)
        if a == b or r == courante:
            continue
        if b:
            git(repo, "update-ref", r, b)
            dist = distant(repo)[0]
            if not a and r.startswith("refs/heads/") and dist and git(
                    repo, "rev-parse", "-q", "--verify", "refs/remotes/%s/%s" % (dist, r[11:]), check=False)[0] == 0:
                git(repo, "branch", "-q", "--set-upstream-to=%s/%s" % (dist, r[11:]), r[11:], check=False)
        else:
            git(repo, "update-ref", "-d", r)
    if courante and vers["refs"].get(courante) and _photo(repo)["head"] != vers["refs"][courante]:
        if mode == "soft":
            git(repo, "reset", "-q", "--soft", vers["refs"][courante])
        else:
            code, out, err = git(repo, "reset", "-q", "--keep", vers["refs"][courante], check=False)
            if code:
                raise Erreur("Vos changements en cours touchent les mêmes fichiers : enregistrez-les ou mettez-les "
                             "de côté, puis recommencez.\n\nDétail de Git :\n" + (err or out).strip())


def _copier_retour(base, repo, p):
    src = Path(base, p)
    if base and (src.is_file() or src.is_symlink()):
        cible = Path(repo, p)
        cible.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(src), str(cible), follow_symlinks=False)
        _toucher(cible)
        return True
    return False


def _toucher(chemin):
    """Remet l'heure du fichier à maintenant. Sinon, un fichier remis avec son ancienne heure et la même taille peut
    sembler « pas changé » pour Git (surtout sous Windows), et il n'apparaîtrait pas dans « Changements »."""
    try:
        if not os.path.islink(chemin):
            os.utime(chemin, None)
    except OSError:
        pass


def _mettre_a_la_corbeille(repo, paths):
    base = CORBEILLE / (time.strftime("%Y-%m-%d %Hh%M %S") + " " + secrets.token_hex(2)) / Path(repo).name
    for p in paths:
        src = Path(repo, p)
        if src.is_file() or src.is_symlink():
            (base / p).parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(base / p))
    return base


def defaire(repo):
    j = _lire_journal(repo)
    if not j.get("undo"):
        raise Erreur("Il n'y a rien à annuler pour le moment.")
    e = j["undo"][-1]
    a, d = e["action"], e.get("d") or {}
    refaisable = True
    if a in NOUVEAUX and e["apres"]["head"] != e["avant"]["head"] and _sur_github(repo, e["apres"]["head"]):
        raise Erreur("Cet enregistrement est déjà sur GitHub : il ne peut plus être défait ici. "
                     "Utilisez plutôt Historique › Annuler ce changement.")
    if a == "discard":
        for p, etat_ in (e.get("etats") or {}).items():
            if etat_ == "supprime":
                _mettre_a_la_corbeille(repo, [p])
            else:
                _copier_retour(e.get("trash"), repo, p)
    elif a == "trash":
        for p in d.get("paths") or []:
            src = Path(e.get("trash") or "", p)
            if e.get("trash") and os.path.lexists(src):
                Path(repo, p).parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(Path(repo, p)))
                _toucher(Path(repo, p))
        suivis_avant = [p for p, x in (e.get("etats") or {}).items() if x == "suivi"]
        if suivis_avant:
            git(repo, "add", "-f", "--", *suivis_avant, check=False)
        refaisable = True
    elif a == "drop":
        for p in e.get("files") or []:
            if not _copier_retour(e.get("trash"), repo, p):
                _mettre_a_la_corbeille(repo, [p])
        refaisable = False
    elif a == "stash":
        remettre_cote(repo, e["apres"]["stash"])
    elif a == "stashdrop":
        x = e["dropped"]
        git(repo, "stash", "store", "-m", x.get("subject") or "Mis de côté", x["hash"])
    else:
        _remettre_refs(repo, e["apres"], e["avant"], "soft" if a in DOUX else "keep")
    j["undo"].pop()
    if refaisable:
        e["refait"] = _photo(repo)
        j.setdefault("redo", []).append(e)
    _ecrire_journal(repo, j)
    return {"state": etat(repo), "done": e["label"], "redo": bool(refaisable), "next": j["undo"][-1]["label"] if j["undo"] else ""}


def refaire(repo):
    j = _lire_journal(repo)
    if not j.get("redo"):
        raise Erreur("Il n'y a rien à refaire.")
    e = j["redo"][-1]
    a, d = e["action"], e.get("d") or {}
    if a == "discard":
        annuler_fichiers(repo, d.get("paths"))
    elif a == "trash":
        supprimer(repo, d.get("paths") or [])
    elif a == "stash":
        mettre_de_cote(repo, d.get("message"), d.get("paths"))
    elif a == "stashdrop":
        jeter_cote(repo, e["dropped"]["hash"])
    else:
        _remettre_refs(repo, e.get("refait") or e["avant"], e["apres"], "soft" if a in DOUX else "keep")
    j["redo"].pop()
    e.pop("refait", None)
    e["apres"] = _photo(repo) if a in ("stash", "discard", "trash") else e["apres"]
    j.setdefault("undo", []).append(e)
    _ecrire_journal(repo, j)
    return {"state": etat(repo), "done": e["label"]}


def avant_action(repo, action, d):
    avant = _photo(repo)
    if action in ("discard", "trash"):
        actuels = {f["path"]: f["state"] for f in fichiers(repo)}
        suivi = set(suivis(repo))
        tete = set(git(repo, "ls-tree", "-r", "-z", "--name-only", "HEAD").split("\0")) if a_commit(repo) else set()
        avant["etats"] = {p: (actuels.get(p) if action == "discard" else "suivi" if p in suivi and p not in tete else "libre")
                          for p in d.get("paths") or [] if isinstance(p, str)}
    elif action == "stashdrop":
        h = str(d.get("hash") or "")
        for l in git(repo, "stash", "list", "--format=%H%x1f%s").splitlines():
            x, _, sujet = l.partition("\x1f")
            if h and x.startswith(h):
                avant["dropped"] = {"hash": x, "subject": sujet}
    return avant


DEPOSE_MAX = 400 * 1024 * 1024


def deposer(repo, dossier, liste, remplacer=False, verifier=False):
    """Ajoute au projet des fichiers glissés depuis l'Explorateur (leur contenu arrive du navigateur)."""
    racine = Path(repo).resolve()
    base = Path(dossier) if dossier and os.path.isabs(str(dossier)) else racine / str(dossier or "")
    base = base.resolve()
    if base != racine and racine not in base.parents:
        raise Erreur("Ce dossier n'est pas dans le projet.")
    if not isinstance(liste, list) or not liste:
        raise Erreur("Aucun fichier à ajouter.")
    cibles = []
    for f in liste:
        rel = f.get("path") if isinstance(f, dict) else None
        morceaux = str(rel or "").replace("\\", "/").split("/")
        if not rel or any(m in ("", ".", "..") or m.lower() == ".git" or ":" in m for m in morceaux):
            raise Erreur("Ce nom de fichier ne peut pas être ajouté : %s" % rel)
        c = base.joinpath(*morceaux)
        if racine not in c.parent.resolve().parents and c.parent.resolve() != racine:
            raise Erreur("Ce fichier n'est pas dans le projet : %s" % rel)
        cibles.append((c, f))
    nom = lambda c: c.relative_to(racine).as_posix()
    if verifier:
        return {"exists": [nom(c) for c, _ in cibles if c.exists()], "dir": nom(base) if base != racine else ""}
    corbeille = CORBEILLE / (time.strftime("%Y-%m-%d %Hh%M %S") + " " + secrets.token_hex(2)) / Path(repo).name
    ecrits, total, copies = [], 0, 0
    for c, f in cibles:
        if c.is_dir():
            raise Erreur("Un dossier porte déjà ce nom : %s" % nom(c))
        if c.exists() and not remplacer:
            continue
        try:
            contenu = base64.b64decode(f.get("data") or "", validate=True)
        except ValueError:
            raise Erreur("Le fichier « %s » n'a pas pu être lu." % f.get("path"))
        total += len(contenu)
        if total > DEPOSE_MAX:
            raise Erreur("Trop de données d'un coup. Ajoutez moins de fichiers à la fois.")
        if c.exists():
            garde = corbeille / nom(c)
            garde.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(c), str(garde), follow_symlinks=False)
            copies += 1
        c.parent.mkdir(parents=True, exist_ok=True)
        c.write_bytes(contenu)
        ecrits.append(nom(c))
    return {"state": etat(repo), "count": len(ecrits), "select": ecrits, "trash": str(corbeille) if copies else "",
            "dir": nom(base) if base != racine else ""}


SLOOP_GITHUB = "Bouly47/sloop"


def _numero(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v or ""))[:3])


def nouvelle_version(force=False):
    """Regarde au plus une fois par jour s'il existe une version plus récente de Sloop sur GitHub."""
    u = dict(charger().get("upd") or {})
    if u.get("off") and not force:
        return {"off": True, "current": VERSION}
    maintenant = time.time()
    if force or not isinstance(u.get("t"), (int, float)) or maintenant - u["t"] > 86400:
        u["t"] = maintenant
        adresse = os.environ.get("DEPOT_GIT_MAJ_URL") or GITHUB_API + "/repos/%s/releases/latest" % SLOOP_GITHUB
        try:
            req = urllib.request.Request(adresse, headers={"Accept": "application/vnd.github+json", "User-Agent": "Sloop"})
            opener = urllib.request.build_opener(SansRedirection, urllib.request.HTTPSHandler(context=certificats()))
            with opener.open(req, timeout=8) as r:
                rel = json.loads(r.read(200000) or b"{}")
            v = str(rel.get("tag_name") or "").lstrip("vV")[:20]
            if re.fullmatch(r"\d+(\.\d+){0,2}", v):
                page = str(rel.get("html_url") or "")
                if not re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+/releases/tag/[\w.+-]+", page):
                    page = "https://github.com/%s/releases/latest" % SLOOP_GITHUB
                u.update(v=v, url=page)
        except (OSError, ValueError, AttributeError):
            pass
        noter(upd=u)
    v = u.get("v") or ""
    return {"latest": v, "url": u.get("url") or "", "current": VERSION, "off": bool(u.get("off")),
            "newer": bool(v) and _numero(v) > _numero(VERSION) and (force or v != u.get("skip"))}


def regler_version(off=None, skip=None):
    u = dict(charger().get("upd") or {})
    if off is not None:
        u["off"] = bool(off)
    if skip:
        u["skip"] = str(skip)[:20]
    noter(upd=u)
    return {"off": bool(u.get("off"))}


def demandes_fusion(repo, muet=False):
    """Les demandes de fusion ouvertes sur GitHub, avec l'état de leurs vérifications et de leur relecture."""
    cle = depot_github(repo)
    if not cle:
        raise Erreur("Ce projet n'est pas relié à GitHub.")
    jeton, _ = connexion_github(repo, muet=muet)
    code, prs = github(jeton, "GET", "/repos/%s/pulls?state=open&per_page=20" % cle)
    if code in (401, 403):
        raise Erreur("GitHub refuse l'accès. Reconnectez votre compte GitHub dans les réglages, puis réessayez.")
    if code == 404:
        raise Erreur("GitHub ne trouve pas ce dépôt, ou votre compte n'y a pas accès.")
    if code != 200 or not isinstance(prs, list):
        raise Erreur("GitHub n'a pas répondu correctement (code %s). Réessayez plus tard." % code)
    res = []
    for p in prs[:15]:
        try:
            n, sha = int(p["number"]), str(p["head"]["sha"])
        except (KeyError, TypeError, ValueError):
            continue
        _, avis = github(jeton, "GET", "/repos/%s/pulls/%d/reviews?per_page=100" % (cle, n))
        dernier = {}
        for a in avis if isinstance(avis, list) else []:
            qui, etat_ = (a.get("user") or {}).get("login") or "?", a.get("state")
            if etat_ in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
                dernier[qui] = etat_
            elif etat_ == "COMMENTED":
                dernier.setdefault(qui, etat_)
        v = set(dernier.values())
        relecture = ("changes" if "CHANGES_REQUESTED" in v else "approved" if "APPROVED" in v
                     else "commented" if "COMMENTED" in v else "waiting")
        compte = {"ok": 0, "fail": 0, "run": 0}
        _, ch = github(jeton, "GET", "/repos/%s/commits/%s/check-runs?per_page=100" % (cle, sha))
        for r in (ch.get("check_runs") if isinstance(ch, dict) else None) or []:
            if r.get("status") != "completed":
                compte["run"] += 1
            elif r.get("conclusion") in ("failure", "timed_out", "cancelled", "action_required", "startup_failure"):
                compte["fail"] += 1
            else:
                compte["ok"] += 1
        _, st = github(jeton, "GET", "/repos/%s/commits/%s/status" % (cle, sha))
        for r in (st.get("statuses") if isinstance(st, dict) else None) or []:
            k = {"pending": "run", "failure": "fail", "error": "fail", "success": "ok"}.get(r.get("state"))
            if k:
                compte[k] += 1
        verif = "fail" if compte["fail"] else "run" if compte["run"] else "ok" if compte["ok"] else "none"
        res.append({"number": n, "title": str(p.get("title") or "")[:200], "url": str(p.get("html_url") or ""),
                    "branch": str((p.get("head") or {}).get("ref") or ""), "base": str((p.get("base") or {}).get("ref") or ""),
                    "author": str((p.get("user") or {}).get("login") or ""), "draft": bool(p.get("draft")),
                    "updated": str(p.get("updated_at") or "")[:16].replace("T", " "),
                    "review": relecture, "checks": verif, "counts": compte, "sha": sha[:12]})
    return {"pulls": res, "repo": cle}


# ---------- GitHub ----------

GITHUB_API = "https://api.github.com"


class SansRedirection(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None     # la connexion ne doit jamais suivre vers un autre site


def nom_github(nom):
    n = unicodedata.normalize("NFD", nom or "")
    n = "".join(c for c in n if not unicodedata.combining(c))
    n = re.sub(r"[^A-Za-z0-9_.-]+", "-", n).strip("-")[:100]
    if n in ("", ".", "..") or n.lower().endswith(".git"):
        raise Erreur("Ce nom ne peut pas être utilisé sur GitHub. Utilisez des lettres, des chiffres et des tirets.")
    return n


def connexion_github(repo, muet=False):
    """Demande à Git la connexion déjà enregistrée. Elle n'est ni affichée ni conservée ici."""
    code, out, _ = git(repo, "credential", "fill", data=b"protocol=https\nhost=github.com\n\n", check=False, muet=muet)
    champs = dict(l.split("=", 1) for l in out.splitlines() if "=" in l) if code == 0 else {}
    if champs.get("password"):
        return champs["password"], out.strip() + "\n\n"
    if shutil.which("gh"):
        r = subprocess.run(["gh", "auth", "token", "--hostname", "github.com"], stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.decode().strip(), None
    if os.name != "nt":
        raise Erreur("Git n'est pas connecté à GitHub sur cet ordinateur. Installez « GitHub CLI » (https://cli.github.com), "
                     "tapez « gh auth login » dans un terminal, puis réessayez.")
    raise Erreur("Git n'est pas connecté à GitHub sur cet ordinateur. Réessayez et connectez-vous dans la fenêtre qui s'ouvre. "
                 "Si aucune fenêtre ne s'ouvre, réinstallez Git pour Windows avec l'option « Git Credential Manager ».")


CLE_COMPTE = "credential.https://github.com.username"


def compte_du_depot(repo):
    """Le compte GitHub choisi pour ce projet seulement (vide : le compte habituel de l'ordinateur)."""
    return git(repo, "config", "--local", "--get", CLE_COMPTE, check=False)[1].strip()


def choisir_compte(repo, login):
    login = (login or "").strip().lstrip("@")
    if not login:
        git(repo, "config", "--local", "--unset-all", CLE_COMPTE, check=False)
        return ""
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})", login):
        raise Erreur("Ce nom de compte GitHub n'est pas valide. Écrivez seulement le nom du compte, par exemple « nordily ».")
    git(repo, "config", "--local", CLE_COMPTE, login)
    return login


def comptes_github():
    """Les comptes GitHub déjà connectés sur cet ordinateur (Git Credential Manager), sans ouvrir de fenêtre."""
    res = []
    for cmd in (["credential-manager", "github", "list"], ["credential-manager-core", "github", "list"]):
        code, out, _ = git(Path.home(), *cmd, check=False, muet=True, timeout=20)
        if code == 0:
            res = [l.strip() for l in out.splitlines() if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", l.strip())]
            break
    habituel = charger().get("github")
    if habituel and habituel not in res:
        res.insert(0, habituel)
    return {"accounts": res}


def certificats():
    """L'application autonome peut ne pas trouver seule les certificats du système."""
    ctx = ssl.create_default_context()
    if not ctx.cert_store_stats().get("x509_ca"):
        for f in ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt", "/etc/ssl/ca-bundle.pem"):
            if os.path.isfile(f):
                ctx.load_verify_locations(f)
                break
    return ctx


def github(jeton, methode, chemin, corps=None):
    req = urllib.request.Request(GITHUB_API + chemin, method=methode,
                                 data=json.dumps(corps).encode() if corps is not None else None,
                                 headers={"Authorization": "Bearer " + jeton, "Accept": "application/vnd.github+json",
                                          "Content-Type": "application/json", "User-Agent": "Depot-Git"})
    try:
        https = urllib.request.HTTPSHandler(context=certificats())
        with urllib.request.build_opener(SansRedirection, https).open(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}
    except (OSError, ValueError):
        raise Erreur("GitHub est injoignable. Vérifiez votre connexion internet, puis réessayez.")


def compte_github(cwd):
    """Vérifie la connexion et renvoie (jeton, compte)."""
    jeton, fiche = connexion_github(cwd)
    code, moi = github(jeton, "GET", "/user")
    if code == 401:
        if fiche:
            git(cwd, "credential", "reject", data=fiche.encode(), check=False)
        raise Erreur("Votre connexion à GitHub a expiré. Réessayez : une fenêtre de connexion devrait s'ouvrir.")
    if code != 200 or not moi.get("login"):
        raise Erreur("GitHub a refusé la demande (code %d). Réessayez plus tard." % code)
    if fiche:
        git(cwd, "credential", "approve", data=fiche.encode(), check=False)
    noter(github=moi["login"], asked=True)
    return jeton, moi


def etat_github():
    """Compte connecté, sans jamais ouvrir de fenêtre de connexion."""
    try:
        jeton, _ = connexion_github(Path.home(), muet=True)
    except Erreur:
        return {"login": None}
    code, moi = github(jeton, "GET", "/user")
    return {"login": moi.get("login") if code == 200 else None}


def deconnecter():
    try:
        _, fiche = connexion_github(Path.home(), muet=True)
    except Erreur:
        fiche = None
    else:
        if not fiche:
            raise Erreur("La connexion vient du programme « GitHub CLI ». Pour vous déconnecter, tapez « gh auth logout » dans un terminal.")
        git(Path.home(), "credential", "reject", data=fiche.encode(), check=False)
    noter(github=None)


def adresse_complete(v):
    v = (v or "").strip()
    if not v:
        raise Erreur("Écrivez le nom ou l'adresse du dépôt.")
    if re.match(r"https?://[^/@]*:[^/@]*@", v, re.I) or re.search(r"(ghp|gho|ghu|ghs|github_pat)_\w{10}", v):
        raise Erreur("N'écrivez pas de mot de passe ni de clé dans l'adresse. Utilisez « Se connecter à GitHub ».")
    if re.fullmatch(r"[\w-]+/[\w.-]+", v):
        v = "https://github.com/" + v + ("" if v.endswith(".git") else ".git")
    elif re.fullmatch(r"(https?://)?(www\.)?github\.com/[\w.-]+/[\w.-]+/?", v, re.I):
        v = "https://github.com/" + v.rstrip("/").split("/", 3 if "://" in v else 1)[-1]
        v += "" if v.endswith(".git") else ".git"
    return sans_option(v, "Adresse")


def tester_lien(repo, url):
    """Vérifie que le dépôt répond, et que le compte a le droit d'y envoyer."""
    url = adresse_complete(url)
    git(repo, "ls-remote", "--", url, timeout=90)
    droit = None
    nom = adresse_github(url)
    if nom:
        try:
            jeton, _ = connexion_github(repo, muet=True)
            code, d = github(jeton, "GET", "/repos/" + quote(nom))
            if code == 200 and isinstance(d.get("permissions"), dict):
                droit = bool(d["permissions"].get("push"))
        except Erreur:
            pass
    return {"url": url, "push": droit}


def lier(repo, url):
    """Change l'adresse. Si le nouveau dépôt ne répond pas, l'ancienne est gardée."""
    if en_fusion(repo):
        raise Erreur("Terminez d'abord la fusion en cours.")
    r = tester_lien(repo, url)
    nom, _ = distant(repo)
    ancien = git(repo, "config", "--get", "remote.%s.url" % nom, check=False)[1].strip() if nom else ""
    if r["url"] != ancien:
        if nom:
            git(repo, "remote", "set-url", nom, "--", r["url"])
        else:
            nom = "origin"
            git(repo, "remote", "add", nom, "--", r["url"])
        try:
            git(repo, "fetch", "--prune", nom)
        except Erreur:
            git(repo, "remote", *(["set-url", nom, "--", ancien] if ancien else ["remove", nom]), check=False)
            raise
    r["state"] = etat(repo)
    return r


def identite(moi):
    return {"name": moi.get("name") or moi["login"],
            "email": "%s+%s@users.noreply.github.com" % (moi.get("id"), moi["login"])}


def adresse_github(url):
    m = re.search(r"github\.com[:/]+([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", url or "", re.I)
    return (m[1] + "/" + m[2]).lower() if m else None


def depot_github(repo):
    nom, _ = distant(repo)
    return adresse_github(git(repo, "config", "--get", "remote.%s.url" % nom, check=False)[1].strip()) if nom else None


def liens_locaux():
    """{compte/nom: dossier} pour les dépôts de la liste reliés à GitHub."""
    res = {}
    for r in lire_config():
        try:
            cle = depot_github(r) if Path(r).is_dir() else None
        except Erreur:
            continue
        if cle:
            res[cle] = r
    return res


def liste_github():
    maison = Path.home()
    jeton, moi = compte_github(maison)
    locaux, res = liens_locaux(), []
    for page in range(1, 11):
        code, lot = github(jeton, "GET", "/user/repos?per_page=100&sort=updated&page=%d" % page)
        if code != 200 or not isinstance(lot, list):
            raise Erreur("GitHub n'a pas donné la liste de vos dépôts (code %d). Réessayez plus tard." % code)
        for d in lot:
            res.append({"full": d["full_name"], "private": bool(d.get("private")), "size": (d.get("size") or 0) * 1024,
                        "updated": d.get("pushed_at") or d.get("updated_at"), "local": locaux.get(d["full_name"].lower())})
        if len(lot) < 100:
            break
    connu = {c: git(maison, "config", "--global", "user." + c, check=False)[1].strip() for c in ("name", "email")}
    return {"login": moi["login"], "repos": res, "path": str(PROJETS), "suggest": identite(moi),
            "needId": not (connu["name"] and connu["email"])}


def identifier(nom, courriel):
    """Nom et courriel par défaut pour tous les dépôts, seulement s'ils manquent."""
    for c, v in (("name", nom), ("email", courriel)):
        if (v or "").strip() and not git(Path.home(), "config", "--global", "user." + c, check=False)[1].strip():
            git(Path.home(), "config", "--global", "user." + c, sans_option(v, "Identité"))


def copier_github(complet, parent):
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", complet or ""):
        raise Erreur("Nom de dépôt invalide.")
    deja = liens_locaux().get(complet.lower())
    if deja:
        return deja
    parent = Path(sans_option(parent, "Dossier")).expanduser()
    if parent == PROJETS:
        parent.mkdir(exist_ok=True)
    if not parent.is_dir():
        raise Erreur("Ce dossier n'existe pas : " + str(parent))
    compte, nom = complet.split("/")
    for dossier in (nom, compte + "-" + nom):
        cible = parent / dossier
        if cible.is_dir() and racine(cible) and Path(racine(cible)).resolve() == cible.resolve() \
                and depot_github(cible) == complet.lower():
            break
        if not os.path.lexists(cible) or (cible.is_dir() and not any(cible.iterdir())):
            _cloner(parent, "https://github.com/" + complet + ".git", dossier)
            break
    else:
        raise Erreur("Un autre dossier porte déjà ce nom : " + str(parent / nom))
    r = racine(cible)
    memoriser(r)
    return r


def actualiser_tout():
    """Demande les nouveautés au serveur, sans toucher aux fichiers de l'ordinateur."""
    def un(r):
        try:
            git(r, "fetch", "--prune", timeout=120)
        except Erreur:
            return titre(r)
    with ThreadPoolExecutor(4) as ex:
        rates = [x for x in ex.map(un, liens_locaux().values()) if x]
    return {"failed": rates}


def creer_github(repo, nom, prive, relier):
    """Crée le dépôt sur le compte GitHub de l'utilisateur et y relie le projet."""
    if distant(repo)[0]:
        raise Erreur("Ce projet est déjà relié à un serveur.")
    nom = nom_github(nom)
    jeton, moi = compte_github(repo)
    login = moi["login"]
    if relier:
        code, d = github(jeton, "GET", "/repos/%s/%s" % (quote(login), quote(nom)))
        if code != 200:
            raise Erreur("Ce dépôt est introuvable sur votre compte GitHub.")
    else:
        code, d = github(jeton, "POST", "/user/repos", {"name": nom, "private": bool(prive), "auto_init": False})
        if code == 422 and "already exists" in json.dumps(d):
            return {"exists": login + "/" + nom}
        if code in (403, 404):
            raise Erreur("Votre connexion GitHub n'a pas le droit de créer un dépôt. Créez-le sur https://github.com/new, "
                         "puis collez son adresse dans « Réglages ».")
        if code != 201:
            raise Erreur("GitHub n'a pas pu créer le dépôt (code %d). %s" % (code, str(d.get("message", ""))[:200]))
    url = d.get("clone_url", "")
    if not url.startswith("https://github.com/"):
        raise Erreur("Réponse inattendue de GitHub. Vérifiez votre compte avant de réessayer.")
    git(repo, "remote", "add", "origin", "--", url)
    return {"state": etat(repo), "full": d.get("full_name", login + "/" + nom), "private": d.get("private", bool(prive)),
            "suggest": identite(moi)}


def disparus(repo):
    """Fichiers absents aujourd'hui mais présents dans l'historique, du plus récent au plus ancien."""
    if not a_commit(repo):
        return []
    res, vus = [], set()
    for f in fichiers(repo):
        if f["state"] == "supprime":
            vus.add(f["path"])
            res.append({"path": f["path"], "date": "", "subject": "", "pending": True})
    presents = set(git(repo, "ls-tree", "-r", "-z", "--name-only", "HEAD").split("\0"))
    out = git(repo, "log", "-m", "--no-renames", "--diff-filter=D", "--name-only", "-z",
              "--date=format:%Y-%m-%d %H:%M", "--format=%x1e%H%x1f%ad%x1f%s%x1f")
    for bloc in out.split("\x1e")[1:]:
        _, date, sujet, noms = bloc.split("\x1f", 3)
        for n in noms.split("\0"):
            n = n.lstrip("\n")
            if n and n not in presents and n not in vus:
                vus.add(n)
                res.append({"path": n, "date": date, "subject": sujet, "pending": False})
    return res


def restaurer(repo, paths):
    if en_fusion(repo):
        raise Erreur("Terminez d'abord la fusion en cours.")
    perdus = {f["path"]: f for f in disparus(repo)}
    paths = [p for p in dict.fromkeys(paths) if p in perdus]
    if not paths:
        raise Erreur("Cochez au moins un fichier.")
    rates = []
    for p in paths:
        # Un fichier encore présent sur l'ordinateur n'est jamais écrasé.
        if os.path.lexists(os.path.join(repo, p)):
            continue
        if perdus[p]["pending"]:
            sources = ["HEAD"]
        else:
            c = git(repo, "log", "-1", "-m", "--no-renames", "--diff-filter=D", "--format=%H", "--", p).split()
            sources = git(repo, "rev-parse", c[0] + "^@").split() if c else []
        if not any(git(repo, "checkout", x, "--", p, check=False)[0] == 0 for x in sources):
            rates.append(p)
    ecrire_masques(repo, set(lire_masques(repo)) - set(paths))
    e = etat(repo)
    changes = {f["path"] for f in e["files"]}
    res = {"state": e, "restored": len(paths) - len(rates), "select": [p for p in paths if p in changes and p not in rates]}
    if rates:
        res["warning"] = "Impossible de récupérer : " + ", ".join(rates[:8])
    return res


def arbre(repo, ref):
    code, out, _ = git(repo, "ls-tree", "-r", "-z", "--name-only", ref, check=False)
    return {p for p in out.split("\0") if p} if code == 0 else set()


def imbriques(repo):
    """Dossiers suivis comme un simple lien vers un autre dépôt : leur contenu n'est jamais envoyé."""
    if os.path.exists(os.path.join(repo, ".gitmodules")):
        return []
    return [l.split("\t", 1)[1] for l in git(repo, "ls-files", "-s", "-z").split("\0") if l.startswith("160000 ")]


def serveur(repo):
    """Interroge vraiment le serveur : (nom, branche distante, branche affichée par défaut)."""
    nom, _ = distant(repo)
    if not nom:
        raise Erreur("Aucune adresse distante. Ajoutez-la dans « Réglages ».")
    b = branche(repo)
    if not b:
        raise Erreur("Vous n'êtes sur aucune branche. Choisissez-en une d'abord.")
    git(repo, "fetch", "--prune", nom)
    defaut = None
    for l in git(repo, "ls-remote", "--symref", nom, "HEAD").splitlines():
        if l.startswith("ref: refs/heads/"):
            defaut = l[len("ref: refs/heads/"):].split("\t")[0]
    code, out, _ = git(repo, "rev-parse", "--abbrev-ref", "@{upstream}", check=False)
    suivi = out.strip()
    cible = suivi[len(nom) + 1:] if code == 0 and suivi.startswith(nom + "/") else b
    return nom, cible, defaut


def verifier(repo):
    nom, cible, defaut = serveur(repo)
    ref = "refs/remotes/%s/%s" % (nom, cible)
    en_ligne = arbre(repo, ref)
    code, base, _ = git(repo, "merge-base", "HEAD", ref, check=False)
    avant = arbre(repo, base.strip()) if code == 0 and base.strip() else set()
    masques = set(lire_masques(repo))
    liens = set(imbriques(repo))
    manquants = []

    def ajoute(p, raison, coche=True):
        w = "" if raison == "nested" else alerte(repo, p)
        manquants.append({"path": p, "reason": raison, "warn": w, "on": coche and not w})

    for p in suivis(repo):
        if p in liens:
            if os.path.isdir(os.path.join(repo, p)):
                ajoute(p + "/", "nested")
        elif p not in en_ligne and os.path.lexists(os.path.join(repo, p)):
            ajoute(p, "deleted" if p in avant else "unsent")
    for p in git(repo, "ls-files", "-z", "--others", "--exclude-standard").split("\0"):
        if p:
            ajoute(p, "nested" if p.endswith("/") else "hidden" if p in masques else "new")
    for p in git(repo, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory").split("\0"):
        if p:
            manquants.append({"path": p, "reason": "ignored", "warn": "", "on": False})
    _, url = distant(repo)
    m = re.search(r"github\.com[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", url)
    return {"state": etat(repo), "missing": manquants, "online": len(en_ligne), "branch": cible, "default": defaut,
            "web": "https://github.com/%s/%s/tree/%s" % (m[1], m[2], quote(cible)) if m else None}


def remettre(repo, paths):
    """Envoie les fichiers choisis, même s'ils ont été effacés sur le serveur, ignorés ou masqués."""
    if en_fusion(repo):
        raise Erreur("Terminez d'abord la fusion en cours.")
    connus = {m["path"]: m for m in verifier(repo)["missing"]}
    choisis = [p for p in dict.fromkeys(paths) if p in connus]
    if not choisis:
        raise Erreur("Cochez au moins un fichier.")
    liste = ["--pathspec-from-file=-", "--pathspec-file-nul"]
    voulus = []
    for p in choisis:
        if connus[p]["reason"] != "nested":
            voulus.append(p)
            continue
        d = p.rstrip("/")
        interne = Path(repo, d, ".git")
        if os.path.lexists(interne):
            sauve = CORBEILLE / (time.strftime("%Y-%m-%d %Hh%M %S") + " " + secrets.token_hex(2)) / Path(repo).name / d
            sauve.mkdir(parents=True, exist_ok=True)
            shutil.move(str(interne), str(sauve / ".git"))
        git(repo, "rm", "-q", "-f", "--cached", "--ignore-unmatch", "--", d)
        voulus += [q for q in git(repo, "ls-files", "-z", "--others", "--exclude-standard", "--", d).split("\0")
                   if q and not alerte(repo, q)]
        if not Path(repo, d).is_dir():
            raise Erreur("Ce dossier n'existe plus : " + d)
    ecrire_masques(repo, set(lire_masques(repo)) - set(voulus))
    neufs = [p for p in voulus if p.endswith("/") or p not in arbre_tete(repo)]
    if neufs:
        data = "\0".join(neufs).encode()
        git(repo, "add", "-f", *liste, data=data)
        # Le lien vers un dépôt imbriqué doit disparaître dans le même enregistrement.
        if any(connus[p]["reason"] == "nested" for p in choisis):
            git(repo, "commit", "-m", T("Ajoute les fichiers manquants"))
        else:
            git(repo, "commit", "-m", T("Ajoute les fichiers manquants"), "--only", *liste, data=data)
    nom, cible, _ = serveur(repo)
    ref = "refs/remotes/%s/%s" % (nom, cible)
    if git(repo, "rev-parse", "--verify", "-q", ref, check=False)[0] == 0:
        ancien = git(repo, "rev-parse", "HEAD").strip()
        if int(git(repo, "rev-list", "--count", "HEAD.." + ref)):
            git(repo, "merge", "--no-edit", ref)
        # La fusion a pu effacer ici ce qui l'avait été sur le serveur : on le remet.
        tete, vieux = arbre_tete(repo), arbre(repo, ancien)
        retour = [p for p in vieux if p not in tete and any(p == v or (v.endswith("/") and p.startswith(v)) for v in voulus)]
        if retour:
            data = "\0".join(retour).encode()
            git(repo, "checkout", ancien, *liste, data=data)
            git(repo, "commit", "-m", T("Remet les fichiers sur le serveur"), "--only", *liste, data=data)
    git(repo, "push", "-u", nom, "HEAD:refs/heads/" + cible)
    r = verifier(repo)
    r["left"] = len({m["path"] for m in r["missing"]} & set(choisis))
    r["sent"] = len(voulus)
    return r


def effaces(repo, base, ref):
    return {p for p in git(repo, "diff", "--name-only", "--no-renames", "--diff-filter=D", "-z", base, ref).split("\0") if p}


def synchroniser(repo, accord):
    """Récupère puis envoie. Aucune suppression, ici ou en ligne, sans l'accord donné pour ces fichiers précis."""
    if en_fusion(repo):
        raise Erreur("Une fusion est en cours. Corrigez les fichiers marqués « Conflit », puis enregistrez.")
    if not distant(repo)[0]:
        return {"state": etat(repo), "skip": True}
    nom, cible, _ = serveur(repo)
    ref = "refs/remotes/%s/%s" % (nom, cible)
    en_ligne = git(repo, "rev-parse", "--verify", "-q", ref, check=False)[0] == 0
    ici = a_commit(repo)
    recus = envoyes = 0
    if en_ligne:
        recus = int(git(repo, "rev-list", "--count", *(["HEAD.." + ref] if ici else [ref])))
    if en_ligne and ici:
        code, base, _ = git(repo, "merge-base", "HEAD", ref, check=False)
        base = base.strip()
        if code == 0 and base:
            local = sorted(effaces(repo, base, ref) & arbre_tete(repo)) if recus else []
            serv = sorted(effaces(repo, base, "HEAD") & arbre(repo, ref))
            accord = accord or {}
            if set(local) - set(accord.get("local") or []) or set(serv) - set(accord.get("remote") or []):
                return {"confirm": {"local": local, "remote": serv}}
    if recus:
        try:
            git(repo, "merge", "--no-edit", ref)
        except Erreur as e:
            return {"state": etat(repo), "failed": str(e)}
    if a_commit(repo):
        envoyes = int(git(repo, "rev-list", "--count", "HEAD", *(["^" + ref] if en_ligne else [])))
        if envoyes or not en_ligne:
            try:
                git(repo, "push", "-u", nom, "HEAD:refs/heads/" + cible)
            except Erreur as e:
                return {"state": etat(repo), "failed": str(e)}
    return {"state": etat(repo), "pulled": recus, "pushed": envoyes}


def arbre_tete(repo):
    return arbre(repo, "HEAD")


# ---------- Branches ----------

def _nom_branche(repo, nom):
    nom = sans_option((nom or "").strip(), "Branche")
    if not nom or git(repo, "check-ref-format", "--branch", nom, check=False)[0] != 0:
        raise Erreur("Ce nom ne convient pas. Utilisez des lettres, des chiffres et des tirets, sans espace.")
    return nom


def _existe(repo, nom):
    return git(repo, "rev-parse", "--verify", "--quiet", "refs/heads/" + nom, check=False)[0] == 0


def branches(repo):
    """Toutes les branches : celles de l'ordinateur, et celles qui ne sont que sur le serveur."""
    actuelle, (dist, _) = branche(repo), distant(repo)
    fusionnees = set(git(repo, "branch", "--merged", "HEAD", "--format=%(refname:short)", check=False)[1].split()) \
        if a_commit(repo) else set()
    locales = []
    out = git(repo, "for-each-ref", "--format=%(refname:short)%1f%(upstream:short)%1f%(committerdate:format:%Y-%m-%d %H:%M)%1f%(subject)",
              "refs/heads", check=False)[1]
    for l in out.splitlines():
        if not l:
            continue
        nom, amont, date, sujet = (l.split("\x1f") + ["", "", ""])[:4]
        avance = retard = 0
        if amont:
            code, o, _ = git(repo, "rev-list", "--left-right", "--count", nom + "..." + amont, check=False)
            if code == 0:
                avance, retard = map(int, o.split())
        locales.append({"name": nom, "current": nom == actuelle, "upstream": amont, "ahead": avance, "behind": retard,
                        "date": date, "subject": sujet, "merged": nom in fusionnees and nom != actuelle})
    distantes = []
    if dist:
        noms = {b["name"] for b in locales}
        out = git(repo, "for-each-ref", "--format=%(refname:short)%1f%(committerdate:format:%Y-%m-%d %H:%M)%1f%(subject)",
                  "refs/remotes/" + dist, check=False)[1]
        for l in out.splitlines():
            ref, date, sujet = (l.split("\x1f") + ["", ""])[:3]
            nom = ref[len(dist) + 1:]
            if nom and nom != "HEAD" and nom not in noms and ref != dist:
                distantes.append({"name": nom, "date": date, "subject": sujet})
    defaut = ""
    if dist:
        code, out, _ = git(repo, "symbolic-ref", "--short", "-q", "refs/remotes/%s/HEAD" % dist, check=False)
        defaut = out.strip().split("/", 1)[-1] if code == 0 and out.strip() else ""
    if not defaut:
        noms = {x["name"] for x in locales}
        defaut = "main" if "main" in noms else "master" if "master" in noms else ""
    return {"current": actuelle, "local": locales, "remote": distantes, "remote_name": dist or "", "default": defaut}


def fusionner(repo, nom):
    """Fusionne une branche dans la branche actuelle."""
    actuelle = branche(repo)
    if not actuelle:
        raise Erreur("Vous n'êtes sur aucune branche. Choisissez-en une d'abord.")
    if en_fusion(repo):
        raise Erreur("Terminez d'abord la fusion en cours.")
    if any(f["state"] != "nouveau" for f in fichiers(repo)):
        raise Erreur("Enregistrez ou retirez d'abord vos changements en cours : la fusion pourrait les mélanger.")
    nom = _nom_branche(repo, nom)
    if nom == actuelle:
        raise Erreur("On ne peut pas fusionner une branche dans elle-même.")
    dist = distant(repo)[0]
    # D'abord la dernière version sur GitHub : les changements faits par d'autres sont pris aussi.
    en_ligne = dist and git(repo, "fetch", dist, check=False)[0] == 0
    locale = nom if _existe(repo, nom) else None
    distante = "%s/%s" % (dist, nom) if dist and git(
        repo, "rev-parse", "--verify", "--quiet", "refs/remotes/%s/%s" % (dist, nom), check=False)[0] == 0 else None
    dans = lambda a, b: git(repo, "merge-base", "--is-ancestor", a, b, check=False)[0] == 0
    if locale and distante:
        if dans(locale, distante):
            git(repo, "update-ref", "refs/heads/" + nom, distante)  # la branche de l'ordinateur rattrape GitHub
            refs = [nom]
        elif dans(distante, locale):
            refs = [nom]
        else:
            refs = [nom, distante]  # chacune a des enregistrements que l'autre n'a pas : on prend les deux
    elif locale or distante:
        refs = [locale or distante]
    else:
        raise Erreur("Cette branche n'existe pas.")
    refs = [r for r in refs if not dans(r, "HEAD")]
    if not refs:
        return {"state": etat(repo), "uptodate": True, "online": bool(en_ligne)}
    for ref in refs:
        code, out, err = git(repo, "merge", "--no-edit", ref, check=False)
        if code != 0:
            if en_fusion(repo):
                return {"state": etat(repo), "conflict": True, "online": bool(en_ligne)}
            raise Erreur(expliquer((err + "\n" + out).strip()))
    return {"state": etat(repo), "merged": True, "online": bool(en_ligne)}


def renommer_branche(repo, ancien, nouveau):
    ancien, nouveau = _nom_branche(repo, ancien), _nom_branche(repo, nouveau)
    if not _existe(repo, ancien):
        raise Erreur("Cette branche n'existe pas.")
    if _existe(repo, nouveau):
        raise Erreur("Une branche porte déjà ce nom.")
    git(repo, "branch", "-m", ancien, nouveau)
    # Le serveur garde l'ancien nom : le prochain envoi crée la branche sous le nouveau nom.
    git(repo, "branch", "--unset-upstream", nouveau, check=False)
    return {"state": etat(repo)}


def supprimer_branche(repo, nom, forcer=False, aussi_distant=False):
    nom = _nom_branche(repo, nom)
    if nom == branche(repo):
        raise Erreur("Allez d'abord sur une autre branche : on ne peut pas supprimer la branche où l'on se trouve.")
    if _existe(repo, nom):
        if not forcer and git(repo, "merge-base", "--is-ancestor", nom, "HEAD", check=False)[0] != 0:
            amont = git(repo, "rev-parse", "--abbrev-ref", nom + "@{upstream}", check=False)
            if amont[0] != 0 or git(repo, "merge-base", "--is-ancestor", nom, amont[1].strip(), check=False)[0] != 0:
                return {"unmerged": True}
        git(repo, "branch", "-D", nom)
    if aussi_distant:
        dist = distant(repo)[0]
        if not dist:
            raise Erreur("Aucune adresse distante. Ajoutez-la dans « Réglages ».")
        git(repo, "push", dist, "--delete", nom)
        git(repo, "fetch", "--prune", check=False)
    return {"state": etat(repo)}


def nettoyer_branches(repo, noms, aussi_distant=False):
    """Supprime d'un coup les branches déjà fusionnées dans la branche actuelle."""
    actuelle = branche(repo)
    faits, gardes, distants = [], [], []
    for nom in noms if isinstance(noms, list) else []:
        nom = _nom_branche(repo, nom)
        if nom == actuelle or not _existe(repo, nom):
            continue
        if git(repo, "merge-base", "--is-ancestor", nom, "HEAD", check=False)[0] != 0:
            gardes.append(nom)      # pas (ou plus) fusionnée : on ne touche à rien
            continue
        amont = git(repo, "rev-parse", "--abbrev-ref", nom + "@{upstream}", check=False)
        git(repo, "branch", "-D", nom)
        faits.append(nom)
        if aussi_distant and amont[0] == 0 and "/" in amont[1].strip():
            dist, nom_distant = amont[1].strip().split("/", 1)
            code, out, err = git(repo, "push", dist, "--delete", nom_distant, check=False)
            if code == 0:
                distants.append(nom)
    if aussi_distant and distants:
        git(repo, "fetch", "--prune", check=False)
    if not faits:
        raise Erreur("Aucune branche à supprimer : elles ne sont pas toutes fusionnées dans la branche actuelle.")
    return {"state": etat(repo), "deleted": faits, "kept": gardes, "remote": distants}


def recuperer_branche(repo, nom):
    """Crée sur l'ordinateur une branche qui n'existe que sur le serveur, et va dessus."""
    nom = _nom_branche(repo, nom)
    dist = distant(repo)[0]
    if not dist:
        raise Erreur("Aucune adresse distante. Ajoutez-la dans « Réglages ».")
    if _existe(repo, nom):
        raise Erreur("Une branche porte déjà ce nom.")
    git(repo, "switch", "--track", "%s/%s" % (dist, nom))
    return {"state": etat(repo)}


def unifier(repo):
    """Place les fichiers de la branche actuelle sur la branche que le serveur affiche."""
    nom, cible, defaut = serveur(repo)
    if not defaut or defaut == cible:
        raise Erreur("Vous êtes déjà sur la branche affichée par le serveur.")
    b = branche(repo)
    git(repo, "merge", "--no-edit", "--allow-unrelated-histories", "refs/remotes/%s/%s" % (nom, defaut))
    git(repo, "push", nom, "HEAD:refs/heads/" + defaut)
    if git(repo, "rev-parse", "--verify", "-q", "refs/heads/" + defaut, check=False)[0]:
        git(repo, "branch", "-m", b, defaut)
        git(repo, "branch", "--set-upstream-to=%s/%s" % (nom, defaut), defaut)
    return verifier(repo)


def renommer(repo, path, nouveau):
    nouveau = (nouveau or "").strip().replace("\\", "/")
    morceaux = nouveau.split("/")
    if not nouveau or os.path.isabs(nouveau) or ":" in nouveau or \
            any(m in ("", ".", "..") or m.lower() == ".git" for m in morceaux):
        raise Erreur("Ce nom n'est pas valide.")
    if not path or not any(p == path or p.startswith(path + "/") for p in suivis(repo)):
        raise Erreur("Cet élément n'est plus dans le projet.")
    if nouveau.startswith(path + "/"):
        raise Erreur("Un dossier ne peut pas être déplacé dans lui-même.")
    src, dst = Path(repo, path), Path(repo, nouveau)
    if not os.path.lexists(src):
        raise Erreur("Ce fichier n'est plus sur votre ordinateur.")
    if relatif(repo, dst) is None:
        raise Erreur("Ce nom n'est pas valide.")
    if nouveau == path:
        return
    if os.path.lexists(dst) and not os.path.samefile(src, dst):
        raise Erreur("Un élément porte déjà ce nom : " + nouveau)
    dst.parent.mkdir(parents=True, exist_ok=True)
    git(repo, "mv", "--", path, nouveau)


def envoyer(repo):
    b = branche(repo)
    nom, _ = distant(repo)
    if not b:
        raise Erreur("Vous n'êtes sur aucune branche. Choisissez-en une d'abord.")
    if not nom:
        raise Erreur("Aucune adresse distante. Ajoutez-la dans « Réglages ».")
    if git(repo, "rev-parse", "@{upstream}", check=False)[0] == 0:
        git(repo, "push")
    else:
        git(repo, "push", "-u", nom, b)


def a_envoyer(repo):
    """Les enregistrements qui ne sont pas encore sur le serveur, du plus récent au plus ancien, avec leurs fichiers."""
    if not a_commit(repo):
        return []
    nom, _ = distant(repo)
    if git(repo, "rev-parse", "@{upstream}", check=False)[0] == 0:
        borne = ["@{upstream}..HEAD"]
    else:
        borne = ["HEAD"] + (["--not", "--remotes=" + nom] if nom else [])
    out = git(repo, "log", "-200", "-z", "--date=format:%Y-%m-%d %H:%M", "--format=%H%x1f%h%x1f%an%x1f%ad%x1f%s", *borne)
    res = []
    for l in out.split("\0"):
        l = l.strip("\n")
        if not l:
            continue
        h, court, a, d, sujet = l.split("\x1f", 4)
        lignes = git(repo, "diff-tree", "--no-commit-id", "--name-status", "-r", "--root", "-z", h, check=False)[1].split("\0")
        fichiers = []
        for i in range(0, len(lignes) - 1, 2):
            if lignes[i] and len(fichiers) < 30:
                fichiers.append({"state": lignes[i][:1], "path": lignes[i + 1]})
        res.append({"hash": h, "short": court, "author": a, "date": d, "subject": sujet, "files": fichiers,
                    "more": max(0, len([x for x in lignes[::2] if x]) - len(fichiers))})
    return res


def envoyer_jusqua(repo, h):
    """Envoie seulement les enregistrements jusqu'à celui choisi (les plus anciens d'abord, comme Git l'exige)."""
    attente = a_envoyer(repo)
    if not attente:
        return
    if not h or h == attente[0]["hash"]:
        envoyer(repo)
        return
    if h not in {c["hash"] for c in attente}:
        raise Erreur("Enregistrement inconnu.")
    b = branche(repo)
    nom, _ = distant(repo)
    if not b:
        raise Erreur("Vous n'êtes sur aucune branche. Choisissez-en une d'abord.")
    if not nom:
        raise Erreur("Aucune adresse distante. Ajoutez-la dans « Réglages ».")
    git(repo, "push", nom, "%s:refs/heads/%s" % (h, b))
    if git(repo, "rev-parse", "@{upstream}", check=False)[0] != 0:
        git(repo, "fetch", nom, b, check=False)
        git(repo, "branch", "--set-upstream-to=%s/%s" % (nom, b), b, check=False)


# ---------- Outils Git avancés ----------
# Avant toute opération qui réécrit ou jette quelque chose, Sloop garde un repère
# (refs/sloop/...) : rien n'est perdu, tout se retrouve dans « Outils ».

def _gitdir(repo):
    return Path(git(repo, "rev-parse", "--absolute-git-dir", muet=True).strip())


def _commit(repo, ref):
    """Le hash complet d'un enregistrement, ou une erreur claire."""
    ref = str(ref or "")
    if not re.fullmatch(r"[0-9a-fA-F]{4,64}|HEAD", ref):
        raise Erreur("Enregistrement inconnu.")
    code, out, _ = git(repo, "rev-parse", "--verify", "-q", ref + "^{commit}", check=False)
    if code:
        raise Erreur("Enregistrement inconnu.")
    return out.strip()


def sauvegarde(repo, raison, ref="HEAD"):
    code, out, _ = git(repo, "rev-parse", "--verify", "-q", ref, check=False)
    if code:
        return None
    base = "refs/sloop/" + time.strftime("%Y%m%d-%H%M%S") + "-" + raison
    nom, i = base, 1
    while git(repo, "rev-parse", "--verify", "-q", nom, check=False)[0] == 0:
        i += 1
        nom = base + "-" + str(i)
    git(repo, "update-ref", nom, out.strip())
    return nom


def sauvegardes(repo):
    res = []
    out = git(repo, "for-each-ref", "--sort=-refname", "--count=60",
              "--format=%(refname)%1f%(objectname)%1f%(objectname:short)%1f%(contents:subject)", "refs/sloop")
    for l in out.splitlines():
        ref, h, court, sujet = (l.split("\x1f") + ["", "", ""])[:4]
        m = re.fullmatch(r"refs/sloop/(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)\d\d-([a-z-]+?)(?:-\d+)?", ref)
        if m:
            if m.group(6) == "mise-de-cote":
                sujet = re.sub(r"^(?:On|WIP on) [^:]+: ", "", sujet)
            res.append({"ref": ref, "hash": h, "short": court, "subject": sujet, "kind": m.group(6),
                        "date": "%s-%s-%s %s:%s" % m.groups()[:5]})
    return res


def est_envoye(repo, ref="HEAD"):
    code, out, _ = git(repo, "branch", "-r", "--contains", ref, "--format=%(refname)", check=False)
    return code == 0 and bool(out.strip())


def _modifie(repo):
    return bool(git(repo, "status", "--porcelain", "--ignore-submodules=dirty").strip())


def _sans_recherche(repo):
    if recherche_etat(repo):
        raise Erreur("Une recherche de problème est en cours. Terminez-la ou arrêtez-la d'abord (onglet « Outils »).")


def _deplacer_etiquettes(repo, carte):
    """Après une réécriture, les étiquettes suivent leurs enregistrements (ancien hash -> nouveau)."""
    for t in etiquettes(repo):
        neuf = carte.get(t["hash"])
        if not neuf:
            continue
        annotee = git(repo, "cat-file", "-t", "refs/tags/" + t["name"]).strip() == "tag"
        if annotee:
            msg = git(repo, "tag", "-l", "--format=%(contents)", t["name"]).strip() or t["name"]
            git(repo, "tag", "-f", "-a", t["name"], "-m", msg, neuf)
        else:
            git(repo, "tag", "-f", t["name"], neuf)


# --- Corriger le dernier enregistrement ---

def corriger(repo, message, paths):
    if not a_commit(repo):
        raise Erreur("Il n'y a encore aucun enregistrement à corriger.")
    if en_fusion(repo):
        raise Erreur("Terminez d'abord la fusion en cours.")
    if not branche(repo):
        raise Erreur("Vous n'êtes sur aucune branche. Choisissez-en une d'abord.")
    if est_envoye(repo):
        raise Erreur("Ce dernier enregistrement est déjà sur GitHub. Le corriger créerait deux versions différentes : faites plutôt un nouvel enregistrement.")
    message = (message or "").strip()
    paths = [p for p in (paths or []) if isinstance(p, str) and p]
    if not message and not paths:
        raise Erreur("Écrivez un nouveau message ou cochez des fichiers à ajouter.")
    avant = git(repo, "rev-parse", "HEAD").strip()
    sauvegarde(repo, "correction")
    args = ["commit", "--amend", "--no-verify", "-q"] + (["-m", message] if message else ["--no-edit"])
    if paths:
        git(repo, "add", "-A", "--pathspec-from-file=-", "--pathspec-file-nul", data="\0".join(paths).encode())
        git(repo, *args, "--pathspec-from-file=-", "--pathspec-file-nul", data="\0".join(paths).encode())
    else:
        git(repo, *args, "--only")
    _deplacer_etiquettes(repo, {avant: git(repo, "rev-parse", "HEAD").strip()})
    return {"state": etat(repo)}


# --- Mettre de côté ---

def mises_de_cote(repo):
    res = []
    out = git(repo, "stash", "list", "-z", "--date=format:%Y-%m-%d %H:%M", "--format=%H%x1f%gd%x1f%cd%x1f%s", check=False)[1]
    for l in out.split("\0"):
        if not l.strip():
            continue
        h, nom, date, sujet = (l.strip("\n").split("\x1f") + ["", "", ""])[:4]
        sujet = re.sub(r"^(?:On|WIP on) [^:]+: ", "", sujet)
        code, f, _ = git(repo, "stash", "show", "--include-untracked", "--name-only", "-z", h, check=False)
        if code:
            f = git(repo, "stash", "show", "--name-only", "-z", h, check=False)[1]
        noms = [x for x in f.split("\0") if x]
        res.append({"hash": h, "date": date, "subject": sujet, "files": noms[:20], "count": len(noms)})
    return res


def _index_cote(repo, h):
    for l in git(repo, "stash", "list", "--format=%H %gd").splitlines():
        x, nom = l.split(" ", 1)
        if x == h:
            return nom
    raise Erreur("Cette mise de côté n'existe plus.")


def mettre_de_cote(repo, message, paths):
    _sans_recherche(repo)
    if en_fusion(repo):
        raise Erreur("Terminez d'abord la fusion en cours.")
    if not a_commit(repo):
        raise Erreur("Faites d'abord un premier enregistrement.")
    if not _modifie(repo):
        raise Erreur("Il n'y a aucun changement à mettre de côté.")
    paths = [p for p in (paths or []) if isinstance(p, str) and p]
    args = ["stash", "push", "--include-untracked", "-q", "-m", (message or "").strip() or T("Mis de côté par Sloop")]
    # « git stash -u » ignore les fichiers nouveaux quand GIT_LITERAL_PATHSPECS est actif.
    sans = {"GIT_LITERAL_PATHSPECS": "0"}
    if paths:
        git(repo, *args, "--pathspec-from-file=-", "--pathspec-file-nul", extra=sans,
            data="\0".join(":(literal)" + p for p in paths).encode())
    else:
        git(repo, *args, extra=sans)
    return {"state": etat(repo)}


def remettre_cote(repo, h):
    _sans_recherche(repo)
    nom = _index_cote(repo, h)
    code, out, err = git(repo, "stash", "apply", "--index", nom, check=False)
    if code:
        code, out, err = git(repo, "stash", "apply", nom, check=False)
    if code:
        if "CONFLICT" in out + err:
            return {"state": etat(repo), "conflict": True}
        raise Erreur(expliquer((err + "\n" + out).strip()))
    sauvegarde(repo, "mise-de-cote", h)
    git(repo, "stash", "drop", "-q", _index_cote(repo, h))
    return {"state": etat(repo)}


def jeter_cote(repo, h):
    nom = _index_cote(repo, h)
    sauvegarde(repo, "mise-de-cote", h)
    git(repo, "stash", "drop", "-q", nom)
    return {}


# --- Comparer deux versions, et qui a écrit chaque ligne ---

def _chemin(repo, path):
    path = str(path or "").replace("\\", "/").strip("/")
    if not path or ".." in path.split("/") or path.startswith(".git/") or path == ".git":
        raise Erreur("Fichier inconnu.")
    return path


def versions_fichier(repo, path):
    path = _chemin(repo, path)
    out = git(repo, "log", "-60", "-z", "--follow", "--date=format:%Y-%m-%d %H:%M",
              "--format=%H%x1f%h%x1f%an%x1f%ad%x1f%s", "--", path, check=False)[1]
    res = []
    for l in out.split("\0"):
        l = l.strip("\n")
        if l:
            h, court, a, d, s = l.split("\x1f", 4)
            res.append({"hash": h, "short": court, "author": a, "date": d, "subject": s})
    return {"versions": res, "disk": Path(repo, path).is_file()}


def comparer(repo, path, a, b, espaces=False, contexte=3):
    path = _chemin(repo, path)
    a = _commit(repo, a) if a else ""
    b = _commit(repo, b) if b else ""
    if not a and not b:
        raise Erreur("Choisissez au moins une version enregistrée.")
    if a and b:
        args = [a, b]
    else:
        args = [a or b]
    texte = git(repo, "diff", "--no-color", "--no-ext-diff", "-M", *_vue(espaces, contexte), *args, "--", path)
    if espaces and texte.strip() and "@@" not in texte and "Binary files" not in texte:
        return {"diff": "(Seuls des espaces sont différents entre ces deux versions.)"}
    if not texte.strip():
        return {"diff": "(Aucune différence entre ces deux versions.)"}
    if "Binary files" in texte and "@@" not in texte:
        return {"diff": "(Fichier binaire : les deux versions sont différentes, mais leur contenu ne peut pas être montré.)"}
    lignes = texte.splitlines()
    debut = next((i for i, x in enumerate(lignes) if x.startswith("@@")), 0)
    texte = "\n".join(lignes[debut:])
    return {"diff": texte[:MAX_DIFF] + ("\n…" if len(texte) > MAX_DIFF else "")}


def auteurs(repo, path, ref):
    path = _chemin(repo, path)
    args = [_commit(repo, ref)] if ref else []
    code, out, err = git(repo, "blame", "--line-porcelain", "-w", *args, "--", path, check=False)
    if code:
        raise Erreur("Impossible de savoir qui a écrit ce fichier : il n'existe pas dans cette version, ou ce n'est pas un fichier texte.")
    res, cur = [], {}
    for l in out.split("\n"):
        if l.startswith("\t"):
            if len(res) < 5000:
                res.append({"hash": cur.get("hash", ""), "author": cur.get("author", ""),
                            "date": cur.get("date", ""), "subject": cur.get("summary", ""), "text": l[1:],
                            "new": set(cur.get("hash", "")) == {"0"}})
            cur = {}
        elif re.match(r"[0-9a-f]{40,64} \d+ \d+", l):
            cur = {"hash": l.split()[0]}
        elif l.startswith("author "):
            cur["author"] = l[7:]
        elif l.startswith("author-time "):
            cur["date"] = time.strftime("%Y-%m-%d", time.localtime(int(l[12:])))
        elif l.startswith("summary "):
            cur["summary"] = l[8:]
    return {"lines": res}


# --- Étiquettes ---

def etiquettes(repo):
    out = git(repo, "for-each-ref", "--sort=-creatordate", "--count=200",
              "--format=%(refname:short)%1f%(if)%(*objectname)%(then)%(*objectname)%(else)%(objectname)%(end)"
              "%1f%(creatordate:format:%Y-%m-%d %H:%M)%1f%(contents:subject)", "refs/tags")
    res = []
    for l in out.splitlines():
        nom, h, d, s = (l.split("\x1f") + ["", "", ""])[:4]
        res.append({"name": nom, "hash": h, "short": h[:7], "date": d, "message": s})
    return res


def etiquettes_distantes(repo):
    nom, _ = distant(repo)
    if not nom:
        return {"remote": None}
    code, out, _ = git(repo, "ls-remote", "--tags", nom, check=False, muet=True, timeout=20)
    if code:
        return {"remote": None}
    return {"remote": sorted({l.split("refs/tags/", 1)[1].removesuffix("^{}") for l in out.splitlines() if "refs/tags/" in l})}


def _nom_etiquette(repo, nom):
    nom = str(nom or "").strip()
    if not nom or git(repo, "check-ref-format", "refs/tags/" + nom, check=False)[0] or nom.startswith("-"):
        raise Erreur("Ce nom d'étiquette n'est pas valide. Utilisez par exemple « v1.0 » (sans espace).")
    return nom


def etiqueter(repo, nom, h, message):
    nom = _nom_etiquette(repo, nom)
    h = _commit(repo, h or "HEAD")
    if git(repo, "rev-parse", "--verify", "-q", "refs/tags/" + nom, check=False)[0] == 0:
        raise Erreur("Une étiquette porte déjà ce nom.")
    git(repo, "tag", "-a", nom, "-m", (message or "").strip() or nom, h)
    return {"state": etat(repo)}


def envoyer_etiquettes(repo, noms):
    nom, _ = distant(repo)
    if not nom:
        raise Erreur("Aucune adresse distante. Ajoutez-la dans « Réglages ».")
    noms = [_nom_etiquette(repo, n) for n in (noms or [])]
    if not noms:
        raise Erreur("Choisissez au moins une étiquette.")
    git(repo, "push", nom, *["refs/tags/" + n for n in noms])
    return {}


def supprimer_etiquette(repo, nom, aussi_distant):
    nom = _nom_etiquette(repo, nom)
    if git(repo, "rev-parse", "--verify", "-q", "refs/tags/" + nom, check=False)[0]:
        raise Erreur("Cette étiquette n'existe plus.")
    sauvegarde(repo, "etiquette", "refs/tags/" + nom)
    git(repo, "tag", "-d", nom)
    if aussi_distant:
        d, _ = distant(repo)
        if d:
            git(repo, "push", d, ":refs/tags/" + nom)
    return {"state": etat(repo)}


# --- Retrouver un travail perdu ---

def journal_git(repo):
    out = git(repo, "log", "-g", "-120", "-z", "--date=format:%Y-%m-%d %H:%M",
              "--format=%H%x1f%h%x1f%gd%x1f%gs%x1f%s", "HEAD", check=False)[1]
    atteints = set(git(repo, "rev-list", "--branches", "--tags", "--remotes", "--max-count=50000", check=False)[1].split())
    res = []
    for l in out.split("\0"):
        l = l.strip("\n")
        if not l:
            continue
        h, court, gd, gs, s = (l.split("\x1f") + [""] * 4)[:5]
        m = re.search(r"\{(.+)\}", gd)
        action = gs.split(":", 1)[0].strip()
        genre = ("initial" if "initial" in action else "amend" if "amend" in action else
                 "merge" if action.startswith("merge") else "commit" if action.startswith("commit") else
                 "checkout" if action.startswith("checkout") else "reset" if action.startswith("reset") else
                 "pull" if action.startswith("pull") else "pick" if action.startswith("cherry-pick") else
                 "rebase" if action.startswith("rebase") else "sloop" if action.startswith("sloop") else "other")
        res.append({"hash": h, "short": court, "date": m.group(1) if m else "", "kind": genre,
                    "subject": s, "lost": h not in atteints})
    return res


def recuperer_version(repo, h, nom):
    h = _commit(repo, h)
    nom = _nom_branche(repo, nom)
    if _existe(repo, nom):
        raise Erreur("Une branche porte déjà ce nom.")
    git(repo, "branch", nom, h)
    return {"state": etat(repo), "branch": nom}


def reprendre_sauvegarde(repo, ref, nom):
    if ref not in {s["ref"] for s in sauvegardes(repo)}:
        raise Erreur("Cette sauvegarde n'existe plus.")
    if "-mise-de-cote" in ref:
        _sans_recherche(repo)
        code, out, err = git(repo, "stash", "apply", ref, check=False)
        if code and "CONFLICT" not in out + err:
            raise Erreur(expliquer((err + "\n" + out).strip()))
        return {"state": etat(repo), "conflict": bool(code)}
    return recuperer_version(repo, git(repo, "rev-parse", ref).strip(), nom)


# --- Gros fichiers (Git LFS) ---

def lfs_present(repo):
    return git(repo, "lfs", "version", check=False)[0] == 0


def gros_fichiers(repo):
    motifs = []
    attr = Path(repo, ".gitattributes")
    if attr.is_file():
        for l in attr.read_text("utf-8", "replace").splitlines():
            if "filter=lfs" in l and not l.lstrip().startswith("#"):
                motifs.append(l.split()[0])
    gros = []
    noms = [p for p in git(repo, "ls-files", "-z", "-co", "--exclude-standard").split("\0") if p]
    for p in noms:
        try:
            t = os.path.getsize(Path(repo, p))
        except OSError:
            continue
        if t >= BIG_FILE:
            gros.append({"path": p, "size": t})
    if gros:
        out = git(repo, "check-attr", "-z", "--stdin", "filter", data="\0".join(g["path"] for g in gros).encode())
        x = out.split("\0")
        dans = {x[i] for i in range(0, len(x) - 2, 3) if x[i + 2] == "lfs"}
        for g in gros:
            g["lfs"] = g["path"] in dans
    return {"present": lfs_present(repo), "patterns": motifs, "big": sorted(gros, key=lambda g: -g["size"])[:50]}


def _motif(m):
    m = str(m or "").strip()
    if not m or re.search(r"[\s\"'\\]", m) or m.startswith(("-", "#", "!")) or len(m) > 200:
        raise Erreur("Ce modèle n'est pas valide. Utilisez par exemple « *.mp4 » ou « videos/** ».")
    return m


def lfs_suivre(repo, motif):
    motif = _motif(motif)
    if not lfs_present(repo):
        raise Erreur("Git LFS n'est pas installé sur cet ordinateur.")
    git(repo, "lfs", "install", "--local")
    git(repo, "lfs", "track", "--", motif)
    return {"state": etat(repo)}


def lfs_retirer(repo, motif):
    motif = _motif(motif)
    if not lfs_present(repo):
        raise Erreur("Git LFS n'est pas installé sur cet ordinateur.")
    git(repo, "lfs", "untrack", "--", motif)
    return {"state": etat(repo)}


# --- Prendre un changement d'une autre branche ---

def changements_branche(repo, nom):
    nom = str(nom or "")
    if not _existe(repo, nom):
        raise Erreur("Cette branche n'existe plus.")
    out = git(repo, "log", "-80", "-z", "--no-merges", "--cherry-pick", "--right-only", "--date=format:%Y-%m-%d %H:%M",
              "--format=%H%x1f%h%x1f%an%x1f%ad%x1f%s", "HEAD...refs/heads/" + nom, check=False)[1]
    res = []
    for l in out.split("\0"):
        l = l.strip("\n")
        if l:
            h, court, a, d, s = l.split("\x1f", 4)
            f = git(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "-z", h, check=False)[1].split("\0")
            res.append({"hash": h, "short": court, "author": a, "date": d, "subject": s, "files": [x for x in f if x][:12]})
    return {"commits": res}


def prendre(repo, h):
    _sans_recherche(repo)
    h = _commit(repo, h)
    if en_fusion(repo):
        raise Erreur("Terminez d'abord la fusion en cours.")
    if not branche(repo):
        raise Erreur("Vous n'êtes sur aucune branche. Choisissez-en une d'abord.")
    if len(git(repo, "rev-list", "--parents", "-n", "1", h).split()) > 2:
        raise Erreur("C'est une fusion : utilisez plutôt « Fusionner ici » dans « Branches ».")
    code, out, err = git(repo, "cherry-pick", "-x", "--allow-empty", h, check=False)
    if code:
        git(repo, "cherry-pick", "--abort", check=False)
        if "CONFLICT" in out + err or "conflict" in err:
            raise Erreur("Ce changement entre en conflit avec vos fichiers. Rien n'a été modifié.")
        raise Erreur(expliquer((err + "\n" + out).strip()))
    return {"state": etat(repo)}


# --- Réorganiser les enregistrements pas encore envoyés ---

def _reorganiser_libre(repo, b, plan, attente):
    """Changer l'ordre ou retirer des enregistrements : on rejoue leurs changements un par un."""
    if _modifie(repo):
        raise Erreur("Enregistrez ou mettez de côté vos changements d'abord : changer l'ordre ou retirer un enregistrement modifie les fichiers.")
    if all(p.get("drop") for p in plan):
        raise Erreur("Gardez au moins un enregistrement. Pour tout défaire, utilisez « Revenir à cette version ».")
    groupes = []
    for p in plan:
        if p.get("drop"):
            continue
        if p.get("join") and groupes:
            groupes[-1]["all"].append(p["hash"])
        else:
            m = str(p.get("message") or "").strip()
            if not m:
                raise Erreur("Chaque enregistrement doit garder un message.")
            groupes.append({"first": p["hash"], "message": m, "all": [p["hash"]]})
    ancien = git(repo, "rev-parse", "HEAD").strip()
    parent = git(repo, "rev-parse", "--verify", "-q", attente[0]["hash"] + "^", check=False)[1].strip()
    tmp = str(_gitdir(repo) / "sloop-index-tmp")
    carte = {}
    try:
        if parent:
            git(repo, "read-tree", parent, index=tmp)
        else:
            git(repo, "read-tree", "--empty", index=tmp)
        nouveaux = []
        for g in groupes:
            for h in g["all"]:
                patch = git(repo, "diff-tree", "-p", "--binary", "--full-index", "--no-color", "--root", h)
                patch = patch.split("\n", 1)[1] if patch.startswith(h) else patch
                code, out, err = git(repo, "apply", "--cached", "-", data=patch.encode("utf-8", "surrogateescape"), index=tmp, check=False)
                if code:
                    raise Erreur("Dans cet ordre, deux enregistrements changent les mêmes lignes : Git ne peut pas les rejouer. Rien n'a été modifié.")
            arbre = git(repo, "write-tree", index=tmp).strip()
            info = git(repo, "log", "-1", "--format=%an%x1f%ae%x1f%aD", g["first"]).strip().split("\x1f")
            nouveaux.append((g, arbre, info))
    finally:
        Path(tmp).unlink(missing_ok=True)
    sauvegarde(repo, "reorganisation")
    for g, arbre, info in nouveaux:
        parent = git(repo, "commit-tree", arbre, *(["-p", parent] if parent else []), "-F", "-", data=g["message"].encode(),
                     extra={"GIT_AUTHOR_NAME": info[0], "GIT_AUTHOR_EMAIL": info[1], "GIT_AUTHOR_DATE": info[2]}).strip()
        for h in g["all"]:
            carte[h] = parent
    git(repo, "read-tree", "-m", "-u", ancien, parent)
    git(repo, "update-ref", "-m", "sloop: reorganisation", "refs/heads/" + b, parent, ancien)
    _deplacer_etiquettes(repo, carte)
    return {"state": etat(repo)}


def reorganiser(repo, plan):
    """Change les messages et regroupe des enregistrements voisins, sans toucher aux fichiers.
    plan : du plus ancien au plus récent, [{hash, message, join}] ; join = fondre dans le précédent."""
    _sans_recherche(repo)
    if en_fusion(repo):
        raise Erreur("Terminez d'abord la fusion en cours.")
    b = branche(repo)
    if not b:
        raise Erreur("Vous n'êtes sur aucune branche. Choisissez-en une d'abord.")
    attente = list(reversed(a_envoyer(repo)))
    plan = [p for p in plan if isinstance(p, dict)] if isinstance(plan, list) else []
    ordre = [str(p.get("hash")) for p in plan]
    if sorted(ordre) != sorted(c["hash"] for c in attente) or len(set(ordre)) != len(ordre):
        raise Erreur("La liste a changé entre-temps. Rouvrez « Réorganiser » et recommencez.")
    if not plan:
        raise Erreur("Il n'y a aucun enregistrement à réorganiser.")
    for c in attente:
        if len(git(repo, "rev-list", "--parents", "-n", "1", c["hash"]).split()) > 2:
            raise Erreur("Ces enregistrements contiennent une fusion : ils ne peuvent pas être réorganisés.")
    if ordre != [c["hash"] for c in attente] or any(p.get("drop") for p in plan):
        return _reorganiser_libre(repo, b, plan, attente)
    groupes = []
    for p in plan:
        if p.get("join") and groupes:
            groupes[-1]["last"] = p["hash"]
        else:
            m = str(p.get("message") or "").strip()
            if not m:
                raise Erreur("Chaque enregistrement doit garder un message.")
            groupes.append({"first": p["hash"], "last": p["hash"], "message": m, "all": []})
        groupes[-1]["all"].append(p["hash"])
    ancien = git(repo, "rev-parse", "HEAD").strip()
    parent = git(repo, "rev-parse", "--verify", "-q", attente[0]["hash"] + "^", check=False)[1].strip()
    sauvegarde(repo, "reorganisation")
    carte = {}
    for g in groupes:
        arbre_g = git(repo, "rev-parse", g["last"] + "^{tree}").strip()
        info = git(repo, "log", "-1", "--format=%an%x1f%ae%x1f%aD", g["first"]).strip().split("\x1f")
        extra = {"GIT_AUTHOR_NAME": info[0], "GIT_AUTHOR_EMAIL": info[1], "GIT_AUTHOR_DATE": info[2]}
        parent = git(repo, "commit-tree", arbre_g, *(["-p", parent] if parent else []), "-F", "-",
                     data=g["message"].encode(), extra=extra).strip()
        for h in g["all"]:
            carte[h] = parent
    git(repo, "update-ref", "-m", "sloop: reorganisation", "refs/heads/" + b, parent, ancien)
    _deplacer_etiquettes(repo, carte)
    return {"state": etat(repo)}


# --- Trouver quand un problème est apparu ---

def _fichier_recherche(repo):
    return _gitdir(repo) / "sloop-recherche.json"


def recherche_etat(repo):
    try:
        if not (_gitdir(repo) / "BISECT_START").is_file():
            return None
    except Erreur:
        return None
    try:
        info = json.loads(_fichier_recherche(repo).read_text("utf-8"))
    except (OSError, ValueError):
        info = {}
    h = git(repo, "log", "-1", "--date=format:%Y-%m-%d %H:%M", "--format=%H%x1f%h%x1f%ad%x1f%s", check=False)[1].strip().split("\x1f")
    return {"left": info.get("left"), "steps": info.get("steps"),
            "current": {"hash": h[0], "short": h[1], "date": h[2], "subject": h[3]} if len(h) == 4 else None}


def _premier_mauvais(repo, sortie):
    """L'enregistrement fautif, s'il est trouvé. On ne se fie pas au texte de Git, qui change selon les versions :
    on regarde s'il ne reste qu'un seul candidat entre les versions « bonnes » et la « mauvaise »."""
    m = re.search(r"([0-9a-f]{7,64}) is the first bad commit", sortie)
    if m:
        return m.group(1)
    code, mauvais, _ = git(repo, "rev-parse", "--verify", "-q", "refs/bisect/bad", check=False)
    if code:
        return None
    bons = git(repo, "for-each-ref", "--format=%(objectname)", "refs/bisect/good-*", check=False)[1].split()
    reste = git(repo, "rev-list", mauvais.strip(), "--not", *bons, check=False)[1].split()
    if len(reste) == 1:
        return reste[0]
    return None


def _suite_recherche(repo, sortie):
    h = _premier_mauvais(repo, sortie)
    if h:
        info = git(repo, "log", "-1", "--date=format:%Y-%m-%d %H:%M", "--format=%h%x1f%an%x1f%ad%x1f%s", h).strip().split("\x1f")
        f = git(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "-z", h, check=False)[1].split("\0")
        git(repo, "bisect", "reset", check=False)
        _fichier_recherche(repo).unlink(missing_ok=True)
        return {"state": etat(repo), "found": {"hash": h, "short": info[0], "author": info[1], "date": info[2],
                                               "subject": info[3], "files": [x for x in f if x][:20]}}
    if "only skipped commits left" in sortie:
        git(repo, "bisect", "reset", check=False)
        _fichier_recherche(repo).unlink(missing_ok=True)
        return {"state": etat(repo), "unsure": True}
    m = re.search(r"Bisecting: (\d+) revisions? left to test after this \(roughly (\d+) steps?\)", sortie)
    _fichier_recherche(repo).write_text(json.dumps({"left": int(m.group(1)) if m else None,
                                                     "steps": int(m.group(2)) if m else None}), "utf-8")
    return {"state": etat(repo)}


def recherche_debut(repo, bon):
    if recherche_etat(repo):
        raise Erreur("Une recherche est déjà en cours.")
    if en_fusion(repo):
        raise Erreur("Terminez d'abord la fusion en cours.")
    if not branche(repo):
        raise Erreur("Vous n'êtes sur aucune branche. Choisissez-en une d'abord.")
    if _modifie(repo):
        raise Erreur("Enregistrez ou mettez de côté vos changements d'abord : la recherche remplace les fichiers du dossier par d'anciennes versions.")
    bon = _commit(repo, bon)
    tete = git(repo, "rev-parse", "HEAD").strip()
    if bon == tete or git(repo, "merge-base", "--is-ancestor", bon, tete, check=False)[0]:
        raise Erreur("Choisissez une version plus ancienne que la version actuelle.")
    code, out, err = git(repo, "bisect", "start", tete, bon, check=False)
    if code:
        git(repo, "bisect", "reset", check=False)
        raise Erreur(expliquer((err + "\n" + out).strip()))
    return _suite_recherche(repo, out + err)


def recherche_reponse(repo, reponse):
    if not recherche_etat(repo):
        raise Erreur("Aucune recherche en cours.")
    mot = {"good": "good", "bad": "bad", "skip": "skip"}.get(reponse)
    if not mot:
        raise Erreur("Réponse inconnue.")
    if _modifie(repo):
        raise Erreur("Des fichiers ont été modifiés pendant le test. Annulez ces changements avant de répondre.")
    code, out, err = git(repo, "bisect", mot, check=False)
    if code and "first bad commit" not in out + err and not _premier_mauvais(repo, ""):
        raise Erreur(expliquer((err + "\n" + out).strip()))
    return _suite_recherche(repo, out + err)


def recherche_arreter(repo):
    git(repo, "bisect", "reset", check=False)
    try:
        _fichier_recherche(repo).unlink(missing_ok=True)
    except OSError:
        pass
    return {"state": etat(repo)}


# --- Sous-projets ---

def sous_projets(repo):
    if not Path(repo, ".gitmodules").is_file():
        return []
    conf = git(repo, "config", "-f", ".gitmodules", "--get-regexp", r"^submodule\..*\.(path|url)$", check=False)[1]
    par = {}
    for l in conf.splitlines():
        cle, _, val = l.partition(" ")
        nom, champ = cle[len("submodule."):].rsplit(".", 1)
        par.setdefault(nom, {})[champ] = val
    etats = {}
    for l in git(repo, "submodule", "status", check=False)[1].splitlines():
        if len(l) > 42:
            etats[l[42:].split(" (")[0].strip()] = {"-": "absent", "+": "autre", "U": "conflit"}.get(l[0], "ok")
    return [{"path": v.get("path", ""), "url": v.get("url", ""), "state": etats.get(v.get("path", ""), "absent")}
            for v in par.values() if v.get("path")]


def ajouter_sous_projet(repo, url, chemin):
    _sans_recherche(repo)
    url = adresse_complete(str(url or "").strip())
    if not re.match(r"(https://|git@|ssh://)", url):
        raise Erreur("Adresse invalide.")
    chemin = _chemin(repo, chemin)
    if os.path.lexists(Path(repo, chemin)) and any(Path(repo, chemin).iterdir()):
        raise Erreur("Ce dossier existe déjà dans le projet et n'est pas vide.")
    git(repo, "submodule", "add", "--", url, chemin, timeout=1800, muet=True)
    return {"state": etat(repo)}


def actualiser_sous_projets(repo):
    git(repo, "submodule", "update", "--init", "--recursive", timeout=1800, muet=True)
    return {"state": etat(repo)}


def retirer_sous_projet(repo, chemin):
    _sans_recherche(repo)
    chemin = _chemin(repo, chemin)
    if chemin not in {s["path"] for s in sous_projets(repo)}:
        raise Erreur("Ce sous-projet n'existe plus.")
    p = Path(repo, chemin)
    if p.is_dir() and (p / ".git").exists() and git(str(p), "status", "--porcelain", check=False)[1].strip():
        raise Erreur("Ce sous-projet a des changements qui ne sont pas enregistrés. Enregistrez-les ou annulez-les dans le sous-projet d'abord.")
    # Son historique reste dans .git/modules : il peut être remis plus tard.
    git(repo, "submodule", "deinit", "-f", "--", chemin)
    git(repo, "rm", "-q", "-f", "--", chemin)
    return {"state": etat(repo)}


# --- Plusieurs dossiers de travail ---

def dossiers_travail(repo):
    res, cur = [], None
    for l in git(repo, "worktree", "list", "--porcelain").splitlines() + [""]:
        if l.startswith("worktree "):
            cur = {"path": os.path.normpath(l[9:]), "branch": "", "detached": False}
        elif cur is not None and l.startswith("branch "):
            cur["branch"] = l[7:].removeprefix("refs/heads/")
        elif cur is not None and l == "detached":
            cur["detached"] = True
        elif cur is not None and l.startswith("prunable"):
            cur["missing"] = True
        elif not l and cur:
            res.append(cur)
            cur = None
    ici = os.path.normcase(os.path.realpath(repo))
    for i, w in enumerate(res):
        w["main"] = i == 0
        w["here"] = os.path.normcase(os.path.realpath(w["path"])) == ici
    return res


def ajouter_dossier_travail(repo, nom, dossier, nouvelle):
    nom = _nom_branche(repo, nom)
    dossier = Path(sans_option(dossier, "Dossier")).expanduser()
    if not dossier.is_absolute():
        raise Erreur("Choisissez un dossier complet, par exemple C:\\Projets\\mon-site-essai.")
    if os.path.lexists(dossier) and (not dossier.is_dir() or any(dossier.iterdir())):
        raise Erreur("Ce dossier existe déjà et n'est pas vide. Choisissez un nouveau nom de dossier.")
    if not dossier.parent.is_dir():
        raise Erreur("Ce dossier n'existe pas : " + str(dossier.parent))
    if nouvelle:
        if _existe(repo, nom):
            raise Erreur("Une branche porte déjà ce nom.")
        git(repo, "worktree", "add", "-q", "-b", nom, str(dossier))
    else:
        if not _existe(repo, nom):
            raise Erreur("Cette branche n'existe plus.")
        if nom in {w["branch"] for w in dossiers_travail(repo)}:
            raise Erreur("Cette branche est déjà ouverte dans un autre dossier de travail.")
        git(repo, "worktree", "add", "-q", str(dossier), nom)
    r = racine(dossier)
    memoriser(r)
    return {"path": r}


def retirer_dossier_travail(repo, chemin):
    w = next((x for x in dossiers_travail(repo) if os.path.normcase(x["path"]) == os.path.normcase(os.path.normpath(str(chemin or "")))), None)
    if not w or w["main"]:
        raise Erreur("Ce dossier de travail n'existe plus.")
    if w["here"]:
        raise Erreur("Ouvrez d'abord un autre dossier dans Sloop : celui-ci est ouvert.")
    p = Path(w["path"])
    base = ""
    if p.is_dir():
        if git(str(p), "status", "--porcelain", check=False)[1].strip():
            raise Erreur("Ce dossier de travail a des changements qui ne sont pas enregistrés. Enregistrez-les d'abord.")
        base = CORBEILLE / (time.strftime("%Y-%m-%d %Hh%M %S") + " " + secrets.token_hex(2))
        base.mkdir(parents=True, exist_ok=True)
        try:
            shutil.move(str(p), str(base / p.name))
        except OSError as e:
            raise Erreur("Impossible de déplacer ce dossier. Il est peut-être ouvert dans un autre programme.\n%s" % e)
    git(repo, "worktree", "prune")
    ecrire_config([x for x in lire_config() if os.path.normcase(x) != os.path.normcase(str(p))])
    return {"trash": str(base)}


def outils(repo):
    """Tout ce que montre l'onglet « Outils »."""
    dernier = None
    if a_commit(repo):
        h = git(repo, "log", "-1", "--date=format:%Y-%m-%d %H:%M", "--format=%H%x1f%h%x1f%an%x1f%ad%x1f%B").split("\x1f", 4)
        dernier = {"hash": h[0], "short": h[1], "author": h[2], "date": h[3], "message": h[4].strip(),
                   "sent": est_envoye(repo)}
    autres = [b for b in git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads").splitlines() if b != branche(repo)]
    return {"last": dernier, "stashes": mises_de_cote(repo), "tags": etiquettes(repo),
            "reflog": journal_git(repo), "backups": sauvegardes(repo), "lfs": gros_fichiers(repo),
            "outgoing": a_envoyer(repo), "others": autres, "bisect": recherche_etat(repo),
            "subs": sous_projets(repo), "worktrees": dossiers_travail(repo),
            "versions": [c for c in etat(repo)["log"]], "tracked": suivis(repo)[:20000]}


# ---------- 1.5.0 ----------

SECRETS = [
    (r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP |ENCRYPTED )?PRIVATE KEY", "cle"),
    (r"\bgh[pousr]_[A-Za-z0-9]{36,}", "github"),
    (r"\bgithub_pat_[A-Za-z0-9_]{30,}", "github"),
    (r"\bAKIA[0-9A-Z]{16}\b", "aws"),
    (r"\bAIza[0-9A-Za-z_\-]{35}", "google"),
    (r"\bGOCSPX-[A-Za-z0-9_\-]{20,}", "google"),
    (r"\bsk_live_[A-Za-z0-9]{20,}|\bsk-(?:proj-|ant-)?[A-Za-z0-9_\-]{32,}", "api"),
    (r"\bxox[baprs]-[A-Za-z0-9-]{10,}", "slack"),
    (r"(?i)\b(?:password|passwd|pwd|mot_?de_?passe|motdepasse|secret|api_?key|access_?token|token)\b[\"']?\s*[:=]\s*[\"'][^\"'\s]{6,}[\"']", "motdepasse"),
]
NOM_SENSIBLE = re.compile(r"(?i)(^|/)(\.env(\.(?!example$|sample$|template$)[\w.-]+)?|id_rsa|id_dsa|id_ecdsa|id_ed25519|[^/]*\.(pem|key|p12|pfx|keystore|jks)|credentials\.json|secrets?\.(json|ya?ml|txt|ini))$")
LIMITE_GITHUB = 100 * 1024 * 1024


def _masquer(t):
    t = t.strip()
    return (t[:4] + "…" + "•" * 6) if len(t) > 4 else "•" * 6


def _base_envoi(repo, attente):
    p = git(repo, "rev-parse", "--verify", "-q", attente[-1]["hash"] + "^", check=False)[1].strip()
    return p or git(repo, "hash-object", "-t", "tree", "--stdin", data=b"").strip()


def verifier_envoi(repo, jusqua=None):
    """Avant l'envoi : mots de passe, clés et fichiers trop gros dans ce qui va partir sur GitHub."""
    attente = a_envoyer(repo)
    if not attente:
        return {"alerts": [], "big": []}
    hashes = [c["hash"] for c in attente]
    h = jusqua if jusqua in hashes else hashes[0]
    attente = attente[hashes.index(h):]
    base = _base_envoi(repo, attente)
    alertes, vus = [], set()
    noms = git(repo, "diff", "--name-only", "-z", "--no-renames", "--diff-filter=AMR", base, h, check=False)[1].split("\0")
    for p in noms:
        if p and NOM_SENSIBLE.search(p):
            alertes.append({"path": p, "kind": "fichier", "line": 0, "excerpt": ""})
            vus.add(p)
    out = git(repo, "diff", "-U0", "--no-color", "--no-ext-diff", "--no-renames", "--diff-filter=AMR", base, h, check=False)[1]
    fichier, ligne = None, 0
    for l in out.split("\n"):
        if l.startswith("+++ "):
            fichier = l[6:] if l.startswith("+++ b/") else None
        elif l.startswith("@@"):
            m = re.search(r"\+(\d+)", l)
            ligne = int(m.group(1)) if m else 0
        elif l.startswith("+") and fichier:
            for motif, genre in SECRETS:
                m = re.search(motif, l)
                if m and (fichier, genre) not in vus and len(alertes) < 50:
                    alertes.append({"path": fichier, "kind": genre, "line": ligne, "excerpt": _masquer(m.group(0))})
                    vus.add((fichier, genre))
            ligne += 1
    gros = []
    for p in noms:
        if p:
            code, t, _ = git(repo, "cat-file", "-s", h + ":" + p, check=False)
            if not code and t.strip().isdigit() and int(t) > LIMITE_GITHUB:
                gros.append({"path": p, "size": int(t)})
    return {"alerts": alertes, "big": gros}


def _reecrire(repo, attente, changer, raison):
    """Réécrit les enregistrements pas encore envoyés (du plus ancien au plus récent).
    changer(index_temporaire, enregistrement) prépare l'arbre ; les fichiers du dossier ne bougent pas."""
    b = branche(repo)
    ancien = git(repo, "rev-parse", "HEAD").strip()
    parent = git(repo, "rev-parse", "--verify", "-q", attente[0]["hash"] + "^", check=False)[1].strip()
    tmp = str(_gitdir(repo) / "sloop-index-tmp")
    sauvegarde(repo, raison)
    carte = {}
    try:
        for c in attente:
            git(repo, "read-tree", c["hash"], index=tmp)
            changer(tmp, c)
            arbre = git(repo, "write-tree", index=tmp).strip()
            if parent and arbre == git(repo, "rev-parse", parent + "^{tree}").strip() and \
                    git(repo, "rev-parse", c["hash"] + "^{tree}").strip() != arbre:
                carte[c["hash"]] = parent
                continue          # il ne restait que ce fichier : l'enregistrement devient vide, on le retire
            info = git(repo, "log", "-1", "--format=%an%x1f%ae%x1f%aD%x1f%B", c["hash"]).split("\x1f", 3)
            parent = git(repo, "commit-tree", arbre, *(["-p", parent] if parent else []), "-F", "-",
                         data=info[3].rstrip("\n").encode() or b"-",
                         extra={"GIT_AUTHOR_NAME": info[0], "GIT_AUTHOR_EMAIL": info[1], "GIT_AUTHOR_DATE": info[2]}).strip()
            carte[c["hash"]] = parent
    finally:
        Path(tmp).unlink(missing_ok=True)
    if not parent:
        raise Erreur("Ce fichier est le seul de tous vos enregistrements : il ne peut pas être retiré.")
    git(repo, "update-ref", "-m", "sloop: " + raison, "refs/heads/" + b, parent, ancien)
    _deplacer_etiquettes(repo, carte)


def retirer_des_envois(repo, chemin):
    """Retire un fichier de tous les enregistrements pas encore envoyés. Il reste sur l'ordinateur, ignoré."""
    _sans_recherche(repo)
    chemin = _chemin(repo, chemin)
    if en_fusion(repo) or not branche(repo):
        raise Erreur("Terminez d'abord la fusion en cours.")
    attente = list(reversed(a_envoyer(repo)))
    if not attente:
        raise Erreur("Il n'y a aucun enregistrement à réorganiser.")
    for c in attente:
        if len(git(repo, "rev-list", "--parents", "-n", "1", c["hash"]).split()) > 2:
            raise Erreur("Ces enregistrements contiennent une fusion : ils ne peuvent pas être réorganisés.")
    _reecrire(repo, attente, lambda tmp, c: git(repo, "rm", "-q", "--cached", "--ignore-unmatch", "--", chemin, index=tmp),
              "retrait")
    git(repo, "rm", "-q", "--cached", "--ignore-unmatch", "--", chemin, check=False)
    ign = Path(repo, ".gitignore")
    lignes = ign.read_text("utf-8", "replace").splitlines() if ign.is_file() else []
    if "/" + chemin not in lignes:
        with open(ign, "a", encoding="utf-8") as f:
            f.write(("\n" if lignes and not ign.read_text("utf-8", "replace").endswith("\n") else "") + "/" + chemin + "\n")
    return {"state": etat(repo)}


# --- Annuler ---

def annuler_dernier(repo):
    """Défait le dernier enregistrement (pas encore envoyé) ; ses changements reviennent dans « Changements »."""
    _sans_recherche(repo)
    if en_fusion(repo):
        raise Erreur("Terminez d'abord la fusion en cours.")
    if not branche(repo):
        raise Erreur("Vous n'êtes sur aucune branche. Choisissez-en une d'abord.")
    if not a_commit(repo):
        raise Erreur("Il n'y a encore aucun enregistrement à corriger.")
    if est_envoye(repo):
        raise Erreur("Cet enregistrement est déjà sur GitHub : utilisez plutôt « Annuler ce changement » dans l'Historique.")
    if git(repo, "rev-parse", "--verify", "-q", "HEAD^", check=False)[0]:
        raise Erreur("C'est le tout premier enregistrement : il ne peut pas être annulé.")
    tete = git(repo, "rev-parse", "HEAD").strip()
    if any(t["hash"] == tete for t in etiquettes(repo)):
        raise Erreur("Une étiquette est posée sur cet enregistrement. Supprimez-la d'abord dans « Étiquettes ».")
    sauvegarde(repo, "annulation")
    git(repo, "reset", "-q", "HEAD^")
    return {"state": etat(repo)}


def annuler_changement(repo, h):
    """Crée un nouvel enregistrement qui défait celui choisi. L'historique n'est pas réécrit."""
    _sans_recherche(repo)
    h = _commit(repo, h)
    if en_fusion(repo):
        raise Erreur("Terminez d'abord la fusion en cours.")
    if not branche(repo):
        raise Erreur("Vous n'êtes sur aucune branche. Choisissez-en une d'abord.")
    if len(git(repo, "rev-list", "--parents", "-n", "1", h).split()) > 2:
        raise Erreur("C'est une fusion : elle ne peut pas être annulée ici. Utilisez plutôt « Revenir à cette version ».")
    if git(repo, "diff", "--cached", "--quiet", check=False)[0]:
        git(repo, "reset", "-q", check=False)
    sujet = git(repo, "log", "-1", "--format=%s", h).strip()
    code, out, err = git(repo, "revert", "--no-commit", h, check=False)
    if code:
        git(repo, "revert", "--abort", check=False)
        if "conflict" in (out + err).lower():
            raise Erreur("Ce changement a été modifié depuis : l'annuler entre en conflit avec vos fichiers. Rien n'a été modifié.")
        raise Erreur(expliquer((err + "\n" + out).strip()))
    if not git(repo, "diff", "--cached", "--quiet", check=False)[0]:
        git(repo, "revert", "--quit", check=False)
        raise Erreur("Ce changement est déjà annulé : il n'y a rien à défaire.")
    git(repo, "commit", "-q", "--no-verify", "-m", T("Annule « %s »") % sujet)
    return {"state": etat(repo)}


# --- Régler un conflit ---

def _etape(repo, n, chemin):
    code, out, _ = git(repo, "cat-file", "-p", ":%d:%s" % (n, chemin), check=False)
    return None if code else out


def versions_conflit(repo, chemin):
    chemin = _chemin(repo, chemin)
    mien, leur, base = _etape(repo, 2, chemin), _etape(repo, 3, chemin), _etape(repo, 1, chemin)
    if mien is None and leur is None:
        raise Erreur("Ce fichier n'est plus en conflit.")
    binaire = any(x is not None and "\0" in x[:8000] for x in (mien, leur))
    coupe = lambda x: None if x is None else ("" if binaire else x[:200000])
    return {"mine": coupe(mien), "theirs": coupe(leur), "base": base is not None, "binary": binaire}


def regler_conflit(repo, chemin, choix):
    chemin = _chemin(repo, chemin)
    if choix not in ("mine", "theirs", "both", "done"):
        raise Erreur("Réponse inconnue.")
    p = Path(repo, chemin)
    if choix in ("mine", "theirs"):
        n = 2 if choix == "mine" else 3
        if git(repo, "rev-parse", "--verify", "-q", ":%d:%s" % (n, chemin), check=False)[0]:
            git(repo, "rm", "-q", "--", chemin)          # ce côté avait supprimé le fichier
            return {"state": etat(repo)}
        git(repo, "checkout", "--ours" if n == 2 else "--theirs", "--", chemin)
    elif choix == "both":
        mien, leur, base = (_etape(repo, n, chemin) for n in (2, 3, 1))
        if mien is None or leur is None:
            raise Erreur("Un des deux côtés a supprimé ce fichier : choisissez une des deux versions.")
        d = Path(tempfile.mkdtemp())
        try:
            for nom, txt in (("m", mien), ("b", base or ""), ("t", leur)):
                (d / nom).write_bytes(txt.encode("utf-8", "surrogateescape"))
            code, out, _ = git(repo, "merge-file", "-p", "--union", str(d / "m"), str(d / "b"), str(d / "t"), check=False)
            p.write_bytes(out.encode("utf-8", "surrogateescape"))
        finally:
            shutil.rmtree(d, ignore_errors=True)
    elif p.is_file() and re.search(r"^(<{7}|>{7})( |$)", p.read_text("utf-8", "replace"), re.M):
        raise Erreur("Le fichier contient encore des marques de conflit (<<<<<<< ou >>>>>>>). Retirez-les d'abord.")
    git(repo, "add", "--", chemin) if p.exists() else git(repo, "rm", "-q", "--cached", "--", chemin, check=False)
    return {"state": etat(repo)}


# --- Enregistrer seulement une partie d'un fichier ---

def _morceaux(repo, chemin):
    return _decouper(git(repo, "diff", "-U3", "--no-color", "--no-ext-diff", "HEAD", "--", chemin, check=False)[1])


def parties_fichier(repo, chemin):
    chemin = _chemin(repo, chemin)
    if not a_commit(repo) or chemin not in set(suivis(repo)):
        raise Erreur("Choisissez un fichier déjà enregistré et modifié.")
    _, m = _morceaux(repo, chemin)
    if not m:
        raise Erreur("Ce fichier n'a pas de changement qui puisse être coupé en parties (fichier binaire, ou aucun changement).")
    return {"hunks": m}


def _garder_lignes(morceau, garder):
    """Un morceau de changement où seules les lignes choisies (+ ou -) restent des changements."""
    lignes = morceau.rstrip("\n").split("\n")
    sortie, change, garde_prec = [lignes[0]], False, False
    for i, l in enumerate(lignes[1:]):
        if l.startswith("+"):
            if i in garder:
                sortie.append(l); change = True; garde_prec = True
            else:
                garde_prec = False
        elif l.startswith("-"):
            if i in garder:
                sortie.append(l); change = True
            else:
                sortie.append(" " + l[1:])
            garde_prec = True
        elif l.startswith("\\"):
            if garde_prec:
                sortie.append(l)
        else:
            sortie.append(l); garde_prec = True
    return ("\n".join(sortie) + "\n") if change else ""


def _patch_lignes(tete, m, lignes):
    par = {}
    for x in lignes if isinstance(lignes, list) else []:
        if isinstance(x, list) and len(x) == 2 and all(isinstance(v, int) and v >= 0 for v in x) and x[0] < len(m):
            par.setdefault(x[0], set()).add(x[1])
    corps = "".join(_garder_lignes(m[h], par[h]) for h in sorted(par))
    return tete + corps if corps else ""


def enregistrer_parties(repo, chemin, message, pousser, lignes):
    _sans_recherche(repo)
    chemin = _chemin(repo, chemin)
    message = (message or "").strip()
    if not message:
        raise Erreur("Écrivez en quelques mots ce que vous avez changé.")
    if en_fusion(repo):
        raise Erreur("Terminez d'abord la fusion en cours.")
    b = branche(repo)
    if not b:
        raise Erreur("Vous n'êtes sur aucune branche. Choisissez-en une d'abord.")
    tete, m = _morceaux(repo, chemin)
    patch = _patch_lignes(tete, m, lignes)
    if not patch:
        raise Erreur("Cochez au moins une ligne.")
    ancien = git(repo, "rev-parse", "HEAD").strip()
    tmp = str(_gitdir(repo) / "sloop-index-tmp")
    try:
        git(repo, "read-tree", "HEAD", index=tmp)
        code, out, err = git(repo, "apply", "--cached", "--recount", "--whitespace=nowarn", "-", data=patch.encode("utf-8", "surrogateescape"), index=tmp, check=False)
        if code:
            raise Erreur("Ces parties ne peuvent pas être enregistrées seules. Enregistrez le fichier entier.")
        arbre = git(repo, "write-tree", index=tmp).strip()
    finally:
        Path(tmp).unlink(missing_ok=True)
    neuf = git(repo, "commit-tree", arbre, "-p", ancien, "-F", "-", data=message.encode()).strip()
    git(repo, "update-ref", "-m", "sloop: parties", "refs/heads/" + b, neuf, ancien)
    git(repo, "reset", "-q", "--", chemin, check=False)
    if pousser:
        envoyer(repo)
    return {"state": etat(repo)}


# --- Chercher dans l'historique ---

def chercher(repo, q):
    q = str(q or "").strip()
    if not q or not a_commit(repo):
        return {"results": []}
    fmt = "--format=%h%x1f%H%x1f%an%x1f%ad%x1f%at%x1f%s%x1f%B"
    vus, res = set(), []
    sorties = [git(repo, "log", "-80", "-z", "-i", "--fixed-strings", "--grep=" + q, "--date=format:%Y-%m-%d %H:%M", fmt, check=False)[1],
               git(repo, "log", "-80", "-z", "-i", "--fixed-strings", "--author=" + q, "--date=format:%Y-%m-%d %H:%M", fmt, check=False)[1]]
    motif = ":(icase,glob)**/*" + re.sub(r"[*?\[\]\\]", "", q) + "*"
    sorties.append(git(repo, "log", "-80", "-z", "--date=format:%Y-%m-%d %H:%M", fmt, "--", motif, extra={"GIT_LITERAL_PATHSPECS": "0"}, check=False)[1])
    for out in sorties:
        for l in out.split("\0"):
            l = l.strip("\n")
            if l:
                h, full, a, d, t, s, corps = l.split("\x1f", 6)
                if full not in vus:
                    vus.add(full)
                    res.append({"hash": h, "full": full, "author": a, "date": d, "t": int(t), "subject": s, "body": corps.strip(), "tags": []})
    res.sort(key=lambda x: -x["t"])
    return {"results": res[:100]}


# ---------- Ce qui a changé dans le code (pour le message proposé) ----------

_MOTS_CLES = {"if", "for", "while", "switch", "catch", "return", "function", "else", "do", "try", "with", "new", "typeof", "await", "elif", "except", "sizeof", "foreach", "using", "lock", "fixed", "unless", "until", "case", "in", "not", "and", "or", "is", "def", "class", "print", "lambda", "yield", "assert", "del", "pass", "raise", "global", "nonlocal", "import", "from", "as", "const", "let", "var", "this", "self", "super"}
_R = re.compile
_FONCTIONS = {
    "py": [_R(r"^\s*(?:async\s+)?def\s+(\w+)")],
    "js": [_R(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)"),
           _R(r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:function\b|\([^)]*\)\s*=>|[A-Za-z_$][\w$]*\s*=>)"),
           _R(r"^\s*(?:(?:async|static|get|set|public|private|protected)\s+)*([A-Za-z_$][\w$]*)\s*\([^()]*\)\s*\{\s*$")],
    "php": [_R(r"\bfunction\s+&?\s*(\w+)\s*\(")],
    "go": [_R(r"^\s*func\s+(?:\([^)]*\)\s*)?(\w+)\s*\(")],
    "rb": [_R(r"^\s*def\s+(?:self\.)?([\w?!]+)")],
    "rs": [_R(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+(\w+)")],
    "sh": [_R(r"^\s*(?:function\s+)?([A-Za-z_][\w-]*)\s*\(\)\s*\{?"), _R(r"^\s*function\s+([A-Za-z_][\w-]*)")],
    "ps": [_R(r"^\s*function\s+([\w-]+)", re.I)],
    "bat": [_R(r"^\s*:([A-Za-z_]\w*)\s*$")],
    "c": [_R(r"^\s*(?:\w+\s+)*fun\s+(?:<[^>]*>\s*)?(?:\w+\.)?(\w+)\s*\("), _R(r"^\s*(?:\w+\s+)*func\s+(\w+)"),
          _R(r"^\s*(?:\w+\s+)*def\s+(\w+)"),
          _R(r"^\s*(?:[\w:<>,*&\[\]?]+\s+)+[*&]*([A-Za-z_]\w*)\s*\([^;{}]*\)\s*(?:const\s*)?(?:throws\s+[\w., ]+)?(?:\{\s*)?$")],
    "lua": [_R(r"^\s*(?:local\s+)?function\s+([\w.:]+)"), _R(r"^\s*(?:local\s+)?([\w.]+)\s*=\s*function\b")],
    "sql": [_R(r"^\s*create\s+(?:or\s+replace\s+)?(?:function|procedure|trigger)\s+(?:if\s+not\s+exists\s+)?([\w.\"`\[\]]+)", re.I)],
    "r": [_R(r"^\s*([\w.]+)\s*(?:<-|=)\s*function\s*\(")],
    "pl": [_R(r"^\s*sub\s+(\w+)")],
    "vb": [_R(r"^\s*(?:(?:public|private|friend|protected|shared|static|overrides|async)\s+)*(?:sub|function)\s+(\w+)", re.I)],
    "pas": [_R(r"^\s*(?:class\s+)?(?:procedure|function|constructor|destructor)\s+([\w.]+)", re.I)],
}
_CLASSES = {"py": _R(r"^\s*class\s+(\w+)"), "js": _R(r"^\s*(?:export\s+)?(?:default\s+)?class\s+([A-Za-z_$][\w$]*)"),
            "php": _R(r"^\s*(?:abstract\s+|final\s+)?class\s+(\w+)"), "rb": _R(r"^\s*class\s+([\w:]+)"),
            "c": _R(r"^\s*(?:(?:public|private|internal|static|abstract|sealed|final|open|data|inner|partial)\s+)*(?:class|struct|interface|enum|object|record|protocol)\s+(\w+)"),
            "sql": _R(r"^\s*create\s+(?:or\s+replace\s+)?(?:table|view)\s+(?:if\s+not\s+exists\s+)?([\w.\"`\[\]]+)", re.I),
            "vb": _R(r"^\s*(?:(?:public|private|friend)\s+)?(?:class|module|structure)\s+(\w+)", re.I),
            "pl": _R(r"^\s*package\s+([\w:]+)"), "lua": None, "r": None, "pas": _R(r"^\s*(\w+)\s*=\s*class\b", re.I),
            "rs": _R(r"^\s*(?:pub\s+)?(?:struct|enum|trait|impl)\s+(\w+)"), "go": _R(r"^\s*type\s+(\w+)\s+struct")}
_VARIABLES = {"py": _R(r"^\s*(?:self\.)?([A-Za-z_]\w*)\s*(?::\s*[\w\[\], .|]+)?\s*(?:[-+*/%|&]?=)(?!=)"),
              "js": _R(r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)"),
              "php": _R(r"^\s*(\$\w+)\s*=(?!=)"), "go": _R(r"^\s*(?:var\s+(\w+)|(\w+)\s*:=)"),
              "rb": _R(r"^\s*(@?\w+)\s*=(?!=)"), "rs": _R(r"^\s*let\s+(?:mut\s+)?(\w+)"),
              "sh": _R(r"^\s*(?:export\s+|local\s+)?([A-Za-z_]\w*)=") , "ps": _R(r"^\s*(\$\w+)\s*=(?!=)"),
              "bat": _R(r"^\s*set\s+(?:/[ap]\s+)?\"?(\w+)=", re.I),
              "lua": _R(r"^\s*(?:local\s+)?([A-Za-z_][\w.]*)\s*=(?!=)"), "r": _R(r"^\s*([\w.]+)\s*(?:<-|=)(?!=)"),
              "pl": _R(r"^\s*(?:my|our|local)\s+([$@%]\w+)"), "vb": _R(r"^\s*(?:dim|const|private|public)\s+(\w+)", re.I),
              "pas": _R(r"^\s*(\w+)\s*:\s*[\w.<>]+\s*(?:=|;)"), "sql": None,
              "c": _R(r"^\s*(?:(?:private|public|internal|override|lateinit|static|const)\s+)*(?:val|var|let)\s+(\w+)|^\s*(?:(?:const|static|final|readonly|public|private|var|let|auto|unsigned)\s+)*[\w:<>\[\]*&]+\s+\**([A-Za-z_]\w*)\s*(?:=(?!=)|;)")}
_IMPORTS = {"py": _R(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))"),
            "js": _R(r"""^\s*import\b(?:.*?\bfrom\s*)?\s*['"]([^'"]+)['"]|\brequire\(\s*['"]([^'"]+)['"]\s*\)"""),
            "php": _R(r"""^\s*(?:use\s+([\w\\]+)|(?:require|include)(?:_once)?\s*\(?\s*['"]([^'"]+))"""),
            "go": _R(r"""^\s*(?:import\s+)?"([\w./-]+)"\s*$"""), "rb": _R(r"""^\s*require(?:_relative)?\s+['"]([^'"]+)"""),
            "rs": _R(r"^\s*use\s+([\w:]+)"), "lua": _R(r"""require\s*\(?\s*['"]([^'"]+)"""),
            "r": _R(r"^\s*(?:library|require)\(\s*['\"]?([\w.]+)"), "pl": _R(r"^\s*use\s+([\w:]+)"),
            "vb": _R(r"^\s*imports\s+([\w.]+)", re.I), "pas": _R(r"^\s*uses\s+([\w., ]+)", re.I), "c": _R(r"""^\s*(?:#include\s*[<"]([^>"]+)|using\s+([\w.]+)\s*;|import\s+([\w.*]+)\s*;)""")}
_TYPES = {".py": "py", ".pyw": "py", ".js": "js", ".mjs": "js", ".cjs": "js", ".jsx": "js", ".ts": "js", ".tsx": "js", ".vue": "html",
          ".svelte": "html", ".html": "html", ".htm": "html", ".xhtml": "html", ".css": "css", ".scss": "css", ".sass": "css", ".less": "css",
          ".php": "php", ".go": "go", ".rb": "rb", ".rs": "rs", ".sh": "sh", ".bash": "sh", ".zsh": "sh", ".ps1": "ps", ".psm1": "ps",
          ".bat": "bat", ".cmd": "bat", ".c": "c", ".h": "c", ".cpp": "c", ".hpp": "c", ".cc": "c", ".cs": "c", ".java": "c", ".kt": "c",
          ".swift": "c", ".dart": "c", ".kts": "c", ".scala": "c", ".groovy": "c", ".gradle": "c", ".m": "c", ".mm": "c",
          ".lua": "lua", ".sql": "sql", ".r": "r", ".pl": "pl", ".pm": "pl", ".vb": "vb", ".vbs": "vb", ".bas": "vb", ".cls": "vb",
          ".pas": "pas", ".pp": "pas", ".dpr": "pas", ".xml": "html", ".svg": "html", ".xaml": "html", ".csproj": "html", ".jsx": "js",
          ".astro": "html", ".twig": "html", ".erb": "html", ".ejs": "html", ".hbs": "html", ".jinja": "html", ".j2": "html", ".json": "json", ".yml": "yaml", ".yaml": "yaml", ".toml": "ini", ".ini": "ini", ".cfg": "ini",
          ".conf": "ini", ".env": "ini", ".properties": "ini", ".md": "md", ".markdown": "md"}


def _sorte(chemin):
    nom = chemin.rsplit("/", 1)[-1].lower()
    if nom.startswith(".env"):
        return "ini"
    return _TYPES.get(os.path.splitext(nom)[1], "")


def _commentaire(t, s):
    t = t.strip()
    if not t:
        return False
    if s in ("py", "sh", "rb", "yaml", "ps") and t.startswith("#") and not t.startswith("#!"):
        return True
    if s == "ini" and t[0] in "#;":
        return True
    if s == "bat" and (t.lower().startswith("rem ") or t.lower() == "rem" or t.startswith("::")):
        return True
    if s in ("lua", "sql") and t.startswith("--"):
        return True
    if s in ("r", "pl") and t.startswith("#") and not t.startswith("#!"):
        return True
    if s == "vb" and (t.startswith("'") or t.lower().startswith("rem ")):
        return True
    if s == "pas" and (t.startswith("//") or t.startswith("{") or t.startswith("(*")):
        return True
    if s in ("js", "php", "go", "rs", "c", "css", "html") and (t.startswith("//") or t.startswith("/*") or t.startswith("*") or t.endswith("*/")):
        return s != "css" or not t.startswith("*") or t.startswith("*/") or t.startswith("* ") or t == "*"
    if s == "php" and t.startswith("#"):
        return True
    if s in ("html", "md") and (t.startswith("<!--") or t.endswith("-->")):
        return True
    return False


def _nom(m):
    n = next((g for g in m.groups() if g), "")
    return n[:40]


def _fonction(t, s):
    for r in _FONCTIONS.get("js" if s == "html" else s, []):
        m = r.search(t)
        if m and _nom(m) and _nom(m) not in _MOTS_CLES:
            return _nom(m) + ("" if s == "bat" else "()")
    return None


def _definition(t, s):
    r = _CLASSES.get("js" if s == "html" else s)
    m = r.search(t) if r else None
    if m and _nom(m):
        return ("table" if s == "sql" else "classe", _nom(m))
    f = _fonction(t, s)
    if f:
        return ("fonction", f)
    if s == "css":
        m = re.match(r"^\s*([^{};@/][^{};]*?)\s*\{", t)
        if m and not re.match(r"^(?:if|for|while|else|switch|function|try|catch)\b", m.group(1)):
            return ("style", re.sub(r"\s+", " ", m.group(1))[:40])
    return None


def _elements(t, s):
    """Les éléments nommés sur une ligne : [(sorte, nom)]."""
    res = []
    if s in ("json",):
        m = re.match(r'^\s*"([^"]+)"\s*:', t)
        return [("cle", m.group(1)[:40])] if m else []
    if s == "yaml":
        m = re.match(r"^\s*-?\s*([\w.-]+)\s*:(?!//)", t)
        return [("cle", m.group(1)[:40])] if m else []
    if s == "ini":
        m = re.match(r"^\s*(?:export\s+)?([\w.-]+)\s*[=:]", t) or re.match(r"^\s*\[([^\]]+)\]", t)
        return [("cle", m.group(1)[:40])] if m else []
    if s == "md":
        m = re.match(r"^\s*#{1,6}\s+(.+?)\s*#*\s*$", t)
        return [("titre", m.group(1)[:40])] if m else []
    if s == "html":
        for m in re.finditer(r"""\bid\s*=\s*["']([^"'{}]+)["']""", t):
            res.append(("id", m.group(1)[:40]))
        for m in re.finditer(r"""\bclass\s*=\s*["']([^"'{}]+)["']""", t):
            res += [("cls", c[:40]) for c in m.group(1).split()[:4]]
        for m in re.finditer(r"<h([1-6])[^>]*>(.*?)</h\1>", t, re.I):
            x = re.sub(r"<[^>]+>", "", m.group(2)).strip()
            if x:
                res.append(("titre", x[:40]))
        if res or re.search(r"^\s*<", t):
            return res
    d = _definition(t, s)
    if d:
        return [d]
    r = _IMPORTS.get("js" if s == "html" else s)
    m = r.search(t) if r else None
    if m and _nom(m):
        return [("import", _nom(m))]
    r = _VARIABLES.get("js" if s == "html" else s)
    m = r.search(t) if r else None
    if m and _nom(m) and _nom(m) not in _MOTS_CLES and not t.lstrip().startswith("return"):
        return [("variable", _nom(m))]
    return res


def _englobant(lignes, i, cote, s, tete):
    """La fonction, la classe ou le style qui contient la ligne i."""
    t = lignes[i][1:]
    retrait = len(t) - len(t.lstrip())
    for j in range(i - 1, -1, -1):
        l = lignes[j]
        if not l or l[0] not in (" ", cote):
            continue
        u = l[1:]
        r = len(u) - len(u.lstrip())
        if s == "py" and (not u.strip() or r >= retrait):
            continue
        d = _definition(u, s)
        if d:
            return d
        if s == "css" and "}" in u:
            break
    m = re.match(r"^@@[^@]*@@\s?(.*)$", tete)
    return _definition(m.group(1), s) if m and m.group(1) else None


def analyser_changements(chemin, morceaux):
    """Liste ce qui a changé : [{k: sorte, a: 0 ajout / 1 modif / 2 retrait, n: nom ou c: nombre}]."""
    s = _sorte(chemin)
    if not s:
        return []
    plus, moins, touche, notes = [], [], [], {"+": 0, "-": 0}
    for morceau in morceaux:
        lignes = morceau.rstrip("\n").split("\n")
        tete, lignes = lignes[0], lignes[1:]
        for i, l in enumerate(lignes):
            if not l or l[0] not in "+-":
                continue
            t = l[1:].rstrip("\r")
            if not t.strip():
                continue
            if _commentaire(t, s):
                notes[l[0]] += 1
                continue
            el = _elements(t, s)
            (plus if l[0] == "+" else moins).extend(e for e in el if e not in (plus if l[0] == "+" else moins))
            if not el or s == "html":
                e = _englobant(lignes, i, l[0], s, tete) if s not in ("json", "yaml", "ini", "md") else None
                if e and e not in touche:
                    touche.append(e)
    res, vus = [], set()
    for e in plus + moins + touche:
        if e in vus:
            continue
        vus.add(e)
        a = 1 if (e in plus and e in moins) else 0 if e in plus else 2 if e in moins else 1
        if e[0] == "cls" and a == 1:
            continue
        if e[0] == "id" and a == 1 and e not in touche and False:
            continue
        res.append({"k": e[0], "a": a, "n": e[1]})
    aj = [x for x in res if x["k"] == "titre" and x["a"] == 0]
    en = [x for x in res if x["k"] == "titre" and x["a"] == 2]
    if aj and len(aj) == len(en):
        for x, y in zip(en, aj):
            x.update(a=3, m=y["n"])
            res.remove(y)
    ordre = ["fonction", "classe", "table", "style", "id", "variable", "import", "cle", "titre", "cls"]
    res.sort(key=lambda x: (ordre.index(x["k"]), x["a"]))
    c = min(notes["+"], notes["-"])
    for a, n in ((1, c), (0, notes["+"] - c), (2, notes["-"] - c)):
        if n:
            res.append({"k": "note", "a": a, "c": n})
    return res


def _numeros(morceaux, par=None):
    """Les numéros des lignes changées (dans le fichier tel qu'il est maintenant), groupés : [[début, fin], …]."""
    vus = set()
    for k, morceau in enumerate(morceaux):
        if par is not None and k not in par:
            continue
        l = morceau.rstrip("\n").split("\n")
        m = re.match(r"^@@ -\d+(?:,\d+)? \+(\d+)", l[0])
        if not m:
            continue
        n = int(m.group(1))
        for i, x in enumerate(l[1:]):
            pris = par is None or i in par[k]
            if x.startswith("+"):
                if pris:
                    vus.add(n)
                n += 1
            elif x.startswith("-"):
                if pris:
                    vus.add(max(n, 1))
            elif x.startswith(" ") or x == "":
                n += 1
    res = []
    for v in sorted(vus):
        if res and v <= res[-1][1] + 1:
            res[-1][1] = max(res[-1][1], v)
        else:
            res.append([v, v])
    return res


def _decouper(texte):
    lignes = texte.split("\n")
    i = next((k for k, x in enumerate(lignes) if x.startswith("@@")), None)
    if i is None or "Binary files" in texte:
        return "", []
    tete = "\n".join(lignes[:i]) + "\n"
    morceaux, cur = [], []
    for x in lignes[i:]:
        if x.startswith("@@") and cur:
            morceaux.append("\n".join(cur) + "\n")
            cur = []
        if x or cur:
            cur.append(x)
    if cur:
        morceaux.append("\n".join(cur).rstrip("\n") + "\n")
    return tete, morceaux


def _morceaux_tous(repo, chemins):
    """Les morceaux de changement de plusieurs fichiers en un seul appel à Git : {chemin: morceaux}."""
    res = {}
    if not chemins:
        return res
    texte = ""
    for k in range(0, len(chemins), 80):
        texte += git(repo, "-c", "core.quotePath=false", "diff", "-U3", "--no-color", "--no-ext-diff", "--no-renames", "HEAD",
                     "--", *chemins[k:k + 80], check=False)[1] + "\n"
    voulus = set(chemins)
    for bloc in re.split(r"(?m)^(?=diff --git )", texte):
        if not bloc.startswith("diff --git "):
            continue
        m = re.search(r"(?m)^\+\+\+ b/(.*?)\t?$", bloc) or re.search(r"(?m)^--- a/(.*?)\t?$", bloc)
        if m and m.group(1) in voulus:
            res[m.group(1)] = _decouper(bloc)[1]
    return res


def _quoi(repo, d, lignes, tous=None):
    p, etat = d["path"], d["state"]
    if d.get("binary"):
        return []
    if not _sorte(p):
        if etat in ("modifie", "conflit", "renomme") and a_commit(repo):
            try:
                m = tous[p] if tous is not None and p in tous else _morceaux(repo, p)[1]
                choix = (lignes or {}).get(p) if isinstance(lignes, dict) else None
                if isinstance(choix, list):
                    par = {}
                    for x in choix:
                        if isinstance(x, list) and len(x) == 2 and all(isinstance(v, int) and v >= 0 for v in x) and x[0] < len(m):
                            par.setdefault(x[0], set()).add(x[1])
                    d["at"] = _numeros(m, par)
                else:
                    d["at"] = _numeros(m)
            except (OSError, Erreur):
                pass
        return []
    try:
        if etat == "nouveau":
            if (d.get("size") or 0) > 1_000_000:
                return []
            texte = Path(repo, p).read_bytes().decode("utf-8", "replace").split("\n")[:5000]
            return analyser_changements(p, ["@@ -0,0 +1 @@\n" + "".join("+" + x + "\n" for x in texte)])
        if etat in ("modifie", "conflit", "renomme") and a_commit(repo):
            m = tous[p] if tous is not None and p in tous else _morceaux(repo, p)[1]
            choix = (lignes or {}).get(p) if isinstance(lignes, dict) else None
            if isinstance(choix, list):
                par = {}
                for x in choix:
                    if isinstance(x, list) and len(x) == 2 and all(isinstance(v, int) and v >= 0 for v in x) and x[0] < len(m):
                        par.setdefault(x[0], set()).add(x[1])
                d["at"] = _numeros(m, par)
                m = [k for k in (_garder_lignes(m[h], par[h]) for h in sorted(par)) if k]
            else:
                d["at"] = _numeros(m)
            return analyser_changements(p, m[:400])
    except (OSError, Erreur, re.error):
        pass
    return []


def _effacees(morceaux):
    """Les lignes dont tout le texte a été effacé (la ligne reste, vide) : une ligne enlevée suivie d'une ligne vide."""
    n = 0
    for h in morceaux or []:
        moins, plus = [], []
        for l in h.rstrip("\n").split("\n")[1:] + [" "]:
            if l[:1] == "-" and not plus:
                moins.append(l[1:])
            elif l[:1] == "+" and moins:
                plus.append(l[1:])
            else:
                n += sum(1 for a, b in zip(moins, plus) if a.strip() and not b.strip())
                moins, plus = ([l[1:]] if l[:1] == "-" else []), []
    return n


def decrire(repo, paths, lignes=None):
    """Ce qui a changé dans chaque fichier coché, pour écrire un message détaillé."""
    paths = [p for p in (paths or []) if isinstance(p, str) and p][:300]
    if not paths:
        return {"files": []}
    infos = {f["path"]: f for f in fichiers(repo)}
    nombres = {}
    if a_commit(repo):
        out = git(repo, "diff", "--numstat", "-z", "--no-renames", "HEAD", "--", *paths, check=False)[1]
        for x in out.split("\0"):
            parts = x.split("\t")
            if len(parts) == 3:
                nombres[parts[2]] = (None, None) if parts[0] == "-" else (int(parts[0]), int(parts[1]))
    res = []
    try:
        tous = _morceaux_tous(repo, [p for p in paths if p in infos and infos[p]["state"] in ("modifie", "conflit", "renomme")]) if a_commit(repo) else {}
    except Exception:
        tous = None
    for p in paths:
        f = infos.get(p)
        if not f:
            continue
        d = {"path": p, "state": f["state"], "old": f.get("old") or ""}
        if p in nombres:
            d["added"], d["removed"] = nombres[p]
            d["binary"] = d["added"] is None
            if tous and p in tous and not (isinstance(lignes, dict) and lignes.get(p)):
                d["erased"] = _effacees(tous[p])
        if f["state"] == "nouveau" or (f["state"] != "supprime" and p not in nombres):
            fp = Path(repo, p)
            try:
                taille = fp.stat().st_size
                d["size"] = taille
                if taille <= 2_000_000:
                    contenu = fp.read_bytes()
                    d["binary"] = b"\0" in contenu[:8000]
                    if not d["binary"]:
                        d["lines"] = contenu.count(b"\n") + (0 if contenu.endswith(b"\n") or not contenu else 1)
                else:
                    d["binary"] = True
            except OSError:
                pass
        try:
            d["what"] = _quoi(repo, d, lignes, tous)
        except Exception:
            d["what"] = []
        res.append(d)
    return {"files": res}


def recuperer(repo):
    b = branche(repo)
    nom, _ = distant(repo)
    if not nom:
        raise Erreur("Aucune adresse distante. Ajoutez-la dans « Réglages ».")
    if git(repo, "rev-parse", "@{upstream}", check=False)[0] == 0:
        git(repo, "pull", "--no-rebase", "--no-edit")
    else:
        git(repo, "pull", "--no-rebase", "--no-edit", nom, sans_option(b, "Branche"))


# ---------- Liste des dépôts ----------

def charger():
    try:
        d = json.loads(CONFIG.read_text("utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def lire_config():
    return [r for r in charger().get("repos") or [] if isinstance(r, str)]


def ecrire_config(repos, masques=None, noms=None):
    d = charger()
    m = (d.get("hidden") or {}) if masques is None else masques
    m = {r: v for r, v in m.items() if r in repos and v}
    n = (d.get("names") or {}) if noms is None else noms
    n = {r: v for r, v in n.items() if r in repos and v}
    d.update(repos=repos, hidden=m, names=n)
    CONFIG.write_text(json.dumps(d, ensure_ascii=False, indent=2), "utf-8")


def noter(**valeurs):
    d = charger()
    d.update(valeurs)
    CONFIG.write_text(json.dumps(d, ensure_ascii=False, indent=2), "utf-8")


def titre(repo):
    return str((charger().get("names") or {}).get(repo) or Path(repo).name or repo)


def nommer(repo, nom):
    nom = " ".join((nom or "").split())[:100]
    noms = charger().get("names") or {}
    noms[repo] = "" if nom == Path(repo).name else nom
    ecrire_config(lire_config(), None, noms)


PROJETS = Path.home() / "Projets Git"


def creer(nom, parent):
    """Crée un dossier au nom choisi et le prépare pour Git."""
    nom = (nom or "").strip()
    if not nom or len(nom) > 100 or nom.startswith("-") or nom[-1] == "." or nom.lower() == ".git" \
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', nom) \
            or re.fullmatch(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", nom, re.I):
        raise Erreur("Ce nom ne peut pas être utilisé. Évitez les caractères < > : \" / \\ | ? * et le point à la fin.")
    parent = Path(sans_option(parent, "Dossier")).expanduser()
    if parent == PROJETS:
        parent.mkdir(exist_ok=True)
    if not parent.is_dir():
        raise Erreur("Ce dossier n'existe pas : " + str(parent))
    dehors = racine(parent)
    if dehors:
        raise Erreur("Cet emplacement est déjà à l'intérieur d'un autre dépôt Git : " + dehors + "\nChoisissez un autre dossier.")
    cible = parent / nom
    if os.path.lexists(cible) and (not cible.is_dir() or any(cible.iterdir())):
        raise Erreur("« %s » existe déjà et n'est pas vide. Pour l'utiliser, choisissez « Depuis mon ordinateur »." % cible)
    cible.mkdir(exist_ok=True)
    return initialiser(cible)


def initialiser(dossier):
    git(Path(dossier).expanduser(), "init")
    r = racine(dossier)
    # Même nom de branche que GitHub, sauf si l'utilisateur en a choisi un autre dans Git.
    if not a_commit(r) and git(r, "config", "init.defaultBranch", check=False)[0]:
        git(r, "symbolic-ref", "HEAD", "refs/heads/main")
    return r


def lire_masques(repo):
    return (charger().get("hidden") or {}).get(repo) or []


def ecrire_masques(repo, chemins):
    m = charger().get("hidden") or {}
    m[repo] = sorted(chemins)
    ecrire_config(lire_config(), m)


def memoriser(repo):
    repos = lire_config()
    if repo not in repos:
        ecrire_config(repos + [repo])


def choisir(mode, sortie, depart=""):
    """Fenêtre de sélection du système, ouverte dans un processus à part."""
    import tkinter
    from tkinter import filedialog
    f = tkinter.Tk()
    f.withdraw()
    f.attributes("-topmost", True)
    if mode == "file":
        v = filedialog.askopenfilename(title=T("Choisir un fichier"))
    else:
        v = filedialog.askdirectory(title=T("Choisir un dossier"),
                                    **({"initialdir": depart} if depart and os.path.isdir(depart) else {}))
    Path(sortie).write_text(json.dumps([v] if v else []), "utf-8")


def _parcourir_processus(mode, depart):
    """La fenêtre de choix dans un processus à part (le plus sûr pour tkinter)."""
    moi = [sys.executable] if AUTONOME else [sys.executable, os.path.abspath(__file__)]
    if not moi[0] or not os.path.isfile(moi[0]):
        raise OSError("programme introuvable : %r" % moi[0])
    with tempfile.TemporaryDirectory() as tmp:
        sortie = os.path.join(tmp, "choix.json")
        r = subprocess.run([*moi, "--choisir", "file" if mode == "file" else "folder", sortie,
                            *([depart] if depart else [])],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"),
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode or not os.path.isfile(sortie):
            raise OSError("la fenêtre de choix s'est fermée sans réponse (code %s)" % r.returncode)
        return json.loads(Path(sortie).read_text("utf-8"))


def _parcourir_ici(mode, depart):
    """Plan B : la même fenêtre, dans un fil à part de ce processus."""
    with tempfile.TemporaryDirectory() as tmp:
        sortie = os.path.join(tmp, "choix.json")
        erreurs = []

        def tache():
            try:
                choisir("file" if mode == "file" else "folder", sortie, depart)
            except Exception as e:  # tkinter absent, pas d'écran…
                erreurs.append(e)
        t = threading.Thread(target=tache, daemon=True)
        t.start()
        t.join()
        if erreurs or not os.path.isfile(sortie):
            raise OSError(str(erreurs[0]) if erreurs else "pas de réponse")
        return json.loads(Path(sortie).read_text("utf-8"))


def parcourir(mode, depart=""):
    depart = depart if depart and os.path.isdir(depart) else ""
    for essai in (_parcourir_processus, _parcourir_ici):
        try:
            return essai(mode, depart)
        except (OSError, ValueError, RuntimeError):
            continue
    raise Erreur("La fenêtre de sélection n'est pas disponible ici. Collez le chemin à la main.")


def nom_libre(dossier, nom):
    """« rapport.pdf », puis « rapport (2).pdf »… : une copie n'écrase jamais un fichier existant."""
    cible = Path(dossier, nom)
    if not os.path.lexists(cible):
        return cible
    racine, ext = (nom, "") if cible.is_dir() else os.path.splitext(nom)
    i = 2
    while os.path.lexists(Path(dossier, "%s (%d)%s" % (racine, i, ext))):
        i += 1
    return Path(dossier, "%s (%d)%s" % (racine, i, ext))


def exporter(repo, chemins, dest):
    """Copie les fichiers et dossiers cochés, tels qu'ils sont sur le disque, dans un dossier choisi.
    Le projet ne change pas et rien n'est écrasé dans le dossier choisi."""
    dest = Path(sans_option(dest, "Dossier")).expanduser()
    if not dest.is_dir():
        raise Erreur("Ce dossier n'existe pas : " + str(dest))
    racine, dest = Path(repo).resolve(), dest.resolve()
    if dest == racine or racine in dest.parents:
        raise Erreur("Choisissez un dossier en dehors du projet.")
    choisis = [c for c in dict.fromkeys(chemins or []) if isinstance(c, str) and c]
    choisis = [c for c in choisis if not any(c.startswith(a + "/") for a in choisis)]
    if not choisis:
        raise Erreur("Cochez au moins un fichier ou un dossier.")
    copies, noms, absents, paires = 0, [], [], []
    for c in choisis:
        src = Path(repo, c)
        if relatif(repo, src) is None:
            raise Erreur("Introuvable : " + c)
        if src.is_symlink() or not src.exists():
            absents.append(c)
            continue
        cible = nom_libre(dest, src.name)
        if src.is_dir():
            cible.mkdir()
            paires.append((cible, Path(c).as_posix()))
            for haut, dossiers, fichiers in os.walk(src):
                dossiers[:] = [x for x in dossiers if x != ".git" and not Path(haut, x).is_symlink()]
                for f in fichiers:
                    p = Path(haut, f)
                    if p.is_symlink():
                        continue
                    t = cible / p.relative_to(src)
                    t.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(p, t)
                    paires.append((t, Path(p).relative_to(Path(repo)).as_posix()))
                    copies += 1
        else:
            shutil.copy2(src, cible)
            paires.append((cible, Path(c).as_posix()))
            copies += 1
        noms.append(cible.name)
    if not noms:
        raise Erreur("Ces fichiers ne sont pas sur votre ordinateur. Récupérez-les d'abord avec « Récupérer des fichiers disparus ».")
    garder_export(repo, dest)
    noter_copies(repo, paires)
    montrer(dest)
    return {"copied": copies, "dest": str(dest), "names": noms, "missing": absents}


def dernier_export(repo):
    """Le dernier dossier choisi pour « Enregistrer sur mon ordinateur » : celui du projet, sinon le dernier tous projets."""
    d = charger().get("export") or {}
    for c in (dossier_sauvegarde(repo), (d.get("par_depot") or {}).get(str(repo or "")), d.get("dernier")):
        if c and os.path.isdir(c):
            return c
    return ""


def colonnes(repo):
    """Largeurs des colonnes de la vue Détails, gardées pour chaque projet."""
    return dict((charger().get("cols") or {}).get(str(repo)) or {})


def garder_colonnes(repo, cle, largeurs):
    if not isinstance(cle, str) or not re.fullmatch(r"[a-z0-9-]{1,40}", cle):
        raise Erreur("Valeur non valide.")
    tous = dict(charger().get("cols") or {})
    projet = dict(tous.get(str(repo)) or {})
    if largeurs is None:
        projet.pop(cle, None)
    elif isinstance(largeurs, list) and 1 <= len(largeurs) <= 12 and all(isinstance(n, int) and 40 <= n <= 2000 for n in largeurs):
        projet[cle] = largeurs
    else:
        raise Erreur("Valeur non valide.")
    tous[str(repo)] = projet
    noter(cols=tous)


def dossier_sauvegarde(repo):
    """Le répertoire de sauvegarde choisi dans les Réglages du projet (vide si aucun)."""
    return str((charger().get("backup") or {}).get(str(repo or "")) or "")


def choisir_sauvegarde(repo, chemin):
    chemin = (chemin or "").strip()
    tous = dict(charger().get("backup") or {})
    if chemin:
        p = Path(sans_option(chemin, "Dossier")).expanduser()
        if not p.is_dir():
            raise Erreur("Ce dossier n'existe pas : " + chemin)
        p = p.resolve()
        if p == Path(repo).resolve() or Path(repo).resolve() in p.parents:
            raise Erreur("Choisissez un dossier en dehors du projet.")
        tous[str(repo)] = str(p)
    else:
        tous.pop(str(repo), None)
    noter(backup=tous)


def garder_export(repo, dest):
    d = charger().get("export") or {}
    par = dict(d.get("par_depot") or {})
    par[str(repo)] = str(dest)
    noter(export={"dernier": str(dest), "par_depot": par})


def montrer(dossier):
    """Ouvre le dossier dans l'Explorateur (ou le Finder) pour voir les copies."""
    if os.environ.get("SLOOP_SANS_EXPLORATEUR"):
        return
    try:
        if os.name == "nt":
            os.startfile(str(dossier))
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(dossier)],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass  # la copie est faite ; le message dit où elle se trouve


def relatif(repo, chemin):
    """Chemin dans le dépôt, ou None si le fichier est ailleurs."""
    p = Path(chemin).expanduser()
    try:
        rel = (p.parent.resolve() / p.name).relative_to(Path(repo).resolve())
    except ValueError:
        return None
    if rel.parts and rel.parts[0].lower() == ".git":
        raise Erreur("Ce fichier appartient à Git et ne peut pas être ajouté : " + str(p))
    return rel.as_posix()


def contenu(dossier):
    """Tous les fichiers d'un dossier, sans les données internes de Git ni les liens."""
    def bloque(e):
        raise Erreur("Impossible de lire ce dossier : %s" % e.filename)
    for base, dirs, noms in os.walk(dossier, onerror=bloque):
        dirs[:] = sorted(d for d in dirs if d.lower() != ".git" and not os.path.islink(os.path.join(base, d)))
        for n in sorted(noms):
            f = Path(base, n)
            if n.lower() != ".git" and f.is_file() and not f.is_symlink():
                yield f


# ---------- Liens vers l'origine des fichiers ajoutés ----------
# Quand un fichier ou un dossier vient d'ailleurs sur l'ordinateur, Sloop note d'où il vient
# (dans le dossier .git du projet, jamais envoyé sur GitHub). Il peut ainsi signaler une version plus récente.

def _fichier_liens(repo):
    return Path(git(repo, "rev-parse", "--absolute-git-dir", muet=True).strip(), "sloop-liens.json")


def lire_liens(repo):
    try:
        d = json.loads(_fichier_liens(repo).read_text("utf-8"))
        return {"files": dict(d.get("files") or {}), "dirs": dict(d.get("dirs") or {}),
                "copies": dict(d.get("copies") or {})}
    except (OSError, ValueError, Erreur, AttributeError):
        return {"files": {}, "dirs": {}, "copies": {}}


def ecrire_liens(repo, liens):
    try:
        f = _fichier_liens(repo)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(liens, ensure_ascii=False, indent=1), "utf-8")
        os.replace(tmp, f)
    except (OSError, Erreur):
        pass  # les liens sont un confort : sans eux, rien d'autre ne change


def _empreinte(src):
    st = os.stat(src)
    return {"src": str(src), "size": st.st_size, "mtime": st.st_mtime_ns}


def noter_copies(repo, paires):
    """Retient où chaque fichier a été copié par « Enregistrer sur mon ordinateur », pour suivre la copie."""
    liens = lire_liens(repo)
    for copie, rel in paires:
        try:
            liens["copies"][rel] = _empreinte(Path(copie).resolve())
        except OSError:
            pass
    ecrire_liens(repo, liens)


def noter_liens(repo, fichiers_copies, dossiers):
    """fichiers_copies : [(source, chemin dans le projet)] ; dossiers : [(dossier source, chemin dans le projet)]."""
    liens = lire_liens(repo)
    for src, rel in fichiers_copies:
        try:
            liens["files"][rel] = _empreinte(Path(src).resolve())
        except OSError:
            pass
    for src, rel in dossiers:
        liens["dirs"][rel] = str(Path(src).resolve())
    ecrire_liens(repo, liens)


def mises_a_jour(repo, noter=True):
    """{chemin dans le projet: source} pour chaque fichier dont l'origine a une version plus récente,
    plus les nouveaux fichiers apparus dans un dossier ajouté."""
    liens, res, change, quand = lire_liens(repo), {}, False, {}
    # « files » : l'original d'un fichier ajouté ; « copies » : la copie faite par « Enregistrer sur mon ordinateur ».
    for genre in ("files", "copies"):
        for rel, info in list(liens[genre].items()):
            src, cible = Path(info.get("src") or ""), Path(repo, rel)
            try:
                st = os.stat(src)
            except OSError:
                continue  # l'original ou la copie n'existe plus : rien à proposer
            if not src.is_file() or (st.st_size, st.st_mtime_ns) == (info.get("size"), info.get("mtime")):
                continue
            if not cible.is_file() or cible.is_symlink():
                continue  # retiré du projet : on ne le remet pas de lui-même
            if filecmp.cmp(src, cible, shallow=False):
                liens[genre][rel] = _empreinte(src)
                change = True
            elif rel not in res or st.st_mtime_ns > quand[rel]:
                res[rel], quand[rel] = str(src), st.st_mtime_ns  # la plus récente des deux
    for rel, src in liens["dirs"].items():
        d = Path(src)
        if not d.is_dir() or not Path(repo, rel).is_dir():
            continue
        try:
            for f in contenu(d):
                r = rel + "/" + f.relative_to(d).as_posix()
                if r not in liens["files"] and not os.path.lexists(Path(repo, r)):
                    res[r] = str(f)
        except Erreur:
            continue
    if change and noter:
        ecrire_liens(repo, liens)
    for rel, src in plus_recents(repo, liens).items():
        res[rel] = src  # le plus récent du même nom, n'importe où dans le dossier commun
    return res


_INDEX = {}  # dossier commun -> (heure du balayage, {nom en minuscules: (chemin, mtime_ns)})
_IGNORES = {".git", "node_modules", "__pycache__", "$recycle.bin", "appdata", ".venv", "venv"}


def dossier_commun(repo, liens=None):
    """Le dossier d'où viennent les fichiers ajoutés, remonté jusque sous le Bureau, Documents, etc.
    Ex. : Bureau\\Sloop\\Sloop_projet_1.3.11\\sloop -> Bureau\\Sloop. None si on tomberait sur tout le disque."""
    liens = liens or lire_liens(repo)
    bases = []
    for rel, info in liens["files"].items():
        b = Path(info.get("src") or "")
        for _ in Path(rel).parts:
            b = b.parent
        if str(b) not in ("", "."):
            bases.append(str(b))
    bases += [str(Path(s).parent) for s in liens["dirs"].values()]
    if not bases:
        return None
    try:
        c = Path(os.path.commonpath(bases))
    except ValueError:
        return None  # sur plusieurs disques : pas de dossier commun
    maison = Path.home()
    arrets = {maison, Path(c.anchor)}
    for b in [maison] + ([Path(os.environ["OneDrive"])] if os.environ.get("OneDrive") else []):
        for n in ("Desktop", "Bureau", "Documents", "Downloads", "Téléchargements", "Pictures", "Images"):
            arrets.add(b / n)
    while c.parent != c and c.parent not in arrets and c not in arrets:
        c = c.parent
    if c == maison or c == Path(c.anchor) or not c.is_dir():
        return None
    return c


def index_dossier(dossier, repo):
    """Le fichier le plus récent de chaque nom dans le dossier et tous ses sous-dossiers (gardé 30 s)."""
    cle = str(dossier)
    vu = _INDEX.get(cle)
    if vu and time.time() - vu[0] < 30:
        return vu[1]
    projet, res, n = Path(repo).resolve(), {}, 0
    pile = [str(dossier)]
    while pile and n < 50000:
        d = pile.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_symlink():
                            continue
                        if e.is_dir():
                            if e.name.lower() not in _IGNORES and not e.name.startswith(".") and Path(e.path).resolve() != projet:
                                pile.append(e.path)
                        elif e.is_file():
                            n += 1
                            m = e.stat().st_mtime_ns
                            k = e.name.lower()
                            if k not in res or m > res[k][1]:
                                res[k] = (e.path, m)
                    except OSError:
                        continue
        except OSError:
            continue
    _INDEX[cle] = (time.time(), res)
    return res


def plus_recents(repo, liens=None):
    """{chemin dans le projet: fichier plus récent du même nom} trouvés dans le dossier commun."""
    c = dossier_commun(repo, liens)
    if not c:
        return {}
    idx, res = index_dossier(c, repo), {}
    for rel in set(suivis(repo)) | set((liens or lire_liens(repo))["files"]):
        cible = Path(repo, rel)
        trouve = idx.get(cible.name.lower())
        if not trouve:
            continue
        try:
            st = os.stat(cible)
        except OSError:
            continue
        if cible.is_symlink() or trouve[1] <= st.st_mtime_ns:
            continue
        try:
            if filecmp.cmp(trouve[0], cible, shallow=False):
                continue
        except OSError:
            continue
        res[rel] = trouve[0]
    return res


def mettre_a_jour(repo, chemins, remplacer=False):
    """Copie dans le projet la nouvelle version des fichiers choisis (tous si rien n'est choisi)."""
    maj = mises_a_jour(repo)
    choisis = [c for c in (chemins or []) if isinstance(c, str) and c]
    if choisis:
        maj = {r: s for r, s in maj.items() if any(r == c or r.startswith(c + "/") for c in choisis)}
    if not maj:
        raise Erreur("Aucune mise à jour pour ce choix.")
    en_cours = {f["path"] for f in fichiers(repo)}
    touches = sorted(r for r in maj if r in en_cours and Path(repo, r).exists())
    if touches and not remplacer:
        return {"exists": touches}
    faits = []
    for rel, src in maj.items():
        cible = Path(repo, rel)
        if relatif(repo, cible) is None:
            continue
        cible.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, cible)  # date du jour : Git voit toujours le changement
        faits.append((src, rel))
    liens = lire_liens(repo)
    de_copies = [(s_, r) for s_, r in faits if (liens["copies"].get(r) or {}).get("src") == str(Path(s_).resolve())]
    noter_liens(repo, [f for f in faits if f not in de_copies], [])
    noter_copies(repo, de_copies)
    e = etat(repo)
    changes = {f["path"] for f in e["files"]}
    return {"state": e, "copied": len(faits), "select": [r for _, r in faits if r in changes]}


def importer(repo, chemins, remplacer, beaucoup):
    """Sélectionne des fichiers ou dossiers du projet ; copie dans le projet ceux qui viennent d'ailleurs."""
    sources = [Path(sans_option(c, "Chemin")).expanduser() for c in chemins]
    sources = [p for p in dict.fromkeys(sources) if not any(a in sources for a in p.parents)]
    if not sources:
        raise Erreur("Cochez au moins un fichier ou un dossier.")
    racine_repo = Path(repo).resolve()
    en_attente = [f["path"] for f in fichiers(repo)]
    choisis, a_copier, dossier = [], {}, False

    def prevoir(src, rel):
        if rel.lower() in a_copier:
            raise Erreur("Deux éléments choisis portent le même nom : " + rel)
        a_copier[rel.lower()] = (src, rel)
        choisis.append(rel)

    for src in sources:
        rel = relatif(repo, src)
        if src.is_dir():
            dossier = True
            if rel is not None:
                choisis += [p for p in en_attente if rel == "." or p.startswith(rel + "/")]
                continue
            if src.resolve() == racine_repo:
                choisis += en_attente
                continue
            if src.resolve() in racine_repo.parents:
                raise Erreur("Ce dossier contient le projet lui-même : " + str(src))
            if not src.name or src.name.lower() == ".git":
                raise Erreur("Ce dossier ne peut pas être ajouté : " + str(src))
            for f in contenu(src):
                prevoir(f, src.name + "/" + f.relative_to(src).as_posix())
        elif src.is_file():
            if rel is not None:
                choisis.append(rel)
            elif src.name.lower() == ".git":
                raise Erreur("Ce fichier ne peut pas être ajouté : " + str(src))
            else:
                prevoir(src, src.name)
        else:
            raise Erreur("Introuvable : " + str(src))

    if len(a_copier) > 1000 and not beaucoup:
        return {"many": len(a_copier)}
    copies, existants = [], []
    for src, rel in a_copier.values():
        cible = Path(repo, rel)
        for parent in cible.parents:
            if parent == Path(repo):
                break
            if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
                raise Erreur("Impossible de copier ici, le nom est déjà pris : " + str(parent))
        if cible.is_dir() and not cible.is_symlink():
            raise Erreur("Impossible de copier ce fichier, un dossier porte déjà ce nom : " + rel)
        if os.path.lexists(cible):
            if not cible.is_symlink() and filecmp.cmp(src, cible, shallow=False):
                continue
            existants.append(rel)
        copies.append((src, cible))
    if existants and not remplacer:
        return {"exists": existants}
    for src, cible in copies:
        cible.parent.mkdir(parents=True, exist_ok=True)
        if cible.is_symlink():
            cible.unlink()
        shutil.copy2(src, cible)
        _toucher(cible)
    noter_liens(repo, [(src, rel) for src, rel in a_copier.values()],
                [(p, p.name) for p in sources if p.is_dir() and relatif(repo, p) is None])
    ecrire_masques(repo, set(lire_masques(repo)) - set(choisis))
    e = etat(repo)
    changes = {f["path"]: f for f in e["files"]}
    # Dans un dossier entier, les fichiers à risque restent décochés.
    directs = {relatif(repo, p) or p.name for p in sources if p.is_file()}
    prets = [c for c in dict.fromkeys(choisis) if c in changes]
    res = {"state": e, "copied": len(copies), "select": [c for c in prets if c in directs or not changes[c]["warn"]]}
    notes = []
    risque = len(prets) - len(res["select"])
    if risque:
        notes.append("%d fichier(s) à vérifier laissé(s) décoché(s)." % risque)
    sans = [c for c in dict.fromkeys(choisis) if c not in changes]
    if sans:
        notes.append("Rien à enregistrer pour : " + ", ".join(sans[:8]) + (" et %d autres" % (len(sans) - 8) if len(sans) > 8 else "") +
                     ". Ces fichiers sont déjà à jour, ou ignorés par le fichier .gitignore.")
    if dossier and not choisis:
        notes.append("Aucun fichier à enregistrer dans ce choix : dossier vide ou déjà à jour. Git n'enregistre pas les dossiers vides.")
    if notes:
        res["warning"] = " ".join(notes)
    return res


def explorer(chemin, repo):
    """Contenu d'un dossier de l'ordinateur, pour l'explorateur de l'interface."""
    maison = Path.home()
    p = Path(chemin).expanduser() if chemin else maison
    if not p.is_dir():
        raise Erreur("Ce dossier n'existe pas : " + str(p))
    p = Path(os.path.abspath(p))
    entrees = []
    try:
        with os.scandir(p) as it:
            for e in it:
                try:
                    if e.name.lower() == ".git" or getattr(e.stat(follow_symlinks=False), "st_file_attributes", 0) & \
                            (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM):
                        continue
                    if e.is_dir() or e.is_file():
                        st = e.stat()
                        entrees.append({"name": e.name, "path": str(p / e.name), "dir": e.is_dir(),
                                        "size": None if e.is_dir() else st.st_size, "mtime": st.st_mtime})
                except OSError:
                    continue
    except OSError:
        raise Erreur("Windows ou votre système refuse l'accès à ce dossier : " + str(p))
    entrees.sort(key=lambda e: (not e["dir"], e["name"].lower()))
    raccourcis = [("Projet", Path(repo)), ("Dossier personnel", maison)]
    for nom, options in (("Bureau", ("Desktop", "Bureau")), ("Documents", ("Documents",)), ("Téléchargements", ("Downloads", "Téléchargements"))):
        bases = [Path(os.environ["OneDrive"])] if os.environ.get("OneDrive") else []
        trouve = next((b / o for b in bases + [maison] for o in options if (b / o).is_dir()), None)
        if trouve:
            raccourcis.append((nom, trouve))
    if os.name == "nt":
        raccourcis += [(l + ":", Path(l + ":\\")) for l in "CDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.isdir(l + ":\\")]
    elif sys.platform == "darwin":
        raccourcis += [(v.name, v) for v in sorted(Path("/Volumes").glob("*")) if v.is_dir()]
    else:
        base = Path("/run/media") / os.environ.get("USER", "") if os.path.isdir("/run/media") else Path("/media") / os.environ.get("USER", "")
        raccourcis += [(v.name, v) for v in sorted(base.glob("*")) if v.is_dir()]
    chemin_complet = [*reversed(p.parents), p]
    return {"path": str(p), "parent": str(p.parent) if p.parent != p else None, "entries": entrees,
            "crumbs": [{"name": c.name or str(c), "path": str(c)} for c in chemin_complet],
            "shortcuts": [{"name": T(n), "path": str(c)} for n, c in raccourcis]}


def resume(repo):
    """Une ligne de la page d'accueil. Ne contacte pas le serveur, pour rester rapide."""
    r = {"path": repo, "title": titre(repo), "ok": False, "error": ""}
    if not Path(repo).is_dir():
        r["error"] = "Dossier introuvable"
        return r
    try:
        masques = set(lire_masques(repo))
        tous = fichiers(repo)
        avance = retard = 0
        code, out, _ = git(repo, "rev-list", "--left-right", "--count", "HEAD...@{upstream}", check=False)
        nom, url = distant(repo)
        commit = a_commit(repo)
        if code == 0:
            avance, retard = map(int, out.split())
        elif commit and nom:
            avance = int(git(repo, "rev-list", "--count", "HEAD", "--not", "--remotes=" + nom))
        r.update(ok=True, branch=branche(repo), remote=url, ahead=avance, behind=retard,
                 changes=sum(f["state"] == "conflit" or f["path"] not in masques for f in tous),
                 conflict=any(f["state"] == "conflit" for f in tous),
                 last=int(git(repo, "log", "-1", "--format=%ct")) if commit else None)
    except (Erreur, ValueError):
        r["error"] = "Ce dossier n'est plus un dépôt Git lisible"
    return r


def _non_sauves(repo):
    """Les fichiers du dépôt que VS Code a modifiés sans les sauvegarder (Sloop ne voit que le disque)."""
    if time.time() - NON_SAUVES["quand"] > 20:
        return []
    try:
        racine = Path(repo).resolve()
    except OSError:
        return []
    res = []
    for f in NON_SAUVES["fichiers"]:
        try:
            p = Path(f).resolve()
            if racine in p.parents:
                res.append(p.relative_to(racine).as_posix())
        except (OSError, ValueError):
            pass
    return sorted(res)


def api(action, d):
    if action == "cancel":
        return arreter()
    if action == "unsaved":    # envoyé par l'extension VS Code
        l = d.get("files") if isinstance(d, dict) else None
        NON_SAUVES["fichiers"] = [x for x in l if isinstance(x, str)][:200] if isinstance(l, list) else []
        NON_SAUVES["quand"] = time.time()
        return {}
    if action not in ("pulls", "newver", "describe", "tracked", "state", "diff", "hunks", "image", "people", "unsaved", "unsavedlist"):
        ARRET["demande"] = False     # une nouvelle action de l'utilisateur repart sans l'arrêt précédent
    repo = d.get("repo") if isinstance(d, dict) else None
    if repo in lire_config() and Path(str(repo)).is_dir():
        if action == "undoaction":
            _sans_recherche(repo)
            return defaire(repo)
        if action == "redoaction":
            _sans_recherche(repo)
            return refaire(repo)
        if action == "undoinfo":
            j = _lire_journal(repo)
            return {"undo": j["undo"][-1]["label"] if j.get("undo") else "", "redo": j["redo"][-1]["label"] if j.get("redo") else ""}
        if action == "unsavedlist":
            return {"files": _non_sauves(repo)}
        if action == "people":
            return personnes(repo)
        if action == "image":
            return image(repo, d.get("path"), d.get("ref"))
        if action in ANNULABLES and not (action == "drop" and d.get("check")):
            try:
                avant = avant_action(repo, action, d)
            except Erreur:
                avant = None
            res = _api(action, d)
            if avant is not None:
                try:
                    res = noter_action(repo, action, d, avant, res)
                except (Erreur, OSError):
                    pass
            return res
    return _api(action, d)


def _api(action, d):
    if action == "repos":
        d = charger()
        return {"repos": lire_config(), "github": d.get("github"), "asked": bool(d.get("asked")), "last": d.get("last"),
                "guide": d.get("guide") if isinstance(d.get("guide"), dict) else {}}
    if action == "guide":
        g = charger().get("guide")
        g = g if isinstance(g, dict) else {}
        vus = [x for x in g.get("seen") or [] if isinstance(x, str)][:100]
        if isinstance(d.get("seen"), str) and d["seen"] not in vus and len(d["seen"]) < 20:
            vus.append(d["seen"])
        if d.get("reset"):
            vus = []
        g = {"pages": bool(d["pages"]) if "pages" in d else g.get("pages", True) is not False, "seen": vus}
        noter(guide=g)
        return {"guide": g}
    if action == "lang":
        noter(lang=d.get("lang") if d.get("lang") in LANGUES else "fr")
        return {}
    if action == "asked":
        noter(asked=True)
        return {}
    if action == "ghlist":
        return liste_github()
    if action == "ghstatus":
        return etat_github()
    if action == "ghconnect":
        return {"login": compte_github(Path.home())[1]["login"]}
    if action == "ghaccounts":
        return comptes_github()
    if action == "ghlogout":
        deconnecter()
        return {}
    if action == "ghid":
        identifier(d.get("name"), d.get("email"))
        return {}
    if action == "ghclone":
        return {"repo": copier_github(d.get("full"), d.get("path"))}
    if action == "fetchall":
        return actualiser_tout()
    if action == "home":
        with ThreadPoolExecutor(8) as ex:
            return {"repos": list(ex.map(resume, lire_config()))}
    if action == "newver":
        return nouvelle_version(bool(d.get("force")))
    if action == "newverset":
        return regler_version(d.get("off"), d.get("skip"))
    if action == "theme":
        noter(theme=d.get("theme") if d.get("theme") in ("auto", "light", "dark") else "auto")
        return {}
    if action == "web":
        url = str(d.get("url") or "")
        if not re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+(/tree/[\w./%-]+|/compare/[\w./%-]+\?expand=1|/pull/\d+|/pulls|/releases/tag/[\w.+-]+|/releases/latest)?|https://git-lfs\.com/", url):
            raise Erreur("Adresse invalide.")
        webbrowser.open(url)
        return {"ok": True}
    if action == "lastexport":
        return {"path": dernier_export(d.get("repo"))}
    if action == "browse":
        depart = str(d.get("start") or "") if os.path.isdir(str(d.get("start") or "")) else ""
        if not depart and d.get("for") == "export":
            depart = dernier_export(d.get("repo"))
        return {"paths": parcourir(d.get("mode"), depart)}
    if action == "add":
        chemin = sans_option(d.get("path"), "Dossier")
        fichier = Path(chemin).expanduser()
        fichier = fichier if fichier.is_file() else None
        if fichier:
            chemin = str(fichier.parent)
        r = racine(chemin)
        if not r:
            if not d.get("init"):
                return {"needInit": True, "folder": chemin}
            r = initialiser(chemin)
        nouveau = r not in lire_config()
        memoriser(r)
        return {"repo": r, "new": nouveau, "file": str(fichier) if fichier else None}
    if action == "place":
        return {"path": str(PROJETS)}
    if action == "create":
        r = creer(d.get("name"), d.get("path"))
        memoriser(r)
        return {"repo": r}
    if action == "clone":
        url = sans_option(d.get("url"), "Adresse")
        parent = Path(sans_option(d.get("path"), "Dossier")).expanduser()
        if not parent.is_dir():
            raise Erreur("Ce dossier n'existe pas : " + str(parent))
        nom = url.rstrip("/").replace("\\", "/").split("/")[-1].split(":")[-1]
        nom = nom[:-4] if nom.endswith(".git") else nom
        if nom in ("", ".", ".."):
            raise Erreur("Adresse invalide.")
        _cloner(parent, url, nom)
        r = racine(parent / nom)
        memoriser(r)
        return {"repo": r}

    repo = d.get("repo")
    repos = lire_config()
    if repo not in repos:
        raise Erreur("Dépôt inconnu.")
    if action == "forget":
        ecrire_config([r for r in repos if r != repo])
        return {}
    if not Path(repo).is_dir():
        raise Erreur("Ce dossier n'existe plus : " + repo)
    if action in ("commit", "push", "pull", "revert", "undo", "undolast", "commitparts", "purge", "discard", "switch", "branch", "brmerge", "brget", "unify", "sync", "resend", "restore", "import", "update", "drop"):
        _sans_recherche(repo)
    if action == "discard":
        return annuler_fichiers(repo, d.get("paths"))
    if action == "drop":
        return deposer(repo, d.get("dir"), d.get("files"), bool(d.get("overwrite")), bool(d.get("check")))
    if action == "pulls":
        return demandes_fusion(repo, bool(d.get("quiet")))
    if action == "openfile":
        return ouvrir_fichier(repo, d.get("path"), "reveal" if d.get("mode") == "reveal" else "edit")
    if action == "describe":
        return decrire(repo, d.get("paths"), d.get("lines"))
    if action == "pushcheck":
        return verifier_envoi(repo, d.get("upto"))
    if action == "purge":
        return retirer_des_envois(repo, d.get("path"))
    if action == "undolast":
        return annuler_dernier(repo)
    if action == "undo":
        return annuler_changement(repo, d.get("hash"))
    if action == "conflict":
        return versions_conflit(repo, d.get("path"))
    if action == "resolve":
        return regler_conflit(repo, d.get("path"), d.get("choice"))
    if action == "hunks":
        return parties_fichier(repo, d.get("path"))
    if action == "unlines":
        return annuler_lignes(repo, d.get("path"), d.get("lines"))
    if action == "commitparts":
        return enregistrer_parties(repo, d.get("path"), d.get("message"), bool(d.get("push")), d.get("lines"))
    if action == "search":
        return chercher(repo, d.get("q"))
    if action == "tools":
        return {"tools": outils(repo)}
    if action == "tagsremote":
        return etiquettes_distantes(repo)
    if action == "amend":
        return corriger(repo, d.get("message"), d.get("paths"))
    if action == "stash":
        return mettre_de_cote(repo, d.get("message"), d.get("paths"))
    if action == "stashapply":
        return remettre_cote(repo, d.get("hash"))
    if action == "stashdrop":
        return jeter_cote(repo, d.get("hash"))
    if action == "fileversions":
        return versions_fichier(repo, d.get("path"))
    if action == "compare":
        return comparer(repo, d.get("path"), d.get("a"), d.get("b"), bool(d.get("ws")), d.get("ctx"))
    if action == "blame":
        return auteurs(repo, d.get("path"), d.get("ref"))
    if action == "tag":
        return etiqueter(repo, d.get("name"), d.get("hash"), d.get("message"))
    if action == "tagpush":
        return envoyer_etiquettes(repo, d.get("names"))
    if action == "tagdelete":
        return supprimer_etiquette(repo, d.get("name"), bool(d.get("remote")))
    if action == "recover":
        return recuperer_version(repo, d.get("hash"), d.get("name"))
    if action == "backup":
        return reprendre_sauvegarde(repo, d.get("ref"), d.get("name"))
    if action == "lfstrack":
        return lfs_suivre(repo, d.get("pattern"))
    if action == "lfsuntrack":
        return lfs_retirer(repo, d.get("pattern"))
    if action == "picklist":
        return changements_branche(repo, d.get("branch"))
    if action == "pick":
        return prendre(repo, d.get("hash"))
    if action == "reorder":
        return reorganiser(repo, d.get("plan"))
    if action == "bisectstart":
        return recherche_debut(repo, d.get("good"))
    if action == "bisectanswer":
        return recherche_reponse(repo, d.get("answer"))
    if action == "bisectstop":
        return recherche_arreter(repo)
    if action == "subadd":
        return ajouter_sous_projet(repo, d.get("url"), d.get("path"))
    if action == "subupdate":
        return actualiser_sous_projets(repo)
    if action == "subremove":
        return retirer_sous_projet(repo, d.get("path"))
    if action == "wtadd":
        return ajouter_dossier_travail(repo, d.get("branch"), d.get("path"), bool(d.get("new")))
    if action == "wtremove":
        return retirer_dossier_travail(repo, d.get("path"))
    if action == "diff":
        return {"diff": voir(repo, d.get("path"), bool(d.get("ws")), d.get("ctx"))}
    if action == "tracked":
        liens = lire_liens(repo)
        origines = {**liens["dirs"], **{r: i.get("src") for r, i in liens["files"].items()}}
        copies = {r: i.get("src") for r, i in liens["copies"].items()}
        maj = mises_a_jour(repo)
        commun = dossier_commun(repo, liens)
        return {"tracked": details_suivis(repo), "updates": sorted(maj), "found": maj, "origins": origines, "copies": copies,
                "root": str(Path(repo).resolve()), "sep": os.sep, "cols": colonnes(repo),
                "watch": str(commun) if commun else ""}
    if action == "update":
        return mettre_a_jour(repo, d.get("paths") or [], d.get("overwrite"))
    if action == "cols":
        garder_colonnes(repo, d.get("key"), d.get("widths"))
        return {"ok": True}
    if action == "outgoing":
        return {"commits": a_envoyer(repo), "branch": branche(repo) or ""}
    if action == "branches":
        return branches(repo)
    if action == "brmerge":
        return fusionner(repo, d.get("branch"))
    if action == "brrename":
        return renommer_branche(repo, d.get("branch"), d.get("to"))
    if action == "brpurge":
        return nettoyer_branches(repo, d.get("branches"), bool(d.get("remote")))
    if action == "brdelete":
        return supprimer_branche(repo, d.get("branch"), bool(d.get("force")), bool(d.get("remote")))
    if action == "brget":
        return recuperer_branche(repo, d.get("branch"))
    if action == "revert":
        return revenir(repo, d.get("hash"))
    if action == "export":
        return exporter(repo, d.get("paths") or [], d.get("dest"))
    if action == "view":
        return {"text": apercu(repo, d.get("path"))}
    if action == "github":
        return creer_github(repo, d.get("name"), d.get("private"), d.get("link"))
    if action == "check":
        return verifier(repo)
    if action == "linktest":
        return tester_lien(repo, d.get("url"))
    if action == "link":
        return lier(repo, d.get("url"))
    if action == "unlink":
        nom, _ = distant(repo)
        if nom:
            git(repo, "remote", "remove", nom)
        return {"state": etat(repo)}
    if action == "sync":
        return synchroniser(repo, d.get("ok"))
    if action == "resend":
        return remettre(repo, d.get("paths") or [])
    if action == "unify":
        return unifier(repo)
    if action == "lost":
        return {"lost": disparus(repo)}
    if action == "restore":
        return restaurer(repo, d.get("paths") or [])
    if action == "trash":
        return supprimer(repo, d.get("paths") or [])
    if action == "import":
        return importer(repo, d.get("paths") or [], d.get("overwrite"), d.get("many"))
    if action == "list":
        return explorer(d.get("path"), repo)
    if action == "commit":
        enregistrer(repo, d.get("paths") or [], avec_coauteurs(d.get("message"), d.get("coauthors")), d.get("lines"))
        if d.get("push"):
            try:
                envoyer(repo)
            except Erreur as e:
                return {"state": etat(repo), "warning": "Enregistré sur votre ordinateur, mais pas envoyé.\n" + str(e)}
    elif action == "hide":
        ecrire_masques(repo, set(lire_masques(repo)) | set(d.get("paths") or []))
    elif action == "unhide":
        ecrire_masques(repo, [])
    elif action == "untrack":
        retirer_du_depot(repo, d.get("paths") or [])
    elif action == "rename":
        renommer(repo, d.get("path"), d.get("to"))
    elif action == "push":
        envoyer_jusqua(repo, d.get("upto"))
    elif action == "pull":
        try:
            recuperer(repo)
        except Erreur as e:
            return {"state": etat(repo), "warning": str(e)}
    elif action == "fetch":
        if distant(repo)[0]:
            if d.get("quiet"):
                git(repo, "fetch", "--prune", muet=True, check=False, timeout=60)
            else:
                git(repo, "fetch", "--prune")
    elif action == "abort":
        git(repo, "merge", "--abort")
    elif action == "switch":
        git(repo, "switch", sans_option(d.get("branch"), "Branche"))
    elif action == "branch":
        git(repo, "switch", "-c", sans_option(d.get("branch"), "Branche"))
    elif action == "settings":
        if "backupdir" in d:  # vérifié en premier : un mauvais dossier ne laisse rien à moitié enregistré
            choisir_sauvegarde(repo, d.get("backupdir"))
        if "title" in d:
            nommer(repo, d["title"])
        url = (d.get("remote") or "").strip()
        nom, ancien = distant(repo)
        if url and url != ancien:
            sans_option(url, "Adresse distante")
            git(repo, "remote", *(["set-url", nom] if nom else ["add", "origin"]), "--", url)
        if "ghuser" in d:
            choisir_compte(repo, d.get("ghuser"))
        for cle in ("name", "email"):
            v = (d.get(cle) or "").strip()
            if v and v != git(repo, "config", "user." + cle, check=False)[1].strip():
                git(repo, "config", "user." + cle, sans_option(v, "Identité"))
    elif action == "open":
        noter(last=repo)
    elif action != "state":
        raise Erreur("Action inconnue.")
    return {"state": etat(repo)}


# ---------- Page ----------

PAGE = r"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8"><script>document.documentElement.dataset.theme="__THEME__";(()=>{try{const q=new URLSearchParams(location.search),t=q.get("theme"),d=document.documentElement;if(q.get("vscode"))d.classList.add("vscode");if((t==="dark"||t==="light")&&(!d.dataset.theme||d.dataset.theme==="auto"))d.dataset.theme=t}catch(e){}})()</script><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Sloop</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Crect width='64' height='64' rx='14' fill='%230a2a5c'/%3E%3Cpath d='M6.4 37.3a2.5 2.5 0 0 1 2.5-2.5h12.6l3.8 4H48L58 39.2L54 55H8.5z' fill='%23e3a21a'/%3E%3Cg transform='translate(0 -.500) scale(.83)'%3E%3Cpath d='M20.5 9.5C28 3.5 38 2.8 46 6.5L57.5 18C63.5 27.5 61.5 35.5 52.5 41.2C43 33.2 31 34 20.5 42.3C29 31.5 29 20.5 20.5 9.5z' fill='%23fff'/%3E%3Cpath d='M20.5 9.5C29 20.5 29 31.5 20.5 42.3C23.2 40.2 26 38.6 28.9 37.5C34.5 27 33 15 26.3 5.9C24.3 6.8 22.3 8 20.5 9.5z' fill='%23dbe3f1'/%3E%3Cpath d='M46 6.5C44.5 13 48.5 18.8 57.5 18z' fill='%23b7c4dc'/%3E%3C/g%3E%3Cpath d='M35 2.7V50' fill='none' stroke='%23b0701f' stroke-width='2.5' stroke-linecap='round'/%3E%3Cpath d='M6 42.6C22 44.1 41 43.5 58.3 38.9a1.6 1.6 0 0 1 2 1.5C60.6 47.5 58.5 53.5 53 57.6Q48.41 62.2 43.82 57.6T34.64 57.6T25.46 57.6T16.28 57.6T7.1 57.6L4.4 44.5a1.6 1.6 0 0 1 1.6-1.9z' fill='%23ffcb3d'/%3E%3C/svg%3E">
<style>
:root{color-scheme:light dark;--bg:#f5f6f9;--panel:#fff;--ink:#1a2233;--mute:#5d677a;--line:#dde1e9;--sel:#e6eef9;
--accent:#0d3b7a;--on:#fff;--bar:#0a2a5c;--bar2:#2f5089;--baron:#fff;--brass:#f0b01f;--add:#1f6a48;--addbg:#e8f3ed;--del:#9c2f36;--delbg:#f9ebec;--warn:#7a5410;--warnbg:#faf2e0}
:root[data-theme=light]{color-scheme:light}:root[data-theme=dark]{color-scheme:dark;--bg:#121722;--panel:#1a2130;--ink:#e6eaf2;--mute:#9ba6ba;--line:#2d3648;--sel:#25314a;
--accent:#9db8ee;--on:#101725;--bar:#081f45;--bar2:#29477b;--brass:#ffcb3d;--add:#8fd3b0;--addbg:#193128;--del:#f0a3a8;--delbg:#3a2226;--warn:#e9c27a;--warnbg:#352a17}@media(prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#121722;--panel:#1a2130;--ink:#e6eaf2;--mute:#9ba6ba;--line:#2d3648;--sel:#25314a;
--accent:#9db8ee;--on:#101725;--bar:#081f45;--bar2:#29477b;--brass:#ffcb3d;--add:#8fd3b0;--addbg:#193128;--del:#f0a3a8;--delbg:#3a2226;--warn:#e9c27a;--warnbg:#352a17}}
*{box-sizing:border-box}[hidden]{display:none!important}
body{margin:0;height:100vh;display:flex;flex-direction:column;background:var(--bg);color:var(--ink);font:14px/1.5 "Segoe UI Variable Text","Segoe UI",Inter,system-ui,sans-serif;font-variant-numeric:tabular-nums}
button,input,select,textarea{font:inherit;color:inherit}
button{background:var(--panel);border:1px solid var(--line);border-radius:4px;padding:7px 13px;cursor:pointer}
button:hover:not(:disabled){border-color:var(--accent)}button:disabled{opacity:.42;cursor:default}
button.main:hover:not(:disabled){filter:brightness(1.12)}button.main{background:var(--accent);color:var(--on);border-color:var(--accent);font-weight:600}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
input:not([type=checkbox]),select,textarea{background:var(--panel);border:1px solid var(--line);border-radius:4px;padding:7px 10px;width:100%}
input[type=checkbox]{accent-color:var(--accent);width:16px;height:16px;flex:none;margin:0}
main{flex:1;display:flex;flex-direction:column;min-width:0;min-height:0}
option{background:var(--panel);color:var(--ink)}
.bar{display:grid;grid-template-columns:minmax(min-content,1fr) auto minmax(min-content,1fr);gap:16px;align-items:center;padding:0 20px;height:64px;background:var(--bar);color:var(--baron)}
.title{min-width:0;display:flex;align-items:center;gap:14px}.brand{height:42px;flex:none}.bar #rbtn{display:flex;align-items:center;gap:10px;min-width:0;max-width:300px;height:46px;padding:0 6px 0 11px;text-align:left;background:#ffffff14;border-color:#5f82bd;border-radius:6px}
.bar #rbtn:hover:not(:disabled){background:#ffffff26;border-color:#fff}#rbtn svg{display:block;width:22px;height:22px}.rt{min-width:0;flex:1}.rt small{display:block;font-size:11.5px;line-height:1.2;color:#c3d2ec}.rt b{display:block;font-size:15px;line-height:1.3;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.rc{flex:none;margin-left:4px;padding:5px 9px;border-radius:4px;background:#fff;color:#0a2a5c;font-size:13px;font-weight:600}.rc::after{content:"";display:inline-block;width:6px;height:6px;margin:0 1px 3px 7px;border:solid currentColor;border-width:0 2px 2px 0;transform:rotate(45deg)}
#rd{position:fixed;margin:0;inset:auto;width:min(460px,calc(100vw - 24px));max-height:calc(100vh - 90px);padding:0;overflow:hidden}#rd[open]{display:flex;flex-direction:column}#rd::backdrop{background:#0f182d4d}#rd h3{margin:0;padding:16px 18px 12px;font-size:17px}#rd #rq{width:auto;margin:0 18px 12px}
#rl{overflow:auto;border-top:1px solid var(--line)}.ri{display:grid;grid-template-columns:26px minmax(0,1fr) auto;gap:12px;align-items:center;width:100%;min-height:58px;padding:8px 18px;border:0;border-bottom:1px solid var(--line);border-radius:0;background:none;text-align:left;outline-offset:-3px}
.ri svg{display:block;width:26px;height:26px}.ri:hover:not(:disabled){background:var(--bg)}.ri[aria-current=true]{background:var(--sel)}.ri b{display:block;font-size:15px;font-weight:600;overflow-wrap:anywhere}.ri small{display:block;color:var(--mute);font-size:12.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ri .st{font-size:13px;color:var(--mute);text-align:right}.ri .st.todo{color:var(--warn);font-weight:600}.ri .st.bad{color:var(--del)}.ri .st.now{color:var(--accent);font-weight:600}
.rf{display:flex;justify-content:space-between;gap:8px;padding:12px 18px}#radd{color:var(--accent);border-color:var(--accent);font-weight:600}.hello{margin-bottom:30px}.hello svg{height:64px;display:block;color:var(--ink)}.hello p{margin:10px 0 0;color:var(--mute);font-size:16px}.title h2{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
.bar select,.bar button{height:36px;padding-top:0;padding-bottom:0;background-color:transparent;border-color:var(--bar2);color:inherit}
.bar select:hover,.bar button:hover:not(:disabled){border-color:#8fabd8}.bar :focus-visible{outline-color:#fff}
.title #rsel{field-sizing:content;width:auto;max-width:100%;height:38px;border-color:transparent;font:600 17px/1.2 "Segoe UI Variable Display","Segoe UI",Inter,system-ui,sans-serif;letter-spacing:-.01em;text-overflow:ellipsis}
.bar #sync{background:#fff;color:#0a2a5c;border-color:#fff;padding:0 22px;font-weight:600}.bar #sync:hover:not(:disabled){background:#e4eaf6}
.right{display:flex;gap:8px;justify-content:flex-end}
.bar .right>button{white-space:nowrap}.bar .ic{width:38px;padding:0;font-size:0;display:inline-grid;place-items:center}.bar .ic::before{width:20px;height:20px;margin:0}
#settings{--i:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round'%3E%3Ccircle cx='12' cy='12' r='3'/%3E%3Cpath d='M19.4 15a1.700 1.700 0 0 0 .3 1.800l.1.100a2 2 0 1 1-2.800 2.800l-.1-.1a1.700 1.700 0 0 0-1.800-.3 1.700 1.700 0 0 0-1 1.500V21a2 2 0 0 1-4 0v-.1A1.700 1.700 0 0 0 9 19.400a1.700 1.700 0 0 0-1.800.3l-.1.100a2 2 0 1 1-2.800-2.800l.1-.1a1.700 1.700 0 0 0 .3-1.800 1.700 1.700 0 0 0-1.500-1H3a2 2 0 0 1 0-4h.1A1.700 1.700 0 0 0 4.600 9a1.700 1.700 0 0 0-.3-1.800l-.1-.1a2 2 0 1 1 2.800-2.800l.1.100a1.700 1.700 0 0 0 1.800.3H9a1.700 1.700 0 0 0 1-1.500V3a2 2 0 0 1 4 0v.1a1.700 1.700 0 0 0 1 1.500 1.700 1.700 0 0 0 1.800-.3l.1-.1a2 2 0 1 1 2.800 2.800l-.1.100a1.700 1.700 0 0 0-.3 1.800V9a1.700 1.700 0 0 0 1.500 1H21a2 2 0 0 1 0 4h-.1a1.700 1.700 0 0 0-1.500 1z'/%3E%3C/svg%3E")}#help{--i:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Ccircle cx='12' cy='12' r='9.500'/%3E%3Cpath d='M9.300 9.200a2.800 2.800 0 0 1 5.400 1c0 1.900-2.700 2.500-2.700 4.100'/%3E%3Cpath d='M12 17.600h.01'/%3E%3C/svg%3E")}
.ver{align-self:flex-end;margin:0 0 4px -8px;font-size:12px;font-weight:600;color:#c3d2ec;white-space:nowrap}
#helpd{max-width:940px;width:calc(100vw - 32px)}.ghd{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:10px}.ghd h3{margin:0}.glang{display:flex;border:1px solid var(--line);border-radius:8px;overflow:hidden}.glang button{border:0;border-radius:0;height:32px;padding:0 12px;background:transparent;font-size:13px}.glang button[aria-pressed=true]{background:var(--navy,#0a2a5c);color:#fff}.gwrap{display:grid;grid-template-columns:200px 1fr;gap:18px;height:min(62vh,620px)}#gtoc{overflow:auto;border-right:1px solid var(--line);padding-right:10px;display:flex;flex-direction:column;gap:2px}#gtoc a{color:inherit;text-decoration:none;font-size:13px;padding:5px 8px;border-radius:6px;line-height:1.3}#gtoc a:hover,#gtoc a:focus-visible{background:rgba(10,42,92,.08)}#gbody{overflow:auto;padding-right:8px;line-height:1.55;font-size:14px}#gbody h4{font-size:16px;margin:18px 0 6px}#gbody section:first-child h4{margin-top:0}#gbody p{margin:6px 0}.gfig{margin:14px 0;padding:12px 12px 8px;border:1px solid var(--line);border-radius:10px;background:var(--bg)}.gfig figcaption{margin-top:6px;font-size:13px;color:var(--mute);line-height:1.45}.gsv{display:block;width:100%;height:auto;max-width:640px;margin:0 auto;font-family:inherit}
.gsv .z-b{fill:var(--panel);stroke:var(--line);stroke-width:1.5}.gsv .z-a{fill:var(--sel);stroke:var(--accent);stroke-width:1.5}.gsv .z-bg{fill:var(--panel);stroke:var(--line)}.gsv .z-t{fill:var(--ink)}.gsv .z-m{fill:var(--mute)}.gsv .z-k,.gsv .z-k2{fill:var(--accent)}.gsv .z-ka{fill:var(--add)}.gsv .z-kd{fill:var(--del)}
.gsv .z-ln{stroke:var(--accent);stroke-width:2.5;fill:none}.gsv .z-ln2{stroke:var(--brass);stroke-width:2.5;fill:none}.gsv .z-ln3{fill:var(--line)}.gsv .z-ln3s{stroke:var(--mute);stroke-width:1;stroke-dasharray:3 3}.gsv .z-arr{fill:var(--accent)}
.gsv .z-pt{fill:var(--accent);stroke:var(--panel);stroke-width:2}.gsv .z-pt2{fill:var(--brass);stroke:var(--panel);stroke-width:2}.gsv .z-ptx{fill:none;stroke:var(--mute);stroke-width:2;stroke-dasharray:3 2}
.gsv .z-bar{fill:var(--bar)}.gsv .z-barb{fill:#ffffff40}.gsv .z-acc{fill:var(--brass)}.gsv .z-num{fill:var(--accent)}.gsv .z-numt{fill:var(--on)}.gsv .z-baron{fill:#fff}.gsv .z-spin{fill:none;stroke:var(--brass);stroke-width:3;stroke-dasharray:40 20}.gsv .z-stop{fill:#fff}.gsv .z-stopt{fill:#0a2a5c}
.gsv .z-add{fill:var(--addbg);stroke:var(--add);stroke-width:1}.gsv .z-del{fill:var(--delbg);stroke:var(--del);stroke-width:1}.gsv .z-chk{fill:var(--panel);stroke:var(--accent);stroke-width:1.5}.gsv .z-btn{fill:var(--accent)}.gsv .z-bt{fill:var(--on)}.gsv .z-chip{fill:var(--sel);stroke:var(--line)}.gsv .z-fade{fill:var(--delbg);stroke:var(--line);stroke-dasharray:4 3}
.gsv .z-sun{fill:var(--brass)}.gsv .z-mont{fill:var(--add)}.gsv .z-maison{fill:var(--del)}.gsv .z-dark{fill:#111;stroke:var(--line)}.gsv .z-glow{fill:#fff}
#askd{max-width:560px;width:min(560px,92vw)}#askm{white-space:pre-wrap;overflow-wrap:anywhere;margin:0 0 14px;line-height:1.5}#aski{width:100%;box-sizing:border-box;margin:0 0 14px;height:34px;padding:0 10px}.prefwrap{display:flex;flex-direction:column;gap:12px}fieldset.prefs{margin:6px 0 0;padding:10px 14px 8px;border:1px solid var(--line);border-radius:8px;display:flex;flex-direction:column;gap:6px}fieldset.prefs legend{padding:0 6px;font-weight:600;font-size:14px}fieldset.prefs .gopt{display:flex;align-items:center;gap:8px;font-weight:400}.prefrow{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.prefrow button{height:30px;padding:0 12px;font-size:13px}.prefnote{margin:2px 0 0;font-size:12.5px;color:var(--mute)}#gbody p.gnote,.pgb p.gnote,p.gnote{margin:10px 0;padding:9px 13px;border-left:4px solid var(--accent);border-radius:0 6px 6px 0;background:var(--sel)}#gbody ul,#gbody ol{margin:6px 0 10px;padding-left:22px}#gbody li{margin:3px 0}#gbody table{border-collapse:collapse;width:100%;margin:6px 0 12px;font-size:13.5px}#gbody th,#gbody td{border-top:1px solid var(--line);padding:7px 8px;text-align:left;vertical-align:top}#gbody th{width:34%;font-weight:600;white-space:normal}#gbody code{font-size:12.5px;background:rgba(10,42,92,.07);padding:1px 4px;border-radius:4px;word-break:break-all}@media(max-width:680px){.gwrap{grid-template-columns:1fr;height:auto}#gtoc{display:none}#gbody{max-height:62vh}}#helpd .who{display:flex;align-items:center;gap:8px;color:var(--mute);font-size:13px;border-top:1px solid var(--line);padding-top:12px}.lang{width:auto;height:36px}
.strip{display:flex;flex-wrap:wrap;align-items:center;gap:0 22px;padding:0 20px;background:var(--panel);border-bottom:1px solid var(--line)}
.strip>button{background:none;border:0;border-bottom:2px solid transparent;border-radius:0;height:48px;padding:2px 0 0;color:var(--mute)}
.strip>button:hover:not([aria-pressed=true]){color:var(--ink);border-bottom-color:var(--line)}
.strip>button[aria-pressed=true]{color:var(--ink);border-color:var(--brass);font-weight:600}
.ops{margin:6px 0 6px auto;display:flex;flex-wrap:wrap;gap:2px;align-items:center;border:2px solid #0a2a5c;border-radius:10px;padding:2px 4px 2px 2px;background:var(--panel)}.ops .ghl,.ops .ghl:disabled{display:inline-flex;align-items:center;gap:6px;height:30px;padding:0 10px;margin-right:4px;border:0;border-radius:7px;background:#0a2a5c;color:#fff;font-size:13px;font-weight:600;opacity:1;cursor:default}.ops .ghl:not(:disabled){cursor:pointer}.ops .ghl:hover:not(:disabled){background:#163f80}.ops .ghl:focus-visible{outline:2px solid #ffcb3d;outline-offset:2px}.ops .ghl:not(:disabled)::after{content:"";width:13px;height:13px;background:currentColor;opacity:.85;-webkit-mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='2.2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5'/%3E%3C/svg%3E") center/contain no-repeat;mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='2.2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5'/%3E%3C/svg%3E") center/contain no-repeat}.ghl::before{content:"";width:16px;height:16px;background:currentColor;-webkit-mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M7 18.5a4.5 4.5 0 0 1-.6-9A6 6 0 0 1 18 10a4.3 4.3 0 0 1-.5 8.5z'/%3E%3C/svg%3E") center/contain no-repeat;mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M7 18.5a4.5 4.5 0 0 1-.6-9A6 6 0 0 1 18 10a4.3 4.3 0 0 1-.5 8.5z'/%3E%3C/svg%3E") center/contain no-repeat}.ops button{border-color:transparent;background:none;height:34px;padding:0 10px}
.ops button:hover:not(:disabled){background:var(--sel);border-color:transparent}
.ops select{field-sizing:content;width:auto;max-width:150px;height:34px;padding:0 8px;margin-right:6px}
.line{display:flex;flex-wrap:wrap;gap:8px;align-items:center;padding:12px 20px 0}.line .path{flex:1 1 200px}.line button{height:34px;padding:0 12px}
#lost,#save,#pick{background:none;border-color:transparent;color:var(--ink);height:34px;padding:0 10px;font-weight:400}#lost:hover:not(:disabled),#save:hover:not(:disabled),#pick:hover:not(:disabled){border-color:transparent;color:var(--ink);background:var(--sel)}
#abort{color:var(--del)}
.path{color:var(--mute);font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
@media(max-width:1010px){.ops{margin:0 0 10px;flex-basis:100%}.ops select{margin-left:10px}}
@media(max-width:1240px){#rico{display:none}.bar #sync{padding:0 14px}.title{gap:12px}.bar{gap:12px}}
@media(max-width:1010px){.brand{width:42px}.brand .wm{display:none}}
.i::before{content:"";display:inline-block;width:16px;height:16px;margin-right:7px;vertical-align:-3px;background:currentColor;-webkit-mask:var(--i) center/contain no-repeat;mask:var(--i) center/contain no-repeat}
#busy{position:fixed;left:50%;top:50%;transform:translate(-50%,-50%);z-index:60;display:flex;align-items:center;gap:12px;padding:14px 24px;border-radius:999px;font-size:15px;background:#0a2a5c;color:#fff;font-weight:600;box-shadow:0 8px 24px rgba(10,42,92,.3)}#busy[hidden]{display:none}#busys{font-weight:400;opacity:.8}
.bspin{width:16px;height:16px;border-radius:50%;border:2.5px solid rgba(255,255,255,.35);border-top-color:#ffcb3d;animation:bsp .8s linear infinite}@keyframes bsp{to{transform:rotate(360deg)}}@media(prefers-reduced-motion:reduce){.bspin{animation-duration:2.4s}}
#msg{margin:12px 20px 0;padding:10px 14px;border-radius:4px;white-space:pre-wrap;overflow:auto;max-height:180px;flex:none;display:flex;gap:12px;justify-content:space-between;overflow-wrap:anywhere}
#msg.ok{background:var(--addbg);color:var(--add)}#msg.err{background:var(--delbg);color:var(--del)}#msg.info{background:var(--warnbg);color:var(--warn)}
#msg button{background:none;border:0;padding:0 4px;align-self:start}
.tabs{display:flex;gap:18px;padding:10px 20px 0}
.tabs button{background:none;border:0;border-bottom:2px solid transparent;border-radius:0;padding:6px 0;color:var(--mute)}
.tabs button[aria-pressed=true]{color:var(--ink);border-color:var(--accent);font-weight:600}
.tabs{flex-wrap:wrap}.tabs #save{margin-left:auto}
.work{flex:1;min-height:0;display:grid;grid-template-columns:minmax(240px,2fr) 3fr;gap:12px;padding:12px 20px}
.box{background:var(--panel);border:1px solid var(--line);border-radius:6px;overflow:auto;min-height:0}
.all{flex-wrap:wrap;display:flex;gap:10px;align-items:center;padding:9px 12px;border-bottom:1px solid var(--line);position:sticky;top:0;background:var(--panel)}
.file svg{flex:none}.file{display:flex;gap:10px;align-items:center;padding:0 12px}.file.on{background:var(--sel)}
.file .fname{flex:1;min-width:0;padding:8px 0;overflow-wrap:anywhere}.file button{border:0;background:none;padding:8px 0;flex:1;min-width:0;text-align:left;overflow-wrap:anywhere}
.file .act{flex:none;color:var(--mute);font-size:13px;padding:8px 2px}.file .act:hover{color:var(--accent);text-decoration:underline}
#hidden{padding:10px 12px;border-top:1px solid var(--line);color:var(--mute);font-size:13px}#hidden button{border:0;background:none;padding:0;color:var(--accent);text-decoration:underline}
#project{flex:1;min-height:0;display:flex;padding:12px 20px 8px}
#par{flex:none;display:flex;align-items:center;justify-content:flex-end;gap:6px;padding:0 20px 7px;font-size:12px;color:var(--mute)}#par svg{width:16px;height:16px;color:var(--ink)}
.xp{flex:1;min-width:0;min-height:0;display:flex;flex-direction:column;background:var(--panel);border:1px solid var(--line);border-radius:6px;overflow:hidden}
.xp svg{flex:none;display:block}.xbar{display:flex;flex-wrap:wrap;gap:6px;align-items:center;padding:8px;border-bottom:1px solid var(--line)}
.xbar button{padding:5px 10px}.xbar .nav{border-color:transparent;background:none;width:34px;padding:5px 0}.xbar .nav:hover:not(:disabled){background:var(--sel);border-color:transparent}
.addr{flex:3 1 170px;min-width:0;height:34px;display:flex;align-items:center;border:1px solid var(--line);border-radius:4px;padding:0 4px;overflow:auto hidden;scrollbar-width:none;background:var(--bg)}
.addr.edit{cursor:text}.addr button{border:0;background:none;padding:3px 7px;white-space:nowrap;border-radius:4px;flex:none}.addr button:hover{background:var(--sel)}.addr i{color:var(--mute);font-style:normal;flex:none}
.addr input{border:0;background:none;height:100%;padding:0 7px;outline-offset:-2px}.xbar .q{flex:1 1 130px;width:auto;min-width:0;height:34px}
.xmid{flex:1;min-height:0;display:grid;grid-template-columns:180px minmax(0,1fr)}
.xnav{border-right:1px solid var(--line);padding:8px;overflow:auto;display:flex;flex-direction:column;gap:1px}
.xnav button{display:flex;gap:8px;align-items:center;border:0;background:none;text-align:left;padding:6px 8px;flex:none}.xnav button span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.xnav button:hover,.xnav button.on{background:var(--sel)}
.xlist{overflow:auto;min-height:0;user-select:none;position:relative;outline-offset:-2px}
.xhead,.xrow{display:grid;grid-template-columns:22px 22px minmax(140px,1fr) 150px 130px 80px;gap:8px;align-items:center;padding:0 12px}
.xp.st .xhead,.xp.st .xrow{grid-template-columns:22px 22px minmax(140px,1fr) 80px 150px 130px 80px}
.xp.st.or .xhead,.xp.st.or .xrow{grid-template-columns:22px 22px minmax(140px,1fr) 118px minmax(110px,.8fr) 140px 120px 70px}.xrow .o{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;direction:rtl;text-align:left}
.xhead{position:sticky;top:0;z-index:1;background:var(--panel);border-bottom:1px solid var(--line);font-size:13px}
.xhead button{border:0;border-radius:0;background:none;text-align:left;padding:7px 0;color:var(--mute);white-space:nowrap}.xhead button:hover{color:var(--ink)}
.xrow{min-height:36px;cursor:default;border-bottom:1px solid color-mix(in srgb,var(--line) 55%,transparent)}.xrow:hover{background:var(--bg)}.xrow[aria-selected=true]{background:var(--sel)}
.xlist:focus-visible .xrow.cur{outline:1px dashed var(--accent);outline-offset:-1px}
.xrow .n{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.xrow .m{color:var(--mute);font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.xrow .r{text-align:right}.xrow .touche{color:var(--warn);font-weight:600}.xrow .supprime{color:var(--del);font-weight:600}
.ck{width:16px;height:16px;border:1px solid var(--mute);border-radius:4px;display:grid;place-items:center;font-size:12px;line-height:1;color:var(--on)}
[aria-selected=true]>.ck{background:var(--accent);border-color:var(--accent)}[aria-selected=true]>.ck::after{content:"✓"}
.xlist.big{display:grid;grid-template-columns:repeat(auto-fill,minmax(112px,1fr));gap:6px;padding:10px;align-content:start}
.big .xhead,.big .m{display:none}.big .empty{grid-column:1/-1}.xp .big .xrow{display:flex;flex-direction:column;gap:6px;padding:14px 6px 8px;border-radius:4px;position:relative;text-align:center}
.big .xrow svg{width:46px;height:46px}.big .xrow .n{white-space:normal;overflow-wrap:anywhere;font-size:13px;max-width:100%;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical}.big .ck{position:absolute;left:7px;top:7px}
.xfoot{display:flex;flex-wrap:wrap;gap:4px 14px;padding:7px 12px;border-top:1px solid var(--line);font-size:13px;color:var(--mute)}.xfoot .bad{color:var(--del)}.xfoot button{border:0;background:none;padding:0;color:var(--accent);text-decoration:underline}
.fo{color:#dd9c14}.fo path{fill:#ffcb3d;fill-opacity:1}.fi{color:var(--mute)}.im{color:#3c7d68}.co{color:var(--accent)}.do{color:#4d6fa8}.ar{color:#8a7350}.md{color:#83608f}.pc{color:var(--mute)}
#ex[open]{width:min(1020px,96vw);height:min(720px,92vh);display:flex;flex-direction:column;max-width:none;max-height:none}#exh{flex:1;min-height:0;display:flex}#ex .end{margin-top:14px}
#cd{width:min(740px,94vw)}#cp{color:var(--mute);margin:0 0 12px;white-space:pre-line;overflow-wrap:anywhere}#cl{max-height:42vh}#cl .file small{display:block;color:var(--mute)}#cu{background:var(--warnbg);color:var(--warn);padding:12px;border-radius:4px;margin-bottom:12px}#cu p{margin:0 0 8px}#cw{color:var(--accent);align-self:center}
#kd{width:min(600px,94vw)}#kd section{border-top:1px solid var(--line);padding:14px 0 18px}#kd h4{margin:0 0 6px;font-size:15px;font-weight:600}#kd .row{flex-wrap:wrap}#kd .st{margin:0 0 12px;color:var(--mute);overflow-wrap:anywhere}#kd .st.yes{color:var(--add)}#kun,#kout{color:var(--del)}#km{margin:0;padding:10px 12px;border-radius:4px;white-space:pre-line;overflow-wrap:anywhere;max-height:24vh;overflow:auto;background:var(--warnbg);color:var(--warn)}#km.ok{background:var(--addbg);color:var(--add)}#km.bad{background:var(--delbg);color:var(--del)}
#ld{width:min(680px,94vw)}#lp{color:var(--mute);margin:0 0 12px}#ll{max-height:46vh}#ll .file small{display:block;color:var(--mute)}
#view{width:min(820px,94vw)}#view pre{margin:0;max-height:60vh;overflow:auto;background:var(--bg);border-radius:4px;padding:12px;font:13px/1.5 ui-monospace,Consolas,Menlo,monospace}
.all span{flex:1 1 100%}.all button{padding:5px 10px}button.del:not(:disabled){color:var(--del)}button.del:hover:not(:disabled){border-color:var(--del)}
#choice p{margin:0 0 14px;white-space:pre-wrap;overflow-wrap:anywhere;max-height:30vh;overflow:auto}#choice .opt{display:block;width:100%;text-align:left;margin-bottom:8px}#choice small{display:block;color:var(--mute);font-weight:400}
@media(max-width:760px){.xmid{grid-template-columns:minmax(0,1fr)}.xnav{flex-direction:row;border:0;border-bottom:1px solid var(--line)}.xp .xhead,.xp .xrow,.xp.st .xhead,.xp.st .xrow,.xp.st.or .xhead,.xp.st.or .xrow{grid-template-columns:22px 22px minmax(0,1fr)}.xp .m,.xhead button:not(:first-of-type){display:none}#project .xp{height:70vh;flex:1 1 auto}}
.tag{font-size:12px;color:var(--mute);flex:none}.nouveau{color:var(--add)}.supprime,.conflit{color:var(--del)}.conflit{font-weight:700}
.alert{display:block;font-size:12px;color:var(--warn)}
#diff{margin:0;padding:10px 0;font:13px/1.5 ui-monospace,Consolas,Menlo,monospace;min-width:max-content}
#diff span{display:block;padding:0 14px;white-space:pre;min-height:1.5em}
#diff.lines span{padding-left:41px}#diff.lines span.lck{padding-left:12px}#diff .lck input{display:inline-block;margin:0 14px 0 0;vertical-align:-3px;width:15px;height:15px;cursor:pointer}
#diff .dhead{position:sticky;left:0;top:-10px;z-index:2;display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:-10px 0 0;padding:8px 14px;background:var(--sel);border-bottom:1px solid var(--line);font:14px/1.4 system-ui,sans-serif;white-space:normal}
#diff .dhead span,#diff .dhead b{padding:0;min-height:0;display:inline}#diff .dhead .dhok{display:inline-grid;place-items:center;width:18px;height:18px;border-radius:50%;background:#1f8a4c;color:#fff;font-size:11px;font-weight:700}
#diff .dhead .tag{margin-left:4px}#diff .dhead .dhtools{display:flex;flex-wrap:wrap;gap:6px;margin-left:auto}#diff>.dhead,#diff>.sbsnote{contain:inline-size;max-width:var(--bw,none);box-sizing:border-box}
#diff .dhead .dhb{font:13px/1.2 system-ui,sans-serif;padding:4px 10px;height:auto;background:var(--panel);border:1px solid var(--line);border-radius:5px;color:var(--ink)}#diff .dhead .dhb:hover{background:var(--sel)}#diff .dhead .dhb.del{color:var(--del)}
#diff .sbsnote{margin:8px 14px;color:var(--mute);font:13px system-ui,sans-serif;white-space:normal}
#diff.split{min-width:0;white-space:normal}#theme{--i:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='1.9'%3E%3Ccircle cx='12' cy='12' r='8.5'/%3E%3Cpath d='M12 3.5a8.5 8.5 0 0 1 0 17z' fill='%23000'/%3E%3C/svg%3E")}
#msg>span{flex:1;min-width:0}#msg .msgb{flex:none;height:28px!important;width:auto!important;padding:0 12px!important;margin-left:8px;font-size:13px!important;font-weight:600;border:1px solid currentColor!important;border-radius:6px;background:transparent;color:inherit;opacity:1}#msg .msgb:hover{background:rgba(127,127,127,.15)}.imgbody .sbsnote{flex-basis:100%;margin:0}#msg .msgb[hidden]{display:none}#busy #bstop{margin-left:10px;height:30px;padding:0 14px;font-size:13px;font-weight:600;color:#0a2a5c;background:#fff;border:1px solid #fff;border-radius:999px;opacity:1;cursor:pointer}#busy #bstop:hover{background:#ffcb3d;border-color:#ffcb3d;color:#0a2a5c}#busy #bstop:focus-visible{outline:2px solid #ffcb3d;outline-offset:2px}#busy #bstop:disabled{opacity:.6;cursor:default}#bstop[hidden]{display:none}
#coal{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-top:6px}#coal[hidden]{display:none}.coh{color:var(--mute);font-size:13px}.coc{display:inline-flex;align-items:center;gap:4px;padding:1px 4px 1px 9px;border-radius:12px;background:var(--sel);font-size:13px}.coc button{border:0;background:none;height:20px;width:20px;padding:0;font-size:11px;color:var(--mute)}
#cad{max-width:560px;width:calc(100vw - 32px)}#cal{display:grid;gap:2px;max-height:45vh;overflow:auto;margin:8px 0}.cap{display:flex;align-items:center;gap:8px;padding:5px 8px;border-radius:6px;cursor:pointer}.cap:hover{background:var(--sel)}.cap small{color:var(--mute)}.caadd{display:flex;gap:8px;margin:6px 0 4px}.caadd input{flex:1;min-width:0}
.imgcmp{padding:10px 14px;white-space:normal;font:13px/1.4 system-ui,sans-serif}.imgbar{display:flex;gap:6px;margin-bottom:10px}.imgbody{display:flex;flex-wrap:wrap;gap:14px}.imgf{margin:0;flex:1 1 240px;min-width:0;display:grid;gap:6px;align-content:start}.imgf figcaption{font-weight:600}.imgf small{color:var(--mute)}.imgbox,.imgstack{background:repeating-conic-gradient(#d8dde6 0 25%,#fff 0 50%) 0 0/16px 16px;border:1px solid var(--line);border-radius:6px;padding:6px;display:grid;place-items:center;min-height:60px}.imgbox img,.imgstack img{max-width:100%;max-height:48vh;object-fit:contain}
.imgstack{position:relative;background:#000;display:inline-grid;justify-items:start;place-items:start}.imgstack img{grid-area:1/1}.imgstack img.dif{mix-blend-mode:difference}#tvb .imgcmp{padding:0}
#updbar{display:flex;flex-wrap:wrap;align-items:center;gap:8px 10px;margin:0 0 10px;padding:9px 14px;border:1px solid var(--line);border-radius:8px;background:var(--panel)}#updbar[hidden]{display:none}#updt{flex:1;min-width:220px;font-weight:600}
#dropz{position:fixed;inset:0;z-index:50;display:grid;place-items:center;background:rgba(10,42,92,.35);pointer-events:none}#dropz[hidden]{display:none}#dropz>div{display:grid;gap:6px;text-align:center;padding:28px 40px;border:3px dashed #fff;border-radius:14px;background:var(--bar);color:#fff;font-size:18px}#dropz span{font-size:14px;opacity:.9}
#prd{max-width:760px;width:calc(100vw - 32px)}#prl{display:grid;gap:0;max-height:60vh;overflow:auto;border:1px solid var(--line);border-radius:8px}.prrow{display:flex;gap:14px;align-items:center;justify-content:space-between;padding:10px 14px;border-bottom:1px solid var(--line)}.prrow:last-child{border-bottom:0}.prtxt{display:grid;gap:3px;min-width:0}.prtxt b{overflow-wrap:anywhere}.prtxt small{color:var(--mute)}.prchips{display:flex;flex-wrap:wrap;gap:6px}.prc{font-size:12px;font-weight:600;padding:1px 8px;border-radius:9px;background:var(--sel)}.prc.ok{background:var(--addbg);color:var(--add)}.prc.bad{background:var(--delbg);color:var(--del)}.prc.run{background:var(--warnbg);color:var(--warn)}.prrow button{flex:none}#prl .tnote{padding:12px 14px;margin:0}
#prbtn.alert::after{content:"";width:8px;height:8px;border-radius:50%;background:#f0a3a8;margin-left:6px;display:inline-block}.dhb[aria-pressed=true],#tvws[aria-pressed=true]{background:var(--sel);border-color:var(--accent)}#gupdnow{height:30px}
.sbs{border-collapse:collapse;width:100%;table-layout:fixed;font:13px/1.5 ui-monospace,Consolas,Menlo,monospace}.sbs th{position:sticky;top:27px;background:var(--panel);text-align:left;font:600 13px system-ui,sans-serif;padding:6px 10px;border-bottom:1px solid var(--line)}
.sbs td{vertical-align:top;padding:0 10px;white-space:pre-wrap;overflow-wrap:anywhere;width:50%;border-left:1px solid var(--line)}.sbs td:first-child{border-left:0}.sbs td.d{background:var(--delbg);color:var(--del)}.sbs td.a{background:var(--addbg);color:var(--add)}.sbs td.vide{background:repeating-linear-gradient(135deg,transparent 0 6px,var(--line) 6px 7px);opacity:.5}
.sbs td.sbshunk{color:var(--mute);padding:4px 10px;background:var(--bg)}.sbs .lnum{min-width:3ch;margin-right:8px}#tvb .sbs{max-height:none}
#history .hrow{position:relative}.hg{position:relative;align-self:stretch;flex:none;margin:-11px 0}.hg svg{position:absolute;inset:0;width:100%;height:100%}.hdot{position:absolute;top:calc(50% - 5px);width:10px;height:10px;border-radius:50%;box-shadow:0 0 0 2px var(--panel)}.hdot.merge{width:12px;height:12px;top:calc(50% - 6px);margin-left:-1px}
#history .hg{display:block;padding:0;border:0}.hbr{display:inline-block;margin-left:8px;padding:0 7px;border-radius:4px;font-size:12px;font-weight:600;background:#0a2a5c;color:#fff;vertical-align:1px}.hbr.far{background:var(--sel);color:var(--ink)}@keyframes dfl{from{background:#ffe7a3}to{background:var(--sel)}}#diff .dhead.flash{animation:dfl 1.2s ease-out}@media(prefers-reduced-motion:reduce){#diff .dhead.flash{animation:none}}
#diff .lnbar{position:sticky;left:0;top:27px;z-index:1;display:flex;flex-wrap:wrap;gap:6px 16px;align-items:center;margin:0 0 8px;padding:9px 14px;background:var(--panel);border-bottom:1px solid var(--line);font:14px/1.4 system-ui,sans-serif;white-space:normal}
#diff .lnbar span{padding:0;min-height:0;white-space:normal}#diff .lnbar label{font-weight:600;cursor:pointer;display:flex;align-items:center;gap:4px}#diff .lncount{color:var(--mute)}
.lnum{display:inline-block;min-width:4ch;margin-right:12px;text-align:right;color:var(--mute);font-style:normal;opacity:.8;user-select:none;-webkit-user-select:none}
#diff .h .lnum{display:none}pre.num{counter-reset:ln}pre.num>span{display:block;counter-increment:ln;white-space:pre-wrap;padding-left:calc(var(--w,3ch) + 18px);text-indent:calc(-1 * (var(--w,3ch) + 18px))}
pre.num>span::before{content:counter(ln);display:inline-block;width:var(--w,3ch);margin-right:18px;text-align:right;color:var(--mute);text-indent:0;user-select:none;-webkit-user-select:none}
#diff .a{background:var(--addbg);color:var(--add)}#diff .d{background:var(--delbg);color:var(--del)}#diff .m{background:rgba(214,160,20,.18);color:inherit}:root[data-theme=dark] #diff .m{background:rgba(214,160,20,.22)}
#diff.lines span.lck span.ltx,#diff.lines span.lck span.lold,#diff span.lck span.ltx,#diff span.lck span.lold{display:inline;padding:0;margin-top:0;background:none;white-space:pre}#diff .d .ltx{text-decoration:line-through}.vsnote{margin:8px 0 4px;padding:9px 12px;border-radius:8px;border:1px solid rgba(214,160,20,.7);background:rgba(214,160,20,.14);font-size:13.5px;line-height:1.45}#diff .lold{margin-left:2.5em;color:var(--del);font-style:italic;opacity:.9}#diff .m .lold{color:var(--mute)}
#diff .lnback{all:unset;cursor:pointer;display:inline-block;width:1.4em;text-align:center;border-radius:4px;color:var(--mute);margin:0 2px 0 4px}#diff .lnback:hover,#diff .lnback:focus-visible{background:var(--sel);color:var(--accent);outline:none}#diff .h{color:var(--mute)}
.commit{display:flex;gap:12px;align-items:flex-end;padding:0 20px 12px}.commit button{height:36px;padding:0 16px}.commit label{flex:1}
.commit textarea{resize:vertical;min-height:48px;max-height:40vh;display:block;margin-top:4px}
.commit div{display:flex;flex-direction:column;gap:6px}
#history{flex:1;min-height:0;margin:14px 20px 20px}
#history div{display:flex;flex-wrap:wrap;justify-content:space-between;gap:2px 24px;padding:11px 16px;border-bottom:1px solid var(--line);overflow-wrap:anywhere}#history small{color:var(--mute);font-size:13px}
.empty{padding:28px 18px;color:var(--mute);text-align:center}
#home{width:100%;max-width:980px;margin:0 auto;padding:36px 24px;overflow:auto;flex:1}
.hhead{display:flex;flex-wrap:wrap;gap:12px;align-items:center;margin-bottom:20px}.hhead h1{margin:0;font-size:26px;flex:1 1 200px}.hhead .main{padding:10px 18px}
#hfind{margin-bottom:12px}#hlist{background:var(--panel);border:1px solid var(--line);border-radius:8px;overflow:hidden}
.repo{display:flex;align-items:center;border-bottom:1px solid var(--line)}.repo:last-child{border-bottom:0}.repo:hover{background:var(--sel)}
.repo .go{flex:1;min-width:0;display:grid;grid-template-columns:32px minmax(0,1fr) auto;gap:14px;align-items:center;border:0;border-radius:0;background:none;text-align:left;padding:14px 8px 14px 18px;outline-offset:-3px}
.repo svg{width:30px;height:30px}.repo b{display:block;font-size:16px;overflow-wrap:anywhere}.repo small{display:block;color:var(--mute);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.repo .info{text-align:right}.pill{display:inline-block;font-size:13px;font-weight:600;color:var(--add)}.pill.todo{color:var(--warn)}.pill.bad{color:var(--del)}
.repo .rm{border:0;background:none;color:var(--mute);margin-right:10px;padding:7px 10px}.repo .rm:hover{color:var(--del)}
#hlist .empty{padding:48px 20px}#hlist .empty b{display:block;color:var(--ink);font-size:17px;margin-bottom:4px}
#ad .opt{display:block;width:100%;text-align:left;margin-bottom:8px;padding:12px 14px;font-weight:600}#ad small{display:block;color:var(--mute);font-weight:400}
dialog{border:1px solid var(--line);border-radius:8px;background:var(--panel);color:var(--ink);padding:22px;width:min(480px,92vw)}
dialog{box-shadow:0 18px 50px #0c152b47}dialog::backdrop{background:#0f182d80}dialog h3{margin:0 0 14px;font:600 19px/1.3 "Segoe UI Variable Display","Segoe UI",Inter,system-ui,sans-serif;letter-spacing:-.01em}.vis{display:flex;flex-wrap:wrap;gap:6px 18px;border:0;padding:0;margin:0 0 12px}.vis legend{padding:0;margin-bottom:4px}.vis label,label.chk{display:flex;gap:8px;align-items:center;margin:0}label.chk{margin-bottom:12px}.vis input{width:auto;accent-color:var(--accent)}.slug{margin:0 0 12px;font-size:13px;color:var(--mute);overflow-wrap:anywhere}.gh button{color:var(--accent);font-weight:600}.gh button+span{margin-top:4px}.gh span+button{color:inherit;font-weight:400}.gh span{display:block;font-size:13px;color:var(--mute);margin:2px 0 12px}#gs{margin:0 0 14px;padding:10px 12px;border-radius:4px;background:var(--addbg);color:var(--add);white-space:pre-line;overflow-wrap:anywhere;max-height:22vh;overflow:auto}#gs.warn{background:var(--warnbg);color:var(--warn)}#gs.bad{background:var(--delbg);color:var(--del)}#gd{width:min(680px,94vw)}#gid{display:grid;grid-template-columns:1fr 1fr;gap:0 12px}#gid p{grid-column:1/-1;margin-bottom:8px}#gd .end{position:sticky;bottom:-22px;background:var(--panel);padding:12px 0 22px;margin:6px 0 -22px}#gl{max-height:27vh;margin:10px 0 14px}#gl .file small{display:block;color:var(--mute)}#gt button{flex:none}#gm{margin:12px 0 0;white-space:pre-line;overflow-wrap:anywhere}#gm.bad{color:var(--del)}.intro{margin:0 0 16px;color:var(--mute)}dialog label{display:block;margin-bottom:12px}
.row{display:flex;gap:8px}.row button{flex:none}.end{display:flex;gap:8px;justify-content:flex-end;margin-top:18px}
@media(max-width:760px){body{display:block;height:auto}.bar{grid-template-columns:minmax(0,1fr) auto;height:auto;padding:12px 16px}.bar .title{grid-column:1/-1}.bar #rbtn{max-width:none;flex:1}.bar #sync{grid-column:1/-1}.bar .right{grid-column:1/-1;justify-content:flex-start}.xnav button{align-self:center}#history div{display:block}#home{padding:22px 14px}.repo .go{grid-template-columns:30px minmax(0,1fr)}.repo .info{grid-column:2;text-align:left}.work{grid-template-columns:minmax(0,1fr)}.box{max-height:45vh}.commit{flex-direction:column;align-items:stretch}}
@media(prefers-reduced-motion:no-preference){button,select,.xrow{transition:background-color .12s,border-color .12s,color .12s}}
#sync{--i:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M4 12a8 8 0 0 1 13.7-5.6L20 8.6M20 4v4.6h-4.6'/%3E%3Cpath d='M20 12a8 8 0 0 1-13.7 5.6L4 15.4M4 20v-4.6h4.6'/%3E%3C/svg%3E")}.xrow .m.maj{color:#1f6feb;font-weight:600}.xrow .o.cp{color:#1a7f37}.xrow .o.loc{color:var(--mute);opacity:.75}
.upd{display:inline-block;flex:none;width:15px;height:15px;margin-right:6px;vertical-align:-2px;background:#1f6feb;-webkit-mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='2.2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M20 12a8 8 0 0 1-14.3 4.9M4 12A8 8 0 0 1 18.3 7.1'/%3E%3Cpath d='M18.6 3v4.4h-4.4M5.4 21v-4.4h4.4'/%3E%3C/svg%3E") center/contain no-repeat;mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='2.2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M20 12a8 8 0 0 1-14.3 4.9M4 12A8 8 0 0 1 18.3 7.1'/%3E%3Cpath d='M18.6 3v4.4h-4.4M5.4 21v-4.4h4.4'/%3E%3C/svg%3E") center/contain no-repeat}
#upd{color:#1f6feb;border-color:#1f6feb;font-weight:600}#upd::before{content:"";display:inline-block;width:14px;height:14px;margin-right:6px;vertical-align:-2px;background:currentColor;-webkit-mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='2.2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M20 12a8 8 0 0 1-14.3 4.9M4 12A8 8 0 0 1 18.3 7.1'/%3E%3Cpath d='M18.6 3v4.4h-4.4M5.4 21v-4.4h4.4'/%3E%3C/svg%3E") center/contain no-repeat;mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='2.2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M20 12a8 8 0 0 1-14.3 4.9M4 12A8 8 0 0 1 18.3 7.1'/%3E%3Cpath d='M18.6 3v4.4h-4.4M5.4 21v-4.4h4.4'/%3E%3C/svg%3E") center/contain no-repeat}
#save{--i:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M12 3v10M7.5 8.5 12 13l4.5-4.5M4 15v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4'/%3E%3C/svg%3E")}
#lost{--i:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M3.5 12a8.5 8.5 0 1 0 2.6-6.1M3.5 4v4.5H8M12 7.5V12l3 2'/%3E%3C/svg%3E")}
#pick{--i:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M3 7a1.5 1.5 0 0 1 1.5-1.5H9l2 2h8.5A1.5 1.5 0 0 1 21 9v8.5a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17.5zM12 10.5v6M9 13.5h6'/%3E%3C/svg%3E")}
#ghview{--i:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5'/%3E%3C/svg%3E")}
#pull{--i:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M12 4v11M7.5 10.8 12 15.3l4.500-4.500M5 20h14'/%3E%3C/svg%3E")}#push{--i:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M12 15.500V4.500M7.500 9 12 4.500 16.500 9M5 20h14'/%3E%3C/svg%3E")}#check{--i:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M4 6.500c0-1.400 3.600-2.500 8-2.500s8 1.100 8 2.500-3.600 2.500-8 2.500-8-1.100-8-2.500z'/%3E%3Cpath d='M4 6.500v11C4 18.900 7.600 20 12 20M20 6.500V11M15 17l2.300 2.300L21.500 15'/%3E%3C/svg%3E")}#ghlink{--i:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M10 14a4 4 0 0 0 6 .4l3-3a4.200 4.200 0 0 0-6-6l-1.500 1.500'/%3E%3Cpath d='M14 10a4 4 0 0 0-6-.4l-3 3a4.200 4.200 0 0 0 6 6l1.500-1.500'/%3E%3C/svg%3E")}#refresh{--i:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M20 12a8 8 0 1 1-2.500-5.800L20 8.500M20 4v4.500h-4.500'/%3E%3C/svg%3E")}

/* Groupe GitHub : fond bleu marine */
.ops{background:#0a2a5c;border-color:#0a2a5c}.ops button{color:#fff}.ops button:hover:not(:disabled){background:rgba(255,255,255,.14);border-color:transparent}.ops button:focus-visible{outline:2px solid #ffcb3d;outline-offset:1px}.ops button:disabled{opacity:.5}.ops .ghl,.ops .ghl:disabled{background:none;opacity:1;height:34px;padding:0 10px;margin-right:6px;font-size:inherit;font-weight:inherit;gap:7px}.ops .ghl:hover:not(:disabled){background:rgba(255,255,255,.14)}.ops select{background-color:#0a2a5c;color:#fff;border-color:rgba(255,255,255,.35)}.ops select:hover{background-color:#163f80}.ops select:focus-visible{outline:2px solid #ffcb3d;outline-offset:1px}.ops select option{background:#fff;color:#0a2a5c}
#history .hrow{display:flex;align-items:center;justify-content:space-between;gap:14px;padding:11px 16px;border-bottom:1px solid var(--line)}#history .htxt{display:block;padding:0;border:0;min-width:0;flex:1}#history .htxt small{display:block;margin-top:2px}#history .htxt .hbody{display:block;padding:0;border:0;max-width:none;white-space:pre-wrap;overflow-wrap:anywhere;margin:4px 0 2px;color:var(--mute,#555);font-size:.92em;line-height:1.45}#history .htxt .hbody.cut{display:-webkit-box;-webkit-line-clamp:4;-webkit-box-orient:vertical;overflow:hidden}#history .htxt .hmore{display:block;height:auto;margin:2px 0 4px;padding:0;border:0;background:none;color:var(--accent);font-weight:400;font-size:.9em;cursor:pointer;text-decoration:underline}#history .hback{flex:none;height:32px;padding:0 10px;background:none;border-color:transparent;color:var(--ink);font-weight:400;--i:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M3.5 12a8.5 8.5 0 1 0 2.6-6.1M3.5 4v4.5H8M12 7.5V12l3 2'/%3E%3C/svg%3E")}#history .hback:hover:not(:disabled){background:var(--sel)}@media(max-width:620px){#history .hrow{flex-wrap:wrap}#history .hback{margin-left:-10px}}
#brbtn{--i:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round'%3E%3Ccircle cx='6' cy='5' r='2.2'/%3E%3Ccircle cx='6' cy='19' r='2.2'/%3E%3Ccircle cx='18' cy='7' r='2.2'/%3E%3Cpath d='M6 7.2v9.6M18 9.2c0 5-7 3.5-11 7.8'/%3E%3C/svg%3E")}#brd{max-width:760px;width:calc(100vw - 32px)}.brcur{margin:0 0 8px;color:var(--mute)}#brlist{max-height:60vh;overflow:auto;border-top:1px solid var(--line)}.brrow{display:flex;gap:12px;align-items:center;justify-content:space-between;padding:10px 4px;border-bottom:1px solid var(--line)}.brrow.now{background:var(--sel)}.brtxt{min-width:0;flex:1}.brtxt b{margin-right:8px;overflow-wrap:anywhere}.brtxt small{display:block;color:var(--mute);margin-top:3px;overflow-wrap:anywhere}.brtag{display:inline-block;font-size:12px;padding:1px 7px;margin:0 6px 2px 0;border-radius:10px;background:#eef1f6;color:var(--mute)}.brtag.now{background:#0a2a5c;color:#fff}.brtag.up{background:#e8f3ed;color:var(--add)}.bract{display:flex;flex-wrap:wrap;gap:4px;justify-content:flex-end;flex:none;max-width:64%}.bract .lnk{height:30px;padding:0 9px;font-size:13px;background:none;border:1px solid var(--line);border-radius:7px;color:var(--ink)}.bract .lnk:hover{background:var(--sel)}.bract .lnk.strong{border-color:#0a2a5c;color:#0a2a5c;font-weight:600}.bract .lnk.del{color:var(--del)}.brh{margin:14px 4px 4px;font-size:13px;color:var(--mute);font-weight:600}#brnew{--i:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='2' stroke-linecap='round'%3E%3Cpath d='M12 5v14M5 12h14'/%3E%3C/svg%3E")}@media(max-width:620px){.brrow{flex-wrap:wrap}.bract{max-width:none;justify-content:flex-start}}
.ops .brgrp{display:inline-flex;align-items:center;gap:2px;margin:0 6px;padding:2px;border:1px solid rgba(255,255,255,.55);border-radius:9px}.ops .brgrp select{margin:0;border-color:transparent}.ops .brgrp #brbtn{height:30px}#prbtn{--i:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round'%3E%3Ccircle cx='6' cy='5' r='2.2'/%3E%3Ccircle cx='6' cy='19' r='2.2'/%3E%3Ccircle cx='18' cy='19' r='2.2'/%3E%3Cpath d='M6 7.2v9.6M18 16.8V9a3 3 0 0 0-3-3h-4M13 3.5L10.5 6L13 8.5'/%3E%3C/svg%3E")}
@media(min-width:761px){.xp.rs.rs.rs .xhead,.xp.rs.rs.rs .xrow{grid-template-columns:var(--cols);width:max-content;min-width:100%}}.xhead button{position:relative}.xhead .rz{position:absolute;top:2px;bottom:2px;right:-6px;width:9px;cursor:col-resize;z-index:2;touch-action:none}.xhead .rz::after{content:"";position:absolute;top:4px;bottom:4px;left:4px;width:1px;background:var(--line)}.xhead .rz:hover::after,.rzing .xhead .rz::after{background:var(--accent);width:2px;left:3px}.rzing,.rzing *{cursor:col-resize!important;user-select:none!important}.xlist{overflow-x:auto}
#pushd{max-width:720px;width:calc(100vw - 32px)}#pushlist{max-height:56vh;overflow:auto;border-top:1px solid var(--line)}.pushrow{display:flex;gap:12px;align-items:flex-start;padding:10px 4px;border-bottom:1px solid var(--line);cursor:pointer}.pushrow input{margin-top:3px;flex:none}.pushf{list-style:none;margin:6px 0 0;padding:0;font-size:12.5px;color:var(--mute);columns:2;column-gap:18px}.pushf li{overflow-wrap:anywhere;break-inside:avoid}.pushf .st-A{color:var(--add)}.pushf .st-D{color:var(--del)}@media(max-width:620px){.pushf{columns:1}}
#tools{flex:1;min-height:0;overflow:auto;padding:14px 20px 24px}
.bar .ic{flex:none}.bar .rt small{white-space:nowrap}
.gtgs{display:flex;gap:6px;align-items:center}.hhead .gtgs{margin-left:auto}
.strip{position:relative;padding-right:160px!important}.strip>.gtgs{position:absolute;right:20px;top:8px}
.gtg{display:inline-flex;align-items:center;gap:7px;white-space:normal;text-align:left;max-width:118px;font-size:12px;line-height:1.15;background:var(--panel);color:var(--ink);border:1px solid var(--line);border-radius:6px;height:38px;padding:0 9px}
.gtg::before{content:"";flex:none;width:14px;height:14px;border-radius:3px;border:1.5px solid var(--mute);box-sizing:border-box}
.gtg[aria-pressed=true]::before{background:#0a2a5c;border-color:#0a2a5c;content:"✓";color:#fff;font-size:11px;font-weight:800;display:grid;place-items:center;line-height:1}
.gtg:hover{background:var(--sel)}@media(max-width:1200px){.gtg{font-size:0;gap:0;padding:0 11px}}
.pgbtn{background:none;border:1px solid var(--line);border-radius:999px;padding:2px 12px;font-size:12px;color:var(--ink)}.line .pgbtn{font-size:14px;padding:5px 14px;white-space:nowrap}.pgbtn::before{content:"?";display:inline-grid;place-items:center;width:16px;height:16px;margin-right:6px;border-radius:50%;background:#0a2a5c;color:#fff;font-weight:700;font-size:11px}
dialog{position:fixed}dialog>.pgq{position:absolute;top:12px;right:12px;width:26px;height:26px;padding:0;border-radius:50%;display:grid;place-items:center;font-weight:700;background:#0a2a5c;color:#fff;border:0;z-index:2}
dialog>.pgq:hover{background:#163f80}body.nopg .pgq,body.nopg #pgbtn{display:none}dialog>.pgq+*:not(form){padding-right:34px;box-sizing:border-box}dialog>.pgq+form>h3:first-child{padding-right:34px}
.pgd{width:min(640px,94vw)}.pgd::backdrop{background:rgba(12,21,43,.12)}.pgd.moved{position:fixed;inset:auto}
.pgdrag{display:flex;align-items:center;gap:8px;margin:-8px -8px 6px;padding:8px 40px 8px 8px;border-radius:6px;cursor:grab;user-select:none;touch-action:none}.pgdrag:hover{background:var(--sel)}.pgd.dragging .pgdrag{cursor:grabbing}
.pgdrag h3{margin:0!important;padding-right:0!important}.pggrip{color:var(--mute);font-size:16px;line-height:1}.pgb{max-height:60vh;overflow:auto;line-height:1.55}.pgb table{border-collapse:collapse;width:100%}.pgb th,.pgb td{border-top:1px solid var(--line);padding:7px 8px;text-align:left;vertical-align:top}.pgb th{width:34%;font-weight:600}
.pgd .end{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:14px}
.gopt{display:flex;align-items:center;gap:8px;cursor:pointer}
.tintro{margin:0 0 12px;color:var(--mute)}.tgrid[hidden]{display:none}
.tsub{display:flex;gap:4px;margin:0 0 10px;border-bottom:1px solid var(--line)}.tsub button{background:none;border:0;border-bottom:3px solid transparent;border-radius:0;padding:8px 14px;font-weight:600;color:var(--mute)}
.tsub button[aria-selected=true]{color:var(--ink);border-bottom-color:#0a2a5c}.tsub button:hover{color:var(--ink);background:var(--sel)}
.tgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,430px),1fr));gap:16px;align-items:start}.tcard{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:16px 18px 14px;min-width:0}.tcard h3{margin:0 0 4px;font-size:16px}.tcard h4{margin:14px 0 4px;font-size:13px;font-weight:600;color:var(--mute)}.tdesc{margin:0 0 12px;color:var(--mute);font-size:13.5px;line-height:1.45}.tnote{margin:6px 0;font-size:13.5px;line-height:1.45}.tnone{margin:6px 0;color:var(--mute);font-size:13.5px}.tcard .tin,.rorow .tin{width:100%;box-sizing:border-box;font:inherit;padding:7px 9px;border:1px solid var(--line);border-radius:5px;margin:4px 0;resize:vertical}.tcard select{max-width:100%;margin:4px 0}.tcard label{display:block;font-size:13.5px;margin:6px 0}.tcard label select{display:block;width:100%}.tchk[hidden]{display:none!important}.tchk{display:flex!important;align-items:center;gap:6px;font-size:13.5px}.tbtns{display:flex;flex-wrap:wrap;gap:8px;margin:8px 0 2px}.tpair{display:grid;grid-template-columns:1fr 1fr;gap:10px}@media(max-width:560px){.tpair{grid-template-columns:1fr}}.tlist{max-height:260px;overflow:auto;border-top:1px solid var(--line)}.trow{display:flex;align-items:center;gap:8px;padding:8px 2px;border-bottom:1px solid var(--line)}.ttxt{flex:1;min-width:0;overflow-wrap:anywhere}.ttxt b{display:block;font-weight:500;font-size:14px}.ttxt small{display:block;color:var(--mute);font-size:12.5px;margin-top:1px}.trow button{flex:none;height:30px;padding:0 10px}#bisbar{display:flex;flex-wrap:wrap;align-items:center;gap:10px 16px;margin:10px 20px 0;padding:12px 16px;border-radius:8px;background:#0a2a5c;color:#fff}#bisbar[hidden]{display:none}#bisbar p{margin:0;flex:1;min-width:260px;line-height:1.45}#bisbar div{display:flex;flex-wrap:wrap;gap:8px}#bisbar button{background:#fff;color:#0a2a5c;border-color:#fff}#bisbar #bisskip,#bisbar #bisstop{background:transparent;color:#fff;border-color:#9fb2d6}#tvd,#rod{max-width:980px;width:calc(100vw - 32px)}#tvb{max-height:64vh;overflow:auto;border:1px solid var(--line);border-radius:6px}.tdiff{margin:0;font:12.5px/1.5 ui-monospace,Consolas,monospace}.tdiff span{display:block;padding:0 12px;white-space:pre;min-height:1.5em}.tdiff .add{background:var(--addbg);color:var(--add)}.tdiff .del{background:var(--delbg);color:var(--del)}.tdiff .hunk{color:var(--mute)}.tblame{font-size:12.5px}.tbl{display:grid;grid-template-columns:44px 190px minmax(0,1fr);border-top:1px solid transparent}.tbl.first{border-top-color:var(--line)}.tbl .n{color:var(--mute);text-align:right;padding-right:10px}.tbl .who{color:var(--mute);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;padding-right:10px}.tbl code{white-space:pre;font:12.5px/1.5 ui-monospace,Consolas,monospace}#rolist{max-height:58vh;overflow:auto;border-top:1px solid var(--line)}.rorow{padding:10px 2px;border-bottom:1px solid var(--line)}.rorow small{display:block;color:var(--mute);font-size:12.5px}.rorow.joined{padding-left:22px;opacity:.75}.htag{display:inline-block;margin-left:8px;padding:1px 7px;border-radius:9px;background:#e3ebf8;color:#0a2a5c;font-size:12px;font-weight:600;vertical-align:1px}
.tfiles{max-height:200px;overflow:auto;border:1px solid var(--line);border-radius:5px;margin:4px 0}.tfile{display:flex!important;align-items:center;gap:8px;margin:0!important;padding:6px 9px;border-bottom:1px solid var(--line);cursor:pointer}.tfile:last-child{border-bottom:0}.tfp{flex:1;min-width:0;overflow-wrap:anywhere}.tfall{display:flex;gap:14px;margin:2px 0}.tfall .lnk{background:none;border:0;padding:0;height:auto;color:var(--accent);text-decoration:underline;cursor:pointer;font-size:13px}
.hundo{margin-left:auto}#hsearch{margin:12px 20px 0}#hsearch[hidden]{display:none}#hsearch input{width:100%;box-sizing:border-box;font:inherit;padding:8px 11px;border:1px solid var(--line);border-radius:6px;background:var(--panel);color:inherit}#pushwarn{margin:10px 0;padding:12px 14px;border-radius:8px;background:var(--delbg);border:1px solid var(--del);color:inherit}#pushwarn[hidden]{display:none}#pushwarn>b{color:var(--del);display:block}#pushwarn p{margin:6px 0;font-size:13.5px}.pwl{max-height:180px;overflow:auto;margin:6px 0}.pwl .trow{border-bottom:1px solid rgba(0,0,0,.08)}.cfbar{display:flex;align-items:center;gap:12px;justify-content:space-between;padding:10px 12px;margin:0 0 8px;border-radius:6px;background:var(--delbg);font:14px/1.4 Inter,system-ui,sans-serif;white-space:normal}#cfd{max-width:1100px;width:calc(100vw - 32px)}#cfb{display:grid;grid-template-columns:1fr 1fr;gap:12px}#cfb h4{margin:0 0 6px}.cfcol pre{margin:0;max-height:52vh;overflow:auto;border:1px solid var(--line);border-radius:6px;padding:8px 10px;font:12.5px/1.5 ui-monospace,Consolas,monospace;white-space:pre}.cfend{flex-wrap:wrap}@media(max-width:700px){#cfb{grid-template-columns:1fr}}.rotop{display:flex;gap:6px;align-items:center}.rotop .tin{flex:1}.rotop button{flex:none;width:34px;height:32px;padding:0}.ropts{display:flex;flex-wrap:wrap;gap:4px 18px}.rorow.dropped{opacity:.55}.rorow.dropped .tin{text-decoration:line-through}.tparts{max-height:340px;overflow:auto}.tpart{display:block!important;border:1px solid var(--line);border-radius:6px;margin:8px 0!important;overflow:hidden}.tph{display:flex;align-items:center;gap:6px;padding:6px 10px;background:var(--sel);font-weight:600}.tpart .tdiff{max-height:200px;overflow:auto}
.msgh{display:flex;justify-content:space-between;align-items:center;gap:10px}.msgt{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.sugst{display:inline-flex;align-items:center;gap:6px;font-size:13px;font-weight:600;padding:2px 10px;border-radius:999px}.sugst[hidden]{display:none}
.sugst.busy{background:var(--warnbg);color:var(--warn)}.sugst.busy::before{content:"";width:11px;height:11px;border-radius:50%;border:2px solid currentColor;border-top-color:transparent;animation:bsp .8s linear infinite}
.sugst.ok{background:var(--addbg);color:var(--add)}.sugst.ok::before{content:"✓";font-weight:800}.sug[hidden]{display:none!important}#message::placeholder{color:#8a96a8;opacity:1}.sug{height:auto!important;padding:3px 10px!important;font-size:13px!important;font-weight:500}
.tpick{display:flex;gap:12px;align-items:center;margin:4px 0}.tpick button{flex:none}.tchosen{flex:1;min-width:0;overflow-wrap:anywhere;font-weight:600}.tchosen.none{font-weight:400;color:var(--mute)}#pfd{max-width:1000px;width:calc(100vw - 32px)}#pfx{height:min(60vh,520px);display:flex;flex-direction:column}#pfx .xp{flex:1;min-height:0}
.tlines{max-height:240px;overflow:auto;font:12.5px/1.5 ui-monospace,Consolas,monospace}.tln{display:flex!important;align-items:center;gap:6px;margin:0!important;padding:0 8px;font-size:12.5px!important}.tln input{margin:0;flex:none}.tln .tsp{width:13px;flex:none}.tln code{white-space:pre;font:inherit}.tln.add{background:var(--addbg);color:var(--add)}.tln.del{background:var(--delbg);color:var(--del)}.tln.ctx{color:var(--mute)}label.tln{cursor:pointer}
</style></head><body>
<main>
<header id="head" hidden><div class="bar"><div class="title"><svg class="brand" preserveAspectRatio="xMinYMid slice" viewBox="3 1 195 62" role="img" aria-label="Sloop"><path d="M6.4 37.3a2.5 2.5 0 0 1 2.5-2.5h12.6l3.8 4H48L58 39.2L54 55H8.5z" fill="#e3a21a"/><g transform="translate(0 -.500) scale(.83)"><path d="M20.5 9.5C28 3.5 38 2.8 46 6.5L57.5 18C63.5 27.5 61.5 35.5 52.5 41.2C43 33.2 31 34 20.5 42.3C29 31.5 29 20.5 20.5 9.5z" fill="#fff"/><path d="M20.5 9.5C29 20.5 29 31.5 20.5 42.3C23.2 40.2 26 38.6 28.9 37.5C34.5 27 33 15 26.3 5.9C24.3 6.8 22.3 8 20.5 9.5z" fill="#dbe3f1"/><path d="M46 6.5C44.5 13 48.5 18.8 57.5 18z" fill="#b7c4dc"/><path d="M34.8 17.6C38 15.7 41.5 14.9 46.5 15.5" fill="none" stroke="#0a2a5c" stroke-width="2.7" stroke-linecap="round"/><path d="M35.3 24.8C42 21.5 49 21.4 55 24" fill="none" stroke="#0a2a5c" stroke-width="2.7" stroke-linecap="round"/><path d="M34.8 32C41.5 28.5 48.5 28.4 54.5 31" fill="none" stroke="#0a2a5c" stroke-width="2.7" stroke-linecap="round"/></g><path d="M35 2.7V50" fill="none" stroke="#b0701f" stroke-width="2.2" stroke-linecap="round"/><path d="M6 42.6C22 44.1 41 43.5 58.3 38.9a1.6 1.6 0 0 1 2 1.5C60.6 47.5 58.5 53.5 53 57.8Q49.72 60.699999999999996 46.44 57.8T39.89 57.8T33.33 57.8T26.77 57.8T20.21 57.8T13.66 57.8T7.1 57.8L4.4 44.5a1.6 1.6 0 0 1 1.6-1.9z" fill="#ffcb3d"/><path class="wm" fill="currentColor" d="M87.7 42.1Q89.8 42.8 91.6 42.8Q93.4 42.8 94.6 41.6Q95.7 40.4 95.7 38.8Q95.7 37.1 95 35.9Q94.2 34.6 93 33.8Q91.8 33 90.4 32.2Q88.9 31.4 87.5 30.5Q86 29.6 84.8 28.6Q83.6 27.6 82.9 26Q82.1 24.3 82.1 22.4Q82.1 18.7 85 16.3Q87.9 13.9 92.2 13.9Q94.4 13.9 97.1 14.6Q99.8 15.3 101.6 16.2L101 22.6Q99.9 22.9 99.3 22.9Q98.7 22.9 97.7 22.7Q97.1 19.3 95.8 17.8Q94.6 16.3 92.6 16.3Q90.5 16.3 89.4 17.4Q88.2 18.4 88.2 19.9Q88.2 21.4 89.3 22.6Q90.3 23.7 91.9 24.6Q93.4 25.5 95.2 26.7Q97.1 27.9 98.6 29.2Q100.2 30.4 101.2 32.3Q102.3 34.3 102.3 36.6Q102.3 40.6 99.3 43Q96.3 45.3 91.2 45.3Q89 45.3 86 44.6Q83.1 43.8 82.1 43V36Q83.9 35.3 86.3 35.2Q86.5 39.2 87.7 42.1ZM107.1 19.3Q107.1 17.6 106.5 17Q105.9 16.4 104.3 16.3L104.4 14.5Q105 14.4 106.9 14.1Q111.3 13.4 112.8 12.9L113.6 13.4V42Q114.7 42.8 116.5 43.2L116.4 45H104.5L104.7 43.1Q106.2 42.8 107.1 42ZM130.3 24.9Q128 24.9 127 27Q126 29.1 126 33.8Q126 38.6 127 40.7Q128 42.7 130.3 42.7Q132.6 42.7 133.6 40.7Q134.6 38.6 134.6 33.8Q134.6 29.1 133.6 27Q132.6 24.9 130.3 24.9ZM122 42.4Q119.2 39.4 119.2 33.8Q119.2 28.2 122 25.3Q124.8 22.4 130.3 22.4Q135.8 22.4 138.5 25.3Q141.3 28.2 141.3 33.8Q141.3 39.4 138.5 42.4Q135.8 45.3 130.3 45.3Q124.8 45.3 122 42.4ZM156.1 24.9Q153.8 24.9 152.8 27Q151.8 29.1 151.8 33.8Q151.8 38.6 152.8 40.7Q153.8 42.7 156.1 42.7Q158.4 42.7 159.4 40.7Q160.4 38.6 160.4 33.8Q160.4 29.1 159.4 27Q158.4 24.9 156.1 24.9ZM147.9 42.4Q145.1 39.4 145.1 33.8Q145.1 28.2 147.9 25.3Q150.7 22.4 156.1 22.4Q161.6 22.4 164.4 25.3Q167.2 28.2 167.2 33.8Q167.2 39.4 164.4 42.4Q161.6 45.3 156.1 45.3Q150.7 45.3 147.9 42.4ZM179.2 25.9Q181.1 22.4 185.5 22.4Q189.8 22.4 192 25.1Q194.2 27.9 194.2 33.5Q194.2 39.2 191.6 42.2Q188.9 45.3 184 45.3Q181.6 45.3 179.4 44.2V51.7Q180.8 52.5 182.9 52.9L182.7 54.7H170.4L170.6 52.8Q172.1 52.5 173 51.7V28.7Q173 27.1 172.3 26.4Q171.7 25.8 170.1 25.7L170.2 23.9Q176.8 22.7 177.9 22.4L178.7 22.8ZM183.7 25.1Q181.7 25.1 180.6 27.1Q179.4 29 179.4 32.7V42Q180.6 42.9 182.5 42.9Q187.5 42.9 187.5 33.2Q187.5 25.1 183.7 25.1Z"/></svg><span class="ver" title="Version">__VERSION__</span><h2 id="name"></h2><select id="rsel" hidden></select><button id="rbtn" aria-haspopup="dialog" title="Changer de dépôt"><span id="rico"></span><span class="rt"><small>Dépôt ouvert</small><b id="rname"></b></span><span class="rc">Changer</span></button></div>
<button class="i" id="sync">Synchroniser avec GitHub</button><div class="right"><button class="i" id="ghlink">Lien GitHub</button><button class="i ic" id="theme" type="button" title="Thème" aria-label="Thème">Thème</button><button class="i ic" id="settings" title="Réglages" aria-label="Réglages">Réglages</button><button class="i ic" id="help" title="Aide" aria-label="Aide">Aide</button><select class="lang" aria-label="Langue / Language / Idioma" title="Langue / Language / Idioma"><option value='fr'>Français</option><option value="en">English</option><option value="es">Español</option></select></div></div></header>
<div id="updbar" role="status" hidden><span id="updt"></span><button id="updgo" class="main" type="button">Voir la nouvelle version</button><button id="updlater" type="button" data-fix="1" title="Cacher ce message jusqu'au prochain lancement de Sloop.">Plus tard</button><button id="updskip" type="button">Ne plus me prévenir pour cette version</button></div><div id="dropz" hidden><div><b>Déposez ici pour ajouter au projet</b><span id="dropt"></span></div></div>
<div id="home" hidden><div class="hello"><svg viewBox="0 0 198 64" role="img" aria-label="Sloop"><rect width="64" height="64" rx="14" fill="#0a2a5c"/><path d="M6.4 37.3a2.5 2.5 0 0 1 2.5-2.5h12.6l3.8 4H48L58 39.2L54 55H8.5z" fill="#e3a21a"/><g transform="translate(0 -.500) scale(.83)"><path d="M20.5 9.5C28 3.5 38 2.8 46 6.5L57.5 18C63.5 27.5 61.5 35.5 52.5 41.2C43 33.2 31 34 20.5 42.3C29 31.5 29 20.5 20.5 9.5z" fill="#fff"/><path d="M20.5 9.5C29 20.5 29 31.5 20.5 42.3C23.2 40.2 26 38.6 28.9 37.5C34.5 27 33 15 26.3 5.9C24.3 6.8 22.3 8 20.5 9.5z" fill="#dbe3f1"/><path d="M46 6.5C44.5 13 48.5 18.8 57.5 18z" fill="#b7c4dc"/><path d="M34.8 17.6C38 15.7 41.5 14.9 46.5 15.5" fill="none" stroke="#0a2a5c" stroke-width="2.7" stroke-linecap="round"/><path d="M35.3 24.8C42 21.5 49 21.4 55 24" fill="none" stroke="#0a2a5c" stroke-width="2.7" stroke-linecap="round"/><path d="M34.8 32C41.5 28.5 48.5 28.4 54.5 31" fill="none" stroke="#0a2a5c" stroke-width="2.7" stroke-linecap="round"/></g><path d="M35 2.7V50" fill="none" stroke="#b0701f" stroke-width="2.2" stroke-linecap="round"/><path d="M6 42.6C22 44.1 41 43.5 58.3 38.9a1.6 1.6 0 0 1 2 1.5C60.6 47.5 58.5 53.5 53 57.8Q49.72 60.699999999999996 46.44 57.8T39.89 57.8T33.33 57.8T26.77 57.8T20.21 57.8T13.66 57.8T7.1 57.8L4.4 44.5a1.6 1.6 0 0 1 1.6-1.9z" fill="#ffcb3d"/><path class="wm" fill="currentColor" d="M87.7 42.1Q89.8 42.8 91.6 42.8Q93.4 42.8 94.6 41.6Q95.7 40.4 95.7 38.8Q95.7 37.1 95 35.9Q94.2 34.6 93 33.8Q91.8 33 90.4 32.2Q88.9 31.4 87.5 30.5Q86 29.6 84.8 28.6Q83.6 27.6 82.9 26Q82.1 24.3 82.1 22.4Q82.1 18.7 85 16.3Q87.9 13.9 92.2 13.9Q94.4 13.9 97.1 14.6Q99.8 15.3 101.6 16.2L101 22.6Q99.9 22.9 99.3 22.9Q98.7 22.9 97.7 22.7Q97.1 19.3 95.8 17.8Q94.6 16.3 92.6 16.3Q90.5 16.3 89.4 17.4Q88.2 18.4 88.2 19.9Q88.2 21.4 89.3 22.6Q90.3 23.7 91.9 24.6Q93.4 25.5 95.2 26.7Q97.1 27.9 98.6 29.2Q100.2 30.4 101.2 32.3Q102.3 34.3 102.3 36.6Q102.3 40.6 99.3 43Q96.3 45.3 91.2 45.3Q89 45.3 86 44.6Q83.1 43.8 82.1 43V36Q83.9 35.3 86.3 35.2Q86.5 39.2 87.7 42.1ZM107.1 19.3Q107.1 17.6 106.5 17Q105.9 16.4 104.3 16.3L104.4 14.5Q105 14.4 106.9 14.1Q111.3 13.4 112.8 12.9L113.6 13.4V42Q114.7 42.8 116.5 43.2L116.4 45H104.5L104.7 43.1Q106.2 42.8 107.1 42ZM130.3 24.9Q128 24.9 127 27Q126 29.1 126 33.8Q126 38.6 127 40.7Q128 42.7 130.3 42.7Q132.6 42.7 133.6 40.7Q134.6 38.6 134.6 33.8Q134.6 29.1 133.6 27Q132.6 24.9 130.3 24.9ZM122 42.4Q119.2 39.4 119.2 33.8Q119.2 28.2 122 25.3Q124.8 22.4 130.3 22.4Q135.8 22.4 138.5 25.3Q141.3 28.2 141.3 33.8Q141.3 39.4 138.5 42.4Q135.8 45.3 130.3 45.3Q124.8 45.3 122 42.4ZM156.1 24.9Q153.8 24.9 152.8 27Q151.8 29.1 151.8 33.8Q151.8 38.6 152.8 40.7Q153.8 42.7 156.1 42.7Q158.4 42.7 159.4 40.7Q160.4 38.6 160.4 33.8Q160.4 29.1 159.4 27Q158.4 24.9 156.1 24.9ZM147.9 42.4Q145.1 39.4 145.1 33.8Q145.1 28.2 147.9 25.3Q150.7 22.4 156.1 22.4Q161.6 22.4 164.4 25.3Q167.2 28.2 167.2 33.8Q167.2 39.4 164.4 42.4Q161.6 45.3 156.1 45.3Q150.7 45.3 147.9 42.4ZM179.2 25.9Q181.1 22.4 185.5 22.4Q189.8 22.4 192 25.1Q194.2 27.9 194.2 33.5Q194.2 39.2 191.6 42.2Q188.9 45.3 184 45.3Q181.6 45.3 179.4 44.2V51.7Q180.8 52.5 182.9 52.9L182.7 54.7H170.4L170.6 52.8Q172.1 52.5 173 51.7V28.7Q173 27.1 172.3 26.4Q171.7 25.8 170.1 25.7L170.2 23.9Q176.8 22.7 177.9 22.4L178.7 22.8ZM183.7 25.1Q181.7 25.1 180.6 27.1Q179.4 29 179.4 32.7V42Q180.6 42.9 182.5 42.9Q187.5 42.9 187.5 33.2Q187.5 25.1 183.7 25.1Z"/></svg><p>Vos fichiers ont le vent en poupe.</p></div><div class="hhead"><h1>Mes dépôts Git</h1><button id="hrefresh">Actualiser</button><button id="hsync">Synchroniser avec GitHub</button><button class="main" id="addrepo">+ Ajouter un dépôt</button><select class="lang" aria-label="Langue / Language / Idioma" title="Langue / Language / Idioma"><option value='fr'>Français</option><option value="en">English</option><option value="es">Español</option></select></div>
<input id="hfind" type="search" placeholder="Chercher un dépôt" aria-label="Chercher un dépôt" hidden><div id="hlist"></div></div>
<div id="tabs" hidden><div class="strip"><button id="t3" aria-pressed="true">Fichiers du projet</button><button id="t1" aria-pressed="false">Changements</button><button id="t2" aria-pressed="false">Historique</button><button id="t4" aria-pressed="false">Outils</button>
<div class="ops"><button class="ghl" id="ghview" type="button" disabled>GitHub</button><span class="brgrp"><button class="i" id="brbtn" type="button">Branches</button><select id="branch" aria-label="Branche" title="Branche"></select></span><button class="i" id="prbtn" type="button" hidden>Demandes de fusion</button><button class="i" id="pull">Récupérer</button><button class="i" id="push">Envoyer</button><button class="i" id="check">Vérifier le serveur</button><button class="i" id="refresh">Actualiser</button></div></div>
<div class="vsnote" id="vsnote" role="status" hidden></div><div class="line"><div class="path" id="path"></div><button id="abort" hidden>Annuler la fusion en cours</button><button class="i" id="save">Enregistrer sur mon ordinateur</button><button class="i" id="lost">Récupérer des fichiers disparus</button><button class="i" id="pick">Ajouter des fichiers ou des dossiers</button></div></div>
<div id="busy" role="status" aria-live="polite" hidden><span class="bspin" aria-hidden="true"></span><span id="busyt"></span><span id="busys"></span><button id="bstop" type="button" data-fix="1" title="Arrêter l'envoi, la récupération ou la copie en cours. Rien n'est abîmé." hidden>Arrêter</button></div><div id="msg" role="status" hidden><span></span><button id="msgundo" class="msgb" type="button" hidden>↶ Annuler</button><button id="msgredo" class="msgb" type="button" hidden>↷ Refaire</button><button aria-label="Fermer le message">✕</button></div>
<div id="bisbar" hidden><p id="bist"></p><div><button id="bisgood" class="main">Ça marche</button><button id="bisbad" class="main">Ça ne marche pas</button><button id="bisskip">Je ne peux pas tester</button><button id="bisstop">Arrêter la recherche</button></div></div>
<div class="work" id="work" hidden><div class="box"><div class="all"><span id="count"></span><button id="all">Tout cocher</button><button class="del" id="del">Supprimer</button></div><div id="files"></div><div id="hidden" hidden><span></span> <button>Remettre</button></div></div>
<div class="box"><pre id="diff"></pre></div></div>
<div class="commit" id="commit" hidden><label><span class="msgh"><span class="msgt">Qu'avez-vous changé ?<span id="sugst" class="sugst" role="status" aria-live="polite" hidden></span></span><button id="suggest" class="sug" type="button" hidden>Utiliser ce message</button><button id="coab" class="sug" type="button">Co-auteurs</button></span><textarea id="message" rows="5" placeholder="Ex. : Corrige le formulaire de contact"></textarea><span id="coal" hidden></span></label>
<div><button class="main" id="cpush">Enregistrer et envoyer</button><button id="conly">Enregistrer seulement</button></div></div>
<div id="project" hidden></div>
<div id="hsearch" hidden><input id="hq" type="search" placeholder="Chercher un message, un auteur ou un nom de fichier" aria-label="Chercher dans l'historique"></div><div class="box" id="history" hidden></div>
<div id="tools" hidden></div>
</main>
<span class="gtgs" id="gtgs"><button class="gtg" id="ptoggle" type="button" aria-pressed="true" title="Affiche ou masque les fenêtres guide de chaque page et les boutons « ? ».">Fenêtres guide</button></span>
<footer id="par"><button id="pgbtn" class="pgbtn" type="button" title="Ouvre la fenêtre guide qui explique les fonctions de cette page.">Guide de cette page</button><span style="flex:1"></span><svg viewBox="0 0 64 64" aria-hidden="true"><path d="M11 52V15H20.5L38 37V52H34.5L20.5 34.3V52z" fill="currentColor"/><path d="M36 52V33L56 9.5L46 52z" fill="#ffcb3d"/><path d="M36 52V33L56 9.5L40.5 52z" fill="#e3a21a"/></svg><span>Sloop __VERSION__ © 2026 Nordily</span></footer>
<dialog id="dlg"><form id="form"><h3></h3><div id="fields"></div><div class="end"><button type="button" id="cancel">Annuler</button><button class="main" id="ok"></button></div></form></dialog>
<dialog id="pfd" aria-labelledby="pfh"><h3 id="pfh">Choisir un fichier</h3><div id="pfx"></div><div class="end"><button id="pfno" type="button">Annuler</button><button class="main" id="pfok" type="button" disabled>Choisir</button></div></dialog>
<dialog id="ex"><h3>Choisir des fichiers ou des dossiers</h3><div id="exh"></div>
<div class="end"><button id="exno">Annuler</button><button class="main" id="exok">Ajouter</button></div></dialog>
<dialog id="ld"><h3>Récupérer des fichiers disparus</h3><p id="lp"></p><div class="box" id="ll"></div>
<div class="end"><button id="lall">Tout cocher</button><span style="flex:1"></span><button id="lno">Annuler</button><button class="main" id="lok">Récupérer ces fichiers</button></div></dialog>
<dialog id="cd"><h3></h3><p id="cp"></p><div id="cu" hidden><p></p><button>Tout mettre sur cette branche</button></div><div class="box" id="cl"></div>
<div class="end"><a id="cw" target="_blank" rel="noopener noreferrer">Voir sur GitHub</a><span style="flex:1"></span><button id="call">Tout cocher</button><button id="cx">Fermer</button><button class="main" id="cok">Envoyer</button></div></dialog>
<dialog id="view"><h3></h3><pre></pre><div class="end"><button id="vedit" type="button">Ouvrir dans mon éditeur</button><button id="vreveal" type="button">Afficher dans l'Explorateur</button><span style="flex:1"></span><button id="vno">Fermer</button></div></dialog>
<dialog id="cad" aria-labelledby="cah"><h3 id="cah">Co-auteurs de cet enregistrement</h3><p class="brcur">Cochez les personnes qui ont travaillé avec vous. GitHub les montrera à côté de vous dans l'historique.</p><div id="cal"></div><div class="caadd"><input id="canew" type="text" placeholder="Marie Tremblay <marie@exemple.com>" aria-label="Autre personne : nom et courriel"><button id="caadd" type="button" data-fix="1" title="Ajouter cette personne aux co-auteurs.">Ajouter</button></div><div class="end"><button id="caclear" type="button">Aucun co-auteur</button><span style="flex:1"></span><button id="cano" class="main" type="button" data-fix="1" title="Garder ces co-auteurs pour le prochain enregistrement.">OK</button></div></dialog><dialog id="prd" aria-labelledby="prh"><h3 id="prh">Demandes de fusion sur GitHub</h3><p class="brcur">Les demandes ouvertes pour ce dépôt. Pendant que Sloop est ouvert, il regarde toutes les 5 minutes et vous prévient quand une vérification échoue ou qu'une relecture arrive.</p><div id="prl"></div><div class="end"><button id="prall" type="button">Voir toutes sur GitHub</button><button id="prre" type="button" data-fix="1" title="Relire tout de suite les demandes de fusion sur GitHub.">Actualiser</button><span style="flex:1"></span><button id="prno" type="button">Fermer</button></div></dialog><dialog id="tvd" aria-labelledby="tvh"><h3 id="tvh"></h3><p class="brcur" id="tvs"></p><div id="tvb"></div><div class="end"><button id="tvsplit" type="button">Côte à côte</button><button id="tvws" type="button" aria-pressed="false">Ignorer les espaces</button><button id="tvctx" type="button">Plus de lignes autour</button><button id="tvnorm" type="button">Affichage normal</button><span style="flex:1"></span><button id="tvno">Fermer</button></div></dialog><dialog id="rod" aria-labelledby="roh"><h3 id="roh">Réorganiser les enregistrements</h3><p class="brcur">Du plus ancien au plus récent. Changez les messages, ou cochez « Regrouper avec celui du dessus » pour fondre un enregistrement dans le précédent.</p><div id="rolist"></div><p class="tnote" id="ronote" hidden>Changer l'ordre ou retirer un enregistrement change aussi les fichiers de votre dossier. Sloop garde une copie de l'ancienne version.</p><div class="end"><button id="rono" type="button">Annuler</button><button id="rook" class="main" type="button">Appliquer</button></div></dialog><dialog id="cfd" aria-labelledby="cfh"><h3 id="cfh"></h3><p class="brcur">Le même endroit du fichier a été changé des deux côtés. Choisissez ce que vous gardez.</p><div id="cfb"></div><div class="end cfend"><button id="cfno" type="button">Annuler</button><button id="cfdone" type="button">J'ai corrigé le fichier moi-même</button><button id="cfboth" type="button">Garder les deux</button><button id="cftheirs" class="main" type="button">Garder la version reçue</button><button id="cfmine" class="main" type="button">Garder ma version</button></div></dialog><dialog id="pushd" aria-labelledby="pusht"><h3 id="pusht">Envoyer sur GitHub</h3><p class="brcur" id="pushintro"></p><div id="pushlist"></div><div id="pushwarn" hidden></div><p class="brcur" id="pushsum"></p><div class="end"><button id="pushno" type="button">Annuler</button><button id="pushok" class="main" type="button">Envoyer</button></div></dialog><dialog id="brd" aria-labelledby="brt"><div class="ghd"><h3 id="brt">Branches</h3><button class="i" id="brnew" type="button">Nouvelle branche</button></div><p class="brcur" id="brcur"></p><div id="brlist"></div><div class="end"><button id="brpurge" type="button" class="del" hidden>Supprimer les branches déjà fusionnées</button><span style="flex:1"></span><button id="brno">Fermer</button></div></dialog><dialog id="pgd" class="pgd" aria-labelledby="pgt"><div class="pgdrag" id="pgdrag" title="Glissez ici pour déplacer la fenêtre"><span class="pggrip" aria-hidden="true">⠿</span><h3 id="pgt"></h3></div><div id="pgb" class="pgb"></div><div class="end"><label class="gopt"><input type="checkbox" id="pgauto"><span>Afficher les fenêtres guide</span></label><span style="flex:1"></span><button id="pgall" type="button">Voir tout le guide</button><button class="main" id="pgok" type="button">J'ai compris</button></div></dialog>
<dialog id="helpd" aria-labelledby="gtitle"><div class="ghd"><h3 id="gtitle"></h3><div class="glang" role="group" aria-label="Langue / Language / Idioma"><button data-g='fr' lang='fr'>Français</button><button data-g="en" lang="en">English</button><button data-g="es" lang="es">Español</button></div></div><div class="gwrap"><nav id="gtoc"></nav><div id="gbody" tabindex="0"></div></div><p class="who"><span>Sloop __VERSION__ © 2026 Nordily · nordily.logiciels@gmail.com</span></p><div class="end"><button id="hprefs" type="button" data-fix="1" title="Ouvrir les préférences de Sloop : fenêtres guide, nouvelles versions, nouveautés sur GitHub.">Préférences…</button><span style="flex:1"></span><button id="hno">Fermer</button></div></dialog>
<dialog id="askd" class="askd" aria-labelledby="askm"><p id="askm"></p><input id="aski" type="text" autocomplete="off" hidden><div class="end"><span style="flex:1"></span><button id="askno" type="button">Annuler</button><button class="main" id="askok" type="button">OK</button></div></dialog>
<div id="prefpark" hidden><fieldset id="prefs" class="prefs"><legend>Préférences de Sloop (pour tous vos projets)</legend><label class="gopt"><input type="checkbox" id="gpages"><span>Afficher les fenêtres guide</span></label><label class="gopt"><input type="checkbox" id="gfetch"><span>Regarder sur GitHub toutes les 20 minutes s'il y a du nouveau</span></label><div class="prefrow"><label class="gopt"><input type="checkbox" id="gupd"><span>Prévenir quand une nouvelle version de Sloop existe</span></label><button id="gupdnow" type="button">Vérifier maintenant</button></div><p class="prefnote">Ces cases s'appliquent tout de suite, sans « Enregistrer ».</p></fieldset></div>
<dialog id="rd" aria-labelledby="rh"><h3 id="rh">Choisir un dépôt</h3><input id="rq" type="search" placeholder="Chercher un dépôt" aria-label="Chercher un dépôt" hidden><div id="rl"></div>
<div class="rf"><button id="radd">+ Ajouter un dépôt</button><button id="rno">Fermer</button></div></dialog>
<dialog id="ad"><h3>Ajouter un dépôt</h3>
<button class="opt" data-open="create">Créer un nouveau dépôt<small>Un nouveau projet vide, avec le nom de votre choix.</small></button>
<button class="opt" data-open="add">Depuis mon ordinateur<small>Un dossier déjà présent sur ce PC, suivi par Git ou non.</small></button>
<button class="opt" data-open="clone">Depuis GitHub ou un autre serveur<small>Copie un dépôt en ligne sur ce PC, à partir de son adresse.</small></button>
<div class="end"><button id="adno">Annuler</button></div></dialog>
<dialog id="gd"><h3>Synchroniser avec GitHub</h3>
<p id="gs" role="status" hidden></p>
<div id="g1"><p class="intro">Connectez l'application à votre compte GitHub pour retrouver vos dépôts en ligne et les copier sur cet ordinateur. Une fenêtre de connexion GitHub peut s'ouvrir. L'application ne conserve ni votre mot de passe ni votre connexion.</p></div>
<div id="g2" hidden><p class="intro" id="gi"></p><div class="row" id="gt"><input id="gq" type="search" placeholder="Chercher un dépôt" aria-label="Chercher un dépôt"><button id="gall">Tout cocher</button></div>
<div class="box" id="gl"></div><label id="gpl">Copier dans<input id="gp" autocomplete="off"></label>
<div id="gid"><p class="intro">Votre nom et votre courriel accompagnent chaque enregistrement. Ils serviront à tous vos dépôts.</p><label>Votre nom<input id="gn" autocomplete="off"></label><label>Votre courriel<input id="ge" autocomplete="off"></label></div></div>
<p id="gm" role="status"></p><div class="end"><button id="gno">Plus tard</button><button class="main" id="gok">Se connecter à GitHub</button></div></dialog>
<dialog id="kd"><h3>Lien avec GitHub</h3>
<section><h4>Votre compte</h4><p class="st" id="ka" role="status"></p><div class="row"><button class="main" id="kin">Se connecter à GitHub</button><button id="kch">Changer de compte</button><button id="kout">Se déconnecter</button></div></section>
<section><h4>Ce dépôt</h4><p class="st" id="kr"></p><label>Dépôt sur GitHub<input id="ku" list="kl" autocomplete="off" spellcheck="false" placeholder="compte/nom, ou adresse complète"></label><datalist id="kl"></datalist>
<div class="row"><button class="main" id="ksave">Enregistrer le lien</button><button id="ktest">Tester le lien</button><button id="knew">Créer sur GitHub</button><button id="kun">Délier</button></div></section>
<p id="km" role="status" hidden></p><div class="end"><button id="kno">Fermer</button></div></dialog>
<dialog id="choice"><h3></h3><p></p><div></div><div class="end"><button id="cno">Annuler</button></div></dialog>
<script>
const TOKEN="__TOKEN__",$=i=>document.getElementById(i);
let S=null,repo=null,sel=new Set(),known=new Set(),cur=null,tab=3,busy=0,T=[];
let U=new Set(),O={},F={},CP={},ROOT="",SEP="/",COLS={},COLSREPO="";
const TAGS={nouveau:"Nouveau",modifie:"Modifié",supprime:"Supprimé",renomme:"Renommé",conflit:"Conflit"};
const base=p=>p.split(/[\\/]/).filter(Boolean).pop()||p;
function el(t,c,x){const e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e}
const BLAB={undoaction:"Annulation de la dernière action…",redoaction:"Nouvelle exécution de l'action…",push:"Envoi sur GitHub…",commit:"Enregistrement…",commitparts:"Enregistrement…",pull:"Récupération de la dernière version…",fetch:"Actualisation…",check:"Vérification du serveur…",clone:"Copie du dépôt depuis GitHub…",sync:"Synchronisation avec GitHub…",pushcheck:"Vérification avant l'envoi…",tagpush:"Envoi des étiquettes…",brmerge:"Fusion des branches…",search:"Recherche…"};
let BACT="",BT0=0,BTM=0;
function busyTick(){const b=$("busy");if(!busy){b.hidden=true;clearInterval(BTM);BTM=0;return}const t=Math.round((Date.now()-BT0)/1000);if(Date.now()-BT0<600)return;
  b.hidden=false;$("busyt").textContent=BACT||"Travail en cours…";$("busys").textContent=t>=3?t+" s · "+"Ne fermez pas Sloop.":""}
const NETA=new Set(["push","pull","sync","fetchall","ghclone","clone","resend","brget","tagpush","tagsremote","subadd","subupdate","linktest"]);let NETN=0,STOPPED=false,UNDOP=null,REDOP=false;
async function api(a,d={}){if(busy&&BLAB[a])BACT=a==="commit"&&d.push?"Enregistrement et envoi sur GitHub…":BLAB[a];const net=busy&&(NETA.has(a)||(a==="commit"&&d.push)||(a==="fetch"&&!d.quiet));if(net){NETN++;$("bstop").hidden=false}
  let r;try{try{r=await fetch("/api/"+a,{method:"POST",headers:{"Content-Type":"application/json","X-Token":TOKEN},body:JSON.stringify(d)})}
  catch{throw Error("L'application est arrêtée. Relancez Sloop ; vous pouvez fermer cette page.")}}finally{if(net&&!--NETN)$("bstop").hidden=true}
  const j=await r.json();if(j.error)throw Error(j.error);if(j.undo){UNDOP={l:j.undo,t:Date.now()};REDOP=false}return j}
function say(t,k="ok"){$("msg").hidden=!t;$("msg").className=k;$("msg").firstChild.textContent=t||"";const u=$("msgundo"),v=$("msgredo");
  if(t&&k!=="err"&&UNDOP&&Date.now()-UNDOP.t<15000){u.hidden=false;u.title=u.dataset.tb="Annuler "+UNDOP.l+" (Ctrl + Z)";u.dataset.fix="1";UNDOP=null}else u.hidden=true;
  v.hidden=!(t&&REDOP);if(REDOP){v.title=v.dataset.tb="Refaire "+REDOP+" (Maj + Ctrl + Z)";v.dataset.fix="1";REDOP=false}}
$("msg").lastChild.onclick=()=>say("");
function lock(v){busy+=v?1:-1;if(v&&busy===1){BT0=Date.now();BACT="";if(!BTM)BTM=setInterval(busyTick,250)}if(!busy)busyTick();document.body.style.cursor=busy?"progress":"";buttons()}
async function run(f){if(busy)return;lock(true);try{await f()}catch(e){say(e.message,STOPPED?"info":"err")}finally{STOPPED=false;lock(false)}}
async function act(a,d={},ok=""){const r=await api(a,{repo,...d});if(r.state)render(r.state);
  if(r.warning)say(r.warning,"info");else say(ok);return r}
const drafts=new Map();try{for(const[k,v]of JSON.parse(sessionStorage.drafts||"[]"))drafts.set(k,v);sessionStorage.removeItem("drafts")}catch{}
let H=null;
/* Ouvre le dernier dépôt utilisé ; la liste ne s'affiche que s'il n'y a aucun dépôt à ouvrir. */
document.querySelectorAll(".lang").forEach(l=>{l.value="__LANG__";l.onchange=()=>{const v=l.value;if(v==="__LANG__")return;const go=()=>busy?setTimeout(go,80):run(async()=>{await api("lang",{lang:v});if(repo)drafts.set(repo,$("message").value);try{sessionStorage.drafts=JSON.stringify([...drafts])}catch{}location.reload()});go()}});
let GD={pages:true,seen:[]};
function pgOn(){return GD.pages!==false}
function pgSec(){const d=[...document.querySelectorAll("dialog[open]")].filter(x=>x.id!=="helpd"&&x.id!=="pgd").pop();if(d||!$("home").hidden||S)return gsection();return GS("gs-depots")}
function pgOpen(sec,auto){const box=document.createElement("div");box.innerHTML=(GUIDE["__LANG__"]||GUIDE.fr).body;const t=box.querySelector("#gs"+sec);if(!t)return;
  const h=t.querySelector("h4");$("pgt").textContent="Guide : "+(h?h.textContent:"");if(h)h.remove();$("pgb").replaceChildren(...t.childNodes);$("pgb").scrollTop=0;$("pgauto").checked=pgOn();$("pgd").dataset.sec=sec;
  if(!$("pgd").open)$("pgd").showModal();if(!GD.seen.includes("s"+sec)){GD.seen.push("s"+sec);api("guide",{seen:"s"+sec}).catch(()=>{})}}
function pgAuto(){if(!pgOn()||busy||$("helpd").open||$("pgd").open)return;const sec=pgSec();if(!sec||sec===1||GD.seen.includes("s"+sec))return;pgOpen(sec,true)}
function pgSet(on){GD.pages=on;api("guide",{pages:on}).catch(()=>{});pgDraw();if(!on&&$("pgd").open)$("pgd").close();say(on?"Les fenêtres guide sont affichées : un bouton « ? » en haut de chaque fenêtre et « Guide de cette page », juste avant « Enregistrer sur mon ordinateur » (sur l'écran des dépôts : en bas à gauche).":"Les fenêtres guide sont masquées. Pour les revoir : le bouton « Fenêtres guide » à droite de la ligne des onglets, ou la case dans ⚙ Réglages du projet.","ok")}
function pgDraw(){const on=pgOn();document.body.classList.toggle("nopg",!on);if($("gpages"))$("gpages").checked=on;if($("ptoggle"))$("ptoggle").setAttribute("aria-pressed",on)}
/* Ouverture depuis Visual Studio Code : ?vscode=1&ouvrir=<dossier> */
// ?aide=vscode : ouvre l'aide à cette partie ; VS Code peut aussi la demander (bouton ? de ses listes, F1)
const AIDE=(()=>{try{return new URLSearchParams(location.search).get("aide")||""}catch(e){return ""}})();
if(AIDE)setTimeout(()=>{try{hopen(GS("gs-"+AIDE))}catch(e){}},900);
window.addEventListener("message",e=>{if(e.source===window.parent&&e.data&&e.data.sloop==="aide"){try{const k=e.data.section||"vscode";hopen(k==="contexte"?gsection():GS("gs-"+k))}catch(x){}}});
let OUVRIR=(()=>{try{return new URLSearchParams(location.search).get("ouvrir")||""}catch(e){return ""}})();
if(document.documentElement.classList.contains("vscode"))document.addEventListener("click",e=>{const a=e.target.closest&&e.target.closest("a[href]");if(!a||!/^https?:/i.test(a.href)||a.href.startsWith(location.origin))return;e.preventDefault();api("web",{url:a.href}).catch(x=>say(x.message,"err"))},true);
async function ouvrirDemande(p){let r=await api("add",{path:p});
  if(r.needInit){if(!await ask("Ce dossier n'est pas encore suivi par Git :\n"+r.folder+"\n\nCommencer à le suivre ?"))return false;r=await api("add",{path:p,init:true})}
  await open(r.repo,false);history.replaceState({r:r.repo},"");if(r.new)settings(true);return true}
async function start(skip=[]){if(OUVRIR&&!skip.length){const p=OUVRIR;OUVRIR="";try{if(await ouvrirDemande(p))return}catch(e){say(e.message,"err")}}const r=await api("repos");if(r.guide)GD={done:r.guide.done||[],hide:!!r.guide.hide,force:!!r.guide.force,pages:r.guide.pages!==false,seen:r.guide.seen||[]};pgDraw();const l=[...new Set([r.last,...r.repos])].filter(p=>r.repos.includes(p)&&!skip.includes(p));
  for(const p of l){try{await open(p,false,true);history.replaceState({r:p},"");return}catch{}}
  repo=null;render(null);$("home").hidden=false;document.title="Sloop";history.replaceState({},"");await loadHome()}
let homeN=0;
async function loadHome(){const n=++homeN;try{const r=await api("home");if(n!==homeN)return;H=r.repos;if(S)rselDraw();else homeDraw()}catch(e){if(n===homeN&&!S)say(e.message,"err")}}
const plur=(n,a,b)=>n+" "+(n>1?b:a);
function homeDraw(){if(PGL!=="home"){PGL="home";setTimeout(pgAuto,500)}$("hfind").hidden=H.length<7;const q=$("hfind").hidden?"":$("hfind").value.trim().toLowerCase(),l=H.filter(r=>(r.title+" "+r.path+" "+(r.remote||"")).toLowerCase().includes(q)).sort((a,b)=>a.title.localeCompare(b.title,"fr",{numeric:true}));
  if(!l.length){const e=el("div","empty");e.append(el("b","",H.length?"Aucun résultat":"Aucun dépôt pour l'instant"),H.length?"Essayez un autre nom.":"Cliquez sur « + Ajouter un dépôt » pour commencer.");$("hlist").replaceChildren(e);return}
  $("hlist").replaceChildren(...l.map(r=>{const d=el("div","repo"),b=el("button","go"),t=el("span"),i=el("span","info"),x=el("button","rm","Retirer");b.title=r.path;
    t.append(el("b","",r.title),el("small","",r.remote?r.remote.replace(/^\w+:\/\/([^@\/]*@)?/,"").replace(/\.git$/,""):r.ok?"Pas encore relié à un serveur":""),el("small","",r.path));
    const todo=[];if(r.ok){if(r.conflict)todo.push("Conflit à régler");else if(r.changes)todo.push(plur(r.changes,"changement","changements"));if(r.ahead&&r.remote)todo.push(r.ahead+" à envoyer");if(r.behind)todo.push(r.behind+" à récupérer")}
    i.append(el("span","pill"+(r.error||r.conflict?" bad":todo.length?" todo":""),r.error||todo.join(", ")||"Aucun changement"));
    if(r.ok)i.append(el("small","",(r.branch?"Branche "+r.branch:"Aucune branche")+(r.last?", "+DATE.format(r.last*1000):"")));
    b.append(icon({dir:true}),t,i);b.onclick=()=>run(()=>r.error?Promise.reject(Error(r.error+" : "+r.path+"\nS'il a été déplacé, retirez-le de la liste puis ajoutez-le à son nouvel emplacement.")):open(r.path));
    x.setAttribute("aria-label","Retirer "+r.title+" de la liste");x.onclick=()=>run(()=>forget(r.path,r.title));d.append(b,x);return d}))}
$("hfind").oninput=()=>homeDraw();$("hrefresh").onclick=()=>run(()=>start());
$("addrepo").onclick=()=>$("ad").showModal();$("adno").onclick=()=>$("ad").close();
let navT;function nav(){clearTimeout(navT);if(busy){navT=setTimeout(nav,60);return}const r=history.state&&history.state.r;run(async()=>{say("");if(r)await open(r,false);else await start()})}
window.onpopstate=()=>{if(grun){gstop=true}document.querySelectorAll("dialog[open]").forEach(d=>d.close());nav()};
function rselDraw(){const l=(H||[]).map(r=>({p:r.path,t:r.path===repo?S.title:r.title,u:r.path===repo?S.remote:r.remote,e:r.error,n:r.path===repo||!r.ok?"":r.conflict?"conflit":[r.changes?plur(r.changes,"changement","changements"):"",r.ahead&&r.remote?r.ahead+" à envoyer":"",r.behind?r.behind+" à récupérer":""].filter(Boolean).join(", ")}));if(!l.some(r=>r.p===repo))l.push({p:repo,t:S.title,u:S.remote});
  l.sort((a,b)=>a.t.localeCompare(b.t,"fr",{numeric:true}));const twice=t=>l.filter(r=>r.t===t).length>1;
  $("rsel").replaceChildren(...l.map(r=>{const o=new Option(r.t+(twice(r.t)?" ("+r.p+")":"")+(r.e?" (introuvable)":r.n?"  ·  "+r.n:""),"r:"+r.p);o.disabled=!!r.e&&r.p!==repo;return o}),new Option("+ Ajouter un dépôt…","new"));$("rsel").value="r:"+repo;$("rname").textContent=S.title;$("rbtn").setAttribute("aria-label","Changer de dépôt. Dépôt ouvert : "+S.title);if(!$("rico").firstChild)$("rico").append(icon({dir:true}));if($("rd").open)rlist(l)}
let RL=[];
function rlist(l){if(l)RL=l;$("rq").hidden=RL.length<7;const q=$("rq").hidden?"":$("rq").value.trim().toLowerCase(),m=RL.filter(r=>(r.t+" "+r.p+" "+(r.u||"")).toLowerCase().includes(q)),at=document.activeElement&&document.activeElement.dataset.p;
  $("rl").replaceChildren(...(m.length?m.map(r=>{const now=r.p===repo,b=el("button","ri"),t=el("span");b.dataset.p=r.p;b.title=r.p;b.setAttribute("aria-current",now);b.disabled=!!r.e&&!now;
    t.append(el("b","",r.t),el("small","",r.u?r.u.replace(/^\w+:\/\/([^@\/]*@)?/,"").replace(/\.git$/,""):r.p));b.append(icon({dir:true}),t,el("span","st"+(now?" now":r.e?" bad":r.n?" todo":""),now?"Ouvert":r.e||r.n||""));
    b.onclick=()=>{$("rd").close();pick(r.p)};return b}):[el("p","empty","Aucun résultat")]));
  if(at)for(const b of $("rl").children)if(b.dataset.p===at)b.focus()}
const pick=p=>{if(p&&p!==repo)run(async()=>{say("");await open(p)})};
function rplace(){const r=$("rbtn").getBoundingClientRect();$("rd").style.left=Math.max(12,Math.min(r.left,innerWidth-$("rd").offsetWidth-12))+"px";$("rd").style.top=r.bottom+8+"px"}
$("rbtn").onclick=()=>{$("rq").value="";$("rd").showModal();rselDraw();rplace();const c=$("rl").querySelector("[aria-current=true]");if(c)c.focus();loadHome()};
$("rq").oninput=()=>rlist();$("rno").onclick=()=>$("rd").close();$("radd").onclick=()=>{$("rd").close();$("ad").showModal()};
$("rd").onclick=e=>{if(e.target===$("rd")){const r=$("rd").getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)$("rd").close()}};
$("rd").onkeydown=e=>{const d={ArrowDown:1,ArrowUp:-1}[e.key];if(!d)return;const l=[...$("rl").querySelectorAll(".ri:not(:disabled)")];if(!l.length)return;e.preventDefault();const i=l.indexOf(document.activeElement);l[i<0?(d>0?0:l.length-1):(i+d+l.length)%l.length].focus()};
addEventListener("resize",()=>{if($("rd").open)rplace()});
$("rsel").onchange=()=>{const v=$("rsel").value;$("rsel").value="r:"+repo;if(v==="new")$("ad").showModal();else if(v.slice(2)!==repo)run(async()=>{say("");await open(v.slice(2))})};

async function open(p,push=true,quiet=false){const prev=repo;if(p!==repo){if(repo)drafts.set(repo,$("message").value);repo=p;S=null;sel.clear();known.clear();T=[];PX.reset();cur=null;$("message").value=drafts.get(p)||""}
  if(push&&tab!==3)$("t3").onclick();
  try{await act("open")}catch(e){if(quiet)throw e;let ok=false;if(prev&&prev!==p)try{await open(prev,false,true);history.replaceState({r:prev},"");ok=true}catch{}if(!ok)await start([p]);throw e}
  document.title=S.title+" - Sloop";if(push&&!(history.state&&history.state.r===p))history.pushState({r:p},"");loadHome()}
async function forget(p,t){if(!await ask("Retirer « "+t+" » de la liste ?\n\nLe dossier et ses fichiers restent sur votre ordinateur et sur le serveur."))return;await api("forget",{repo:p});if(H)H=H.filter(r=>r.path!==p);if(p===repo||!S){repo=null;S=null;await start([p])}else rselDraw();say("« "+t+" » est retiré de la liste.")}
let PGL="";function render(s){S=s;{const G=$("gtgs"),to=s?$("tabs").querySelector(".strip"):$("home").querySelector(".hhead");if(G&&to&&G.parentNode!==to)to.append(G);const P=$("pgbtn");if(P){if(s){if(P.nextSibling!==$("save"))$("save").before(P)}else if(P.parentNode!==$("par"))$("par").prepend(P)}for(const i of["save","lost","pick"])$(i).hidden=!s||tab!==3}setTimeout(()=>{const k=(s?"t"+tab:"home");if(k!==PGL){PGL=k;setTimeout(pgAuto,500)}},0);const on=!!s;for(const i of["head","tabs"])$(i).hidden=!on;$("home").hidden=true;
  $("work").hidden=!on||tab!==1;$("commit").hidden=!on||tab!==1;$("history").hidden=!on||tab!==2;$("project").hidden=!on||tab!==3;$("tools").hidden=!on||tab!==4;if(!on||tab!==2)$("hsearch").hidden=true;if(!on){$("bisbar").hidden=true;return}bisectDraw();DOLD=new Set(DESC.keys());setTimeout(updSug,0);if(tab===4&&TLR!==s.repo)loadTools();else if(tab===4&&TL){const f=s.files.map(x=>x.path+":"+x.state).join("|");if(f!==TFS){TFS=f;toolsDraw(true)}}
  $("name").textContent=s.title;rselDraw();$("t1").textContent="Changements"+(s.files.length?" ("+s.files.length+")":"");vsDraw(s.unsaved||[]);$("path").textContent=s.remote?s.remote.replace(/\/\/[^@\/]*@/,"//"):"Pas encore d'adresse distante";$("path").title=s.repo;{const m=(s.remote||"").match(/github\.com[:\/]([\w.-]+)\/([\w.-]+?)(?:\.git)?\/?$/);$("ghview").disabled=!m;if(m)$("ghview").dataset.u="https://github.com/"+m[1]+"/"+m[2]+(s.branch?"/tree/"+encodeURIComponent(s.branch):"");const k=m?(m[1]+"/"+m[2]).toLowerCase():"";$("prbtn").hidden=!m;if(s.repo!==COR){COR=s.repo;COA=[];coDraw()}if(k!==PRK){PRK=k;PRD=null;prCount();if(k)setTimeout(()=>prPoll(true),2500)}}
  const o=[...new Set([s.branch,...s.branches].filter(Boolean))].map(b=>new Option(b,"b:"+b));if(!s.branch)o.unshift(new Option("(aucune branche)",""));
  o.push(new Option("+ Nouvelle branche…","new"),new Option("Gérer les branches…","manage"));$("branch").replaceChildren(...o);$("branch").value=s.branch?"b:"+s.branch:"";
  $("push").textContent="Envoyer"+(s.ahead?" ("+s.ahead+")":"");$("pull").textContent="Récupérer"+(s.behind?" ("+s.behind+")":"");
  $("abort").hidden=!s.merging;
  const ps=new Set(s.files.map(f=>f.path));for(const p of[...sel])if(!ps.has(p))sel.delete(p);
  for(const f of s.files)if(!known.has(f.path)&&!f.warn&&f.state!=="supprime")sel.add(f.path);known=ps;
  s.files.forEach(f=>{if(f.state==="conflit")sel.add(f.path)});
  const h=s.hidden.length;$("hidden").hidden=!h;$("hidden").firstChild.textContent=h+(h>1?" fichiers retirés de la liste.":" fichier retiré de la liste.");$("hidden").title=s.hidden.join("\n");
  if(tab===3)loadTracked();
  if(!ps.has(cur))cur=s.files.length?s.files[0].path:null;
  files();diff();
  $("hsearch").hidden=!on||tab!==2||!s.log.length&&!HQ;const HL=HRES||s.log,HG=!HRES&&HL.length?graphOf(HL):null;$("history").replaceChildren(...(HL.length?HL.map((c,i)=>hrow(c,i,!!HRES,HG)):[el("p","empty",HRES?"Aucun enregistrement ne correspond à cette recherche.":"Aucun enregistrement pour l'instant.")]))}
function files(){$("files").replaceChildren(...(S.files.length?S.files.map(f=>{const r=el("div","file"+(f.path===cur?" on":"")),c=el("input");c.type="checkbox";
  c.checked=sel.has(f.path);c.indeterminate=c.checked&&!!lnOff(f.path);c.disabled=f.state==="conflit";c.setAttribute("aria-label","Inclure "+f.path);c.onchange=()=>{c.checked?sel.add(f.path):sel.delete(f.path);const o=LS.get(f.path);if(o&&o.off.size){o.off.clear();if(cur===f.path)lnDraw($("diff"),f.path)}buttons()};
  const b=el("button","",f.old?f.old+" → "+f.path:f.path);if(f.warn)b.append(el("span","alert",f.warn));
  b.onclick=()=>{cur=f.path;files();diff()};b.ondblclick=()=>{if(f.state!=="supprime"&&!f.path.endsWith("/"))openFile(f.path,"edit")};b.title="Cliquez pour voir les changements ; double-cliquez pour ouvrir le fichier.";r.append(c,icon({name:f.path.replace(/\/$/,""),dir:f.path.endsWith("/")}),b,el("span","tag "+f.state,TAGS[f.state]));
  if(f.state!=="conflit"){const u=el("button","act","↺");u.title="Annuler mes changements sur ce fichier";u.setAttribute("aria-label","Annuler mes changements sur "+f.path);u.onclick=e=>{e.stopPropagation();discardFile(f)};r.append(u)}
  if(f.state!=="conflit"){const x=el("button","act","✕");x.title="Retirer de la liste (le fichier reste sur votre ordinateur)";x.setAttribute("aria-label","Retirer "+f.path+" de la liste");
    x.onclick=()=>run(()=>act("hide",{paths:[f.path]},"« "+f.path+" » est retiré de la liste. Le fichier n'est pas effacé."));r.append(x)}return r}):[el("p","empty",S.hidden.length?"Aucun changement affiché, mais des fichiers sont retirés de la liste. Cliquez sur « Remettre » pour les revoir.":"Aucun changement sur cet ordinateur."+(S.remote?" Un doute ? Cliquez sur « Vérifier le serveur ».":""))]));buttons()}
function buttons(){const n=sel.size,t=S?S.files.length:0,b=!!busy;
  $("count").textContent=t?n+" sur "+t+" coché"+(n>1?"s":""):"Aucun changement";$("all").textContent=t&&n===t&&![...LS.keys()].some(p=>sel.has(p)&&lnOff(p))?"Tout décocher":"Tout cocher";$("all").disabled=!t||b;$("del").disabled=!n||b;$("del").textContent="Supprimer"+(n?" ("+n+")":"");
  $("check").disabled=b||!S||!S.remote;const no=b||!S||(!n&&!S.merging);$("cpush").disabled=no||!S.remote;$("cpush").title=S&&!S.remote?"Ajoutez une adresse distante dans Réglages":"";$("conly").disabled=no;
  $("push").disabled=b||!S||(S.remote&&(!S.log.length||(!S.ahead&&S.tracking)));$("pull").disabled=b||!S;{const nr=S&&!S.remote;$("push").classList.toggle("nolink",!!nr);$("pull").classList.toggle("nolink",!!nr)}
  tcount();for(const i of["refresh","settings","abort","branch","pick","lost","rsel","rbtn","addrepo","hrefresh","hsync","sync","ghlink"])$(i).disabled=b;
  for(const i of["brbtn","save"])$(i).disabled=b;if(S&&S.bisect)for(const i of["cpush","conly","push","pull","save","pick","lost","brbtn","branch","sync","rsel","rbtn"])$(i).disabled=true;for(const i of["bisgood","bisbad","bisskip","bisstop"])$(i).disabled=b;$("tools").querySelectorAll("button").forEach(x=>{if(b)x.dataset.wb=x.disabled?"1":"",x.disabled=true;else if(x.dataset.wb!=null){x.disabled=x.dataset.wb==="1";delete x.dataset.wb}})}
function lnums(lines){let o=0,n=0;return lines.map(l=>{const m=/^@@ -(\d+)(?:,\d+)? \+(\d+)/.exec(l);if(m){o=+m[1];n=+m[2];return""}if(!o&&!n)return"";if(l[0]==="-")return String(o++);if(l[0]==="+")return String(n++);if(l[0]===" "){o++;return String(n++)}return""})}
const lnum=n=>{const i=el("i","lnum",n);i.setAttribute("aria-hidden","true");return i};
function numText(pre,t){pre.classList.remove("num");if(/^\((?:image|lien|ce fichier|fichier vide)/i.test(t)||t.startsWith("(")&&t.endsWith(")")&&!t.includes("\n")){pre.textContent=t;return}
  const L=t.replace(/\n$/,"").split("\n");pre.classList.add("num");pre.style.setProperty("--w",String(L.length).length+"ch");pre.replaceChildren(...L.map(l=>el("span","",l)))}
const LS=new Map();
function lnOff(p){const x=LS.get(p);return x&&x.off.size?x:null}
function lnPick(p){const x=LS.get(p),o=[];x.hunks.forEach((h,k)=>h.rstrip.forEach((l,i)=>{if((l[0]==="+"||l[0]==="-")&&!x.off.has(k+":"+i))o.push([k,i])}));return o}
function lnCount(p,all){const x=LS.get(p);let a=0,d=0;x.hunks.forEach((h,k)=>h.rstrip.forEach((l,i)=>{if((all||!x.off.has(k+":"+i))&&(l[0]==="+"||l[0]==="-"))l[0]==="+"?a++:d++}));return{a,d}}
let SPLIT=(()=>{try{return localStorage.getItem("sloop-split")==="1"}catch(e){return false}})();
let VW=(()=>{try{const v=JSON.parse(localStorage.getItem("sloop-view")||"{}");return{ws:!!v.ws,ctx:[3,10,30,-1].includes(v.ctx)?v.ctx:3}}catch(e){return{ws:false,ctx:3}}})();
const vwPlain=()=>!VW.ws&&VW.ctx===3,vwNext=()=>VW.ctx===3?10:VW.ctx===10?30:-1;
function setView(o){Object.assign(VW,o);try{localStorage.setItem("sloop-view",JSON.stringify(VW))}catch(e){}diff();if($("tvd").open&&TVQ)run(tvRun)}
function setSplit(v){SPLIT=v;try{localStorage.setItem("sloop-split",v?"1":"")}catch(e){}diff();if($("tvd").open&&TVA)tview(...TVA)}
function openFile(p,mode){
  // Dans VS Code : le fichier s'ouvre dans un onglet de VS Code (le programme habituel de Windows resterait caché derrière)
  if(mode!=="reveal"&&document.documentElement.classList.contains("vscode")&&window.parent!==window){window.parent.postMessage({sloop:"edit",repo,path:p},"*");say("« "+p+" » est ouvert dans un onglet de VS Code.");return}
  run(async()=>{await api("openfile",{repo,path:p,mode});say(mode==="reveal"?"« "+p+" » est affiché dans l'explorateur de fichiers.":"« "+p+" » est ouvert dans son programme habituel.")})}
async function discardFile(f){const msg=f.state==="nouveau"?"Retirer le nouveau fichier « "+f.path+" » ?\n\nIl n'a jamais été enregistré. Une copie est gardée dans la corbeille de l'application.":"Annuler vos changements dans « "+f.path+" » ?\n\nLe fichier revient comme au dernier enregistrement. Votre version actuelle est copiée dans la corbeille de l'application.";
  if(!await ask(msg))return;run(async()=>{const r=await api("discard",{repo,paths:[f.path]});LS.delete(f.path);render(r.state);say("Les changements de « "+f.path+" » sont annulés."+(r.trash?"\n"+"Copie de votre version : "+r.trash:""))})}
function sbsRows(lines){const rows=[];let o=0,n=0,dl=[],al=[];const flush=()=>{const m=Math.max(dl.length,al.length);for(let i=0;i<m;i++)rows.push({l:dl[i]||null,r:al[i]||null});dl=[];al=[]};
  for(const l of lines){const h=/^@@ -(\d+)(?:,\d+)? \+(\d+)/.exec(l);if(h){flush();o=+h[1];n=+h[2];rows.push({h:l});continue}if(!o&&!n)continue;
    if(l[0]==="-"){dl.push({n:o++,t:l.slice(1),c:"d"})}else if(l[0]==="+"){al.push({n:n++,t:l.slice(1),c:"a"})}else if(l[0]===" "){flush();rows.push({l:{n:o++,t:l.slice(1),c:""},r:{n:n++,t:l.slice(1),c:""}})}else if(l.startsWith("\\"))continue}
  flush();return rows}
function sbsTable(lines){const t=el("table","sbs"),hd=el("tr","sbsh");hd.append(el("th","","Avant (dernier enregistrement)"),el("th","","Maintenant"));t.append(hd);
  for(const r of sbsRows(lines)){const tr=el("tr","");if(r.h){const td=el("td","sbshunk",r.h);td.colSpan=2;tr.append(td);t.append(tr);continue}
    for(const x of[r.l,r.r]){const td=el("td",x?x.c:"vide");if(x){td.append(lnum(String(x.n)),x.t||" ")}tr.append(td)}t.append(tr)}
  if(t.rows.length===1){const tr=el("tr",""),td=el("td","sbshunk","Aucune ligne de texte à comparer.");td.colSpan=2;tr.append(td);t.append(tr)}return t}
function vwNote(f){return f&&f.state==="modifie"&&!vwPlain()?[el("p","sbsnote","Pour choisir les lignes à enregistrer, cliquez sur « Affichage normal ».")]:[]}
let DHP="";function dhead(p){const f=(S&&S.files||[]).find(x=>x.path===p),h=el("div","dhead");h.setAttribute("role","status");
  h.append(el("span","dhok","✓"),el("span","","Fichier chargé :"),el("b","",p),f?el("span","tag "+f.state,TAGS[f.state]):"");
  const tools=el("span","dhtools"),mk=(t,tip,fn,cls)=>{const b=el("button","dhb"+(cls?" "+cls:""),t);b.type="button";b.title=tip;b.onclick=fn;return b};
  if(!f||f.state!=="supprime")tools.append(mk("Ouvrir","Ouvrir ce fichier dans son programme habituel (Bloc-notes, VS Code…).",()=>openFile(p,"edit")));
  if(!f||f.state!=="supprime")tools.append(mk("Afficher dans l'Explorateur","Montrer ce fichier dans l'explorateur de fichiers de l'ordinateur.",()=>openFile(p,"reveal")));
  if(!isImg(p))tools.append(mk(SPLIT?"Une colonne":"Côte à côte",SPLIT?"Revenir à une seule colonne, avec les cases pour choisir les lignes.":"Voir l'ancienne version à gauche et la nouvelle à droite.",()=>setSplit(!SPLIT)));
  if(f&&(f.state==="modifie"||f.state==="renomme")&&!isImg(p)){const w=mk("Ignorer les espaces","Cacher les changements qui ne touchent que les espaces et les retraits, pour voir seulement ceux qui comptent.",()=>setView({ws:!VW.ws}));w.setAttribute("aria-pressed",VW.ws);tools.append(w);
    if(VW.ctx!==-1)tools.append(mk(VW.ctx===30?"Tout le fichier":"Plus de lignes autour",VW.ctx===30?"Montrer tout le fichier, avec les changements en couleur.":"Montrer plus de lignes avant et après chaque changement.",()=>setView({ctx:vwNext()})));
    if(!vwPlain())tools.append(mk("Affichage normal","Revenir à l'affichage habituel : 3 lignes autour de chaque changement, espaces compris, avec les cases pour choisir les lignes.",()=>setView({ws:false,ctx:3})))}
  if(f&&f.state!=="conflit")tools.append(mk("Annuler mes changements","Remettre ce fichier comme au dernier enregistrement. Votre version est copiée dans la corbeille de l'application.",()=>discardFile(f),"del"));
  h.append(tools);if(DHP!==p){DHP=p;h.classList.add("flash")}return h}
function lnDraw(box,p){box.classList.toggle("split",SPLIT);if(SPLIT){const x=LS.get(p),L=[];for(const h of x.hunks)L.push(h.head,...h.rstrip);box.classList.remove("lines","nums");box.replaceChildren(dhead(p),el("p","sbsnote","Pour choisir les lignes à enregistrer, cliquez sur « Une colonne »."),sbsTable(L));return}
  const x=LS.get(p),T=lnCount(p,true),n=lnCount(p),tot=T.a+T.d,on=n.a+n.d,bar=el("div","lnbar"),all=el("input");all.type="checkbox";
  all.checked=on===tot;all.indeterminate=on>0&&on<tot;all.onchange=()=>{x.off.clear();if(!all.checked)x.hunks.forEach((h,k)=>h.rstrip.forEach((l,i)=>{if(l[0]==="+"||l[0]==="-")x.off.add(k+":"+i)}));lnSync(p)};
  const lab=el("label","");lab.append(all," ","Toutes les lignes");bar.title="Décochez les lignes à garder pour plus tard : elles resteront dans « Changements ».";bar.append(lab,el("span","lncount",on+" sur "+tot+" "+(tot>1?"lignes cochées":"ligne cochée")));
  const rows=[bar],row=(k,ids,c,num,txt,oldNum,oldTxt)=>{const sp=el("span",(c==="e"?"d":c)+" lck",""),b=el("input");b.type="checkbox";b.checked=ids.every(i=>!x.off.has(k+":"+i));
      b.setAttribute("aria-label",txt);b.onchange=()=>{for(const i of ids)b.checked?x.off.delete(k+":"+i):x.off.add(k+":"+i);lnSync(p)};
      const back=el("button","lnback","↩");back.type="button";back.title="Remettre comme avant : cette ligne revient comme dans le dernier enregistrement. Une copie du fichier va dans la corbeille de Sloop.";
      back.setAttribute("aria-label","Remettre comme avant");back.onclick=e=>{e.stopPropagation();run(async()=>{const r=await act("unlines",{path:p,lines:ids.map(i=>[k,i])},"Remis comme avant. Une copie du fichier est dans la corbeille de Sloop.");if(r&&r.state){LS.delete(p);diff()}})};
      sp.append(b,back,lnum(c==="d"?"":num),el("span","ltx",(c==="a"?"+ ":c==="d"||c==="e"?"− ":"± ")+txt));
      if(c==="e")sp.append(el("span","lold","ligne effacée, ancienne ligne %d".replace("%d",oldNum)));
      if(c==="m")sp.append(el("span","lold","ancienne ligne %d".replace("%d",oldNum)+" : "+oldTxt));
      if(c==="d")sp.append(el("span","lold","ancienne ligne %d".replace("%d",oldNum)));return sp};
  x.hunks.forEach((h,k)=>{rows.push(el("span","h",h.head));const N=lnums([h.head,...h.rstrip]).slice(1),L=h.rstrip;let i=0;
    while(i<L.length){const l=L[i];
      if(l[0]==="-"){let j=i;while(j<L.length&&L[j][0]==="-")j++;let q=j;while(q<L.length&&L[q][0]==="+")q++;const nm=j-i,np=q-j,pr=Math.min(nm,np);
        // une ligne enlevée suivie d'une ligne ajoutée = une ligne modifiée (jaune), avec son ancien texte
        // une ligne dont tout le texte a été effacé (elle reste, vide) = « effacée » (rouge), comme une ligne enlevée
        for(let t=0;t<pr;t++){const nv=L[j+t].slice(1),av=L[i+t].slice(1);rows.push(!nv.trim()&&av.trim()?row(k,[i+t,j+t],"e",N[j+t],av,N[i+t]):row(k,[i+t,j+t],"m",N[j+t],nv,N[i+t],av))}
        for(let t=pr;t<nm;t++)rows.push(row(k,[i+t],"d","",L[i+t].slice(1),N[i+t]));
        for(let t=pr;t<np;t++)rows.push(row(k,[j+t],"a",N[j+t],L[j+t].slice(1)));i=q;continue}
      if(l[0]==="+"){rows.push(row(k,[i],"a",N[i],l.slice(1)));i++;continue}
      const sp=el("span","","");sp.append(lnum(N[i]),l);rows.push(sp);i++}});
  box.classList.remove("nums");box.classList.add("lines");box.replaceChildren(dhead(p),...rows)}
function lnSync(p){const n=lnCount(p);if(n.a+n.d)sel.add(p);else{sel.delete(p);LS.get(p).off.clear()}files();if(cur===p)lnDraw($("diff"),p);updSug()}
async function diff(){const box=$("diff"),p=cur,r=repo;if(!p){DHP="";box.classList.remove("lines","nums","split");box.replaceChildren(el("span","h","Vos changements s'afficheront ici."));return}
  const f=(S.files||[]).find(x=>x.path===p);if(DHP!==p){box.classList.remove("lines","nums");box.replaceChildren(el("span","h","Chargement de « "+p+" »…"))}
  if(f&&isImg(p)&&f.state!=="conflit"&&S.log&&S.log.length){const [A,B]=await Promise.all([f.state==="nouveau"?{missing:true}:api("image",{repo:r,path:f.old||p,ref:"HEAD"}).catch(e=>({err:e.message})),f.state==="supprime"?{missing:true}:api("image",{repo:r,path:p,ref:""}).catch(e=>({err:e.message}))]);
    if(p!==cur||r!==repo)return;box.classList.remove("lines","nums","split");box.replaceChildren(dhead(p),imgView(A,B,"Avant (dernier enregistrement)","Maintenant"));return}
  if(f&&f.state==="modifie"&&S.log&&S.log.length&&!S.merging&&vwPlain()){let h=null;try{h=(await api("hunks",{repo:r,path:p})).hunks}catch(e){}
    if(p!==cur||r!==repo)return;
    if(h&&h.join("").split("\n").length<4000){const sig=h.join(""),old=LS.get(p);if(!old||old.sig!==sig)LS.set(p,{sig,off:new Set(),hunks:h.map(t=>{const a=t.replace(/\n$/,"").split("\n");return{head:a[0],rstrip:a.slice(1)}})});lnDraw(box,p);files();return}}
  let t;try{t=(await api("diff",{repo:r,path:p,ws:VW.ws,ctx:VW.ctx})).diff}catch(e){t=e.message}
  if(p!==cur||r!==repo)return;let head=t.startsWith("diff ");const TL=t.split("\n").slice(0,4000),N=lnums(TL),nn=TL.some(l=>l.startsWith("@@"));
  box.classList.toggle("split",SPLIT&&nn);if(SPLIT&&nn){box.classList.remove("lines","nums");box.replaceChildren(dhead(p),...vwNote(f),sbsTable(TL));return}
  box.classList.remove("lines");box.classList.toggle("nums",nn);box.replaceChildren(...TL.map((l,i)=>{if(l.startsWith("diff "))head=true;const hunk=l.startsWith("@@");if(hunk)head=false;
    const sp=el("span",head||hunk?"h":l[0]==="+"?"a":l[0]==="-"?"d":"","");if(nn&&!head&&!hunk)sp.append(lnum(N[i]));sp.append(l);return sp}));box.prepend(dhead(p),...vwNote(f));
  if((S.files||[]).some(f=>f.path===p&&f.state==="conflit")){const bar=el("div","cfbar"),b=el("button","main","Régler ce conflit…");b.type="button";b.onclick=()=>run(()=>conflictOpen(p));bar.append(el("span","","Ce fichier est en conflit."),b);box.prepend(bar)}}
$("all").onclick=()=>{const on=sel.size<S.files.length||[...LS.keys()].some(p=>sel.has(p)&&lnOff(p));sel=new Set(S.files.filter(f=>on||f.state==="conflit").map(f=>f.path));for(const x of LS.values())x.off.clear();files();if(cur&&LS.has(cur)&&$("diff").classList.contains("lines"))lnDraw($("diff"),cur)};
const save=push=>run(async()=>{const gone=S.files.filter(f=>sel.has(f.path)&&f.state==="supprime").map(f=>f.path);
  if(gone.length&&!await ask((gone.length>1?"Ces "+gone.length+" fichiers seront SUPPRIMÉS":"Ce fichier sera SUPPRIMÉ")+" du dépôt"+(push?" et de GitHub (ou de votre serveur)":"")+" :\n"+gone.slice(0,15).join("\n")+(gone.length>15?"\n… et "+(gone.length-15)+" autres":"")+"\n\nContinuer ? Pour les garder, annulez puis décochez-les."))return;
  const m=$("message").value;if(!m.trim()){$("message").focus();throw Error("Écrivez un message qui décrit vos changements.")}
  const lines={};for(const p of sel)if(lnOff(p))lines[p]=lnPick(p);
  const r=await act("commit",{paths:[...sel],message:m,push,lines,coauthors:COA},push?"C'est enregistré et envoyé.":"C'est enregistré sur votre ordinateur.");if(r.state){$("message").value="";LS.clear();COA=[];coDraw();diff()}});
$("cpush").onclick=()=>save(true);$("conly").onclick=()=>save(false);
$("message").onkeydown=e=>{if(e.key==="Enter"&&(e.ctrlKey||e.metaKey)){e.preventDefault();const b=$("cpush").disabled?$("conly"):$("cpush");b.click()}};
const sansLien=async()=>{if(S&&S.remote)return false;if(await ask("Ce dépôt n'est pas encore relié à GitHub, alors Sloop ne sait pas où envoyer ou d'où récupérer.\n\nVoulez-vous le relier maintenant ? (Lien GitHub)"))$("ghlink").click();return true};
$("push").onclick=async()=>{if(await sansLien())return;pushGo()};const pushGo=()=>run(async()=>{const r=await api("outgoing",{repo});const c=r.commits||[];
  if(!c.length)return say("Rien à envoyer : tout est déjà sur GitHub.");PC=c;PN=c.length;PSURE.checked=false;$("pushwarn").hidden=true;pushDraw();$("pushd").showModal()});$("pull").onclick=async()=>{if(await sansLien())return;run(()=>act("pull",{},"Vous avez la dernière version."))};
$("refresh").onclick=()=>run(()=>act("fetch"));
$("abort").onclick=async()=>{if(await ask("Annuler la fusion ? Les corrections de conflit déjà faites seront perdues."))run(()=>act("abort",{},"Fusion annulée."))};
for(const n of[1,2,3,4])$("t"+n).onclick=()=>{tab=n;for(const k of[1,2,3,4])$("t"+k).setAttribute("aria-pressed",k===n);render(S);if(n===4&&S)run(()=>loadTools(true))};
$("hidden").lastChild.onclick=()=>run(async()=>{S.hidden.forEach(p=>known.add(p));const keep=known;await api("unhide",{repo});known=keep;await act("state",{},"Les fichiers sont de retour dans la liste, non cochés.")});
const SVG=(c,p)=>`<svg class="${c}" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true">${p}</svg>`,
 PAPER='<path d="M6 2.8h8l4.5 4.5v14H6z" fill="currentColor" fill-opacity=".12"/><path d="M14 2.8v4.5h4.5"/>';
const ICON={dir:SVG("fo",'<path d="M2.8 5.5h6.4l2 2.5h10v11.5H2.8z" fill="currentColor" fill-opacity=".85"/>'),file:SVG("fi",PAPER),
 image:SVG("im",'<path d="M3 4.5h18v15H3z" fill="currentColor" fill-opacity=".12"/><circle cx="8" cy="9.5" r="1.7"/><path d="m3.5 18 5.5-5 3.5 3 3.5-4 5 5.5"/>'),
 code:SVG("co",PAPER+'<path d="m10.3 11.5-2 2.5 2 2.5M14.2 11.5l2 2.5-2 2.5"/>'),doc:SVG("do",PAPER+'<path d="M9 11.5h6.5M9 14.5h6.5M9 17.5h4"/>'),
 zip:SVG("ar",PAPER+'<path d="M11 3v2m0 2v2m0 2v2m-1 2.5h2v3h-2z"/>'),media:SVG("md",PAPER+'<path d="m10 11 5.5 3.3L10 17.6z" fill="currentColor"/>'),
 drive:SVG("pc",'<path d="M3 13.5h18v6H3z" fill="currentColor" fill-opacity=".15"/><path d="M3 13.5 6 5h12l3 8.5M17 16.5h.5"/>')};
const KIND={image:"png jpg jpeg gif svg webp bmp ico tif tiff heic psd",code:"html htm css js mjs ts tsx jsx json py java c h cpp cs php rb go rs sh bat ps1 xml yml yaml sql vue ini toml",
 doc:"txt md pdf doc docx odt rtf xls xlsx csv ppt pptx",zip:"zip rar 7z tar gz iso",media:"mp3 wav ogg flac m4a mp4 mov avi mkv webm"},LABEL={txt:"Document texte",md:"Document Markdown",pdf:"Document PDF",doc:"Document Word",docx:"Document Word",xls:"Feuille Excel",xlsx:"Feuille Excel",
 ppt:"Présentation",pptx:"Présentation",exe:"Application",html:"Page web",htm:"Page web",css:"Feuille de style",py:"Script Python",pyw:"Script Python",js:"Script JavaScript",mjs:"Script JavaScript",ts:"Script TypeScript",json:"Fichier de réglages JSON",yml:"Fichier de réglages YAML",yaml:"Fichier de réglages YAML",php:"Script PHP",bat:"Script Windows",cmd:"Script Windows",ps1:"Script PowerShell",sh:"Script Shell"},EXT={};
for(const k in KIND)for(const e of KIND[k].split(" "))EXT[e]=k;
const ext=n=>{const i=n.lastIndexOf(".");return i>0?n.slice(i+1).toLowerCase():""},kind=e=>e.drive?"drive":e.dir?"dir":EXT[ext(e.name)]||"file";
const type=e=>{if(e.dir)return"Dossier";const x=ext(e.name),k=EXT[x];return LABEL[x]||(k==="image"?"Image "+x.toUpperCase():x?"Fichier "+x.toUpperCase():"Fichier")};
const size=n=>{if(n==null)return"";const f=(v,u)=>v.toLocaleString("fr-CA",{maximumFractionDigits:v<10?1:0})+" "+u;return n<1024?n+" o":n<1048576?f(n/1024,"Ko"):n<1073741824?f(n/1048576,"Mo"):f(n/1073741824,"Go")};
const DATE=new Intl.DateTimeFormat("fr-CA",{dateStyle:"short",timeStyle:"short"});
function icon(e){const t=document.createElement("template");t.innerHTML=ICON[kind(e)];return t.content.firstChild}
let XID=0;
/* Explorateur commun. o : load(chemin, recherche), open(fichier), change(), edit (adresse modifiable), state (colonne État), tools (boutons) */
function Explorer(host,o){const id="x"+(++XID),x={sel:new Map(),data:null};let hist=[],pos=-1,key="name",asc=true,big=false,q="",rows=[],cur=-1,anchor=-1,turn=0;
  const root=el("div","xp"+(o.state?" st":"")+(o.origin?" or":"")),bar=el("div","xbar"),addr=el("div","addr"+(o.edit?" edit":"")),find=el("input","q"),mid=el("div","xmid"),nav=el("nav","xnav"),list=el("div","xlist"),foot=el("div","xfoot");
  const btn=(t,l,f)=>{const b=el("button","nav",t);b.type="button";b.title=l;b.setAttribute("aria-label",l);b.onclick=f;return b};
  // Largeur des colonnes : à la souris, gardée pour la prochaine fois.
  const NC=4+(o.state?1:0)+(o.origin?1:0),WK="sloop-colonnes-"+(o.state?"e":"")+(o.origin?"o":"")+NC;let W=null;
  const wApply=()=>{if(W){root.classList.add("rs");root.style.setProperty("--cols","22px 22px "+W.map(w=>w+"px").join(" "))}else{root.classList.remove("rs");root.style.removeProperty("--cols")}};
  const wOk=v=>Array.isArray(v)&&v.length===NC&&v.every(n=>n>=40&&n<=2000);
  if(!o.cols)try{const v=JSON.parse(localStorage.getItem(WK)||"null");if(wOk(v))W=v}catch{}wApply();
  const wSave=()=>{if(o.cols)o.cols(WK,W);else try{W?localStorage.setItem(WK,JSON.stringify(W)):localStorage.removeItem(WK)}catch{}};
  const wStart=(ev,ci)=>{ev.preventDefault();ev.stopPropagation();const h=root.querySelector(".xhead");if(!h)return;
    if(!W)W=[...h.querySelectorAll("button")].map(b=>Math.round(b.getBoundingClientRect().width));const x0=ev.clientX,w0=W[ci];document.body.classList.add("rzing");
    const mv=e=>{W[ci]=Math.max(48,Math.min(1600,Math.round(w0+e.clientX-x0)));wApply()};
    const up=()=>{removeEventListener("pointermove",mv);removeEventListener("pointerup",up);document.body.classList.remove("rzing");wSave()};
    addEventListener("pointermove",mv);addEventListener("pointerup",up)};
  const wReset=()=>{W=null;wSave();wApply()};
  const back=btn("←","Précédent",()=>{if(pos>0)go(hist[--pos],false)}),fwd=btn("→","Suivant",()=>{if(pos<hist.length-1)go(hist[++pos],false)}),up=btn("↑","Dossier parent",()=>{if(x.data&&x.data.parent!=null)go(x.data.parent)});
  const all=el("button","","Tout cocher"),view=el("button","","Icônes");all.type=view.type="button";
  find.type="search";nav.setAttribute("aria-label","Emplacements");list.tabIndex=0;list.setAttribute("role","listbox");list.setAttribute("aria-multiselectable","true");list.setAttribute("aria-label","Fichiers et dossiers");foot.setAttribute("role","status");
  bar.append(back,fwd,up,addr,find,all,...(o.tools||[]),view);mid.append(nav,list);root.append(bar,mid,foot);host.replaceChildren(root);
  async function go(path,push=true,keep=false){const t=++turn;let d;try{d=await o.load(path,keep?q:"")}catch(e){if(t===turn){foot.replaceChildren(el("span","bad",e.message))}return false}
    if(t!==turn)return false;x.data=d;if(push&&hist[pos]!==d.path){hist=hist.slice(0,pos+1);hist.push(d.path);pos=hist.length-1}
    if(!keep){if(!o.keep)x.sel.clear();q=find.value="";cur=anchor=-1;list.scrollTop=0}draw();return true}
  function crumbs(){addr.replaceChildren(...x.data.crumbs.flatMap((c,i)=>{const b=el("button","",c.name);b.type="button";b.onclick=e=>{e.stopPropagation();go(c.path)};return i?[el("i","","›"),b]:[b]}));addr.scrollLeft=1e6}
  if(o.edit){addr.title="Cliquez dans le vide pour taper un chemin";addr.onclick=()=>{if(addr.querySelector("input")||!x.data)return;const i=el("input");i.value=x.data.path;i.setAttribute("aria-label","Chemin du dossier");addr.replaceChildren(i);i.select();
    i.onkeydown=async e=>{if(e.key==="Enter"){e.preventDefault();await go(i.value.trim().replace(/^"|"$/g,""))}else if(e.key==="Escape"){e.preventDefault();e.stopPropagation();crumbs()}};i.onblur=crumbs}}
  function draw(){const d=x.data;crumbs();back.disabled=pos<1;fwd.disabled=pos>=hist.length-1;up.disabled=d.parent==null;const here=d.crumbs[d.crumbs.length-1].name;find.placeholder="Rechercher dans "+here;find.setAttribute("aria-label","Rechercher dans "+here);
    nav.replaceChildren(...d.shortcuts.map(c=>{const b=el("button",c.path===d.path?"on":"");b.type="button";b.title=c.name;b.append(icon({dir:true,drive:/^[A-Z]:$/.test(c.name)}),el("span","",c.name));b.onclick=()=>go(c.path);return b}));rowsDraw()}
  const val={name:e=>e.name.toLowerCase(),state:e=>e.state||"",origin:e=>(e.origin||e.copy||e.local||"").toLowerCase(),mtime:e=>e.mtime||0,type:e=>type(e),size:e=>e.size||0};
  function rowsDraw(){const s=q.toLowerCase(),cmp=(a,b)=>typeof a==="string"?a.localeCompare(b,"fr",{numeric:true}):a-b;
    const l=x.data.entries.filter(e=>(e.label||e.name).toLowerCase().includes(s)).sort((a,b)=>b.dir-a.dir||(cmp(val[key](a),val[key](b))||0)*(asc?1:-1)||cmp(val.name(a),val.name(b)));
    rows=l.slice(0,2000);x.more=l.length-rows.length;x.visible=l;list.className="xlist"+(big?" big":"");
    const head=el("div","xhead");head.append(el("span"),el("span"),...[["name","Nom"],...(o.state?[["state","État"]]:[]),...(o.origin?[["origin","Origine"]]:[]),["mtime","Modifié le"],["type","Type"],["size","Taille"]].map(([k,t],ci)=>{const b=el("button","",t+(k===key?asc?" ↑":" ↓":""));b.type="button";b.onclick=()=>{asc=k===key?!asc:true;key=k;rowsDraw()};
      const z=el("span","rz");z.title="Glisser pour changer la largeur. Double-clic : largeur d'origine.";z.setAttribute("aria-hidden","true");z.onpointerdown=e=>wStart(e,ci);z.onclick=e=>e.stopPropagation();z.ondblclick=e=>{e.stopPropagation();wReset()};b.append(z);return b}));
    list.replaceChildren(head,...rows.map((e,i)=>{const r=el("div","xrow");r.id=id+"-"+i;r.dataset.i=i;r.setAttribute("role","option");r.title=(e.path||e.name)+(e.origin?"\nVient de : "+e.origin:"")+(e.copy?"\nCopie : "+e.copy:"")+(e.local?"\nSur l'ordinateur : "+e.local:"");const n=el("span","n",e.label||e.name);
      if(e.upd){const u=el("span","upd");u.title="Une version plus récente existe là d'où vous l'avez ajouté. Cliquez sur « Mettre à jour »."+(F[e.path]?"\n"+F[e.path]:"");u.setAttribute("role","img");u.setAttribute("aria-label",u.title);n.prepend(u)}r.append(el("span","ck"),icon(e),n);if(o.state)r.append(el("span","m "+(e.state==="Supprimé"||e.state==="Conflit"?"supprime":e.state==="Nouvelle version"?"maj":e.state&&e.state!=="À jour"?"touche":""),e.state||""));if(o.origin){const v=e.origin||e.copy||e.local||"",g=el("span","m o"+(e.origin?"":e.copy?" cp":" loc"));if(v){const t=el("bdi","",v);t.dir="ltr";g.append(t);g.title=(e.origin?"Vient de : ":e.copy?"Copie : ":"Sur l'ordinateur : ")+v}r.append(g)}
      r.append(el("span","m",e.mtime?DATE.format(e.mtime*1000):""),el("span","m",type(e)),el("span","m r",size(e.size)));return r}),...(rows.length?[]:[el("p","empty",s?"Aucun résultat.":o.empty&&!x.data.path?o.empty:"Ce dossier est vide.")]));paint()}
  function paint(){for(const r of list.querySelectorAll(".xrow")){const i=+r.dataset.i;r.setAttribute("aria-selected",x.sel.has(rows[i].path));r.classList.toggle("cur",i===cur)}
    if(cur>=0&&rows[cur])list.setAttribute("aria-activedescendant",id+"-"+cur);else list.removeAttribute("aria-activedescendant");
    const n=x.sel.size,v=x.visible||[],on=v.length&&v.every(e=>x.sel.has(e.path));all.textContent=on?"Tout décocher":"Tout cocher";all.disabled=!v.length;
    const parts=[el("span","",v.length+(v.length>1?" éléments":" élément")+(x.more>0?" (2000 affichés, utilisez la recherche)":""))];
    if(n){const sum=[...x.sel.values()].reduce((a,e)=>a+(e.size||0),0),dirs=[...x.sel.values()].some(e=>e.dir&&e.size==null);parts.push(el("span","",n+(n>1?" cochés":" coché")+(dirs||!sum?"":" ("+size(sum)+")")));
      const b=el("button","","Vider la sélection");b.type="button";b.onclick=()=>{x.sel.clear();paint()};parts.push(b)}
    foot.replaceChildren(...parts);o.change&&o.change()}
  const put=(e,v)=>v?x.sel.set(e.path,e):x.sel.delete(e.path);
  function choose(i,{ctrl,shift}){const e=rows[i];if(!e)return;
    if(shift&&anchor>=0){if(!ctrl)rows.forEach(r=>put(r,false));for(let k=Math.min(anchor,i);k<=Math.max(anchor,i);k++)put(rows[k],true)}
    else if(ctrl){put(e,!x.sel.has(e.path));anchor=i}else{rows.forEach(r=>put(r,false));put(e,true);anchor=i}cur=i;paint()}
  const enter=e=>{if(e.dir){x.sel.delete(e.path);go(e.path)}else o.open&&o.open(e)};
  list.onclick=e=>{const r=e.target.closest(".xrow");if(!r){if(e.target===list){rows.forEach(k=>put(k,false));paint()}return}
    choose(+r.dataset.i,{ctrl:e.ctrlKey||e.metaKey||e.target.classList.contains("ck"),shift:e.shiftKey})};
  list.ondblclick=e=>{const r=e.target.closest(".xrow");if(r&&!e.target.classList.contains("ck")&&!e.ctrlKey&&!e.shiftKey)enter(rows[+r.dataset.i])};
  list.onkeydown=e=>{if(e.target!==list)return;const k=e.key,ctrl=e.ctrlKey||e.metaKey;let step={ArrowDown:1,ArrowUp:-1,Home:-1e9,End:1e9}[k];
    if(big){const w=Math.max(1,getComputedStyle(list).gridTemplateColumns.split(" ").length);if(k==="ArrowRight")step=1;if(k==="ArrowLeft")step=-1;if(k==="ArrowDown")step=w;if(k==="ArrowUp")step=-w}
    if(e.altKey&&k==="ArrowLeft"){e.preventDefault();back.click()}else if(e.altKey&&k==="ArrowRight"){e.preventDefault();fwd.click()}else if(e.altKey&&k==="ArrowUp"||k==="Backspace"){e.preventDefault();up.click()}
    else if(step&&rows.length){e.preventDefault();const i=Math.min(rows.length-1,Math.max(0,cur+step));if(ctrl&&!e.shiftKey){cur=i;paint()}else choose(i,{shift:e.shiftKey});document.getElementById(id+"-"+i).scrollIntoView({block:"nearest"})}
    else if(k===" "&&cur>=0){e.preventDefault();choose(cur,{ctrl:true})}else if(k==="Enter"&&rows[cur]){e.preventDefault();enter(rows[cur])}
    else if(ctrl&&k.toLowerCase()==="a"){e.preventDefault();rows.forEach(r=>put(r,true));paint()}};
  all.onclick=()=>{const v=x.visible,on=v.every(e=>x.sel.has(e.path));v.forEach(e=>put(e,!on));paint()};
  view.onclick=()=>{big=!big;view.textContent=big?"Détails":"Icônes";rowsDraw()};
  find.oninput=async()=>{q=find.value.trim();cur=anchor=-1;if(!o.keep)x.sel.clear();if(o.deep)await go(x.data.path,false,true);else rowsDraw()};
  find.onkeydown=e=>{if(e.key==="Enter")e.preventDefault()};
  x.go=go;x.focus=()=>list.focus();x.reset=()=>{turn++;x.sel.clear();x.data=null;hist=[];pos=-1;q=find.value=""};
  x.refresh=()=>x.data?go(x.data.path,false,true):go("");x.paint=()=>{if(x.data)paint()};x.setCols=all=>{const v=all&&all[WK];W=wOk(v)?v.slice():null;wApply()};return x}
/* Fichiers du dépôt, présentés en dossiers */
const mk=(id,c,t)=>{const b=el("button",c,t);b.id=id;b.type="button";return b};
const PSTATE={modifie:"Modifié",supprime:"Supprimé",renomme:"Renommé",nouveau:"Nouveau",conflit:"Conflit"};
const PXLOAD=async(path,q)=>{while(path&&!T.some(f=>f.path.startsWith(path+"/")))path=path.includes("/")?path.slice(0,path.lastIndexOf("/")):"";
    const st=new Map(S.files.map(f=>[f.path,PSTATE[f.state]])),pre=path?path+"/":"",m=new Map(),tops=new Set();
    for(const f of T){const top=f.path.indexOf("/");if(top>0)tops.add(f.path.slice(0,top));if(!f.path.startsWith(pre))continue;const rest=f.path.slice(pre.length),i=rest.indexOf("/"),s=st.get(f.path);
      if(q||i<0){m.set(f.path,{name:rest.slice(rest.lastIndexOf("/")+1),label:q?rest:null,path:f.path,dir:false,size:f.size,mtime:f.mtime,state:s||(U.has(f.path)?"Nouvelle version":"À jour"),upd:U.has(f.path),origin:O[f.path]||"",copy:CP[f.path]||"",local:ROOT?ROOT+SEP+f.path.split("/").join(SEP):""});if(q)continue}
      else{const n=rest.slice(0,i),p=pre+n,d=m.get(p)||{name:n,path:p,dir:true,size:0,mtime:0,state:"À jour",origin:O[p]||"",copy:CP[p]||"",local:ROOT?ROOT+SEP+p.split("/").join(SEP):""};d.size+=f.size||0;d.mtime=Math.max(d.mtime,f.mtime||0);if(s)d.state="Modifié";if(U.has(f.path))d.upd=true;if(d.upd&&d.state==="À jour")d.state="Nouvelle version";m.set(p,d)}}if(!q)for(const u of U){if(!u.startsWith(pre))continue;const i=u.slice(pre.length).indexOf("/");if(i>0){const d=m.get(pre+u.slice(pre.length).slice(0,i));if(d){d.upd=true;if(d.state==="À jour")d.state="Nouvelle version"}}}
    const parts=path?path.split("/"):[];
    return{path,parent:path?parts.slice(0,-1).join("/"):null,entries:[...m.values()],crumbs:[{name:base(repo),path:""},...parts.map((n,i)=>({name:n,path:parts.slice(0,i+1).join("/")}))],
      shortcuts:[{name:base(repo),path:""},...[...tops].sort((a,b)=>a.localeCompare(b,"fr")).map(n=>({name:n,path:n}))]}};
const PX=Explorer($("project"),{state:true,origin:true,cols:(k,w)=>{if(repo){COLS[k]=w;api("cols",{repo,key:k,widths:w}).catch(()=>{})}},empty:"Aucun fichier dans ce dépôt pour l'instant. Ajoutez des fichiers, puis enregistrez-les dans l'onglet « Changements ».",deep:true,tools:[mk("upd","","Mettre à jour"),mk("ren","","Renommer"),mk("untrack","del","Supprimer")],change:()=>tcount(),open:e=>run(async()=>{const t=(await api("view",{repo,path:e.path})).text;$("view").querySelector("h3").textContent=e.path;$("view").dataset.p=e.path;numText($("view").querySelector("pre"),t);$("view").showModal()}),
  load:PXLOAD});
const under=()=>{const s=PX.sel;return T.filter(f=>s.has(f.path)||f.path.split("/").some((_,i,a)=>i&&s.has(a.slice(0,i).join("/")))).map(f=>f.path)};
function tcount(){if(!$("untrack"))return;{const u=$("upd"),ks=[...PX.sel.keys()],k=ks.length?[...U].filter(p=>ks.some(c=>p===c||p.startsWith(c+"/"))).length:U.size;u.hidden=!U.size;u.textContent="Mettre à jour"+(k?" ("+k+")":"");u.disabled=!k||!!busy}const n=T.length?under().length:0;$("untrack").textContent="Supprimer"+(n?" ("+n+")":"");$("untrack").disabled=!n||!!busy;$("ren").disabled=PX.sel.size!==1||!!busy}
async function loadTracked(){const r=repo;try{const rr=await api("tracked",{repo:r}),t=rr.tracked;if(r!==repo)return;T=t;U=new Set(rr.updates||[]);O=rr.origins||{};if(COLSREPO!==r||JSON.stringify(rr.cols||{})!==JSON.stringify(COLS)){COLSREPO=r;COLS=rr.cols||{};PX.setCols(COLS)}F=rr.found||{};CP=rr.copies||{};ROOT=rr.root||"";SEP=rr.sep||"/";tcount();for(const p of[...PX.sel.keys()])if(!T.some(f=>f.path===p||f.path.startsWith(p+"/")))PX.sel.delete(p);await PX.refresh()}catch(e){say(e.message,"err")}}
$("vno").onclick=()=>$("view").close();
$("ren").onclick=()=>{const e=[...PX.sel.values()][0];dialog(e.dir?"Renommer le dossier":"Renommer le fichier","Renommer",[["to","Nouveau nom",e.path,""]],async d=>{await act("rename",{path:e.path,to:d.to},"C'est renommé. Enregistrez ce changement dans l'onglet « Changements ».");PX.sel.clear()})};
function choose(l,opts){const c=$("choice");c.querySelector("h3").textContent=l.length>1?"Supprimer "+l.length+" fichiers":"Supprimer 1 fichier";
  c.querySelector("p").textContent=l.slice(0,12).join("\n")+(l.length>12?"\n… et "+(l.length-12)+" autres":"");
  c.querySelector("div").replaceChildren(...opts.map(([t,d,k,f])=>{const b=el("button","opt "+k,t);b.append(el("small","",d));b.onclick=()=>{c.close();run(f)};return b}));c.showModal();$("cno").focus()}
$("cno").onclick=()=>$("choice").close();
const where=r=>r.trashed?"\nVous pouvez les récupérer dans : "+r.trash:"";
$("del").onclick=()=>{const l=[...sel];choose(l,[
  ["Retirer de la liste seulement","Les fichiers restent sur votre ordinateur.","",()=>act("hide",{paths:l},"Retiré de la liste. Rien n'est effacé.")],
  ["Supprimer de l'ordinateur","Les fichiers quittent le projet et vont dans la corbeille de l'application.","del",async()=>{const r=await act("trash",{paths:l});
    const left=l.filter(p=>S.files.some(f=>f.path===p)).length;say("C'est supprimé de votre ordinateur."+(left?" Les fichiers marqués « Supprimé » étaient déjà dans le dépôt : enregistrez et envoyez pour les retirer aussi du serveur.":"")+where(r))}]])};
$("untrack").onclick=()=>{const l=under(),net=()=>S.remote?" Cliquez sur « Envoyer » pour les retirer aussi du serveur.":"",h=" Ils restent visibles dans l'historique.";choose(l,[
  ["Retirer du dépôt seulement","Les fichiers restent sur votre ordinateur."+h,"",async()=>{await act("untrack",{paths:l});say("C'est retiré du dépôt et enregistré."+net())}],
  ["Supprimer du dépôt et de l'ordinateur","Les fichiers vont dans la corbeille de l'application."+h,"del",async()=>{await act("untrack",{paths:l});const r=await act("trash",{paths:l});say("C'est supprimé et enregistré."+net()+where(r))}]])};
$("branch").onchange=()=>{const v=$("branch").value;$("branch").value=S.branch?"b:"+S.branch:"";
  if(v==="manage")brOpen();
  else if(v==="new")dialog("Nouvelle branche","Créer",[["branch","Nom de la branche","","ex. : page-contact"]],async d=>act("branch",d,"Branche créée."));
  else if(v)run(()=>act("switch",{branch:v.slice(2)},"Vous êtes sur « "+v.slice(2)+" »."))};
/* Questions « OK / Annuler » dessinées par Sloop : les fenêtres du navigateur (confirm, prompt) sont bloquées
   dans certains endroits, par exemple dans Visual Studio Code. */
function ask(m,text){return new Promise(res=>{const d=$("askd"),i=$("aski"),t=text!==undefined;$("askm").textContent=m;i.hidden=!t;if(t)i.value=text;
  const end=v=>{d.oncancel=null;if(d.open)d.close();res(v)};$("askok").onclick=()=>end(t?i.value:true);$("askno").onclick=()=>end(t?null:false);
  d.oncancel=e=>{e.preventDefault();end(t?null:false)};i.onkeydown=e=>{if(e.key==="Enter"){e.preventDefault();end(i.value)}};d.showModal();setTimeout(()=>(t?i:$("askok")).focus(),0)})}
function askText(m,v){return ask(m,v==null?"":String(v))}
function prefPark(){const p=$("prefs");if(p&&p.parentElement!==$("prefpark"))$("prefpark").append(p)}
function dialog(title,ok,fields,cb,extra,intro,no="Annuler"){prefPark();const f=$("form");$("cancel").textContent=no;f.querySelector("h3").textContent=title;$("ok").textContent=ok;
  $("fields").replaceChildren(...(intro?[el("p","intro",intro)]:[]),...fields.map(([n,l,v,ph,opt])=>{const w=el("label","",l),i=el("input"),row=el("div","row");i.name=n;i.value=v||"";i.placeholder=ph||"";i.required=!opt;i.autocomplete="off";row.append(i);
    if(n==="path"||n==="backupdir")for(const[m,t]of n==="path"&&l.includes("fichier")?[["folder","Dossier…"],["file","Fichier…"]]:[["folder","Parcourir"]]){const b=el("button","",t);b.type="button";
      b.onclick=()=>run(async()=>{try{const p=(await api("browse",{mode:m,start:i.value,"for":n==="backupdir"?"export":"",repo})).paths[0];if(p)i.value=p}catch(e){if(n==="backupdir"){const t2=await askText("La fenêtre de choix ne s'ouvre pas. Collez ici le chemin du dossier où enregistrer :",i.value);if(t2)i.value=t2.trim();return}$("dlg").close();throw e}});row.append(b)}
    w.append(row);return w}),...(extra?[extra]:[]));
  f.onsubmit=e=>{e.preventDefault();if(busy)return;const d=Object.fromEntries(new FormData(f));$("dlg").close();run(()=>cb(d))};$("dlg").showModal()}
$("cancel").onclick=()=>$("dlg").close();$("dlg").addEventListener("close",prefPark);
async function take(paths){const o={repo,paths};let r=await api("import",o);
  if(r.many){if(!await ask("Ce choix contient "+r.many+" fichiers à copier dans le projet. Continuer ?"))return;o.many=true;r=await api("import",o)}
  if(r.exists){const x=r.exists;if(!await ask("Ces fichiers existent déjà dans le projet :\n"+x.slice(0,15).join("\n")+(x.length>15?"\n… et "+(x.length-15)+" autres":"")+"\n\nLes remplacer ?"))return;o.overwrite=true;r=await api("import",o)}
  if(tab!==1)$("t1").onclick();render(r.state);sel=new Set([...r.select,...S.files.filter(f=>f.state==="conflit").map(f=>f.path)]);
  if(r.select.length)cur=r.select[0];files();diff();
  const n=r.select.length;const m=n?(n>1?n+" fichiers cochés":"1 fichier coché")+(r.copied?", "+r.copied+" copié"+(r.copied>1?"s":"")+" dans le projet.":"."):"";say([m,r.warning].filter(Boolean).join("\n"),r.warning?"info":"ok")}
const EX=Explorer($("exh"),{edit:true,keep:true,load:async p=>api("list",{repo,path:p}),change:()=>{const n=EX&&EX.sel.size;$("exok").disabled=!n;$("exok").textContent="Ajouter"+(n?" ("+n+")":"")},open:e=>{EX.sel.clear();EX.sel.set(e.path,e);$("exok").click()}});
$("exno").onclick=()=>$("ex").close();
$("exok").onclick=()=>{const l=[...EX.sel.keys()];if(!l.length)return;$("ex").close();say("Ajout en cours…","info");run(async()=>{await take(l);if($("msg").textContent.startsWith("Ajout en cours"))say("")})};
$("pick").onclick=()=>{EX.sel.clear();$("exok").disabled=true;$("exok").textContent="Ajouter";$("ex").showModal();EX.refresh().then(EX.focus)};
let C=null,csel=new Set();
const WHY={deleted:"Supprimé sur le serveur, encore sur votre ordinateur",unsent:"Enregistré ici, jamais arrivé sur le serveur",new:"Jamais enregistré",hidden:"Retiré de la liste ou du dépôt",ignored:"Ignoré par le fichier .gitignore",nested:"Ce dossier contient son propre dépôt Git, son contenu n'est donc pas envoyé. Le cocher l'intègre au projet."};
function showCheck(r){C=r;csel=new Set(r.missing.filter(m=>m.on).map(m=>m.path));const real=r.missing.filter(m=>m.reason!=="ignored").length,off=r.default&&r.default!==r.branch;
  $("cd").querySelector("h3").textContent=real?real+(real>1?" éléments ne sont pas sur le serveur":" élément n'est pas sur le serveur"):off?"Vos fichiers sont sur une autre branche":"Tout est bien sur le serveur";
  $("cp").textContent="Dossier vérifié : "+repo+"\nServeur : "+S.remote.replace(/\/\/[^@\/]*@/,"//")+", branche « "+r.branch+" », "+r.online+(r.online>1?" fichiers":" fichier");
  $("cu").hidden=!off;$("cu").firstChild.textContent="Le serveur affiche d'abord la branche « "+r.default+" », mais vos envois vont sur « "+r.branch+" ». C'est pourquoi vos fichiers peuvent sembler absents.";
  $("cw").hidden=!r.web;if(r.web)$("cw").href=r.web;$("cl").hidden=!r.missing.length;
  $("cl").replaceChildren(...r.missing.slice(0,1000).map(m=>{const w=el("label","file"),c=el("input"),n=el("span","fname",m.path);c.type="checkbox";c.checked=csel.has(m.path);c.onchange=()=>{c.checked?csel.add(m.path):csel.delete(m.path);ccount()};
    n.append(el("small","",WHY[m.reason]));if(m.warn)n.append(el("span","alert",m.warn));w.append(c,icon({name:m.path.replace(/\/$/,""),dir:m.path.endsWith("/")}),n);return w}));ccount();if(!$("cd").open)$("cd").showModal()}
function ccount(){const n=csel.size;$("cok").hidden=$("call").hidden=!C.missing.length;$("cok").disabled=!n;$("cok").textContent="Envoyer"+(n?" ("+n+")":"");$("call").textContent=n===C.missing.length?"Tout décocher":"Tout cocher"}
$("call").onclick=()=>{const on=csel.size<C.missing.length,m=C.missing;showCheck({...C,missing:m.map(x=>({...x,on}))})};$("cx").onclick=()=>$("cd").close();
$("gpages").onchange=e=>pgSet(e.target.checked);$("pgauto").onchange=e=>pgSet(e.target.checked);$("ptoggle").onclick=()=>pgSet(!pgOn());
$("pgbtn").onclick=()=>pgOpen(pgSec());$("vedit").onclick=()=>openFile($("view").dataset.p,"edit");$("vreveal").onclick=()=>openFile($("view").dataset.p,"reveal");$("tvsplit").onclick=()=>setSplit(!SPLIT);
{const D=$("pgd"),H=$("pgdrag");let dx=0,dy=0,on=false;const clamp=(x,y)=>{const r=D.getBoundingClientRect();return[Math.max(0,Math.min(x,innerWidth-r.width)),Math.max(0,Math.min(y,innerHeight-r.height))]};
  H.addEventListener("pointerdown",e=>{if(e.button!==0)return;const r=D.getBoundingClientRect();on=true;dx=e.clientX-r.left;dy=e.clientY-r.top;D.style.margin="0";D.style.left=r.left+"px";D.style.top=r.top+"px";D.classList.add("moved","dragging");H.setPointerCapture(e.pointerId);e.preventDefault()});
  H.addEventListener("pointermove",e=>{if(!on)return;const[x,y]=clamp(e.clientX-dx,e.clientY-dy);D.style.left=x+"px";D.style.top=y+"px"});
  const end=()=>{on=false;D.classList.remove("dragging")};H.addEventListener("pointerup",end);H.addEventListener("pointercancel",end);
  H.addEventListener("dblclick",()=>{D.classList.remove("moved");D.style.margin=D.style.left=D.style.top=""});
  addEventListener("resize",()=>{if(D.classList.contains("moved")){const r=D.getBoundingClientRect(),[x,y]=clamp(r.left,r.top);D.style.left=x+"px";D.style.top=y+"px"}})}$("pgok").onclick=()=>$("pgd").close();$("pgall").onclick=()=>{const s=+$("pgd").dataset.sec||0;$("pgd").close();hopen(s)};
for(const d of document.querySelectorAll("dialog"))if(d.id!=="helpd"&&d.id!=="pgd"){const q=el("button","pgq","?");q.type="button";q.title="Guide de cette fenêtre";q.setAttribute("aria-label","Guide de cette fenêtre");q.onclick=e=>{e.preventDefault();e.stopPropagation();pgOpen(pgSec())};d.prepend(q);
  new MutationObserver(()=>{if(d.open)setTimeout(pgAuto,350)}).observe(d,{attributes:true,attributeFilter:["open"]})}
$("check").onclick=()=>run(async()=>{say("Vérification du serveur…","info");const r=await api("check",{repo});say("");render(r.state);showCheck(r)});
const fix=(a,d,ok)=>{$("cd").close();say("Envoi en cours…","info");run(async()=>{let r;try{r=await api(a,{repo,...d})}catch(e){try{render((await api("state",{repo})).state)}catch{}throw e}
  render(r.state);const m=r.left?"Certains fichiers ne sont pas encore sur le serveur.":ok;say(m,r.left?"info":"ok");if(r.left)showCheck(r)})};
$("cok").onclick=()=>fix("resend",{paths:[...csel]},"C'est envoyé et vérifié : les fichiers choisis sont sur le serveur.");
$("cu").lastChild.onclick=async()=>{if(await ask("Réunir vos fichiers avec la branche « "+C.default+" » et les y envoyer ?"))fix("unify",{},"Vos fichiers sont maintenant sur la branche « "+C.default+" ».")};
let L=[],lsel=new Set();
function lost(){$("lp").textContent=L.length?"Ces fichiers ne sont plus dans le projet, mais Git en garde une copie. Cochez ceux que vous voulez retrouver.":"Aucun fichier disparu dans l'historique de cette branche. Vérifiez aussi les autres branches.";$("ll").hidden=!L.length;
  $("ll").replaceChildren(...L.slice(0,1000).map(f=>{const r=el("label","file"),c=el("input"),n=el("span","fname",f.path);c.type="checkbox";c.checked=lsel.has(f.path);c.onchange=()=>{c.checked?lsel.add(f.path):lsel.delete(f.path);lcount()};
    n.append(el("small","",f.pending?"Supprimé de l'ordinateur, encore dans le dépôt":"Supprimé du dépôt le "+f.date+" : "+f.subject));r.append(c,icon({name:f.path}),n);return r}));lcount()}
function lcount(){const n=lsel.size;$("lok").disabled=!n;$("lok").textContent="Récupérer ces fichiers"+(n?" ("+n+")":"");$("lall").disabled=!L.length;$("lall").textContent=n&&n===L.length?"Tout décocher":"Tout cocher"}
$("lall").onclick=()=>{lsel=new Set(lsel.size===L.length?[]:L.map(f=>f.path));lost()};$("lno").onclick=()=>$("ld").close();
$("lost").onclick=()=>run(async()=>{L=(await api("lost",{repo})).lost;lsel.clear();lost();$("ld").showModal()});
$("lok").onclick=()=>{const l=[...lsel];$("ld").close();run(async()=>{const r=await api("restore",{repo,paths:l});if(tab!==1)$("t1").onclick();render(r.state);sel=new Set(r.select);if(r.select.length)cur=r.select[0];files();diff();
  const n=r.restored;say((n>1?n+" fichiers sont de retour":n?"1 fichier est de retour":"Aucun fichier récupéré")+(n?" sur votre ordinateur.":".")+(r.select.length?" Pour les remettre sur le serveur, écrivez un message et cliquez sur « Enregistrer et envoyer ».":"")+(r.warning?"\n"+r.warning:""),r.warning?"info":"ok");if(r.select.length&&!$("message").value)$("message").value="Remet les fichiers disparus"})};
let kbusy=false,klogin=null;
const kmsg=(t,c="")=>{$("km").hidden=!t;$("km").className=c;$("km").textContent=t||""},plain=u=>u.replace(/\/\/[^@\/]*@/,"//");
function kdraw(){for(const i of["kin","kch","kout","ksave","ktest","knew","kun"])$(i).disabled=kbusy;
  $("ka").textContent=klogin===null?"Vérification du compte…":klogin?"Connecté à GitHub : "+klogin:"Pas connecté à GitHub.";$("ka").className="st"+(klogin?" yes":"");$("kin").hidden=klogin!=="";$("kch").hidden=$("kout").hidden=!klogin;
  $("kr").textContent=S.remote?"Relié à "+plain(S.remote):"Pas encore relié. Choisissez un dépôt existant ou créez-le sur GitHub.";$("kr").className="st"+(S.remote?" yes":"");$("kun").hidden=!S.remote;$("knew").hidden=!!S.remote}
async function krun(t,f){if(kbusy)return;kbusy=true;kdraw();kmsg(t);try{await f()}catch(e){kmsg(e.message,"bad")}finally{kbusy=false;kdraw()}}
async function klist(){try{const r=await api("ghlist");$("kl").replaceChildren(...r.repos.map(x=>new Option(x.full,x.full)))}catch{}}
$("ghlink").onclick=()=>{klogin=null;kmsg("");$("ku").value=S.remote?plain(S.remote):"";$("kl").replaceChildren();kdraw();$("kd").showModal();$("ku").focus();
  api("ghstatus").then(r=>{if(klogin===null){klogin=r.login||"";kdraw();if(klogin)klist()}}).catch(()=>{if(klogin===null){klogin="";kdraw()}})};
const kin=async()=>{kmsg("Connexion… Une fenêtre GitHub peut s'ouvrir.");klogin=(await api("ghconnect")).login;kmsg("Connecté à GitHub : "+klogin,"ok");klist()};
$("kin").onclick=()=>krun("",kin);
$("kch").onclick=async()=>{if(await ask("Se déconnecter de GitHub sur cet ordinateur ?\n\nTous les programmes qui utilisent Git devront se reconnecter. Vos fichiers et vos dépôts ne changent pas."))krun("",async()=>{await api("ghlogout");klogin="";kdraw();await kin()})};
$("kout").onclick=async()=>{if(await ask("Se déconnecter de GitHub sur cet ordinateur ?\n\nTous les programmes qui utilisent Git devront se reconnecter. Vos fichiers et vos dépôts ne changent pas."))krun("",async()=>{await api("ghlogout");klogin="";$("kl").replaceChildren();kmsg("Vous êtes déconnecté de GitHub.","ok")})};
const kright=r=>r.push===true?["Le lien fonctionne : vous pouvez récupérer et envoyer.","ok"]:r.push===false?["Le lien fonctionne, mais votre compte peut seulement lire ce dépôt, pas y envoyer de fichiers.",""]:["Le lien fonctionne en lecture. Connectez-vous pour vérifier le droit d'envoyer.",""];
$("ktest").onclick=()=>krun("Test du lien…",async()=>{kmsg(...kright(await api("linktest",{repo,url:$("ku").value})))});
$("ksave").onclick=()=>krun("Test du lien…",async()=>{const t=await api("linktest",{repo,url:$("ku").value}),same=S.remote&&plain(t.url)===plain(S.remote);
  if(S.remote&&!same&&!await ask("Remplacer le lien actuel ?\n\nAncien : "+plain(S.remote)+"\nNouveau : "+plain(t.url)+"\n\nVos prochains envois iront vers le nouveau dépôt.")){kmsg("");return}
  if(!same){kmsg("Enregistrement du lien…");render((await api("link",{repo,url:t.url})).state)}$("ku").value=plain(S.remote);if(t.push===false)kmsg(...kright(t));else kmsg("Le lien est enregistré et fonctionne.","ok")});
$("ku").onkeydown=e=>{if(e.key==="Enter"){e.preventDefault();$("ksave").click()}};
$("kun").onclick=async()=>{if(await ask("Délier ce projet de GitHub ?\n\nVos fichiers restent sur votre ordinateur et sur GitHub, mais vous ne pourrez plus envoyer ni récupérer tant qu'il n'est pas relié de nouveau."))krun("",async()=>{render((await api("unlink",{repo})).state);$("ku").value="";kmsg("Ce projet n'est plus relié à GitHub.","ok")})};
$("knew").onclick=()=>{$("kd").close();ghDialog(false)};$("kno").onclick=()=>$("kd").close();
let G=null,gsel=new Set(),gst=new Map(),grun=false,gstop=false;
const gmsg=(t,bad)=>{$("gm").textContent=t||"";$("gm").className=bad?"bad":""};
function gopen(){G=null;gsel.clear();gst.clear();gmsg("");$("gs").hidden=true;$("g1").hidden=false;$("g2").hidden=true;$("gno").textContent="Plus tard";$("gok").hidden=false;$("gok").disabled=false;$("gok").textContent="Se connecter à GitHub";$("gd").showModal()}
const gshown=()=>{const q=$("gq").value.trim().toLowerCase();return G.repos.filter(r=>r.full.toLowerCase().includes(q))};
function gdraw(){const l=gshown();$("gl").replaceChildren(...(l.length?l.map(r=>{const w=el("label","file"),c=el("input"),n=el("span","fname",r.full),st=gst.get(r.full);c.type="checkbox";c.disabled=!!r.local||grun;c.checked=!!r.local||gsel.has(r.full);
    c.onchange=()=>{c.checked?gsel.add(r.full):gsel.delete(r.full);gcount()};n.append(el("small","",(r.private?"Privé":"Public")+(r.size?", "+size(r.size):", vide")+(r.updated?", modifié le "+DATE.format(new Date(r.updated)):"")));
    w.append(c,n,el("span","tag "+(st==="Échec"?"supprime":r.local?"nouveau":""),st||(r.local?"Sur cet ordinateur":"")));return w}):[el("p","empty",G.repos.length?"Aucun résultat.":"Aucun dépôt sur ce compte pour l'instant.")]));gcount()}
function gcount(){const n=gsel.size,l=gshown().filter(r=>!r.local);$("gok").hidden=false;$("gok").disabled=grun||(!n&&!G.needId);$("gok").textContent=n?"Copier sur cet ordinateur ("+n+")":G.needId?"Enregistrer":"Copier sur cet ordinateur";
  $("gall").disabled=!l.length||grun;$("gall").textContent=l.length&&l.every(r=>gsel.has(r.full))?"Tout décocher":"Tout cocher";$("gno").textContent=grun?"Arrêter":"Terminer"}
$("gall").onclick=()=>{const l=gshown().filter(r=>!r.local),on=!l.every(r=>gsel.has(r.full));l.forEach(r=>on?gsel.add(r.full):gsel.delete(r.full));gdraw()};$("gq").oninput=()=>gdraw();
async function gconnect(){$("gok").disabled=true;gmsg("Connexion à GitHub…");let r;try{r=await api("ghlist")}catch(e){gmsg(e.message,true);$("gok").disabled=false;$("gok").textContent="Réessayer";return}
  if(!$("gd").open)return;G=r;$("gq").value="";$("g1").hidden=true;$("g2").hidden=false;$("gt").hidden=$("gpl").hidden=!r.repos.length;$("gp").value=r.path;$("gid").hidden=!r.needId;$("gn").value=r.suggest.name;$("ge").value=r.suggest.email;
  const here=r.repos.filter(x=>x.local).length;$("gi").textContent="Connecté au compte « "+r.login+" » : "+plur(r.repos.length,"dépôt","dépôts")+" sur GitHub, dont "+here+" sur cet ordinateur."+(r.repos.length>here?" Cochez ceux que vous voulez copier ici.":"");gdraw();
  gmsg("Recherche des nouveautés en ligne…");try{const f=await api("fetchall");gmsg(f.failed.length?"Impossible de vérifier : "+f.failed.join(", "):"",f.failed.length)}catch(e){gmsg(e.message,true)}loadHome()}
async function gcopy(){const l=G.repos.filter(r=>gsel.has(r.full)),bad=[];let ok=0;grun=true;gstop=false;gdraw();
  try{if(G.needId){await api("ghid",{name:$("gn").value,email:$("ge").value});G.needId=false;$("gid").hidden=true}
    for(const r of l){if(gstop)break;gst.set(r.full,"Copie…");gdraw();gmsg("Copie de « "+r.full+" »…");try{r.local=(await api("ghclone",{full:r.full,path:$("gp").value.trim().replace(/^"|"$/g,"")})).repo;gst.delete(r.full);gsel.delete(r.full);ok++}catch(e){gst.set(r.full,"Échec");bad.push(r.full+" : "+e.message.split("\n")[0])}gdraw()}
    gmsg((ok?plur(ok,"dépôt copié","dépôts copiés")+". ":l.length?"":"C'est enregistré. ")+(gstop?"Copie arrêtée. ":"")+(bad.length?"\nÉchec :\n"+bad.join("\n"):""),bad.length)}catch(e){gmsg(e.message,true)}
  grun=false;gdraw();loadHome()}
$("gok").onclick=()=>G?gcopy():gconnect();
$("gno").onclick=()=>{if(grun){gstop=true;gmsg("Arrêt après la copie en cours…");return}$("gd").close()};
$("gd").oncancel=e=>{if(grun)e.preventDefault()};$("gd").onclose=()=>{api("asked").catch(()=>{});if(!S)run(()=>start())};
const short=l=>l.slice(0,12).map(p=>"  • "+p).join("\n")+(l.length>12?"\n  … et "+(l.length-12)+" autres":"");
async function syncRepo(){const p=repo,t=S.title,note=(m,c="")=>{$("gs").hidden=false;$("gs").className=c;$("gs").textContent="« "+t+" » : "+m};note("synchronisation en cours…","warn");
  try{let r=await api("sync",{repo:p}),n=0;
    while(r.confirm&&n++<3){const c=r.confirm;if(!await ask("Synchroniser « "+t+" » va supprimer des fichiers.\n"+(c.local.length?"\nDe cet ordinateur, car ils ont été supprimés sur GitHub :\n"+short(c.local)+"\n":"")+(c.remote.length?"\nDe GitHub, car vous les avez supprimés ici :\n"+short(c.remote)+"\n":"")+"\nContinuer ?")){
        note("rien n'a été modifié. "+(c.local.length?"Pour remettre ces fichiers sur GitHub, utilisez « Vérifier le serveur ». ":"")+(c.remote.length?"Pour retrouver ici les fichiers supprimés, utilisez « Récupérer des fichiers disparus ».":""),"warn");return}
      r=await api("sync",{repo:p,ok:c})}
    if(r.confirm)throw Error("Le contenu en ligne change en ce moment. Réessayez dans un instant.");
    if(repo===p)render(r.state);if(r.failed){note("synchronisation interrompue.\n"+r.failed,"bad");return}
    if(r.skip){note("pas encore relié à GitHub. Utilisez « Réglages » pour le créer en ligne.","warn");return}
    const k=r.state.files.length,done=[r.pulled?plur(r.pulled,"nouveauté récupérée","nouveautés récupérées"):"",r.pushed?plur(r.pushed,"enregistrement envoyé","enregistrements envoyés"):""].filter(Boolean).join(", ");
    note((done||"déjà synchronisé")+"."+(k?"\n"+(k>1?k+" changements ne sont pas encore enregistrés":"1 changement n'est pas encore enregistré")+", donc pas envoyé"+(k>1?"s":"")+". Allez dans l'onglet « Changements ».":""),k?"warn":"")}
  catch(e){note(e.message,"bad")}}
$("hsync").onclick=()=>{gopen();gconnect()};
$("sync").onclick=async()=>{gopen();$("gok").disabled=true;await syncRepo();if($("gd").open)gconnect()};
const OPEN={create:()=>run(async()=>{const p=(await api("place")).path;dialog("Créer un nouveau dépôt","Créer",[["name","Nom du dépôt","","ex. : mon-site"],["path","Placer dans",p,"Dossier de destination"]],async d=>{
  d.path=d.path.trim().replace(/^"|"$/g,"");if(d.gh&&!slug(d.name))throw Error("Ce nom ne peut pas être utilisé sur GitHub. Utilisez des lettres, des chiffres et des tirets.");
  const r=await api("create",{name:d.name,path:d.path});await open(r.repo);if(!d.gh){settings(true);return}
  let g;try{g=await github(d.name,d.private)}catch(e){throw Error("Le dépôt est créé sur votre ordinateur, mais pas sur GitHub.\n"+e.message+"\nPour réessayer : « Réglages », puis « Créer ce dépôt sur GitHub ».")}done(g)},visibility(true))}),
 add:()=>dialog("Ajouter un dépôt depuis mon ordinateur","Ajouter",[["path","Chemin du dossier ou du fichier","",""]],async d=>{d.path=d.path.trim().replace(/^"|"$/g,"");let r=await api("add",d);
  if(r.needInit){if(!await ask("Ce dossier n'est pas encore suivi par Git :\n"+r.folder+"\n\nCommencer à le suivre ?"))return;r=await api("add",{...d,init:true})}await open(r.repo);if(r.file)await take([r.file]);if(r.new)settings(true)}),
 clone:()=>dialog("Copier depuis une adresse","Copier",[["url","Adresse du dépôt","","https://github.com/nom/projet.git"],["path","Placer dans","","Dossier de destination"]],async d=>{say("Copie en cours…","info");await open((await api("clone",d)).repo);settings(true)})};
document.querySelectorAll("[data-open]").forEach(b=>b.onclick=()=>{$("ad").close();OPEN[b.dataset.open]()});
const slug=t=>t.normalize("NFD").replace(/[\u0300-\u036f]/g,"").replace(/[^\w.-]+/g,"-").replace(/^-+|-+$/g,"");
function visibility(check){const d=el("div"),f=el("fieldset","vis"),h=el("p","slug");f.append(el("legend","","Qui peut le voir ?"));
  for(const[v,t]of[["1","Privé : vous seul"],["","Public : tout le monde"]]){const l=el("label"),i=el("input");i.type="radio";i.name="private";i.value=v;i.checked=!!v;l.append(i,t);f.append(l)}
  if(check){const l=el("label","chk"),i=el("input");i.type="checkbox";i.name="gh";i.value="1";i.checked=true;i.onchange=()=>{f.hidden=h.hidden=!i.checked};l.append(i,"Créer aussi ce dépôt sur GitHub");d.append(l)}
  d.append(h,f);setTimeout(()=>{const n=$("form").elements.name;if(!n)return;const u=()=>{h.textContent="Nom sur GitHub : "+(slug(n.value)||"…")};n.oninput=u;u();n.focus()});return d}
async function github(name,priv){const o={repo,name,private:!!priv};say("Création sur GitHub… Une fenêtre de connexion peut s'ouvrir.","info");let r=await api("github",o);
  if(r.exists){say("");if(!await ask("« "+r.exists+" » existe déjà sur votre compte GitHub.\n\nRelier ce projet au dépôt existant ? Pour utiliser un autre nom, annulez."))throw Error("Rien n'a été créé sur GitHub, car le nom « "+r.exists+" » est déjà pris. Choisissez un autre nom.");o.link=true;r=await api("github",o);r.linked=true}
  render(r.state);say("");return r}
const done=r=>settings(true,r.suggest,(r.linked?"Le projet est relié à « "+r.full+" »":"« "+r.full+" » est créé sur GitHub")+(r.private?" (privé).":" (public).")+" Vérifiez votre nom et votre courriel : ils accompagnent chaque enregistrement.");
function ghDialog(first,name){dialog("Créer sur GitHub","Créer",[["name","Nom du dépôt",name||S.title,""]],async d=>{done(await github(d.name,d.private))},visibility(false))}
function settings(first,sug,note){let x;const prefWrap=()=>{const w=el("div","prefwrap");if(x)w.append(x);w.append($("prefs"));return w};if(!first){x=el("button","","Retirer ce projet de la liste");x.type="button";x.onclick=()=>{$("dlg").close();run(()=>forget(repo,S.title))}}
  if(!S.remote){const g=el("div","gh"),b=el("button","","Créer ce dépôt sur GitHub");b.type="button";b.onclick=()=>{$("dlg").close();ghDialog(first)};
    g.append(b,el("span","","L'adresse sera remplie pour vous."));if(x)g.append(x);x=g}
  dialog(first?"Réglages de « "+S.title+" »":"Réglages du projet","Enregistrer",[["title","Nom affiché dans l'application",S.title,base(repo),1],["remote","Adresse du dépôt sur GitHub ou un autre serveur",S.remote,"https://github.com/nom/projet.git",1],["name","Votre nom",S.name||(sug?sug.name:""),"",1],["email","Votre courriel",S.email||(sug?sug.email:""),"",1],["backupdir","Répertoire de sauvegarde",S.backup||"","Dossier où « Enregistrer sur mon ordinateur » s'ouvre",1],["ghuser","Compte GitHub pour ce projet (vide : votre compte habituel)",S.ghuser||"","Nom du compte, par exemple : nordily",1]],
    d=>act("settings",d,first?"Le dépôt est prêt.":"Réglages enregistrés."),prefWrap(),note?note:first?"Le dépôt est ajouté. Vérifiez ces réglages avant votre premier envoi. Votre nom et votre courriel accompagnent chaque enregistrement.":"",first?"Plus tard":"Annuler")}
$("settings").onclick=()=>{settings(false);setTimeout(ghAccList,0)};$("brpurge").onclick=()=>brPurge();
async function ghAccList(){const i=document.querySelector("#dlg [name=ghuser]");if(!i)return;let l=$("ghaccs");if(!l){l=document.createElement("datalist");l.id="ghaccs";document.body.append(l)}i.setAttribute("list","ghaccs");i.autocomplete="off";
  try{const r=await api("ghaccounts",{});l.replaceChildren(...r.accounts.map(a=>new Option(a,a)))}catch{}}
/* L'en-tête du fichier affiché garde la largeur visible de la zone, même quand les lignes sont longues. */
try{new ResizeObserver(()=>$("diff").style.setProperty("--bw",$("diff").parentElement.clientWidth+"px")).observe($("diff").parentElement)}catch(e){}
/* Annuler et refaire la dernière action */
function undoNow(redo){if(!repo||!S)return;run(async()=>{const r=await api(redo?"redoaction":"undoaction",{repo});render(r.state);LS.clear();files();diff();loadTracked();
  if(redo)say("C'est refait : "+r.done+".");else{if(r.redo)REDOP=r.done;say("C'est annulé : "+r.done+"."+(r.redo?" Pour le refaire : Maj + Ctrl + Z.":""),"info")}})}
$("msgundo").onclick=()=>undoNow(false);$("msgredo").onclick=()=>undoNow(true);
/* Raccourcis clavier */
document.addEventListener("keydown",e=>{if(!(e.ctrlKey||e.metaKey)||e.altKey||!repo||!S||busy||document.querySelector("dialog[open]"))return;
  const typing=!!(e.target.closest&&e.target.closest("input,textarea,select,[contenteditable]")),k=(e.key||"").toLowerCase(),go=f=>{e.preventDefault();f()};
  if(k==="z"&&!typing)return go(()=>undoNow(e.shiftKey));if(k==="y"&&!typing)return go(()=>undoNow(true));
  if(!e.shiftKey&&["1","2","3","4"].includes(e.key))return go(()=>$(["t3","t1","t2","t4"][+e.key-1]).click());
  if(k==="b"&&!e.shiftKey)return go(()=>$("brbtn").click());
  if(k==="p")return go(()=>{const b=$(e.shiftKey?"pull":"push");if(!b.disabled)b.click()});
  if(k==="g"&&!e.shiftKey)return go(()=>{$("t1").click();setTimeout(()=>$("message").focus(),80)});
  if(k==="f"&&e.shiftKey)return go(()=>openFile(".","reveal"));
  if(e.key==="/"||e.key===":")return go(()=>hopen(GKEYS()))});
const GKEYS=()=>GS("gs-raccourcis");
/* Arrêter un envoi, une récupération ou une copie */
$("bstop").onclick=()=>{STOPPED=true;$("bstop").hidden=true;api("cancel",{}).catch(()=>{})};
/* Regarder sur GitHub toutes les 20 minutes */
let AF=(()=>{try{return localStorage.getItem("sloop-autofetch")!=="0"}catch(e){return true}})(),AFT=Date.now()-19*60000,AFR="";$("gfetch").checked=AF;
$("gfetch").onchange=()=>{AF=$("gfetch").checked;try{localStorage.setItem("sloop-autofetch",AF?"1":"0")}catch(e){}};
setInterval(async()=>{if(!AF||!repo||!S||!S.remote||busy||document.hidden||document.querySelector("dialog[open]"))return;if(AFR!==repo){AFR=repo;AFT=Date.now()-19*60000}if(Date.now()-AFT<20*60000)return;AFT=Date.now();
  const r0=repo,b0=S.behind||0;try{const r=await api("fetch",{repo:r0,quiet:true});if(r0!==repo||busy||document.querySelector("dialog[open]")||!r.state)return;render(r.state);const n=(r.state.behind||0)-b0;
    if(n>0)say((r.state.behind===1?"1 nouvel enregistrement est sur GitHub.":r.state.behind+" nouveaux enregistrements sont sur GitHub.")+" Cliquez sur « Récupérer » pour les recevoir.","info")}catch{}},30000);
/* Co-auteurs */
let COA=[],CAP=[];const coKey=x=>x.email.toLowerCase();
function coDraw(){const l=$("coal");$("coab").textContent="Co-auteurs"+(COA.length?" ("+COA.length+")":"");l.hidden=!COA.length;
  l.replaceChildren(el("span","coh","Avec :"),...COA.map(x=>{const c=el("span","coc",x.name),b=el("button","","✕");b.type="button";b.title="Retirer "+x.name;b.setAttribute("aria-label","Retirer "+x.name);b.onclick=e=>{e.preventDefault();COA=COA.filter(y=>coKey(y)!==coKey(x));coDraw()};c.append(b);return c}))}
function caDraw(){const all=[...CAP];for(const x of COA)if(!all.some(y=>coKey(y)===coKey(x)))all.push(x);
  $("cal").replaceChildren(...(all.length?all.map(x=>{const l=el("label","cap"),i=el("input");i.type="checkbox";i.checked=COA.some(y=>coKey(y)===coKey(x));i.onchange=()=>{COA=i.checked?[...COA,x]:COA.filter(y=>coKey(y)!==coKey(x));coDraw()};l.append(i,el("span","",x.name),el("small",""," "+x.email));return l}):[el("p","tnote","Personne d'autre n'a encore enregistré dans ce dépôt. Ajoutez une personne ci-dessous.")]))}
$("coab").onclick=e=>{e.preventDefault();$("canew").value="";caDraw();$("cad").showModal();api("people",{repo}).then(r=>{CAP=r.people||[];caDraw()}).catch(()=>{})};
$("caadd").onclick=()=>{const m=$("canew").value.match(/^\s*([^<>]+?)\s*<([^\s<>@]+@[^\s<>@]+)>\s*$/);if(!m){$("canew").focus();return say("Écrivez le nom puis le courriel entre < >, par exemple : Marie Tremblay <marie@exemple.com>","err")}
  const x={name:m[1],email:m[2]};if(!COA.some(y=>coKey(y)===coKey(x)))COA.push(x);if(!CAP.some(y=>coKey(y)===coKey(x)))CAP.push(x);$("canew").value="";caDraw();coDraw()};
$("canew").onkeydown=e=>{if(e.key==="Enter"){e.preventDefault();$("caadd").click()}};$("caclear").onclick=()=>{COA=[];caDraw();coDraw()};$("cano").onclick=()=>$("cad").close();
/* Vues des changements : boutons de la fenêtre Comparer */
$("tvws").onclick=()=>setView({ws:!VW.ws});$("tvctx").onclick=()=>setView({ctx:vwNext()});$("tvnorm").onclick=()=>setView({ws:false,ctx:3});
/* Thème clair, sombre ou automatique */
const THN={auto:"Thème : automatique (comme Windows)",light:"Thème : clair",dark:"Thème : sombre"};
function themeDraw(){const t=document.documentElement.dataset.theme||"auto";$("theme").title=$("theme").dataset.tb=THN[t]+"\n"+"Cliquez pour changer.";$("theme").setAttribute("aria-label",THN[t]);$("theme").dataset.fix="1";$("theme").dataset.t=t}
$("theme").onclick=()=>{const t={auto:"light",light:"dark",dark:"auto"}[document.documentElement.dataset.theme||"auto"];document.documentElement.dataset.theme=t;themeDraw();api("theme",{theme:t}).catch(()=>{});say(THN[t]+".")};themeDraw();
/* Nouvelle version de Sloop */
let UPV=null;function updShow(r){UPV=r;$("gupd").checked=!r.off;if(!r.newer)return;$("updt").textContent="Une nouvelle version de Sloop est disponible : "+r.latest+" (vous avez "+r.current+").";$("updbar").hidden=false}
$("updgo").onclick=()=>{if(UPV&&UPV.url)api("web",{url:UPV.url}).catch(e=>say(e.message,"err"))};$("updlater").onclick=()=>{$("updbar").hidden=true};
$("updskip").onclick=()=>{$("updbar").hidden=true;if(UPV)api("newverset",{skip:UPV.latest}).catch(()=>{})};
$("gupd").onchange=()=>api("newverset",{off:!$("gupd").checked}).catch(()=>{});
$("gupdnow").onclick=()=>run(async()=>{const r=await api("newver",{force:true});updShow(r);if(r.newer)$("helpd").close();else if(r.latest)say("Vous avez la dernière version de Sloop ("+r.current+").");else say("Impossible de savoir s'il existe une nouvelle version. Vérifiez votre connexion internet.","err")});
setTimeout(()=>api("newver",{}).then(updShow).catch(()=>{}),1500);
/* Demandes de fusion sur GitHub */
let PRK="",PRD=null,PRT=0,COR="";
const PRC={ok:["ok","✓ Vérifications réussies"],fail:["bad","✗ Vérifications échouées"],run:["run","Vérifications en cours…"],none:["","Aucune vérification"]};
const PRR={approved:["ok","✓ Approuvée"],changes:["bad","Changements demandés"],commented:["","Commentée"],waiting:["","En attente de relecture"]};
function prCount(){const n=PRD?PRD.length:0;$("prbtn").textContent="Demandes de fusion"+(n?" ("+n+")":"");$("prbtn").classList.toggle("alert",!!(PRD&&PRD.some(x=>x.checks==="fail"||x.review==="changes")))}
function prDraw(){const l=$("prl");if(!PRD){l.replaceChildren(el("p","tnote","Chargement…"));return}
  if(!PRD.length){l.replaceChildren(el("p","tnote","Aucune demande de fusion ouverte. Pour en créer une : ouvrez « Branches », puis « Demande de fusion sur GitHub » à côté de la branche."));return}
  l.replaceChildren(...PRD.map(x=>{const r=el("div","prrow"),t=el("div","prtxt"),h=el("b","","n° "+x.number+" · "+x.title),m=el("small","",x.branch+"  →  "+x.base+" · "+x.author+" · "+x.updated),c=el("div","prchips");
    const chip=(a,txt)=>el("span","prc "+a,txt),[ca,ct]=PRC[x.checks]||PRC.none,[ra,rt]=PRR[x.review]||PRR.waiting;
    c.append(chip(ca,ct+(x.checks==="fail"?" ("+x.counts.fail+" sur "+(x.counts.ok+x.counts.fail+x.counts.run)+")":x.checks==="ok"?" ("+x.counts.ok+")":"")),chip(ra,rt));if(x.draft)c.append(chip("","Brouillon"));
    const b=el("button","","Ouvrir sur GitHub");b.type="button";b.onclick=()=>api("web",{url:x.url}).catch(e=>say(e.message,"err"));t.append(h,m,c);r.append(t,b);return r}))}
function prNotice(list){const k="sloop-pr-"+PRK;let old=null;try{old=JSON.parse(localStorage.getItem(k)||"null")}catch{}
  const now={};for(const x of list)now[x.number]={c:x.checks,r:x.review};try{localStorage.setItem(k,JSON.stringify(now))}catch{}
  if(!old)return;const out=[];for(const x of list){const o=old[x.number],n="n° "+x.number+" "+"« "+x.title+" »";
    if(!o){out.push("Nouvelle demande de fusion : "+n+".");continue}
    if(x.checks!==o.c&&x.checks==="fail")out.push("Demande de fusion "+n+" : les vérifications ont échoué.");
    else if(x.checks!==o.c&&x.checks==="ok"&&o.c!=="none")out.push("Demande de fusion "+n+" : les vérifications ont réussi.");
    if(x.review!==o.r&&x.review==="approved")out.push("Demande de fusion "+n+" : elle a été approuvée.");
    else if(x.review!==o.r&&x.review==="changes")out.push("Demande de fusion "+n+" : des changements sont demandés.");
    else if(x.review!==o.r&&x.review==="commented")out.push("Demande de fusion "+n+" : un commentaire est arrivé.")}
  if(out.length)say(out.join("\n"),"info")}
async function prPoll(quiet){if(!PRK||!repo)return;const k=PRK,r0=repo;try{const r=await api("pulls",{repo:r0,quiet});if(k!==PRK)return;PRD=r.pulls;PRT=Date.now();prCount();prNotice(PRD);if($("prd").open)prDraw()}catch(e){if(!quiet)throw e}}
$("prbtn").onclick=()=>{prDraw();$("prd").showModal();run(()=>prPoll(false))};$("prre").onclick=()=>run(()=>prPoll(false));$("prno").onclick=()=>$("prd").close();
$("prall").onclick=()=>{if(PRK)api("web",{url:"https://github.com/"+PRK+"/pulls"}).catch(e=>say(e.message,"err"))};
setInterval(()=>{if(PRK&&repo&&!document.hidden&&!busy&&Date.now()-PRT>290000)prPoll(true)},30000);
/* Glisser des fichiers depuis l'Explorateur */
let DZN=0;const dzFiles=e=>e.dataTransfer&&[...e.dataTransfer.types].includes("Files");
const dzDir=()=>tab===3&&PX.data&&PX.data.path?PX.data.path:"";
const dzName=()=>{const d=dzDir(),root=S&&S.repo||"";return d&&d!==root?d.slice(root.length).replace(/^[\\\/]+/,""):""};
document.addEventListener("dragenter",e=>{if(!dzFiles(e))return;e.preventDefault();DZN++;if(!repo||!S||document.querySelector("dialog[open]"))return;const n=dzName();$("dropt").textContent=n?"Dans le dossier : "+n:"Dans le dossier principal du projet";$("dropz").hidden=false});
document.addEventListener("dragover",e=>{if(!dzFiles(e))return;e.preventDefault();e.dataTransfer.dropEffect=repo&&S&&!document.querySelector("dialog[open]")?"copy":"none"});
document.addEventListener("dragleave",e=>{if(!dzFiles(e))return;if(--DZN<=0){DZN=0;$("dropz").hidden=true}});
async function dzWalk(entry,pre,out){if(out.length>5000)throw Error("Trop de fichiers d'un coup (plus de 5 000). Ajoutez-les en plusieurs fois.");
  if(entry.isFile){const f=await new Promise((ok,ko)=>entry.file(ok,ko));out.push({path:pre+entry.name,file:f});return}
  if(entry.isDirectory){if(entry.name===".git")return;const rd=entry.createReader();for(;;){const l=await new Promise((ok,ko)=>rd.readEntries(ok,ko));if(!l.length)break;for(const x of l)await dzWalk(x,pre+entry.name+"/",out)}}}
const dz64=f=>new Promise((ok,ko)=>{const r=new FileReader();r.onload=()=>{const t=String(r.result);ok(t.slice(t.indexOf(",")+1))};r.onerror=()=>ko(Error("Impossible de lire « "+f.name+" »."));r.readAsDataURL(f)});
document.addEventListener("drop",e=>{if(!dzFiles(e))return;e.preventDefault();DZN=0;$("dropz").hidden=true;
  if(!repo||!S)return say("Ouvrez d'abord un projet, puis glissez vos fichiers dans la fenêtre.","err");if(document.querySelector("dialog[open]"))return;
  const ents=[...e.dataTransfer.items].map(i=>i.webkitGetAsEntry&&i.webkitGetAsEntry()).filter(Boolean),plain=ents.length?[]:[...e.dataTransfer.files];
  run(async()=>{const list=[];for(const x of ents)await dzWalk(x,"",list);for(const f of plain)list.push({path:f.name,file:f});
    if(!list.length)throw Error("Aucun fichier à ajouter (un dossier vide ne peut pas être ajouté).");
    const tot=list.reduce((a,x)=>a+x.file.size,0);if(tot>400*1024*1024)throw Error("Ces fichiers sont trop gros pour être glissés d'un coup (plus de 400 Mo). Utilisez « Ajouter des fichiers ou des dossiers ».");
    const dir=dzDir(),r0=repo,ck=await api("drop",{repo:r0,dir,files:list.map(x=>({path:x.path})),check:true});let over=false;
    if(ck.exists.length){over=await ask("Ces fichiers existent déjà dans le projet :\n"+ck.exists.slice(0,15).join("\n")+(ck.exists.length>15?"\n… et "+(ck.exists.length-15)+" autres":"")+"\n\nLes remplacer ? Sloop garde une copie des anciens dans la corbeille de l'application.\n(Annuler : seuls les nouveaux fichiers sont ajoutés.)")}
    let last=null,n=0,batch=[],size=0;const send=async()=>{if(!batch.length)return;last=await api("drop",{repo:r0,dir,files:batch,overwrite:over});n+=last.count;batch=[];size=0};
    for(const x of list){if(!over&&ck.exists.includes((ck.dir?ck.dir+"/":"")+x.path))continue;batch.push({path:x.path,data:await dz64(x.file)});size+=x.file.size;if(size>20*1024*1024||batch.length>=200)await send()}await send();
    if(!last){say("Rien n'a été ajouté : ces fichiers sont déjà dans le projet.","info");return}
    if(r0===repo){render(last.state);for(const p of last.select||[])sel.add(p);files();loadTracked()}
    const where=last.dir?" (dossier « "+last.dir+" »)":"";say((n===1?"1 fichier ajouté au projet"+where+".":n+" fichiers ajoutés au projet"+where+".")+" Enregistrez-les dans l'onglet « Changements »."+(last.trash?"\nCopie des anciens fichiers : "+last.trash:""))})});
const GUIDE=__GUIDE__;const gshow=(k,sec)=>{const g=GUIDE[k]||GUIDE.fr;$("gtitle").textContent=g.title;$("gtoc").innerHTML=g.toc;$("gbody").innerHTML=g.body;$("gbody").lang=k;document.querySelectorAll(".glang button").forEach(b=>b.setAttribute("aria-pressed",b.dataset.g===k));const t=sec&&$("gbody").querySelector("#gs"+sec);requestAnimationFrame(()=>{$("gbody").scrollTop=t?t.offsetTop-$("gbody").offsetTop:0})};document.querySelectorAll(".glang button").forEach(b=>b.onclick=()=>gshow(b.dataset.g));$("gtoc").onclick=e=>{const a=e.target.closest("a");if(!a)return;e.preventDefault();const t=$("gbody").querySelector(a.getAttribute("href"));if(t)$("gbody").scrollTop=t.offsetTop-$("gbody").offsetTop};const hopen=sec=>{if($("helpd").open)return gshow(document.querySelector(".glang button[aria-pressed=true]").dataset.g,sec);gshow("__LANG__",sec);$("helpd").showModal()};$("upd").onclick=()=>run(async()=>{const o={repo,paths:[...PX.sel.keys()]};let r=await api("update",o);if(r.exists){const x=r.exists;if(!await ask("Ces fichiers ont aussi été modifiés dans le projet, sans être enregistrés :\n"+x.slice(0,15).join("\n")+(x.length>15?"\n… et "+(x.length-15)+" autres":"")+"\n\nLes remplacer par la nouvelle version ?"))return;o.overwrite=true;r=await api("update",o)}PX.sel.clear();if(tab!==1)$("t1").onclick();render(r.state);sel=new Set(r.select);if(r.select.length)cur=r.select[0];files();diff();say(r.copied===1?"1 fichier mis à jour depuis son emplacement d'origine. Enregistrez-le dans l'onglet « Changements ».":r.copied+" fichiers mis à jour depuis leur emplacement d'origine. Enregistrez-les dans l'onglet « Changements ».");loadTracked()});addEventListener("focus",()=>{if(repo&&S&&!busy&&!document.querySelector("dialog[open]"))loadTracked()});document.addEventListener("visibilitychange",()=>{if(!document.hidden&&repo&&S&&!busy&&!document.querySelector("dialog[open]"))loadTracked()});setInterval(async()=>{if(!repo||!S||busy||document.hidden||tab!==3||document.querySelector("dialog[open]"))return;try{const r=repo,rr=await api("tracked",{repo:r});if(r===repo&&!busy&&JSON.stringify(rr.updates||[])!==JSON.stringify([...U]))loadTracked()}catch{}},10000);async function revert(c){if(!await ask("Remettre tout le projet comme il était le "+c.date+" ?\n\n« "+c.subject+" »\n\nLes fichiers ajoutés depuis iront dans la corbeille de l'application. Rien n'est perdu : l'historique garde tout.\nEnsuite, enregistrez et envoyez pour garder ce retour en arrière."))return;run(async()=>{const r=await api("revert",{repo,hash:c.hash});if(r.error)throw new Error(r.error);if(tab!==1)$("t1").onclick();render(r.state);files();diff();say("Le projet est revenu à cette version. Vérifiez les changements, puis enregistrez-les pour garder ce retour en arrière.")})}let BR=null;
async function brOpen(){try{BR=await api("branches",{repo})}catch(e){return say(e.message,"err")}brDraw();if(!$("brd").open)$("brd").showModal()}
function brBtn(t,cls,f){const b=el("button","lnk"+(cls?" "+cls:""),t);b.type="button";b.onclick=f;return b}
async function brPurge(){const b=BR,l=b.local.filter(x=>x.merged&&!x.current&&x.name!==b.default);if(!l.length)return;
  if(!await ask("Supprimer ces "+l.length+" branches déjà fusionnées dans « "+(b.current||"")+" » ?\n\n"+l.map(x=>x.name).slice(0,20).join("\n")+(l.length>20?"\n…":"")+"\n\nLeur travail est déjà dans la branche actuelle : rien n'est perdu. Ctrl + Z les remet."))return;
  const up=l.some(x=>x.upstream),rem=up&&await ask("Les supprimer aussi sur GitHub ?\n\nOK : aussi sur GitHub (cela ne pourra pas être annulé avec Ctrl + Z).\nAnnuler : seulement sur cet ordinateur.");
  $("brd").close();run(async()=>{const r=await act("brpurge",{branches:l.map(x=>x.name),remote:rem});say((r.deleted.length===1?"1 branche supprimée":r.deleted.length+" branches supprimées")+(r.remote.length?" (aussi sur GitHub : "+r.remote.length+")":"")+"."+(r.kept.length?"\nGardées, car pas encore fusionnées : "+r.kept.join(", "):""))})}
function brDraw(){const b=BR,cur=b.current||"";$("brcur").textContent="Branche actuelle : "+(cur||"(aucune branche)");
  {const n=b.local.filter(x=>x.merged&&!x.current&&x.name!==b.default).length,p=$("brpurge");p.hidden=!n;p.textContent="Supprimer les branches déjà fusionnées ("+n+")"}
  const rows=b.local.map(x=>{const r=el("div","brrow"+(x.current?" now":"")),t=el("div","brtxt"),n=el("b","",x.name);t.append(n);
    if(x.current)t.append(el("span","brtag now","actuelle"));if(x.merged)t.append(el("span","brtag","Déjà fusionnée"));
    if(x.ahead)t.append(el("span","brtag up",x.ahead+" à envoyer"));if(x.behind)t.append(el("span","brtag",x.behind+" à recevoir"));
    if(!x.upstream&&b.remote_name)t.append(el("span","brtag","Pas encore sur GitHub"));
    t.append(el("small","",(x.date?x.date+" · ":"")+(x.subject||"")));const a=el("div","bract");
    if(!x.current){a.append(brBtn("Aller sur cette branche","",()=>{$("brd").close();run(()=>act("switch",{branch:x.name},"Vous êtes sur « "+x.name+" »."))}));
      if(cur&&!x.merged)a.append(brBtn("Fusionner ici","strong",()=>brMerge(x.name,cur)))}
    {const m=(S&&S.remote||"").match(/github\.com[:\/]([\w.-]+)\/([\w.-]+?)(?:\.git)?\/?$/);if(m&&x.upstream&&x.name!==b.default)a.append(brBtn("Demande de fusion sur GitHub","",()=>api("web",{url:"https://github.com/"+m[1]+"/"+m[2]+"/compare/"+encodeURIComponent(x.name)+"?expand=1"}).then(()=>say("La page « Demande de fusion » de GitHub s'ouvre dans votre navigateur.")).catch(e=>say(e.message,"err"))))}
    a.append(brBtn("Renommer","",()=>brRename(x.name)));if(!x.current)a.append(brBtn("Supprimer","del",()=>brDelete(x)));r.append(t,a);return r});
  const out=[...rows];if(b.remote.length){out.push(el("h4","brh","Seulement sur GitHub"));for(const x of b.remote){const r=el("div","brrow"),t=el("div","brtxt");t.append(el("b","",x.name),el("small","",(x.date?x.date+" · ":"")+(x.subject||"")));
    const a=el("div","bract");a.append(brBtn("Récupérer cette branche","strong",()=>{$("brd").close();run(async()=>{const r2=await api("brget",{repo,branch:x.name});render(r2.state);say("Vous êtes sur « "+x.name+" ».")})}),
      brBtn("Supprimer sur GitHub","del",async()=>{if(!await ask("Supprimer cette branche sur GitHub ?\n\n"+x.name+"\n\nPersonne ne pourra plus la récupérer."))return;run(async()=>{const r2=await api("brdelete",{repo,branch:x.name,remote:true});render(r2.state);say("La branche est supprimée.");brOpen()})}));r.append(t,a);out.push(r)}}
  $("brlist").replaceChildren(...out)}
async function brMerge(n,cur){if(!await ask("Fusionner cette branche dans la branche actuelle ?\n\n"+n+"  →  "+cur+"\n\nSes enregistrements seront ajoutés à la branche actuelle. Ensuite, cliquez sur « Envoyer » pour les mettre sur GitHub."))return;$("brd").close();
  run(async()=>{const r=await api("brmerge",{repo,branch:n});render(r.state);
    if(r.uptodate)say("La branche actuelle contient déjà tout cela : rien à fusionner."+(r.online?" (Vérifié aussi sur GitHub.)":""));
    else if(r.conflict){if(tab!==1)$("t1").onclick();say("Des fichiers sont en conflit. Corrigez les fichiers marqués « Conflit » dans « Changements », puis enregistrez. Pour tout annuler : « Annuler la fusion en cours ».","err")}
    else say("La fusion est faite. Cliquez sur « Envoyer » pour la mettre sur GitHub."+(r.online?" Les derniers changements de GitHub ont été pris aussi.":S.remote?" GitHub n'a pas pu être joint : seule la version de l'ordinateur a été fusionnée.":""))})}
async function brRename(n){const t=await askText("Nouveau nom de la branche :",n);if(!t||t.trim()===n)return;run(async()=>{const r=await api("brrename",{repo,branch:n,to:t.trim()});render(r.state);say("La branche est renommée. Le prochain envoi la mettra sur GitHub sous ce nom.");brOpen()})}
async function brDelete(x){if(!await ask("Supprimer cette branche de l'ordinateur ?\n\n"+x.name))return;
  run(async()=>{const remote=!!x.upstream&&await ask("Supprimer aussi cette branche sur GitHub ?\n\n"+x.name);let r=await api("brdelete",{repo,branch:x.name,remote});
    if(r.unmerged){if(!await ask("Cette branche a des enregistrements qui ne sont dans aucune autre branche. Ils seront perdus.\n\nLa supprimer quand même ?"))return;r=await api("brdelete",{repo,branch:x.name,remote,force:true})}
    render(r.state);say("La branche est supprimée.");brOpen()})}
$("brbtn").onclick=()=>brOpen();$("brno").onclick=()=>$("brd").close();$("brnew").onclick=()=>{$("brd").close();$("branch").value="new";$("branch").onchange()};
let PC=[],PN=0;
function pushDraw(){$("pushintro").textContent="Cochez les enregistrements à envoyer sur la branche « "+(S.branch||"")+" ». Les plus anciens partent d'abord : cocher un enregistrement coche aussi ceux d'avant.";
  $("pushlist").replaceChildren(...PC.map((c,i)=>{const r=el("label","pushrow"),k=el("input");k.type="checkbox";k.checked=i>=PC.length-PN;
    k.onchange=()=>{PN=k.checked?PC.length-i:PC.length-i-1;pushDraw()};const t=el("div","brtxt");t.append(el("b","",c.subject||"(sans message)"),el("small","",c.author+", "+c.date+", "+c.short));
    const f=el("ul","pushf");for(const x of c.files)f.append(el("li","st-"+x.state,(x.state==="A"?"+ ":x.state==="D"?"− ":x.state==="R"?"→ ":"~ ")+x.path));if(c.more)f.append(el("li","",c.more===1?"… et 1 autre fichier":"… et "+c.more+" autres fichiers"));
    t.append(f);r.append(k,t);return r}));
  $("pushsum").textContent=PN===PC.length?(PN===1?"1 enregistrement sera envoyé.":PN+" enregistrements seront envoyés."):PN?PN+" sur "+PC.length+" seront envoyés ; les autres restent sur votre ordinateur.":"Cochez au moins un enregistrement.";
  $("pushok").disabled=!PN;pushCheck()}
$("pushno").onclick=()=>{$("pushd").close();PN=0};
$("pushok").onclick=()=>{const c=PC[PC.length-PN];if(!c)return;$("pushd").close();const all=PN===PC.length;PN=0;
  run(()=>act("push",{upto:c.hash},all?"C'est envoyé.":"Les enregistrements choisis sont envoyés. Les autres restent sur votre ordinateur."))};
let TL=null,TREM=null,TCMP=null;
const tb=(t,f,c="",tip="")=>{const b=el("button",c,t);b.type="button";b.onclick=f;if(tip){b.title=b.dataset.tb=tip;b.dataset.fix="1"}return b};
const tcard=(id,title,desc)=>{const c=el("section","tcard");c.id=id;const h=el("h3","",title);c.append(h);if(desc)c.append(el("p","tdesc",desc));return c};
const trow=(main,sub,...bt)=>{const r=el("div","trow"),t=el("div","ttxt");t.append(el("b","",main));if(sub)t.append(el("small","",sub));r.append(t,...bt.filter(Boolean));return r};
const tempty=t=>el("p","tnone",t);
function tfiles(on){const files=(S&&S.files)||[],box=el("div","tfiles"),ks=[];
  for(const f of files){const lab=el("label","tfile"),k=el("input");k.type="checkbox";k.checked=on;k.dataset.p=f.path;lab.append(k,el("span","tfp",f.path),el("span","tag "+f.state,({nouveau:"Nouveau",modifie:"Modifié",supprime:"Supprimé",renomme:"Renommé",conflit:"Conflit"})[f.state]||f.state));box.append(lab);ks.push(k)}
  const all=el("div","tfall");if(files.length>1){const a=el("button","lnk","Tout cocher"),z=el("button","lnk","Tout décocher");a.type=z.type="button";a.onclick=()=>{ks.forEach(k=>k.checked=true);box.dispatchEvent(new Event("change"))};z.onclick=()=>{ks.forEach(k=>k.checked=false);box.dispatchEvent(new Event("change"))};all.append(a,z)}
  return{box,all,ks,picked:()=>ks.filter(k=>k.checked).map(k=>k.dataset.p),count:()=>ks.filter(k=>k.checked).length,total:files.length}}
const tsel=(opts,v)=>{const s=el("select");for(const[k,t]of opts)s.append(new Option(t,k));if(v!=null)s.value=v;return s};
const vlab=c=>c.subject+" ("+c.date+", "+(c.short||c.hash)+")";
const RKIND={commit:"Enregistrement",amend:"Correction",initial:"Premier enregistrement",merge:"Fusion",checkout:"Changement de branche",reset:"Retour en arrière",pull:"Récupération",pick:"Changement pris d'une autre branche",rebase:"Réorganisation",sloop:"Réorganisation",other:"Autre action"};
const BKIND={correction:"Avant une correction",reorganisation:"Avant une réorganisation","mise-de-cote":"Changements mis de côté",etiquette:"Étiquette supprimée"};
async function tdo(a,d,ok){const r=await act(a,d,ok);await loadTools(true);return r}
let TLR=null,TFS=null;async function loadTools(keep){if(!repo)return;const r=repo,t=(await api("tools",{repo:r})).tools;if(r!==repo)return;if(TLR!==r){TREM=null;TCMP=null;keep=false}TL=t;TLR=r;TFS=S.files.map(x=>x.path+":"+x.state).join("|");toolsDraw(keep);if(t.tags.length)api("tagsremote",{repo:r}).then(x=>{if(r===repo){TREM=x.remote;toolsDraw(true)}}).catch(()=>{})}
function toolsDraw(keep){const t=TL;if(!t)return;const y=keep?$("tools").scrollTop:0,box=el("div","tgrid");
  /* 1. Corriger le dernier enregistrement */
  {const c=tcard("tc-amend","Corriger le dernier enregistrement","Changez le message du dernier enregistrement ou ajoutez-y un fichier oublié, tant qu'il n'est pas encore envoyé sur GitHub.");
   if(!t.last)c.append(tempty("Aucun enregistrement pour l'instant."));
   else{c.append(trow(t.last.message.split("\n")[0],t.last.author+", "+t.last.date+", "+t.last.short));
    if(t.last.sent)c.append(el("p","tnote","Cet enregistrement est déjà sur GitHub : il ne peut plus être corrigé. Faites plutôt un nouvel enregistrement."));
    else{const m=el("textarea","tin");m.value=t.last.message;m.rows=2;m.setAttribute("aria-label","Nouveau message");const fp=tfiles(false);
     c.append(m);if(fp.total){c.append(el("h4","","Fichiers à ajouter (facultatif)"),fp.all,fp.box)}
     c.append(el("div","tbtns"));c.lastChild.append(tb("Corriger",()=>run(async()=>{await tdo("amend",{message:m.value===t.last.message?"":m.value,paths:fp.picked()},"Le dernier enregistrement est corrigé. L'ancienne version est gardée dans « Retrouver un travail perdu ».")}),"main"),
      tb("Annuler cet enregistrement",async()=>{if(await ask("Annuler le dernier enregistrement « "+t.last.message.split("\n")[0]+" » ?\n\nSes changements reviennent dans « Changements » : rien n'est perdu sur votre ordinateur."))run(()=>tdo("undolast",{},"Le dernier enregistrement est annulé. Ses changements sont de retour dans « Changements »."))},"","Défaire le dernier enregistrement. Les fichiers restent comme ils sont."))}}
   box.append(c)}
  /* 2. Mettre de côté */
  {const c=tcard("tc-stash","Mettre de côté","Rangez vos changements en cours pour retrouver un dossier propre, puis remettez-les plus tard.");
   const m=el("input","tin");m.placeholder="Nom (facultatif), ex. : essai du menu";m.setAttribute("aria-label","Nom de la mise de côté");const fp=tfiles(true);
   if(fp.total)c.append(m,el("h4","","Fichiers à mettre de côté"),fp.all,fp.box,el("div","tbtns"));else c.append(el("p","tnote","Aucun changement en cours : il n'y a rien à mettre de côté pour l'instant. Modifiez ou ajoutez un fichier, il apparaîtra ici."),el("div","tbtns"));
   const sb=tb("Mettre de côté mes changements",()=>run(async()=>{const n=fp.count();if(!n)return say("Cochez au moins un fichier.","err");await tdo("stash",{message:m.value,paths:n===fp.total?[]:fp.picked()},"Vos changements sont mis de côté. Le dossier est revenu au dernier enregistrement.")}),"main");c.lastChild.append(sb);
   const upd=()=>{const n=fp.count();sb.disabled=!n;sb.textContent=n&&n<fp.total?(n===1?"Mettre de côté 1 fichier":"Mettre de côté "+n+" fichiers"):"Mettre de côté mes changements"};fp.box.onchange=upd;upd();
   const l=el("div","tlist");for(const x of t.stashes)l.append(trow(x.subject,x.date+" · "+(x.count===1?"1 fichier":x.count+" fichiers")+(x.files.length?" : "+x.files.slice(0,4).join(", ")+(x.count>4?"…":""):""),tb("Remettre",()=>run(async()=>{const r=await tdo("stashapply",{hash:x.hash},"Les changements sont remis dans votre dossier.");if(r.conflict)say("Les changements sont remis, mais certains fichiers sont en conflit. Corrigez les fichiers marqués « Conflit » dans « Changements ». La mise de côté est gardée.","err")}),"","Remettre ces changements dans votre dossier."),tb("Jeter",async()=>{if(await ask("Jeter « "+x.subject+" » ?\n\nSloop en garde une copie dans « Retrouver un travail perdu ».")) run(()=>tdo("stashdrop",{hash:x.hash},"La mise de côté est jetée. Une copie reste dans « Retrouver un travail perdu »."))},"del","Jeter ces changements. Sloop en garde une copie.")));
   if(!t.stashes.length)l.append(tempty("Rien n'est mis de côté."));c.append(el("h4","","Mis de côté"),l);box.append(c)}
  /* 3. Comparer deux versions */
  {const c=tcard("tc-cmp","Comparer deux versions d'un fichier","Voyez ligne par ligne ce qui a changé entre deux versions, ou qui a écrit chaque ligne.");
   const f={value:""},fn=el("span","tchosen","Aucun fichier choisi");const show=()=>{fn.textContent=f.value||"Aucun fichier choisi";fn.classList.toggle("none",!f.value)};show();
   const a=tsel([]),b=tsel([]);a.setAttribute("aria-label","Ancienne version");b.setAttribute("aria-label","Nouvelle version");const w=el("div","tpair");const la=el("label","","Ancienne version"),lb=el("label","","Nouvelle version");la.append(a);lb.append(b);w.append(la,lb);w.hidden=true;
   const bb=el("div","tbtns");bb.hidden=true;
   const fill=async()=>{const p=f.value.trim();TCMP=null;w.hidden=bb.hidden=true;if(!t.tracked.includes(p))return;const r=await api("fileversions",{repo,path:p});TCMP={path:p,...r};const o=r.versions.map(v=>[v.hash,vlab(v)]);a.replaceChildren(...o.map(([k,x])=>new Option(x,k)));b.replaceChildren(...(r.disk?[new Option("Sur le disque, maintenant","")]:[]),...o.map(([k,x])=>new Option(x,k)));a.value=o.length>1&&!r.disk?o[1][0]:o.length?o[0][0]:"";b.value=r.disk?"":o.length?o[0][0]:"";w.hidden=bb.hidden=false};
   const fb=tb("Choisir un fichier…",()=>pickFile(p=>{f.value=p;show();run(fill)}),"main","Ouvrir les fichiers du projet, comme dans l'Explorateur, et choisir celui à comparer.");const fr=el("div","tpick");fr.append(fb,fn);
   bb.append(tb("Comparer",()=>run(async()=>{if(!TCMP)return;TVQ={path:TCMP.path,a:a.value,b:b.value,sub:a.selectedOptions[0].text+"  →  "+b.selectedOptions[0].text};await tvRun()}),"main"),tb("Qui a écrit chaque ligne",()=>run(async()=>{if(!TCMP)return;const r=await api("blame",{repo,path:TCMP.path,ref:b.value});tview("Qui a écrit chaque ligne : "+TCMP.path,b.selectedOptions[0].text,null,r.lines)})));
   if(keep&&TCMP){f.value=TCMP.path;show();setTimeout(()=>run(fill),0)}
   c.append(fr,w,bb);box.append(c)}
  /* 3b. Enregistrer une partie d'un fichier */
  {const c=tcard("tc-parts","Enregistrer seulement une partie d'un fichier","Un fichier contient plusieurs changements ? Cochez les lignes à enregistrer maintenant, une par une ou par partie. Les autres restent dans « Changements ».");
   const mods=(S.files||[]).filter(f=>f.state==="modifie");
   if(!mods.length)c.append(tempty("Aucun fichier modifié pour l'instant."));
   else{const s=tsel([["","Choisir un fichier modifié…"],...mods.map(f=>[f.path,f.path])]);s.setAttribute("aria-label","Fichier modifié");const l=el("div","tparts"),m=el("input","tin");m.placeholder="Qu'avez-vous changé ?";m.setAttribute("aria-label","Message");const bb=el("div","tbtns");m.hidden=bb.hidden=true;let ks=[];
    s.onchange=()=>run(async()=>{l.replaceChildren();ks=[];m.hidden=bb.hidden=true;if(!s.value)return;const r=await api("hunks",{repo,path:s.value});r.hunks.forEach((h,i)=>{const box=el("div","tpart"),hl=el("label","tph"),k=el("input");k.type="checkbox";k.checked=true;const lk=[];hl.append(k," ","Partie"+" "+(i+1));const p=el("div","tlines");
      h.replace(/\n$/,"").split("\n").slice(1).forEach((x,j)=>{const ch=x[0]==="+"||x[0]==="-",row=el(ch?"label":"div","tln "+(x[0]==="+"?"add":x[0]==="-"?"del":"ctx"));
        if(ch){const c=el("input");c.type="checkbox";c.checked=true;c.dataset.h=i;c.dataset.l=j;c.setAttribute("aria-label",(x[0]==="+"?"Ligne ajoutée":"Ligne enlevée")+" "+(j+1));c.onchange=()=>{const n=lk.filter(z=>z.checked).length;k.checked=n===lk.length;k.indeterminate=n>0&&n<lk.length};lk.push(c);row.append(c)}else row.append(el("span","tsp"));
        row.append(el("code","",x||" "));p.append(row)});
      k.onchange=()=>{for(const c of lk)c.checked=k.checked;k.indeterminate=false};box.append(hl,p);l.append(box);ks.push(...lk)});m.hidden=bb.hidden=false});
    const go=push=>run(async()=>{const lines=ks.filter(k=>k.checked).map(k=>[+k.dataset.h,+k.dataset.l]);if(!lines.length)return say("Cochez au moins une ligne.","err");await tdo("commitparts",{path:s.value,lines,message:m.value,push},push?"Les lignes cochées sont enregistrées et envoyées. Les autres restent dans « Changements ».":"Les lignes cochées sont enregistrées. Les autres restent dans « Changements ».")});
    bb.append(tb("Enregistrer les lignes cochées",()=>go(false),"main"),tb("Enregistrer et envoyer",()=>go(true)));c.append(s,l,m,bb)}
   box.append(c)}
  /* 4. Étiquettes */
  {const c=tcard("tc-tags","Étiquettes","Marquez une version importante, par exemple « v1.0 ». Sur GitHub, une étiquette sert de base à une « Release » (une version à télécharger).");
   c.append(el("div","tbtns"));c.lastChild.append(tb("Nouvelle étiquette",()=>{const s=tsel(t.versions.map(v=>[v.full,vlab(v)]));s.name="hash";const lab=el("label","","Version à étiqueter");lab.append(s);dialog("Nouvelle étiquette","Créer l'étiquette",[["name","Nom de l'étiquette","","ex. : v1.0"],["message","Description (facultatif)","","ex. : Première version publique",true]],d=>tdo("tag",d,"L'étiquette « "+d.name+" » est créée. Envoyez-la sur GitHub avec le bouton « Envoyer » de l'étiquette."),lab)},"main"));
   if(!t.versions.length)c.querySelector(".main").disabled=true;
   const l=el("div","tlist");for(const x of t.tags){const sur=TREM?TREM.includes(x.name):null;const r=trow(x.name,(x.message&&x.message!==x.name?x.message+" · ":"")+x.date+", "+x.short+(sur===true?" · Sur GitHub":sur===false?" · Pas encore sur GitHub":""),sur===false?tb("Envoyer",()=>run(async()=>{await api("tagpush",{repo,names:[x.name]});say("L'étiquette « "+x.name+" » est sur GitHub.");TREM=null;await loadTools(true)}),"","Mettre cette étiquette sur GitHub."):null,tb("Supprimer",async()=>{const d=await ask(sur?"Supprimer l'étiquette « "+x.name+" » ici et sur GitHub ?\n\nLes fichiers ne changent pas.":"Supprimer l'étiquette « "+x.name+" » ?\n\nLes fichiers ne changent pas.");if(d)run(async()=>{await tdo("tagdelete",{name:x.name,remote:!!sur},"L'étiquette « "+x.name+" » est supprimée. Les fichiers ne changent pas.");TREM=null})},"del","Supprimer cette étiquette. Les fichiers ne changent pas."));l.append(r)}
   if(!t.tags.length)l.append(tempty("Aucune étiquette pour l'instant."));c.append(l);box.append(c)}
  /* 5. Retrouver un travail perdu */
  {const c=tcard("tc-lost","Retrouver un travail perdu","Sloop garde une copie avant chaque correction, réorganisation ou suppression. Git garde aussi la trace de vos dernières actions.");
   const nb=(h,def)=>dialog("Récupérer dans une nouvelle branche","Récupérer cette version",[["name","Nom de la nouvelle branche",def,"ex. : recuperation"]],d=>h(d.name),null,"Les fichiers récupérés seront dans cette nouvelle branche. Votre branche actuelle ne change pas.");
   const l1=el("div","tlist");for(const x of t.backups)l1.append(trow((BKIND[x.kind]||"Sauvegarde")+" : "+x.subject,x.date+", "+x.short,tb(x.kind==="mise-de-cote"?"Remettre ces changements":"Récupérer cette version",()=>{if(x.kind==="mise-de-cote")return run(async()=>{const r=await tdo("backup",{ref:x.ref},"Les changements sont remis dans votre dossier.");if(r.conflict)say("Les changements sont remis, mais certains fichiers sont en conflit. Corrigez les fichiers marqués « Conflit » dans « Changements ».","err")});nb(n=>tdo("backup",{ref:x.ref,name:n},"C'est récupéré dans la branche « "+n+" ». Choisissez-la dans la liste des branches pour la voir."),"recuperation-"+x.date.slice(0,10))})));
   if(!t.backups.length)l1.append(tempty("Aucune sauvegarde pour l'instant."));
   const l2=el("div","tlist");for(const x of t.reflog)l2.append(trow((RKIND[x.kind]||KIND.other)+" : "+x.subject,x.date+", "+x.short+(x.lost?" · N'est plus dans aucune branche":""),x.lost?tb("Récupérer cette version",()=>nb(n=>tdo("recover",{hash:x.hash,name:n},"C'est récupéré dans la branche « "+n+" ». Choisissez-la dans la liste des branches pour la voir."),"recuperation-"+x.short)):null));
   if(!t.reflog.length)l2.append(tempty("Rien pour l'instant."));
   c.append(el("h4","","Sauvegardes faites par Sloop"),l1,el("h4","","Dernières actions (journal de Git)"),l2);box.append(c)}
  /* 6. Gros fichiers */
  {const c=tcard("tc-lfs","Gros fichiers (Git LFS)","GitHub refuse les fichiers de plus de 100 Mo. Git LFS les garde à part : choisissez les types de fichiers à lui confier, par exemple « *.mp4 ».");
   const g=t.lfs;if(!g.present){c.append(el("p","tnote","Git LFS n'est pas installé sur cet ordinateur. Il est inclus dans Git pour Windows ; sinon, téléchargez-le, installez-le puis rouvrez Sloop."),el("div","tbtns"));c.lastChild.append(tb("Télécharger Git LFS",()=>api("web",{url:"https://git-lfs.com/"}).catch(e=>say(e.message,"err"))))}
   else{const m=el("input","tin");m.placeholder="Type de fichier, ex. : *.mp4";m.setAttribute("aria-label","Type de fichier pour Git LFS");const add=v=>run(()=>tdo("lfstrack",{pattern:v},"« "+v+" » ira dans Git LFS. Enregistrez le fichier « .gitattributes » dans « Changements »."));
    c.append(m,el("div","tbtns"));c.lastChild.append(tb("Ajouter",()=>{if(m.value.trim())add(m.value.trim())},"main","Confier ce type de fichier à Git LFS."));
    const l=el("div","tlist");for(const p of g.patterns)l.append(trow(p,"Dans Git LFS",tb("Retirer",()=>run(()=>tdo("lfsuntrack",{pattern:p},"« "+p+" » ne va plus dans Git LFS. Enregistrez le fichier « .gitattributes » dans « Changements ».")),"del","Ce type de fichier n'ira plus dans Git LFS.")));
    if(!g.patterns.length)l.append(tempty("Aucun type de fichier dans Git LFS."));c.append(el("h4","","Types de fichiers confiés à Git LFS"),l);
    if(g.big.length){const l2=el("div","tlist");for(const x of g.big){const e=(x.path.match(/\.[^./]+$/)||[""])[0];l2.append(trow(x.path,(x.size/1048576).toFixed(0)+" Mo"+(x.lfs?" · Dans Git LFS":""),!x.lfs&&e?tb("Mettre les « *"+e+" » dans Git LFS",()=>add("*"+e)):null))}c.append(el("h4","","Gros fichiers du projet"),l2)}}
   box.append(c)}
  /* 7. Prendre un changement d'une autre branche */
  {const c=tcard("tc-pick","Prendre un changement d'une autre branche","Copiez un seul enregistrement d'une autre branche dans la branche « "+(S.branch||"")+" », sans tout fusionner.");
   if(!t.others.length)c.append(tempty("Il n'y a pas d'autre branche."));
   else{const s=tsel([["","Choisir une branche…"],...t.others.map(b=>[b,b])]);s.setAttribute("aria-label","Branche");const l=el("div","tlist");
    s.onchange=()=>run(async()=>{l.replaceChildren();if(!s.value)return;const r=await api("picklist",{repo,branch:s.value});for(const x of r.commits)l.append(trow(x.subject,x.author+", "+x.date+", "+x.short+(x.files.length?" · "+x.files.slice(0,3).join(", ")+(x.files.length>3?"…":""):""),tb("Prendre",async()=>{if(await ask("Prendre « "+x.subject+" » dans la branche « "+S.branch+" » ?"))run(async()=>{await tdo("pick",{hash:x.hash},"Le changement est pris. Il est enregistré dans « "+S.branch+" » ; envoyez-le quand vous voulez.");$("tc-pick").querySelector("select").value=s.value;$("tc-pick").querySelector("select").onchange()})},"","Copier cet enregistrement dans la branche actuelle.")));if(!r.commits.length)l.append(tempty("Cette branche n'a aucun changement que vous n'avez pas déjà."))});c.append(s,l)}
   box.append(c)}
  /* 8. Réorganiser */
  {const c=tcard("tc-reorder","Réorganiser les enregistrements pas encore envoyés","Changez leurs messages ou regroupez plusieurs enregistrements en un seul. Vos fichiers ne changent pas.");
   const n=t.outgoing.length;c.append(el("p","tnote",n?(n===1?"1 enregistrement pas encore envoyé.":n+" enregistrements pas encore envoyés."):"Tout est déjà sur GitHub : il n'y a rien à réorganiser."),el("div","tbtns"));c.lastChild.append(tb("Réorganiser",()=>reorderOpen(),"main"));c.querySelector(".main").disabled=!n;box.append(c)}
  /* 9. Trouver quand un problème est apparu */
  {const c=tcard("tc-bisect","Trouver quand un problème est apparu","Choisissez une version où tout marchait. Sloop remet d'anciennes versions une à une : vous testez et répondez, jusqu'à trouver l'enregistrement qui a causé le problème.");
   if(t.bisect)c.append(el("p","tnote","Recherche en cours. Répondez dans la bande bleue en haut."));
   else if(t.versions.length<2)c.append(tempty("Il faut au moins deux enregistrements."));
   else{const s=tsel(t.versions.slice(1).map(v=>[v.full,vlab(v)]),t.versions[t.versions.length-1].full);const lab=el("label","","Une version où tout marchait");lab.append(s);c.append(lab,el("div","tbtns"));
    c.lastChild.append(tb("Commencer la recherche",async()=>{if(await ask("Commencer la recherche ?\n\nSloop va remettre d'anciennes versions des fichiers dans votre dossier. Testez votre projet à chaque étape. À la fin, tout revient comme maintenant."))run(async()=>{const r=await tdo("bisectstart",{good:s.value},"");bisectDone(r)})},"main"))}
   box.append(c)}
  /* 10. Sous-projets */
  {const c=tcard("tc-subs","Sous-projets","Mettez un autre projet GitHub dans un dossier de celui-ci. Il garde son propre historique.");
   const l=el("div","tlist"),ST={ok:"À jour",absent:"Pas encore téléchargé",autre:"Version différente de celle enregistrée",conflit:"En conflit"};
   for(const x of t.subs)l.append(trow(x.path,x.url+" · "+(ST[x.state]||""),tb("Retirer",async()=>{if(await ask("Retirer le sous-projet « "+x.path+" » ?\n\nSon dossier disparaît de ce projet, mais il reste sur GitHub et peut être remis. Enregistrez ensuite le changement."))run(()=>tdo("subremove",{path:x.path},"Le sous-projet est retiré. Enregistrez le changement dans « Changements »."))},"del","Retirer ce sous-projet. Il reste sur GitHub.")));
   if(!t.subs.length)l.append(tempty("Aucun sous-projet."));
   c.append(el("div","tbtns"),l);c.firstChild.nextSibling.nextSibling.append(tb("Ajouter un sous-projet",()=>dialog("Ajouter un sous-projet","Ajouter",[["url","Adresse du projet GitHub","","compte/nom, ou adresse complète"],["folder","Dossier dans ce projet","","ex. : modules/menu"]],d=>tdo("subadd",{url:d.url,path:d.folder},"Le sous-projet est ajouté. Enregistrez-le dans « Changements »."),null,"Le projet sera téléchargé dans ce dossier. Il faut ensuite l'enregistrer."),"main"),tb("Mettre à jour les sous-projets",()=>run(()=>tdo("subupdate",{},"Les sous-projets sont à jour."))));
   c.querySelectorAll(".tbtns button")[1].disabled=!t.subs.length;box.append(c)}
  /* 11. Dossiers de travail */
  {const c=tcard("tc-wt","Dossiers de travail","Ouvrez une autre branche dans un autre dossier, pour travailler sur deux branches en même temps.");
   const l=el("div","tlist");for(const x of t.worktrees)l.append(trow(x.path,(x.branch?"Branche « "+x.branch+" »":"Aucune branche")+(x.main?" · Dossier principal":"")+(x.here?" · Ouvert dans Sloop":"")+(x.missing?" · Dossier introuvable":""),!x.here&&!x.missing?tb("Ouvrir dans Sloop",()=>run(async()=>{await open(x.path,true);$("t4").onclick()}),"","Ouvrir ce dossier dans Sloop."):null,!x.main&&!x.here?tb("Retirer",async()=>{if(await ask("Retirer le dossier de travail « "+x.path+" » ?\n\nSes fichiers iront dans la corbeille de l'application. La branche et son historique restent."))run(()=>tdo("wtremove",{path:x.path},"Le dossier de travail est retiré. Ses fichiers sont dans la corbeille de l'application."))},"del","Retirer ce dossier de travail. Ses fichiers vont dans la corbeille de l'application."):null));
   c.append(el("div","tbtns"),l);c.firstChild.nextSibling.nextSibling.append(tb("Nouveau dossier de travail",()=>dialog("Nouveau dossier de travail","Créer",[["branch","Branche (nouvelle ou existante)","","ex. : essai-menu"],["path","Nouveau dossier","","ex. : C:\\Projets\\mon-site-essai"]],async d=>{const r=await api("wtadd",{repo,branch:d.branch,path:d.path,new:!S.branches.includes(d.branch)});say("Le dossier de travail est créé : "+r.path+"\nIl est dans la liste des dépôts. Cliquez sur « Ouvrir dans Sloop » pour y travailler.");await loadTools(true)},null,"Le dossier doit être nouveau ou vide. La branche y sera ouverte."),"main"));box.append(c)}
  const ADV=["tc-tags","tc-lfs","tc-pick","tc-reorder","tc-bisect","tc-subs","tc-wt"],adv=el("div","tgrid tadv");for(const id of ADV){const c=box.querySelector("#"+id);if(c)adv.append(c)}
  if(S&&S.bisect)TADV=true;const nav=el("div","tsub"),b1=el("button","",""),b2=el("button","",""),hint=el("p","tintro","");nav.setAttribute("role","tablist");
  b1.type=b2.type="button";b1.id="tsubu";b2.id="tsuba";b1.setAttribute("role","tab");b2.setAttribute("role","tab");b1.textContent="Outils utiles"+" ("+box.children.length+")";b2.textContent="Outils avancés"+" ("+adv.children.length+")";
  const show=()=>{b1.setAttribute("aria-selected",!TADV);b2.setAttribute("aria-selected",TADV);box.hidden=TADV;adv.hidden=!TADV;hint.textContent=TADV?"Étiquettes, gros fichiers, prendre d'une autre branche, réorganiser, chercher un problème, sous-projets et dossiers de travail.":"Les outils les plus utiles au quotidien : corriger, mettre de côté, comparer, enregistrer une partie, retrouver un travail perdu."};
  const pick=v=>{TADV=v;try{localStorage.setItem("sloop-adv",v?"1":"")}catch(e){}show();$("tools").scrollTop=0};b1.onclick=()=>pick(false);b2.onclick=()=>pick(true);nav.append(b1,b2);show();
  $("tools").replaceChildren(nav,hint,box,adv);$("tools").scrollTop=y}
let TADV=(()=>{try{return localStorage.getItem("sloop-adv")==="1"}catch(e){return false}})();
const isImg=p=>/\.(png|jpe?g|gif|webp|bmp|ico|svg|avif)$/i.test(p||"");
let IMGM=(()=>{try{return localStorage.getItem("sloop-imgm")||"side"}catch(e){return "side"}})();
function imgView(A,B,la,lb){const w=el("div","imgcmp"),bar=el("div","imgbar"),body=el("div","imgbody");
  const ko=x=>x.toobig?"Image trop grosse pour être montrée (plus de 20 Mo).":x.err?x.err:"",fig=(x,l)=>{const f=el("figure","imgf"),c=el("figcaption","",l),s=el("small","",x.missing?"N'existe pas dans cette version.":ko(x));f.append(c);if(x.data){const i=new Image();i.alt=l;i.src=x.data;i.onload=()=>{s.textContent=i.naturalWidth+" × "+i.naturalHeight+" px · "+(x.size<1024?x.size+" o":Math.round(x.size/1024)+" Ko")};f.append(el("div","imgbox"));f.lastChild.append(i)}f.append(s);return f};
  const draw=()=>{bar.querySelectorAll("button").forEach(b=>b.setAttribute("aria-pressed",b.dataset.m===IMGM));
    if(IMGM==="diff"&&A.data&&B.data){const st=el("div","imgstack"),i1=new Image(),i2=new Image();i1.src=A.data;i2.src=B.data;i2.className="dif";st.append(i1,i2);const n=el("p","sbsnote","Les zones claires ont changé ; ce qui est noir n'a pas changé.");body.replaceChildren(n,st);
      i2.onload=()=>{if(i1.naturalWidth&&(i1.naturalWidth!==i2.naturalWidth||i1.naturalHeight!==i2.naturalHeight))n.textContent="Les deux images n'ont pas la même taille : la comparaison des zones est approximative."}}
    else body.replaceChildren(fig(A,la),fig(B,lb))};
  for(const [m,t] of [["side","Côte à côte"],["diff","Différences"]]){const b=el("button","dhb",t);b.type="button";b.dataset.m=m;b.onclick=()=>{IMGM=m;try{localStorage.setItem("sloop-imgm",m)}catch(e){}draw()};if(m==="diff")b.disabled=!(A.data&&B.data);bar.append(b)}
  w.append(bar,body);draw();return w}
async function tvImg(q){const [A,B]=await Promise.all([q.a?api("image",{repo,path:q.path,ref:q.a}):{missing:true},api("image",{repo,path:q.path,ref:q.b||""})]);
  TVA=null;for(const id of ["tvsplit","tvws","tvctx","tvnorm"])$(id).hidden=true;$("tvh").textContent="Comparer : "+q.path;$("tvs").textContent=q.sub;const [la,lb]=q.sub.split("  →  ");$("tvb").replaceChildren(imgView(A,B,la||"Avant",lb||"Après"));if(!$("tvd").open)$("tvd").showModal()}
let TVQ=null;async function tvRun(){const q=TVQ;if(isImg(q.path))return tvImg(q);constr=await api("compare",{repo,path:q.path,a:q.a,b:q.b,ws:VW.ws,ctx:VW.ctx});tview("Comparer : "+q.path,q.sub,r.diff,null,q)}
let TVA=null;function tview(title,sub,diff,lines,q){TVA=[title,sub,diff,lines,q];if(!q)TVQ=null;$("tvsplit").hidden=diff==null;for(const id of ["tvws","tvctx","tvnorm"])$(id).hidden=!q;$("tvws").setAttribute("aria-pressed",VW.ws);$("tvctx").hidden=!q||VW.ctx===-1;$("tvctx").textContent=VW.ctx===30?"Tout le fichier":"Plus de lignes autour";$("tvnorm").hidden=!q||vwPlain();$("tvsplit").textContent=SPLIT?"Une colonne":"Côte à côte";$("tvh").textContent=title;$("tvs").textContent=sub;const b=$("tvb");b.replaceChildren();
  if(diff!=null&&SPLIT){b.append(sbsTable(diff.split("\n")))}
  else if(diff!=null){const p=el("pre","tdiff"),DL=diff.split("\n"),N=lnums(DL);DL.forEach((l,i)=>{const sp=el("span",l.startsWith("+")?"add":l.startsWith("-")?"del":l.startsWith("@@")?"hunk":"","");if(N[i])sp.append(lnum(N[i]));else if(!l.startsWith("@@")&&N.some(Boolean))sp.append(lnum(""));sp.append(l+"\n");p.append(sp)});b.append(p)}
  else{const tb2=el("div","tblame");let prev="";lines.forEach((x,i)=>{const r=el("div","tbl"+(x.hash!==prev?" first":"")),who=el("span","who",x.hash!==prev?(x.new?"Pas encore enregistré":x.author+", "+x.date):"");if(x.hash!==prev&&!x.new)who.title=x.subject;r.append(el("span","n",String(i+1)),who,el("code","",x.text||" "));prev=x.hash;tb2.append(r)});if(!lines.length)tb2.append(tempty("Ce fichier est vide."));b.append(tb2)}
  $("tvd").showModal()}
$("tvno").onclick=()=>$("tvd").close();
$("rono").onclick=()=>$("rod").close();
function bisectDraw(){const b=S&&S.bisect;$("bisbar").hidden=!b;if(!b)return;const c=b.current;$("bist").textContent="Recherche en cours. Version remise dans votre dossier : « "+(c?c.subject:"")+" » ("+(c?c.date:"")+"). Testez votre projet, puis répondez."+(b.steps!=null?" Encore environ "+(b.steps+1)+(b.steps+1>1?" étapes.":" étape."):"")}
function bisectDone(r){if(r.found){const f=r.found;say("Le problème est apparu avec cet enregistrement :\n« "+f.subject+" » ("+f.author+", "+f.date+", "+f.short+")"+(f.files.length?"\nFichiers changés : "+f.files.slice(0,8).join(", ")+(f.files.length>8?"…":""):"")+"\nVotre dossier est revenu comme avant la recherche.","info")}else if(r.unsure)say("Impossible de trouver l'enregistrement exact : trop de versions n'ont pas pu être testées. Votre dossier est revenu comme avant la recherche.","info");else say("")}
for(const[i,a]of[["bisgood","good"],["bisbad","bad"],["bisskip","skip"]])$(i).onclick=()=>run(async()=>{const r=await act("bisectanswer",{answer:a});bisectDone(r);if(tab===4)await loadTools(true)});
$("bisstop").onclick=()=>run(async()=>{await act("bisectstop",{},"La recherche est arrêtée. Votre dossier est revenu comme avant.");if(tab===4)await loadTools(true)});
const SKIND={cle:"Clé privée",github:"Jeton GitHub",aws:"Clé Amazon (AWS)",google:"Clé ou secret Google",api:"Clé secrète d'API",slack:"Jeton Slack",motdepasse:"Mot de passe ou clé écrit dans le fichier",fichier:"Fichier qui contient souvent des mots de passe"};
let PCK=0,PCHK=null;const PSURE=el("input");PSURE.type="checkbox";PSURE.onchange=()=>{$("pushok").disabled=!PN||!PSURE.checked};
async function pushCheck(){const n=++PCK,c=PC[PC.length-PN],w=$("pushwarn");if(!c){w.hidden=true;return}
  let r;try{r=await api("pushcheck",{repo,upto:c.hash})}catch(e){return}if(n!==PCK)return;PCHK=r;w.replaceChildren();
  const bad=r.alerts.length+r.big.length;w.hidden=!bad;$("pushok").disabled=!PN||(bad&&!PSURE.checked);if(!bad)return;
  w.append(el("b","",r.alerts.length?"Attention : ce qui va partir semble contenir des mots de passe ou des clés.":"Attention : un fichier est trop gros pour GitHub."));
  if(r.alerts.length)w.append(el("p","","Sur GitHub, n'importe qui pourrait les lire et s'en servir. Retirez le fichier des envois, ou vérifiez qu'il ne s'agit que d'un exemple."));
  const l=el("div","pwl");for(const x of r.alerts){const t=el("div","ttxt");t.append(el("b","",x.path+(x.line?" ("+"ligne"+" "+x.line+")":"")),el("small","",(SKIND[x.kind]||x.kind)+(x.excerpt?" · "+x.excerpt:"")));
    const b=el("button","","Retirer ce fichier des envois");b.type="button";b.onclick=async()=>{if(await ask("Retirer « "+x.path+" » de tous les enregistrements pas encore envoyés ?\n\nLe fichier reste sur votre ordinateur, mais Sloop ne l'enverra plus (il est ajouté au fichier « .gitignore »). Une copie de l'ancienne version est gardée."))run(async()=>{await act("purge",{path:x.path},"« "+x.path+" » est retiré des envois. Il reste sur votre ordinateur.");const o=await api("outgoing",{repo});PC=o.commits||[];PN=PC.length;if(!PN){$("pushd").close();return say("« "+x.path+" » est retiré des envois. Il n'y a plus rien à envoyer.")}pushDraw()})};
    const r2=el("div","trow");r2.append(t,b);l.append(r2)}
  for(const x of r.big){const t=el("div","ttxt");t.append(el("b","",x.path),el("small","",(x.size/1048576).toFixed(0)+" Mo · "+"GitHub refuse les fichiers de plus de 100 Mo. Confiez ce type de fichier à Git LFS (onglet « Outils »)."));const r2=el("div","trow");r2.append(t);l.append(r2)}
  w.append(l);const lab=el("label","tchk");lab.append(PSURE," ","J'ai vérifié : envoyer quand même");w.append(lab)}
const DESC=new Map(),DREQ=new Set();let DOLD=new Set(),DKEY="";
const pl=(n,one,many)=>n+(n===1?one:many);
function sugBuild(list){const V={nouveau:"Ajoute ",modifie:"Modifie ",supprime:"Supprime ",renomme:"Renomme ",conflit:"Règle le conflit dans "},cnt={};
  for(const f of list)cnt[f.state]=(cnt[f.state]||0)+1;
  const head=Object.keys(V).filter(k=>cnt[k]).map((k,i)=>{const v=V[k].trim();return (i?v.toLowerCase():v)+" "+pl(cnt[k]," fichier"," fichiers")}).join(", ");
  const kb=n=>n<1024?pl(n," octet"," octets"):n<1048576?Math.round(n/1024)+" Ko":(n/1048576).toFixed(1).replace(".",",")+" Mo";
  const lines=list.map(f=>{const parts=f.path.split("/"),name=parts.pop(),dir=parts.join("/"),ty=(t=>/^(Python|JavaScript|TypeScript|PHP|PowerShell|Shell|Windows|JSON|YAML|Excel|Word|Markdown|PDF|CSS|HTML)\b/.test(t)?t:t.charAt(0).toLowerCase()+t.slice(1))(type({name})),det=[ty];
    if(f.state==="renomme"){const o=(f.old||"").split("/").pop();return "- "+"Renomme "+o+" en "+name+(dir?" "+"dans le dossier"+" "+dir:"")+"."}
    if(f.state==="nouveau"){if(f.lines!=null&&!f.binary)det.push(pl(f.lines," ligne"," lignes"));else if(f.size!=null)det.push(kb(f.size))}
    const at=f.at&&f.at.length?(()=>{const n=f.at.reduce((s,r)=>s+r[1]-r[0]+1,0),v=f.at.slice(0,6).map(r=>r[0]===r[1]?String(r[0]):"%d à %d".replace("%d",r[0]).replace("%d",r[1])),t=v.length>1?v.slice(0,-1).join(", ")+" "+"et"+" "+v[v.length-1]:v[0];return" ("+(n>1?"lignes %s":"ligne %s").replace("%s",t+(f.at.length>6?", …":""))+")"})():"";
    let extra="";if((f.state==="modifie"||f.state==="conflit")&&f.added!=null){const a=[],ef=Math.min(f.erased||0,f.added,f.removed),c=Math.min(f.added,f.removed)-ef,ad=f.added-c-ef,rm=f.removed-c;if(c)a.push(pl(c," ligne modifiée"," lignes modifiées"));if(ad)a.push(pl(ad," ligne ajoutée"," lignes ajoutées"));if(rm)a.push(pl(rm," ligne enlevée"," lignes enlevées"));if(a.length)extra=" : "+(a.length>1?a.slice(0,-1).join(", ")+" "+"et"+" "+a[a.length-1]:a[0])}
    else if(f.state==="modifie"&&f.binary)extra=" : "+"nouvelle version du fichier";
    return "- "+V[f.state]+name+" ("+det.join(", ")+")"+(dir?" "+"dans le dossier"+" "+dir:"")+extra+(extra?at:"")+"."+quoiTxt(f.what)});
  return head+"\n\n"+lines.join("\n")}
const QW={"table":[["table %s ajoutée","table %s modifiée","table %s enlevée"],["tables %s ajoutées","tables %s modifiées","tables %s enlevées"]],"fonction": [["fonction %s ajoutée", "fonction %s modifiée", "fonction %s enlevée"], ["fonctions %s ajoutées", "fonctions %s modifiées", "fonctions %s enlevées"]], "classe": [["classe %s ajoutée", "classe %s modifiée", "classe %s enlevée"], ["classes %s ajoutées", "classes %s modifiées", "classes %s enlevées"]], "style": [["style %s ajouté", "style %s modifié", "style %s enlevé"], ["styles %s ajoutés", "styles %s modifiés", "styles %s enlevés"]], "id": [["élément %s ajouté", "élément %s modifié", "élément %s enlevé"], ["éléments %s ajoutés", "éléments %s modifiés", "éléments %s enlevés"]], "variable": [["variable %s ajoutée", "variable %s modifiée", "variable %s enlevée"], ["variables %s ajoutées", "variables %s modifiées", "variables %s enlevées"]], "import": [["import %s ajouté", "import %s modifié", "import %s enlevé"], ["imports %s ajoutés", "imports %s modifiés", "imports %s enlevés"]], "cle": [["réglage %s ajouté", "réglage %s modifié", "réglage %s enlevé"], ["réglages %s ajoutés", "réglages %s modifiés", "réglages %s enlevés"]], "titre": [["titre %s ajouté", "titre %s modifié", "titre %s enlevé"], ["titres %s ajoutés", "titres %s modifiés", "titres %s enlevés"]], "cls": [["classe CSS %s ajoutée", "classe CSS %s modifiée", "classe CSS %s enlevée"], ["classes CSS %s ajoutées", "classes CSS %s modifiées", "classes CSS %s enlevées"]]},QN=[["%d commentaire ajouté", "%d commentaire modifié", "%d commentaire enlevé"], ["%d commentaires ajoutés", "%d commentaires modifiés", "%d commentaires enlevés"]];
function quoiTxt(w){if(!w||!w.length)return"";const g=new Map(),out=[];for(const x of w){const k=x.k+":"+x.a;if(!g.has(k))g.set(k,[]);g.get(k).push(x)}
  const fmt=(k,n)=>k==="id"?"#"+n:k==="cls"?"."+n:(k==="style"||k==="cle"||k==="titre")?"« "+n+" »":n;
  const names=(k,l)=>{const v=l.slice(0,4).map(x=>fmt(k,x.n));const more=l.length-v.length;return more?v.join(", ")+" et %d autres".replace("%d",more):v.length>1?v.slice(0,-1).join(", ")+" "+"et"+" "+v[v.length-1]:v[0]};
  for(const[key,l]of g){const x=l[0];if(x.k==="note"){const c=l.reduce((s,y)=>s+y.c,0);out.push(QN[c>1?1:0][x.a].replace("%d",c));continue}
    if(x.a===3){for(const y of l)out.push("titre %s changé en %s".replace("%s",fmt("titre",y.n)).replace("%s",fmt("titre",y.m)));continue}
    const t=QW[x.k];if(!t)continue;out.push(t[l.length>1?1:0][x.a].replace("%s",names(x.k,l)))}
  const v=out.slice(0,8);if(!v.length)return"";const s=v.join(" ; ")+(out.length>8?" ; …":".");return"\n  "+s.charAt(0).toUpperCase()+s.slice(1)}
function sugText(){const fs=(S&&S.files||[]).filter(f=>sel.has(f.path));if(!fs.length)return"";const lines={};for(const f of fs)if(lnOff(f.path))lines[f.path]=lnPick(f.path);const k=fs.map(f=>f.path+":"+f.state).join("|")+JSON.stringify(lines);
  const adj=l=>l.map(f=>{if(f.state!=="modifie"||!lnOff(f.path))return f;const n=lnCount(f.path);return Object.assign({},f,{added:n.a,removed:n.d,binary:false})});
  DKEY=k;const ask=()=>{if(DREQ.has(k))return;DREQ.add(k);const r0=repo;api("describe",{repo,paths:fs.map(f=>f.path),lines}).then(r=>{DREQ.delete(k);if(r0!==repo)return;DESC.set(k,r.files);DOLD.delete(k);if(DESC.size>40)DESC.delete(DESC.keys().next().value);if(DKEY===k)updSug()}).catch(()=>{DREQ.delete(k);if(DKEY===k)setTimeout(()=>{if(DKEY===k&&!DESC.has(k))updSug()},3000)})};
  if(DESC.has(k)){if(DOLD.has(k))ask();return sugBuild(adj(DESC.get(k)))}
  ask();const old=new Map();for(const v of DESC.values())for(const f of v)old.set(f.path+":"+f.state,f);return sugBuild(adj(fs.map(f=>old.get(f.path+":"+f.state)||f)))}
let SUG="";function sugState(t){const e=$("sugst");if(!e)return;const k=DKEY,st=!t?"":DESC.has(k)?"ok":DREQ.has(k)?"busy":"";e.hidden=!st;e.className="sugst "+st;e.textContent=st==="busy"?"Analyse des fichiers en cours…":st==="ok"?"Message prêt":""}
function updSug(){const m=$("message"),t=sugText();SUG=t;sugState(t);m.placeholder=t||"Ex. : Corrige le formulaire de contact";$("suggest").hidden=!t||!!m.value.trim();m.rows=Math.min(4,Math.max(2,((m.value.trim()?m.value:t)||"").split("\n").length+1))}
function suggestMsg(){const m=$("message");if(!SUG)return;m.value=SUG;m.focus();m.dispatchEvent(new Event("input"));updSug()}
$("message").addEventListener("input",updSug);document.addEventListener("change",e=>{if(e.target&&e.target.type==="checkbox")setTimeout(updSug,0)});document.addEventListener("click",()=>setTimeout(updSug,0));
let HQ="",HRES=null,HQN=0;
const GCOL=["#2563eb","#d97706","#059669","#db2777","#7c3aed","#0891b2","#65a30d","#dc2626"];
function graphOf(list){const lanes=[],out=[];let W=1;for(const c of list){const B=lanes.slice();let idx=B.indexOf(c.full);if(idx<0){idx=lanes.indexOf(null);if(idx<0)idx=lanes.length}
    for(let j=0;j<lanes.length;j++)if(lanes[j]===c.full)lanes[j]=null;const ps=c.parents||[];lanes[idx]=ps[0]||null;
    for(const q of ps.slice(1)){if(!lanes.includes(q)){let k=lanes.indexOf(null);if(k<0)k=lanes.length;lanes[k]=q}}
    for(let j=0;j<lanes.length;j++)if(lanes[j]!=null&&lanes.indexOf(lanes[j])<j)lanes[j]=null;
    while(lanes.length&&lanes[lanes.length-1]==null)lanes.pop();const A=lanes.slice();W=Math.max(W,B.length,A.length,idx+1);out.push({B,A,idx,c})}return{rows:out,W:Math.min(W,8)}}
function graphCell(g,row){const W=g.W,X=j=>7+Math.min(j,7)*14,w=X(W-1)+8,NS="http://www.w3.org/2000/svg",sv=document.createElementNS(NS,"svg"),cell=el("div","hg");cell.style.width=w+"px";
  sv.setAttribute("viewBox","0 0 "+w+" 100");sv.setAttribute("preserveAspectRatio","none");const line=(x1,y1,x2,y2,col)=>{const l=document.createElementNS(NS,"path");l.setAttribute("d","M"+x1+" "+y1+(x1===x2?" L"+x2+" "+y2:" C"+x1+" "+(y1+y2)/2+" "+x2+" "+(y1+y2)/2+" "+x2+" "+y2));l.setAttribute("stroke",col);l.setAttribute("stroke-width","2");l.setAttribute("fill","none");l.setAttribute("vector-effect","non-scaling-stroke");sv.append(l)};
  const{B,A,idx,c}=row;B.forEach((v,j)=>{if(v==null)return;if(v===c.full){line(X(j),0,X(idx),50,GCOL[idx%8]);return}const k=A.indexOf(v);if(k>=0)line(X(j),0,X(k),100,GCOL[k%8])});
  (c.parents||[]).forEach((q,n)=>{const k=A.indexOf(q);if(k>=0)line(X(idx),50,X(k),100,GCOL[k%8])});
  const dot=el("span","hdot"+((c.parents||[]).length>1?" merge":""));dot.style.left=(X(idx)-5)+"px";dot.style.background=GCOL[idx%8];cell.append(sv,dot);return cell}
function hbody(c,d){const t=(c.body||"").replace(/\r/g,"").trim(),ls=t.split("\n");if(!t||ls.length<2&&t===c.subject)return;d.firstChild.textContent=ls[0];const rest=ls.slice(1).join("\n").replace(/^\n+/,"");if(!rest)return;const p=el("div","hbody",rest);d.append(p);const n=rest.split("\n").length;if(n>4||rest.length>320){p.classList.add("cut");const b=el("button","hmore","Voir tout le texte");b.title="Afficher ou réduire la description complète de ce changement.";b.onclick=e=>{e.stopPropagation();const o=p.classList.toggle("cut");b.textContent=o?"Voir tout le texte":"Réduire le texte"};d.append(b)}}
function hrow(c,i,list,g){const r=el("div","hrow"),d=el("div","htxt");d.append(document.createTextNode(c.subject||""));if(g)r.append(graphCell(g,g.rows[i]));for(const h of c.heads||[])d.append(el("span","hbr"+(h.includes("/")?" far":""),h));for(const g2 of c.tags||[])d.append(el("span","htag",g2));hbody(c,d);d.append(el("small","",c.author+", "+c.date+", "+c.hash));r.append(d);
  const u=el("button","i hback hundo","Annuler ce changement");u.onclick=async()=>{if(await ask("Annuler « "+c.subject+" » ?\n\nSloop crée un nouvel enregistrement qui défait ce changement. L'historique reste intact : vous pourrez l'annuler à son tour."))run(()=>act("undo",{hash:c.full||c.hash},"Le changement est annulé par un nouvel enregistrement. Envoyez-le quand vous voulez."))};r.append(u);
  if(i>0||list){const b=el("button","i hback","Revenir à cette version");b.onclick=()=>revert(c);r.append(b)}return r}
$("hq").oninput=()=>{const q=$("hq").value.trim(),n=++HQN;HQ=q;if(!q){HRES=null;render(S);return}setTimeout(async()=>{if(n!==HQN)return;try{const r=await api("search",{repo,q});if(n===HQN){HRES=r.results;render(S)}}catch(e){}},250)};
let CFP=null;
async function conflictOpen(p){const r=await api("conflict",{repo,path:p});CFP=p;$("cfh").textContent="Régler le conflit : "+p;
  const side=(t,x)=>{const c=el("div","cfcol");c.append(el("h4","",t));c.append(x==null?el("p","tnone","(Ce côté a supprimé le fichier.)"):r.binary?el("p","tnone","(Fichier binaire : le contenu ne peut pas être montré.)"):el("pre","",x||" "));return c};
  $("cfb").replaceChildren(side("Votre version",r.mine),side("Version reçue",r.theirs));$("cfboth").disabled=r.mine==null||r.theirs==null||r.binary;$("cfd").showModal()}
for(const[i,k,m]of[["cfmine","mine","Votre version est gardée."],["cftheirs","theirs","La version reçue est gardée."],["cfboth","both","Les deux versions sont gardées, l'une après l'autre. Relisez le fichier si besoin."],["cfdone","done","Le conflit est réglé."]])$(i).onclick=()=>{$("cfd").close();run(()=>act("resolve",{path:CFP,choice:k},m+" "+"Quand tous les conflits sont réglés, enregistrez pour terminer la fusion."))};
$("cfno").onclick=()=>$("cfd").close();
function reorderOpen(){const box=$("rolist"),rows=TL.outgoing.slice().reverse().map(c=>({c,msg:c.subject,join:false,drop:false}));
  const draw=()=>{box.replaceChildren(...rows.map((x,i)=>{const r=el("div","rorow"+(x.drop?" dropped":x.join&&i?" joined":"")),top=el("div","rotop"),m=el("input","tin");m.value=x.msg;m.disabled=x.drop||(x.join&&i>0);m.setAttribute("aria-label","Message");m.oninput=()=>x.msg=m.value;
    const up=tb("↑",()=>{[rows[i-1],rows[i]]=[rows[i],rows[i-1]];draw()},"","Monter cet enregistrement");up.disabled=i===0;const dn=tb("↓",()=>{[rows[i+1],rows[i]]=[rows[i],rows[i+1]];draw()},"","Descendre cet enregistrement");dn.disabled=i===rows.length-1;top.append(m,up,dn);
    const f=el("small","",x.c.date+", "+x.c.short+(x.c.files.length?" · "+x.c.files.slice(0,4).map(y=>y.path).join(", ")+(x.c.files.length>4?"…":""):""));
    const o=el("div","ropts"),l1=el("label","tchk"),k1=el("input");k1.type="checkbox";k1.checked=x.join;k1.onchange=()=>{x.join=k1.checked;draw()};l1.append(k1," ","Regrouper avec celui du dessus");l1.hidden=i===0;
    const l2=el("label","tchk"),k2=el("input");k2.type="checkbox";k2.checked=x.drop;k2.onchange=()=>{x.drop=k2.checked;draw()};l2.append(k2," ","Retirer cet enregistrement");o.append(l1,l2);r.append(top,f,o);return r}));
    const moved=rows.some((x,i)=>x.c.hash!==TL.outgoing[TL.outgoing.length-1-i].hash)||rows.some(x=>x.drop);$("ronote").hidden=!moved;$("rook").disabled=rows.every(x=>x.drop)};
  draw();$("rook").onclick=()=>{const plan=rows.map((x,i)=>({hash:x.c.hash,message:x.msg,join:i>0&&x.join,drop:x.drop}));$("rod").close();run(()=>tdo("reorder",{plan},"Les enregistrements sont réorganisés. L'ancienne version est gardée dans « Retrouver un travail perdu »."))};$("rod").showModal()}
$("suggest").onclick=suggestMsg;
let PFX=null,PFCB=null;
function pickFile(cb){PFCB=cb;if(!PFX)PFX=Explorer($("pfx"),{state:true,load:PXLOAD,empty:"Aucun fichier dans ce dépôt pour l'instant.",change:()=>{const f=[...PFX.sel.values()].filter(e=>!e.dir);$("pfok").disabled=f.length!==1},open:e=>{if(!e.dir){$("pfd").close();PFCB&&PFCB(e.path)}}});
  PFX.sel.clear();PFX.go("");$("pfok").disabled=true;$("pfd").showModal()}
$("pfno").onclick=()=>$("pfd").close();
$("pfok").onclick=()=>{const f=[...PFX.sel.values()].filter(e=>!e.dir);if(f.length!==1)return;$("pfd").close();PFCB&&PFCB(f[0].path)};
// Dans VS Code : une note quand des fichiers ne sont pas encore sauvegardés (Sloop ne voit que le disque)
let VSU="";function vsDraw(u){const k=u.join("\n");if(k===VSU)return;VSU=k;$("vsnote").hidden=!u.length;if(u.length)$("vsnote").textContent=(u.length>1?"Pas encore sauvegardés dans VS Code : ":"Pas encore sauvegardé dans VS Code : ")+u.slice(0,4).join(", ")+(u.length>4?"…":"")+". "+"Sloop lit les fichiers sur le disque : ces changements n'apparaissent pas ici tant qu'ils ne sont pas sauvegardés. Dans VS Code, faites Ctrl + S (ou Fichier › Tout enregistrer), puis revenez ici.";if(!u.length&&S&&repo&&!busy)api("state",{repo}).then(r=>{if(!busy&&r.state.repo===repo)render(r.state)}).catch(()=>{})}
setInterval(()=>{if(document.documentElement.classList.contains("vscode")&&repo&&S&&!document.hidden)api("unsavedlist",{repo}).then(r=>vsDraw(r.files||[])).catch(()=>{})},3000)
$("ghview").onclick=()=>{const u=$("ghview").dataset.u;if(u)api("web",{url:u}).catch(e=>say(e.message,"err"))};$("save").onclick=()=>run(async()=>{const l=[...PX.sel.keys()];if(!l.length){if($("t3").getAttribute("aria-pressed")!=="true")$("t3").click();say("Cochez d'abord, dans « Fichiers du projet », les fichiers ou dossiers à enregistrer.");return}let d;try{d=(await api("browse",{mode:"folder","for":"export",repo})).paths[0]}catch(e){let p="";try{p=(await api("lastexport",{repo})).path||""}catch{}d=await askText("La fenêtre de choix ne s'ouvre pas. Collez ici le chemin du dossier où enregistrer :",p);d=d&&d.trim()}if(!d)return;const r=await api("export",{repo,paths:l,dest:d});if(r.error)throw new Error(r.error);say((r.copied===1?"1 fichier enregistré dans :\n":r.copied+" fichiers enregistrés dans :\n")+r.dest+(r.missing.length?"\nAbsents de votre ordinateur, non enregistrés : "+r.missing.slice(0,5).join(", ")+(r.missing.length>5?"…":""):""));loadTracked()});$("help").onclick=()=>hopen(0);let survol=null;const gsection=()=>{const d=[...document.querySelectorAll("dialog[open]")].filter(x=>x.id!=="helpd").pop();if(d&&!(d.id==="dlg"&&!d.querySelector("[name=email],[name=name]"))){if(d.id==="dlg")return GS(d.querySelector("[name=email]")?"gs-reglages":"gs-depots");return GS({cfd:"gs-conflit",tvd:"gs-outils",rod:"gs-outils",pfd:"gs-outils",pushd:"gs-github",prd:"gs-github",brd:"gs-branches",ld:"gs-disparus",cd:"gs-serveur",kd:"gs-lien",rd:"gs-depots",ad:"gs-depots",gd:"gs-haut",ex:"gs-fichiers",view:"gs-fichiers",cad:"gs-message",choice:$("t1").getAttribute("aria-pressed")==="true"?"gs-changements":"gs-fichiers"}[d.id]||"gs-debut")}const el=survol;if(el&&el.closest){if(el.closest("#tools")||el.closest("#bisbar")||el.closest("#t4"))return GS("gs-outils");if(el.closest("#lost"))return GS("gs-disparus");if(el.closest("#save,#pick"))return GS("gs-fichiers");if(el.closest("#check"))return GS("gs-serveur");if(el.closest("#ghlink"))return GS("gs-lien");if(el.closest("#settings"))return GS("gs-reglages");if(el.closest("#theme,.lang"))return GS("gs-preferences");if(el.closest("#head"))return GS("gs-haut");if(el.closest("#updbar"))return GS("gs-haut");if(el.closest("#coab,#coal,#message,#suggest"))return GS("gs-message");if(el.closest("#tabs .ops"))return GS("gs-github")}if(!$("home").hidden)return GS("gs-depots");if($("t4").getAttribute("aria-pressed")==="true")return GS("gs-outils");if($("t1").getAttribute("aria-pressed")==="true")return GS("gs-changements");if($("t2").getAttribute("aria-pressed")==="true")return GS("gs-historique");return GS("gs-fichiers")};const GS=k=>(GUIDE.fr.keys||{})[k]||1;document.addEventListener("keydown",e=>{if(e.key==="F1"){e.preventDefault();hopen(gsection())}},true);window.addEventListener("help",e=>e.preventDefault());const BUL=__BULLES__;const bkey=t=>{t=(t||"").trim().replace(/\s*\(\d+\)$/,"");return t.length>1&&t.endsWith("…")?t.slice(0,-1):t};const bulle=el=>{if(el.dataset.fix)return;if(el.dataset.g&&BUL.guide[el.dataset.g]){el.title=el.dataset.tb=BUL.guide[el.dataset.g];return}if(el.title!==(el.dataset.tb||""))el.dataset.t0=el.title;const lab=el.labels&&el.labels[0]?[...el.labels[0].childNodes].filter(n=>n.nodeType===3).map(n=>n.data).join(""):"";for(const x of [el.getAttribute("aria-label"),el.dataset.t0,lab,el.getAttribute("placeholder"),el.matches("button,a")?el.textContent:""]){const k=bkey(x);if(!k)continue;let v=BUL.exact[k];if(!v)for(const p in BUL.debut)if(k.startsWith(p)){v=BUL.debut[p];break}if(!v&&el.matches("button")){let best="";for(const p in BUL.exact)if(p.length>best.length&&k.startsWith(p))best=p;if(best)v=BUL.exact[best]}if(v){el.title=el.dataset.tb=v;return}}const c=el.closest(".xhead")?"sort":el.closest(".addr")?"crumb":el.closest(".xnav")?"nav":el.closest("#gtoc")?"toc":el.closest("#rd")&&el.matches("button")?"repo":"";if(c){const t0=el.dataset.t0||el.textContent.replace(/ [↑↓]$/,"").trim();el.title=el.dataset.tb=(c==="sort"||c==="toc"?"":t0+"\n")+BUL.ctx[c]}};const BSEL="button,a,select,input,textarea";document.addEventListener("pointerover",e=>{survol=e.target;const el=e.target.closest&&e.target.closest(BSEL);if(el)bulle(el)},true);document.addEventListener("focusin",e=>{survol=e.target;const el=e.target.closest&&e.target.closest(BSEL);if(el)bulle(el)});$("hno").onclick=()=>$("helpd").close();$("hprefs").onclick=()=>{$("helpd").close();prefsOpen()};
function prefsOpen(){if(repo&&S){settings(false);setTimeout(ghAccList,0);setTimeout(()=>{const p=$("prefs");if(p)p.scrollIntoView({block:"nearest"})},50);return}
  dialog("Préférences de Sloop","Fermer",[],()=>{},$("prefs"),"",null);$("cancel").hidden=true;$("dlg").addEventListener("close",()=>{$("cancel").hidden=false},{once:true})}
window.addEventListener("focus",()=>{if(!S&&H&&!busy&&!document.querySelector("dialog[open]"))loadHome();if(repo&&S&&!busy&&!$("dlg").open&&!$("choice").open&&!$("ex").open&&!$("view").open&&!$("ld").open&&!$("cd").open&&!$("kd").open&&!$("rd").open)api("state",{repo}).then(r=>{if(!busy&&r.state.repo===repo)render(r.state)}).catch(()=>{})});
const PAGEID=Array.from(crypto.getRandomValues(new Uint8Array(12)),b=>b.toString(16).padStart(2,"0")).join("");let leaving=false,lostN=0;
async function alive(){while(!leaving){try{const r=await fetch("/vie",{method:"POST",headers:{"X-Token":TOKEN,"X-Page":PAGEID}});if(r.status===403){say("L'application a été relancée. Rechargez cette page.","err");return}
      lostN=0;const rd=r.body.getReader();while(!(await rd.read()).done);}catch{}
    if(leaving)return;if(++lostN===3)say("L'application est arrêtée. Relancez Sloop ; vous pouvez fermer cette page.","err");await new Promise(f=>setTimeout(f,lostN<5?700:5000))}}
window.addEventListener("pagehide",()=>{leaving=true;navigator.sendBeacon("/fermeture",JSON.stringify({token:TOKEN,page:PAGEID}))});
window.addEventListener("pageshow",e=>{if(e.persisted){leaving=false;alive()}});alive();
history.replaceState({},"");run(async()=>{await start();const r=await api("repos");if(!r.asked)gopen()});
</script></body></html>"""


# ---------- Langue : le français est la langue d'origine, l'anglais vient de ce tableau ----------

ANGLAIS = [l.split("⇒") for l in r"""
Changer de dépôt⇒Switch repository
Branche⇒Branch
Récupérer⇒Pull
Récupérer ces fichiers⇒Recover
Envoyer⇒Push
Vérifier le serveur⇒Check server
Actualiser⇒Refresh
Réglages⇒Settings
Synchroniser avec GitHub⇒Sync with GitHub
Fermer le message⇒Close message
Mes dépôts Git⇒My Git repositories
+ Ajouter un dépôt⇒+ Add a repository
Chercher un dépôt⇒Search repositories
Fichiers du projet⇒Project files
Changements⇒Changes
Historique⇒History
Récupérer des fichiers disparus⇒Recover missing files
Ajouter des fichiers ou des dossiers⇒Add files or folders
Annuler la fusion en cours⇒Cancel the current merge
Supprimer⇒Delete
Remettre⇒Put back
Qu'avez-vous changé ?⇒What did you change?
Ex. : Corrige le formulaire de contact⇒E.g. Fix the contact form
Enregistrer et envoyer⇒Save and push
Enregistrer seulement⇒Save only
Annuler⇒Cancel
Choisir des fichiers ou des dossiers⇒Choose files or folders
Ajouter⇒Add
Tout mettre sur cette branche⇒Move everything to this branch
Voir sur GitHub⇒View on GitHub
Fermer⇒Close
Ajouter un dépôt⇒Add a repository
Créer un nouveau dépôt⇒Create a new repository
Un nouveau projet vide, avec le nom de votre choix.⇒A new empty project, with the name you choose.
Depuis mon ordinateur⇒From my computer
Un dossier déjà présent sur ce PC, suivi par Git ou non.⇒A folder already on this PC, tracked by Git or not.
Depuis GitHub ou un autre serveur⇒From GitHub or another server
Copie un dépôt en ligne sur ce PC, à partir de son adresse.⇒Copies an online repository to this PC from its address.
Connectez l'application à votre compte GitHub pour retrouver vos dépôts en ligne et les copier sur cet ordinateur. Une fenêtre de connexion GitHub peut s'ouvrir. L'application ne conserve ni votre mot de passe ni votre connexion.⇒Connect the app to your GitHub account to find your online repositories and copy them to this computer. A GitHub sign-in window may open. The app keeps neither your password nor your sign-in.
Copier dans⇒Copy to
Votre nom et votre courriel accompagnent chaque enregistrement. Ils serviront à tous vos dépôts.⇒Your name and email are attached to every save. They will be used for all your repositories.
Votre nom⇒Your name
Votre courriel⇒Your email
Plus tard⇒Later
Se connecter à GitHub⇒Sign in to GitHub
Nouveau⇒New
Modifié⇒Modified
Supprimé⇒Deleted
Renommé⇒Renamed
Conflit⇒Conflict
L'application est arrêtée. Relancez Sloop ; vous pouvez fermer cette page.⇒The app has stopped. Start Sloop again; you can close this page.
Aucun résultat⇒No results
Aucun dépôt pour l'instant⇒No repositories yet
Essayez un autre nom.⇒Try another name.
Cliquez sur « + Ajouter un dépôt » pour commencer.⇒Click “+ Add a repository” to get started.
Retirer⇒Remove
Pas encore relié à un serveur⇒Not linked to a server yet
Conflit à régler⇒Conflict to resolve
 à envoyer⇒ to push
 à récupérer⇒ to pull
Aucun changement⇒No changes
Branche ⇒Branch 
Aucune branche⇒No branch
\nS'il a été déplacé, retirez-le de la liste puis ajoutez-le à son nouvel emplacement.⇒\nIf it was moved, remove it from the list, then add it from its new location.
Retirer ⇒Remove 
 de la liste⇒ from the list
+ Ajouter un dépôt…⇒+ Add a repository…
Retirer « ⇒Remove “
 » de la liste ?\n\nLe dossier et ses fichiers restent sur votre ordinateur et sur le serveur.⇒” from the list?\n\nThe folder and its files stay on your computer and on the server.
« ⇒“
 » est retiré de la liste.⇒” was removed from the list.
Pas encore d'adresse distante⇒No remote address yet
(aucune branche)⇒(no branch)
+ Nouvelle branche…⇒+ New branch…
 fichiers retirés de la liste.⇒ files removed from the list.
 fichier retiré de la liste.⇒ file removed from the list.
Aucun enregistrement pour l'instant.⇒Nothing saved yet.
Inclure ⇒Include 
Retirer de la liste (le fichier reste sur votre ordinateur)⇒Remove from the list (the file stays on your computer)
 » est retiré de la liste. Le fichier n'est pas effacé.⇒” was removed from the list. The file was not deleted.
Aucun changement affiché, mais des fichiers sont retirés de la liste. Cliquez sur « Remettre » pour les revoir.⇒No changes shown, but some files were removed from the list. Click “Put back” to see them again.
Aucun changement sur cet ordinateur.⇒No changes on this computer.
 Un doute ? Cliquez sur « Vérifier le serveur ».⇒ Not sure? Click “Check server”.
 sur ⇒ of 
Ajoutez une adresse distante dans Réglages⇒Add a remote address in Settings
Vos changements s'afficheront ici.⇒Your changes will appear here.
Ces ⇒These 
 fichiers seront SUPPRIMÉS⇒ files will be DELETED
Ce fichier sera SUPPRIMÉ⇒This file will be DELETED
 du dépôt⇒ from the repository
 et de GitHub (ou de votre serveur)⇒ and from GitHub (or your server)
\n… et ⇒\n… and 
 autres⇒ more
\n\nContinuer ? Pour les garder, annulez puis décochez-les.⇒\n\nContinue? To keep them, cancel and uncheck them.
Écrivez un message qui décrit vos changements.⇒Write a message that describes your changes.
C'est enregistré et envoyé.⇒Saved and pushed.
C'est enregistré sur votre ordinateur.⇒Saved on your computer.
C'est envoyé.⇒Pushed.
Vous avez la dernière version.⇒You have the latest version.
Annuler la fusion ? Les corrections de conflit déjà faites seront perdues.⇒Cancel the merge? Conflict fixes already made will be lost.
Fusion annulée.⇒Merge cancelled.
Les fichiers sont de retour dans la liste, non cochés.⇒The files are back in the list, unchecked.
Document texte⇒Text document
Document Markdown⇒Markdown document
Document PDF⇒PDF document
Document Word⇒Word document
Feuille Excel⇒Excel sheet
Présentation⇒Presentation
Page web⇒Web page
Feuille de style⇒Style sheet
Dossier⇒Folder
Fichier ⇒File 
Fichier⇒File
Ko⇒KB
Mo⇒MB
Go⇒GB
 o⇒ B
Précédent⇒Back
Suivant⇒Forward
Dossier parent⇒Parent folder
Icônes⇒Icons
Emplacements⇒Locations
Fichiers et dossiers⇒Files and folders
Cliquez dans le vide pour taper un chemin⇒Click the empty area to type a path
Chemin du dossier⇒Folder path
Rechercher dans ⇒Search in 
Nom⇒Name
État⇒Status
Modifié le⇒Modified
Taille⇒Size
Aucun résultat.⇒No results.
Ce dossier est vide.⇒This folder is empty.
 éléments⇒ items
 élément⇒ item
 (2000 affichés, utilisez la recherche)⇒ (2000 shown, use search)
Vider la sélection⇒Clear selection
Détails⇒Details
Aucun fichier dans ce dépôt pour l'instant. Ajoutez des fichiers, puis enregistrez-les dans l'onglet « Changements ».⇒No files in this repository yet. Add files, then save them in the “Changes” tab.
Renommer⇒Rename
Aide⇒Help
Version⇒Version
À jour⇒Up to date
Renommer le dossier⇒Rename folder
Renommer le fichier⇒Rename file
Nouveau nom⇒New name
C'est renommé. Enregistrez ce changement dans l'onglet « Changements ».⇒Renamed. Save this change in the “Changes” tab.
Supprimer ⇒Delete 
 fichiers⇒ files
Supprimer 1 fichier⇒Delete 1 file
\nVous pouvez les récupérer dans : ⇒\nYou can recover them from: 
Retirer de la liste seulement⇒Remove from the list only
Les fichiers restent sur votre ordinateur.⇒The files stay on your computer.
Retiré de la liste. Rien n'est effacé.⇒Removed from the list. Nothing was deleted.
Supprimer de l'ordinateur⇒Delete from the computer
Les fichiers quittent le projet et vont dans la corbeille de l'application.⇒The files leave the project and go to the app's own trash.
C'est supprimé de votre ordinateur.⇒Deleted from your computer.
 Les fichiers marqués « Supprimé » étaient déjà dans le dépôt : enregistrez et envoyez pour les retirer aussi du serveur.⇒ Files marked “Deleted” were already in the repository: save and push to remove them from the server too.
 Cliquez sur « Envoyer » pour les retirer aussi du serveur.⇒ Click “Push” to remove them from the server too.
 Ils restent visibles dans l'historique.⇒ They stay visible in the history.
Retirer du dépôt seulement⇒Remove from the repository only
C'est retiré du dépôt et enregistré.⇒Removed from the repository and saved.
Supprimer du dépôt et de l'ordinateur⇒Delete from the repository and the computer
Les fichiers vont dans la corbeille de l'application.⇒The files go to the app's own trash.
C'est supprimé et enregistré.⇒Deleted and saved.
Nouvelle branche⇒New branch
Créer⇒Create
Nom de la branche⇒Branch name
ex. : page-contact⇒e.g. contact-page
Branche créée.⇒Branch created.
Vous êtes sur « ⇒You are on “
 ».⇒”.
Dossier…⇒Folder…
Fichier…⇒File…
Parcourir⇒Browse
Ce choix contient ⇒This selection contains 
 fichiers à copier dans le projet. Continuer ?⇒ files to copy into the project. Continue?
Ces fichiers existent déjà dans le projet :\n⇒These files already exist in the project:\n
\n\nLes remplacer ?⇒\n\nReplace them?
 dans le projet.⇒ into the project.
Ajout en cours…⇒Adding…
Ajout en cours⇒Adding
Supprimé sur le serveur, encore sur votre ordinateur⇒Deleted on the server, still on your computer
Enregistré ici, jamais arrivé sur le serveur⇒Saved here, never reached the server
Jamais enregistré⇒Never saved
Retiré de la liste ou du dépôt⇒Removed from the list or the repository
Ignoré par le fichier .gitignore⇒Ignored by the .gitignore file
Ce dossier contient son propre dépôt Git, son contenu n'est donc pas envoyé. Le cocher l'intègre au projet.⇒This folder contains its own Git repository, so its contents are not pushed. Checking it adds them to the project.
 éléments ne sont pas sur le serveur⇒ items are not on the server
 élément n'est pas sur le serveur⇒ item is not on the server
Vos fichiers sont sur une autre branche⇒Your files are on another branch
Tout est bien sur le serveur⇒Everything is on the server
Dossier vérifié : ⇒Folder checked: 
\nServeur : ⇒\nServer: 
, branche « ⇒, branch “
 », ⇒”, 
 fichier⇒ file
fichier⇒file
Le serveur affiche d'abord la branche « ⇒The server shows the branch “
 », mais vos envois vont sur « ⇒” first, but you push to “
 ». C'est pourquoi vos fichiers peuvent sembler absents.⇒”. That is why your files may seem to be missing.
Vérification du serveur…⇒Checking the server…
Envoi en cours…⇒Pushing…
Certains fichiers ne sont pas encore sur le serveur.⇒Some files are not on the server yet.
C'est envoyé et vérifié : les fichiers choisis sont sur le serveur.⇒Pushed and checked: the chosen files are on the server.
Réunir vos fichiers avec la branche « ⇒Combine your files with the branch “
 » et les y envoyer ?⇒” and push them there?
Vos fichiers sont maintenant sur la branche « ⇒Your files are now on the branch “
Ces fichiers ne sont plus dans le projet, mais Git en garde une copie. Cochez ceux que vous voulez retrouver.⇒These files are no longer in the project, but Git keeps a copy. Check the ones you want back.
Aucun fichier disparu dans l'historique de cette branche. Vérifiez aussi les autres branches.⇒No missing files in this branch's history. Check the other branches too.
Supprimé de l'ordinateur, encore dans le dépôt⇒Deleted from the computer, still in the repository
Supprimé du dépôt le ⇒Deleted from the repository on 
 fichiers sont de retour⇒ files are back
1 fichier est de retour⇒1 file is back
Aucun fichier récupéré⇒No files recovered
 sur votre ordinateur.⇒ on your computer.
 Pour les remettre sur le serveur, écrivez un message et cliquez sur « Enregistrer et envoyer ».⇒ To put them back on the server, write a message and click “Save and push”.
Remet les fichiers disparus⇒Restore missing files
Privé⇒Private
, vide⇒, empty
, modifié le ⇒, modified 
Échec⇒Failed
Sur cet ordinateur⇒On this computer
Aucun dépôt sur ce compte pour l'instant.⇒No repositories on this account yet.
Copier sur cet ordinateur (⇒Copy to this computer (
Enregistrer⇒Save
Copier sur cet ordinateur⇒Copy to this computer
Arrêter⇒Stop
Terminer⇒Done
Connexion à GitHub…⇒Connecting to GitHub…
Réessayer⇒Try again
Connecté au compte « ⇒Signed in as “
 » : ⇒”: 
dépôt⇒repository
dépôts⇒repositories
 sur GitHub, dont ⇒ on GitHub, of which 
 sur cet ordinateur.⇒ on this computer.
 Cochez ceux que vous voulez copier ici.⇒ Check the ones you want to copy here.
Recherche des nouveautés en ligne…⇒Looking for updates online…
Impossible de vérifier : ⇒Could not check: 
Copie…⇒Copying…
Copie de « ⇒Copying “
 »…⇒”…
dépôt copié⇒repository copied
dépôts copiés⇒repositories copied
C'est enregistré. ⇒Saved. 
Copie arrêtée. ⇒Copy stopped. 
\nÉchec :\n⇒\nFailed:\n
Arrêt après la copie en cours…⇒Stopping after the current copy…
\n  … et ⇒\n  … and 
synchronisation en cours…⇒syncing…
Synchroniser « ⇒Syncing “
 » va supprimer des fichiers.\n⇒” will delete files.\n
\nDe cet ordinateur, car ils ont été supprimés sur GitHub :\n⇒\nFrom this computer, because they were deleted on GitHub:\n
\nDe GitHub, car vous les avez supprimés ici :\n⇒\nFrom GitHub, because you deleted them here:\n
\nContinuer ?⇒\nContinue?
rien n'a été modifié. ⇒nothing was changed. 
Pour remettre ces fichiers sur GitHub, utilisez « Vérifier le serveur ». ⇒To put these files back on GitHub, use “Check server”. 
Pour retrouver ici les fichiers supprimés, utilisez « Récupérer des fichiers disparus ».⇒To get the deleted files back here, use “Recover missing files”.
Le contenu en ligne change en ce moment. Réessayez dans un instant.⇒The online content is changing right now. Try again in a moment.
synchronisation interrompue.\n⇒sync interrupted.\n
pas encore relié à GitHub. Utilisez « Réglages » pour le créer en ligne.⇒not linked to GitHub yet. Use “Settings” to create it online.
nouveauté récupérée⇒update pulled
nouveautés récupérées⇒updates pulled
enregistrement envoyé⇒save pushed
enregistrements envoyés⇒saves pushed
déjà synchronisé⇒already in sync
 changements ne sont pas encore enregistrés⇒ changes are not saved yet
1 changement n'est pas encore enregistré⇒1 change is not saved yet
. Allez dans l'onglet « Changements ».⇒. Go to the “Changes” tab.
Nom du dépôt⇒Repository name
ex. : mon-site⇒e.g. my-site
Placer dans⇒Location
Dossier de destination⇒Destination folder
Ce nom ne peut pas être utilisé sur GitHub. Utilisez des lettres, des chiffres et des tirets.⇒This name cannot be used on GitHub. Use letters, digits and hyphens.
Le dépôt est créé sur votre ordinateur, mais pas sur GitHub.\n⇒The repository was created on your computer, but not on GitHub.\n
\nPour réessayer : « Réglages », puis « Créer ce dépôt sur GitHub ».⇒\nTo try again: “Settings”, then “Create this repository on GitHub”.
Ajouter un dépôt depuis mon ordinateur⇒Add a repository from my computer
Chemin du dossier ou du fichier⇒Path of the folder or file
Ce dossier n'est pas encore suivi par Git :\n⇒This folder is not tracked by Git yet:\n
\n\nCommencer à le suivre ?⇒\n\nStart tracking it?
Copier depuis une adresse⇒Copy from an address
Copier⇒Copy
Adresse du dépôt⇒Repository address
https://github.com/nom/projet.git⇒https://github.com/name/project.git
Copie en cours…⇒Copying…
Qui peut le voir ?⇒Who can see it?
Privé : vous seul⇒Private: only you
Public : tout le monde⇒Public: everyone
Créer aussi ce dépôt sur GitHub⇒Also create this repository on GitHub
Nom sur GitHub : ⇒Name on GitHub: 
Création sur GitHub… Une fenêtre de connexion peut s'ouvrir.⇒Creating on GitHub… A sign-in window may open.
 » existe déjà sur votre compte GitHub.\n\nRelier ce projet au dépôt existant ? Pour utiliser un autre nom, annulez.⇒” already exists on your GitHub account.\n\nLink this project to the existing repository? To use another name, cancel.
Rien n'a été créé sur GitHub, car le nom « ⇒Nothing was created on GitHub, because the name “
 » est déjà pris. Choisissez un autre nom.⇒” is already taken. Choose another name.
Le projet est relié à « ⇒The project is linked to “
 »⇒”
 » est créé sur GitHub⇒” was created on GitHub
 (privé).⇒ (private).
 Vérifiez votre nom et votre courriel : ils accompagnent chaque enregistrement.⇒ Check your name and email: they are attached to every save.
Créer sur GitHub⇒Create on GitHub
Retirer ce projet de la liste⇒Remove this project from the list
Créer ce dépôt sur GitHub⇒Create this repository on GitHub
L'adresse sera remplie pour vous.⇒The address will be filled in for you.
Réglages de « ⇒Settings for “
Réglages du projet⇒Project settings
Nom affiché dans l'application⇒Name shown in the app
Adresse du dépôt sur GitHub ou un autre serveur⇒Repository address on GitHub or another server
Le dépôt est prêt.⇒The repository is ready.
Réglages enregistrés.⇒Settings saved.
Le dépôt est ajouté. Vérifiez ces réglages avant votre premier envoi. Votre nom et votre courriel accompagnent chaque enregistrement.⇒The repository was added. Check these settings before your first push. Your name and email are attached to every save.
L'application a été relancée. Rechargez cette page.⇒The app was restarted. Reload this page.
changement⇒change
changements⇒changes
 (introuvable)⇒ (not found)
Projet⇒Project
Dossier personnel⇒Home folder
Bureau⇒Desktop
Téléchargements⇒Downloads
Choisir des fichiers⇒Choose files
Choisir un fichier⇒Choose a file
Choisir un dossier⇒Choose a folder
Git a signalé une erreur sans détail.⇒Git reported an error without details.
Ce dossier contient son propre dépôt Git⇒This folder contains its own Git repository
Peut contenir un secret⇒May contain a secret
(aucune différence de contenu)⇒(no difference in content)
(ce fichier n'est plus sur votre ordinateur)⇒(this file is no longer on your computer)
(lien ou dossier : aperçu non disponible)⇒(link or folder: no preview available)
(image ou fichier binaire : aperçu non disponible)⇒(image or binary file: no preview available)
(fichier binaire : aperçu non disponible)⇒(binary file: no preview available)
(fichier vide)⇒(empty file)
Git n'est pas connecté à GitHub sur cet ordinateur. Réessayez et connectez-vous dans la fenêtre qui s'ouvre. Si aucune fenêtre ne s'ouvre, réinstallez Git pour Windows avec l'option « Git Credential Manager ».⇒Git is not signed in to GitHub on this computer. Try again and sign in using the window that opens. If no window opens, reinstall Git for Windows with the “Git Credential Manager” option.
Dossier introuvable⇒Folder not found
Sloop est ouvert :⇒Sloop is open:
Cette fenêtre se ferme toute seule quand vous fermez la page dans le navigateur.⇒This window closes by itself when you close the page in the browser.
Le serveur contient des changements que vous n'avez pas. Cliquez sur « Récupérer », puis sur « Envoyer ».⇒The server has changes you don't have. Click “Pull”, then “Push”.
Connexion refusée par le serveur. Connectez-vous une première fois dans un terminal avec « git push » (ou « gh auth login » pour GitHub), puis réessayez.⇒The server refused the connection. Sign in once from a terminal with “git push” (or “gh auth login” for GitHub), then try again.
Git ne connaît pas encore votre nom. Ouvrez « Réglages » et indiquez votre nom et votre courriel.⇒Git doesn't know your name yet. Open “Settings” and enter your name and email.
Serveur injoignable. Vérifiez votre connexion internet et l'adresse distante.⇒Can't reach the server. Check your internet connection and the remote address.
Dépôt distant introuvable. Vérifiez l'adresse dans « Réglages » et vos droits d'accès.⇒Remote repository not found. Check the address in “Settings” and your access rights.
Des fichiers non enregistrés seraient écrasés. Enregistrez-les d'abord, puis recommencez.⇒Unsaved files would be overwritten. Save them first, then try again.
Les deux versions modifient les mêmes lignes. Corrigez les fichiers marqués « Conflit », puis enregistrez.⇒Both versions change the same lines. Fix the files marked “Conflict”, then save.
Le dépôt distant et votre dossier n'ont pas d'historique commun. Vérifiez que l'adresse distante est la bonne.⇒The remote repository and your folder have no shared history. Check that the remote address is correct.
Fichier de plus de 50 Mo⇒File over 50 MB
Ce fichier n'a plus de changement.⇒This file no longer has any changes.
Cochez au moins un fichier.⇒Check at least one file.
Ce fichier n'est plus dans le projet.⇒This file is no longer in the project.
Terminez d'abord la fusion en cours.⇒Finish the current merge first.
Votre connexion à GitHub a expiré. Réessayez : une fenêtre de connexion devrait s'ouvrir.⇒Your GitHub sign-in has expired. Try again: a sign-in window should open.
Nom de dépôt invalide.⇒Invalid repository name.
Ce projet est déjà relié à un serveur.⇒This project is already linked to a server.
Réponse inattendue de GitHub. Vérifiez votre compte avant de réessayer.⇒Unexpected reply from GitHub. Check your account before trying again.
Impossible de récupérer : ⇒Could not recover: 
Aucune adresse distante. Ajoutez-la dans « Réglages ».⇒No remote address. Add it in “Settings”.
Vous n'êtes sur aucune branche. Choisissez-en une d'abord.⇒You are not on any branch. Choose one first.
Une fusion est en cours. Corrigez les fichiers marqués « Conflit », puis enregistrez.⇒A merge is in progress. Fix the files marked “Conflict”, then save.
Vous êtes déjà sur la branche affichée par le serveur.⇒You are already on the branch shown by the server.
Ce nom n'est pas valide.⇒This name is not valid.
Cet élément n'est plus dans le projet.⇒This item is no longer in the project.
Un dossier ne peut pas être déplacé dans lui-même.⇒A folder cannot be moved into itself.
Ce fichier n'est plus sur votre ordinateur.⇒This file is no longer on your computer.
Ce nom ne peut pas être utilisé. Évitez les caractères < > : " / \\ | ? * et le point à la fin.⇒This name cannot be used. Avoid the characters < > : " / \\ | ? * and a dot at the end.
La fenêtre de sélection n'est pas disponible ici. Collez le chemin à la main.⇒The selection window is not available here. Paste the path by hand.
Cochez au moins un fichier ou un dossier.⇒Check at least one file or folder.
Aucun fichier à enregistrer dans ce choix : dossier vide ou déjà à jour. Git n'enregistre pas les dossiers vides.⇒No files to save in this selection: the folder is empty or already up to date. Git does not save empty folders.
Ce dossier n'est plus un dépôt Git lisible⇒This folder is no longer a readable Git repository
Dépôt inconnu.⇒Unknown repository.
Git n'est pas installé. Téléchargez-le sur https://git-scm.com, puis relancez Sloop.⇒Git is not installed. Download it from https://git-scm.com, then start Sloop again.
Git n'est pas installé, ou ce dossier n'existe plus.⇒Git is not installed, or this folder no longer exists.
Git n'a pas répondu à temps. Vérifiez votre connexion et votre authentification.⇒Git did not reply in time. Check your connection and your sign-in.
Ce dossier n'existe pas : ⇒This folder does not exist: 
Dossier : valeur invalide.⇒Folder: invalid value.
Adresse : valeur invalide.⇒Address: invalid value.
Branche : valeur invalide.⇒Branch: invalid value.
Chemin : valeur invalide.⇒Path: invalid value.
Identité : valeur invalide.⇒Identity: invalid value.
Adresse distante : valeur invalide.⇒Remote address: invalid value.
GitHub est injoignable. Vérifiez votre connexion internet, puis réessayez.⇒Can't reach GitHub. Check your internet connection, then try again.
GitHub a refusé la demande (code %d). Réessayez plus tard.⇒GitHub refused the request (code %d). Try again later.
Un autre dossier porte déjà ce nom : ⇒Another folder already has this name: 
Ce dépôt est introuvable sur votre compte GitHub.⇒This repository was not found on your GitHub account.
Votre connexion GitHub n'a pas le droit de créer un dépôt. Créez-le sur https://github.com/new, puis collez son adresse dans « Réglages ».⇒Your GitHub sign-in is not allowed to create a repository. Create it at https://github.com/new, then paste its address in “Settings”.
Ajoute les fichiers manquants⇒Add missing files
Remet les fichiers sur le serveur⇒Put files back on the server
Retire ⇒Remove 
%d fichiers⇒%d files
Un élément porte déjà ce nom : ⇒An item already has this name: 
\nChoisissez un autre dossier.⇒\nChoose another folder.
« %s » existe déjà et n'est pas vide. Pour l'utiliser, choisissez « Depuis mon ordinateur ».⇒“%s” already exists and is not empty. To use it, choose “From my computer”.
Ce fichier appartient à Git et ne peut pas être ajouté : ⇒This file belongs to Git and cannot be added: 
Impossible de lire ce dossier : %s⇒Could not read this folder: %s
%d fichier(s) à vérifier laissé(s) décoché(s).⇒%d file(s) to review left unchecked.
. Ces fichiers sont déjà à jour, ou ignorés par le fichier .gitignore.⇒. These files are already up to date, or ignored by the .gitignore file.
Adresse invalide.⇒Invalid address.
Ce dossier n'existe plus : ⇒This folder no longer exists: 
\n\nDétail de Git :\n⇒\n\nGit details:\n
GitHub n'a pas donné la liste de vos dépôts (code %d). Réessayez plus tard.⇒GitHub did not return your list of repositories (code %d). Try again later.
GitHub n'a pas pu créer le dépôt (code %d). %s⇒GitHub could not create the repository (code %d). %s
Cet emplacement est déjà à l'intérieur d'un autre dépôt Git : ⇒This location is already inside another Git repository: 
Deux éléments choisis portent le même nom : ⇒Two chosen items have the same name: 
Impossible de copier ce fichier, un dossier porte déjà ce nom : ⇒Could not copy this file, a folder already has this name: 
Windows ou votre système refuse l'accès à ce dossier : ⇒Windows or your system denies access to this folder: 
Le conflit n'est pas encore corrigé dans : ⇒The conflict is not fixed yet in: 
Impossible de supprimer « %s ». Il est peut-être ouvert dans un autre programme.\n%d fichier(s) déjà déplacé(s) dans : %s\n%s⇒Could not delete “%s”. It may be open in another program.\n%d file(s) already moved to: %s\n%s
Ce dossier contient le projet lui-même : ⇒This folder contains the project itself: 
Ce dossier ne peut pas être ajouté : ⇒This folder cannot be added: 
Ce fichier ne peut pas être ajouté : ⇒This file cannot be added: 
Introuvable : ⇒Not found: 
Impossible de copier ici, le nom est déjà pris : ⇒Could not copy here, the name is already taken: 
Rien à enregistrer pour : ⇒Nothing to save for: 
Session expirée. Rechargez la page.⇒Session expired. Reload the page.
Erreur inattendue : %s⇒Unexpected error: %s
 et %d autres⇒ and %d more
Enregistré sur votre ordinateur, mais pas envoyé.\n⇒Saved on your computer, but not pushed.\n
Action inconnue.⇒Unknown action.
Dépôt ouvert⇒Current repository
Changer⇒Change
Choisir un dépôt⇒Choose a repository
Ouvert⇒Open
Changer de dépôt. Dépôt ouvert : ⇒Switch repository. Current repository: 
Vos fichiers ont le vent en poupe.⇒Smooth sailing for your files.
Git n'est pas connecté à GitHub sur cet ordinateur. Installez « GitHub CLI » (https://cli.github.com), tapez « gh auth login » dans un terminal, puis réessayez.⇒Git is not signed in to GitHub on this computer. Install “GitHub CLI” (https://cli.github.com), type “gh auth login” in a terminal, then try again.
Sloop s'est arrêté à cause d'une erreur. Copiez ce message :\n\n⇒Sloop stopped because of an error. Copy this message:\n\n
Lien GitHub⇒GitHub link
Lien avec GitHub⇒GitHub link
Votre compte⇒Your account
Ce dépôt⇒This repository
Dépôt sur GitHub⇒Repository on GitHub
compte/nom, ou adresse complète⇒account/name, or full address
Changer de compte⇒Switch account
Se déconnecter⇒Sign out
Tester le lien⇒Test link
Enregistrer le lien⇒Save link
Délier⇒Unlink
Vérification du compte…⇒Checking the account…
Connecté à GitHub : ⇒Signed in to GitHub: 
Pas connecté à GitHub.⇒Not signed in to GitHub.
Connexion… Une fenêtre GitHub peut s'ouvrir.⇒Signing in… A GitHub window may open.
Se déconnecter de GitHub sur cet ordinateur ?\n\nTous les programmes qui utilisent Git devront se reconnecter. Vos fichiers et vos dépôts ne changent pas.⇒Sign out of GitHub on this computer?\n\nEvery program that uses Git will have to sign in again. Your files and repositories do not change.
Vous êtes déconnecté de GitHub.⇒You are signed out of GitHub.
Relié à ⇒Linked to 
Pas encore relié. Choisissez un dépôt existant ou créez-le sur GitHub.⇒Not linked yet. Choose an existing repository or create it on GitHub.
Test du lien…⇒Testing the link…
Enregistrement du lien…⇒Saving the link…
Le lien est enregistré et fonctionne.⇒The link is saved and working.
Délier ce projet de GitHub ?\n\nVos fichiers restent sur votre ordinateur et sur GitHub, mais vous ne pourrez plus envoyer ni récupérer tant qu'il n'est pas relié de nouveau.⇒Unlink this project from GitHub?\n\nYour files stay on your computer and on GitHub, but you won't be able to push or pull until it is linked again.
Ce projet n'est plus relié à GitHub.⇒This project is no longer linked to GitHub.
Remplacer le lien actuel ?\n\nAncien : ⇒Replace the current link?\n\nOld: 
\nNouveau : ⇒\nNew: 
\n\nVos prochains envois iront vers le nouveau dépôt.⇒\n\nYour next pushes will go to the new repository.
Le lien fonctionne : vous pouvez récupérer et envoyer.⇒The link works: you can pull and push.
Le lien fonctionne, mais votre compte peut seulement lire ce dépôt, pas y envoyer de fichiers.⇒The link works, but your account can only read this repository, not push files to it.
Le lien fonctionne en lecture. Connectez-vous pour vérifier le droit d'envoyer.⇒The link works for reading. Sign in to check whether you can push.
N'écrivez pas de mot de passe ni de clé dans l'adresse. Utilisez « Se connecter à GitHub ».⇒Don't put a password or key in the address. Use “Sign in to GitHub”.
La connexion vient du programme « GitHub CLI ». Pour vous déconnecter, tapez « gh auth logout » dans un terminal.⇒This sign-in comes from the “GitHub CLI” program. To sign out, type “gh auth logout” in a terminal.
Écrivez le nom ou l'adresse du dépôt.⇒Enter the repository name or address.
Enregistrer sur mon ordinateur⇒Save to my computer
Cochez d'abord, dans « Fichiers du projet », les fichiers ou dossiers à enregistrer.⇒First tick, in “Project files”, the files or folders to save.
1 fichier enregistré dans :\n⇒1 file saved to:\n
 fichiers enregistrés dans :\n⇒ files saved to:\n
\nAbsents de votre ordinateur, non enregistrés : ⇒\nNot on your computer, not saved: 
Choisissez un dossier en dehors du projet.⇒Choose a folder outside the project.
Ces fichiers ne sont pas sur votre ordinateur. Récupérez-les d'abord avec « Récupérer des fichiers disparus ».⇒These files are not on your computer. Get them back first with “Recover missing files”.
Mettre à jour⇒Update
Une version plus récente existe là d'où vous l'avez ajouté. Cliquez sur « Mettre à jour ».⇒A newer version exists where you added it from. Click “Update”.
Ces fichiers ont aussi été modifiés dans le projet, sans être enregistrés :\n⇒These files were also changed in the project and not saved:\n
\n\nLes remplacer par la nouvelle version ?⇒\n\nReplace them with the new version?
1 fichier mis à jour depuis son emplacement d'origine. Enregistrez-le dans l'onglet « Changements ».⇒1 file updated from where it came from. Save it in the “Changes” tab.
 fichiers mis à jour depuis leur emplacement d'origine. Enregistrez-les dans l'onglet « Changements ».⇒ files updated from where they came from. Save them in the “Changes” tab.
Aucune mise à jour pour ce choix.⇒No update for this selection.
Origine⇒Origin
\nVient de : ⇒\nComes from: 
Nouvelle version⇒New version
Revenir à cette version⇒Go back to this version
Remettre tout le projet comme il était le ⇒Put the whole project back as it was on 
 ?\n\n« ⇒?\n\n“
 »\n\nLes fichiers ajoutés depuis iront dans la corbeille de l'application. Rien n'est perdu : l'historique garde tout.\nEnsuite, enregistrez et envoyez pour garder ce retour en arrière.⇒”\n\nFiles added since then go to the app's own trash. Nothing is lost: the history keeps everything.\nThen save and push to keep this rollback.
Le projet est revenu à cette version. Vérifiez les changements, puis enregistrez-les pour garder ce retour en arrière.⇒The project is back to this version. Check the changes, then save them to keep this rollback.
Enregistrez ou retirez d'abord vos changements en cours (y compris ceux retirés de la liste) : ils seraient remplacés.⇒First save or remove your current changes (including those removed from the list): they would be replaced.
Le projet est déjà à cette version.⇒The project is already at this version.
Enregistrement inconnu.⇒Unknown save.
La fenêtre de choix ne s'ouvre pas. Collez ici le chemin du dossier où enregistrer :⇒The folder window does not open. Paste here the path of the folder to save to:
\nCopie : ⇒\nCopy: 
\nSur l'ordinateur : ⇒\nOn this computer: 
Vient de : ⇒Comes from: 
Copie : ⇒Copy: 
Sur l'ordinateur : ⇒On this computer: 
Branches⇒Branches
Gérer les branches…⇒Manage branches…
Branche actuelle : ⇒Current branch: 
actuelle⇒current
Déjà fusionnée⇒Already merged
 à recevoir⇒ to pull
Pas encore sur GitHub⇒Not on GitHub yet
Aller sur cette branche⇒Switch to this branch
Fusionner ici⇒Merge here
Seulement sur GitHub⇒Only on GitHub
Récupérer cette branche⇒Get this branch
Supprimer sur GitHub⇒Delete on GitHub
Supprimer cette branche sur GitHub ?\n\n⇒Delete this branch on GitHub?\n\n
\n\nPersonne ne pourra plus la récupérer.⇒\n\nNobody will be able to get it back.
La branche est supprimée.⇒The branch is deleted.
Fusionner cette branche dans la branche actuelle ?\n\n⇒Merge this branch into the current branch?\n\n
\n\nSes enregistrements seront ajoutés à la branche actuelle. Ensuite, cliquez sur « Envoyer » pour les mettre sur GitHub.⇒\n\nIts saves will be added to the current branch. Then click “Push” to put them on GitHub.
La branche actuelle contient déjà tout cela : rien à fusionner.⇒The current branch already has all of it: nothing to merge.
Des fichiers sont en conflit. Corrigez les fichiers marqués « Conflit » dans « Changements », puis enregistrez. Pour tout annuler : « Annuler la fusion en cours ».⇒Some files are in conflict. Fix the files marked “Conflict” in “Changes”, then save. To undo it all: “Cancel the current merge”.
La fusion est faite. Cliquez sur « Envoyer » pour la mettre sur GitHub.⇒The merge is done. Click “Push” to put it on GitHub.
Nouveau nom de la branche :⇒New name for the branch:
La branche est renommée. Le prochain envoi la mettra sur GitHub sous ce nom.⇒The branch is renamed. The next push will put it on GitHub under this name.
Supprimer cette branche de l'ordinateur ?\n\n⇒Delete this branch from the computer?\n\n
Supprimer aussi cette branche sur GitHub ?\n\n⇒Also delete this branch on GitHub?\n\n
Cette branche a des enregistrements qui ne sont dans aucune autre branche. Ils seront perdus.\n\nLa supprimer quand même ?⇒This branch has saves that are in no other branch. They will be lost.\n\nDelete it anyway?
Ce nom ne convient pas. Utilisez des lettres, des chiffres et des tirets, sans espace.⇒This name will not do. Use letters, digits and hyphens, with no spaces.
Enregistrez ou retirez d'abord vos changements en cours : la fusion pourrait les mélanger.⇒First save or remove your current changes: the merge could mix them up.
Cette branche n'existe pas.⇒This branch does not exist.
On ne peut pas fusionner une branche dans elle-même.⇒A branch cannot be merged into itself.
Une branche porte déjà ce nom.⇒A branch already has this name.
Allez d'abord sur une autre branche : on ne peut pas supprimer la branche où l'on se trouve.⇒First switch to another branch: you cannot delete the branch you are on.
Glisser pour changer la largeur. Double-clic : largeur d'origine.⇒Drag to change the width. Double-click: original width.
Répertoire de sauvegarde⇒Backup folder
Dossier où « Enregistrer sur mon ordinateur » s'ouvre⇒Folder where “Save to my computer” opens
Valeur non valide.⇒Invalid value.
 Les derniers changements de GitHub ont été pris aussi.⇒ The latest changes from GitHub were included too.
 GitHub n'a pas pu être joint : seule la version de l'ordinateur a été fusionnée.⇒ GitHub could not be reached: only the computer's version was merged.
 (Vérifié aussi sur GitHub.)⇒ (Also checked on GitHub.)
Envoyer sur GitHub⇒Push to GitHub
Cochez les enregistrements à envoyer sur la branche « ⇒Tick the saves to push to the branch “
 ». Les plus anciens partent d'abord : cocher un enregistrement coche aussi ceux d'avant.⇒”. The oldest go first: ticking a save also ticks the ones before it.
(sans message)⇒(no message)
… et 1 autre fichier⇒… and 1 more file
… et ⇒… and 
 autres fichiers⇒ more files
1 enregistrement sera envoyé.⇒1 save will be pushed.
 enregistrements seront envoyés.⇒ saves will be pushed.
 seront envoyés ; les autres restent sur votre ordinateur.⇒ will be pushed; the others stay on your computer.
Cochez au moins un enregistrement.⇒Tick at least one save.
Rien à envoyer : tout est déjà sur GitHub.⇒Nothing to push: everything is already on GitHub.
Les enregistrements choisis sont envoyés. Les autres restent sur votre ordinateur.⇒The chosen saves are pushed. The others stay on your computer.
Enregistrement⇒Save
Correction⇒Correction
Premier enregistrement⇒First save
Fusion⇒Merge
Changement de branche⇒Branch change
Retour en arrière⇒Rollback
Récupération⇒Pull
Changement pris d'une autre branche⇒Change taken from another branch
Réorganisation⇒Reorganization
Autre action⇒Other action
Avant une correction⇒Before a correction
Avant une réorganisation⇒Before a reorganization
Changements mis de côté⇒Changes set aside
Étiquette supprimée⇒Deleted tag
Corriger le dernier enregistrement⇒Fix the last save
Changez le message du dernier enregistrement ou ajoutez-y un fichier oublié, tant qu'il n'est pas encore envoyé sur GitHub.⇒Change the message of the last save or add a forgotten file to it, as long as it has not been pushed to GitHub.
Cet enregistrement est déjà sur GitHub : il ne peut plus être corrigé. Faites plutôt un nouvel enregistrement.⇒This save is already on GitHub: it can no longer be fixed. Make a new save instead.
Nouveau message⇒New message
Corriger⇒Fix
Le dernier enregistrement est corrigé. L'ancienne version est gardée dans « Retrouver un travail perdu ».⇒The last save is fixed. The old version is kept in “Recover lost work”.
Mettre de côté⇒Set aside
Rangez vos changements en cours pour retrouver un dossier propre, puis remettez-les plus tard.⇒Put your current changes away to get a clean folder back, then bring them back later.
Nom (facultatif), ex. : essai du menu⇒Name (optional), e.g. menu test
Nom de la mise de côté⇒Name of what you set aside
Mettre de côté mes changements⇒Set my changes aside
Vos changements sont mis de côté. Le dossier est revenu au dernier enregistrement.⇒Your changes are set aside. The folder is back to the last save.
Les changements sont remis dans votre dossier.⇒The changes are back in your folder.
Les changements sont remis, mais certains fichiers sont en conflit. Corrigez les fichiers marqués « Conflit » dans « Changements ». La mise de côté est gardée.⇒The changes are back, but some files are in conflict. Fix the files marked “Conflict” in “Changes”. What you set aside is kept.
Jeter⇒Discard
Jeter « ⇒Discard “
 » ?\n\nSloop en garde une copie dans « Retrouver un travail perdu ».⇒”?\n\nSloop keeps a copy in “Recover lost work”.
La mise de côté est jetée. Une copie reste dans « Retrouver un travail perdu ».⇒It is discarded. A copy stays in “Recover lost work”.
Rien n'est mis de côté.⇒Nothing is set aside.
Mis de côté⇒Set aside
Comparer deux versions d'un fichier⇒Compare two versions of a file
Voyez ligne par ligne ce qui a changé entre deux versions, ou qui a écrit chaque ligne.⇒See line by line what changed between two versions, or who wrote each line.
Ancienne version⇒Older version
Sur le disque, maintenant⇒On disk, now
Comparer⇒Compare
Comparer : ⇒Compare: 
Qui a écrit chaque ligne⇒Who wrote each line
Qui a écrit chaque ligne : ⇒Who wrote each line: 
Étiquettes⇒Tags
Marquez une version importante, par exemple « v1.0 ». Sur GitHub, une étiquette sert de base à une « Release » (une version à télécharger).⇒Mark an important version, for example “v1.0”. On GitHub, a tag is the base of a “Release” (a version people can download).
Nouvelle étiquette⇒New tag
Version à étiqueter⇒Version to tag
Créer l'étiquette⇒Create the tag
Nom de l'étiquette⇒Tag name
Description (facultatif)⇒Description (optional)
ex. : v1.0⇒e.g. v1.0
ex. : Première version publique⇒e.g. First public version
L'étiquette « ⇒The tag “
 » est créée. Envoyez-la sur GitHub avec le bouton « Envoyer » de l'étiquette.⇒” is created. Push it to GitHub with the tag's “Push” button.
 · Sur GitHub⇒ · On GitHub
 · Pas encore sur GitHub⇒ · Not on GitHub yet
 » est sur GitHub.⇒” is on GitHub.
Supprimer l'étiquette « ⇒Delete the tag “
 » ici et sur GitHub ?\n\nLes fichiers ne changent pas.⇒” here and on GitHub?\n\nThe files do not change.
 » ?\n\nLes fichiers ne changent pas.⇒”?\n\nThe files do not change.
 » est supprimée. Les fichiers ne changent pas.⇒” is deleted. The files do not change.
Aucune étiquette pour l'instant.⇒No tags yet.
Retrouver un travail perdu⇒Recover lost work
Sloop garde une copie avant chaque correction, réorganisation ou suppression. Git garde aussi la trace de vos dernières actions.⇒Sloop keeps a copy before every correction, reorganization or deletion. Git also keeps track of your last actions.
Récupérer dans une nouvelle branche⇒Recover into a new branch
Nom de la nouvelle branche⇒Name of the new branch
ex. : recuperation⇒e.g. recovery
Les fichiers récupérés seront dans cette nouvelle branche. Votre branche actuelle ne change pas.⇒The recovered files will be in this new branch. Your current branch does not change.
Sauvegarde⇒Backup
Remettre ces changements⇒Bring these changes back
Les changements sont remis, mais certains fichiers sont en conflit. Corrigez les fichiers marqués « Conflit » dans « Changements ».⇒The changes are back, but some files are in conflict. Fix the files marked “Conflict” in “Changes”.
C'est récupéré dans la branche « ⇒It is recovered in the branch “
 ». Choisissez-la dans la liste des branches pour la voir.⇒”. Choose it in the branch list to see it.
Aucune sauvegarde pour l'instant.⇒No backups yet.
 · N'est plus dans aucune branche⇒ · No longer in any branch
Rien pour l'instant.⇒Nothing yet.
Sauvegardes faites par Sloop⇒Backups made by Sloop
Dernières actions (journal de Git)⇒Last actions (Git's log)
Gros fichiers (Git LFS)⇒Large files (Git LFS)
GitHub refuse les fichiers de plus de 100 Mo. Git LFS les garde à part : choisissez les types de fichiers à lui confier, par exemple « *.mp4 ».⇒GitHub refuses files over 100 MB. Git LFS keeps them apart: choose the file types to give it, for example “*.mp4”.
Git LFS n'est pas installé sur cet ordinateur. Il est inclus dans Git pour Windows ; sinon, téléchargez-le, installez-le puis rouvrez Sloop.⇒Git LFS is not installed on this computer. It comes with Git for Windows; otherwise, download it, install it and reopen Sloop.
Télécharger Git LFS⇒Download Git LFS
Type de fichier, ex. : *.mp4⇒File type, e.g. *.mp4
Type de fichier pour Git LFS⇒File type for Git LFS
 » ira dans Git LFS. Enregistrez le fichier « .gitattributes » dans « Changements ».⇒” will go to Git LFS. Save the “.gitattributes” file in “Changes”.
Dans Git LFS⇒In Git LFS
 » ne va plus dans Git LFS. Enregistrez le fichier « .gitattributes » dans « Changements ».⇒” no longer goes to Git LFS. Save the “.gitattributes” file in “Changes”.
Aucun type de fichier dans Git LFS.⇒No file type in Git LFS.
Types de fichiers confiés à Git LFS⇒File types given to Git LFS
 · Dans Git LFS⇒ · In Git LFS
Mettre les « *⇒Put the “*
 » dans Git LFS⇒” files in Git LFS
Gros fichiers du projet⇒Large files in the project
Prendre un changement d'une autre branche⇒Take a change from another branch
Copiez un seul enregistrement d'une autre branche dans la branche « ⇒Copy a single save from another branch into the branch “
 », sans tout fusionner.⇒”, without merging everything.
Il n'y a pas d'autre branche.⇒There is no other branch.
Choisir une branche…⇒Choose a branch…
Prendre⇒Take
Prendre « ⇒Take “
 » dans la branche « ⇒” into the branch “
Le changement est pris. Il est enregistré dans « ⇒The change is taken. It is saved in “
 » ; envoyez-le quand vous voulez.⇒”; push it whenever you like.
Cette branche n'a aucun changement que vous n'avez pas déjà.⇒This branch has no change you don't already have.
Réorganiser les enregistrements pas encore envoyés⇒Reorganize the saves not pushed yet
Changez leurs messages ou regroupez plusieurs enregistrements en un seul. Vos fichiers ne changent pas.⇒Change their messages or combine several saves into one. Your files do not change.
1 enregistrement pas encore envoyé.⇒1 save not pushed yet.
 enregistrements pas encore envoyés.⇒ saves not pushed yet.
Tout est déjà sur GitHub : il n'y a rien à réorganiser.⇒Everything is already on GitHub: there is nothing to reorganize.
Réorganiser⇒Reorganize
Trouver quand un problème est apparu⇒Find when a problem appeared
Choisissez une version où tout marchait. Sloop remet d'anciennes versions une à une : vous testez et répondez, jusqu'à trouver l'enregistrement qui a causé le problème.⇒Choose a version where everything worked. Sloop brings back older versions one by one: you test and answer, until the save that caused the problem is found.
Recherche en cours. Répondez dans la bande bleue en haut.⇒Search in progress. Answer in the blue band at the top.
Il faut au moins deux enregistrements.⇒At least two saves are needed.
Une version où tout marchait⇒A version where everything worked
Commencer la recherche⇒Start the search
Commencer la recherche ?\n\nSloop va remettre d'anciennes versions des fichiers dans votre dossier. Testez votre projet à chaque étape. À la fin, tout revient comme maintenant.⇒Start the search?\n\nSloop will put older versions of the files in your folder. Test your project at each step. At the end, everything goes back to how it is now.
Sous-projets⇒Subprojects
Mettez un autre projet GitHub dans un dossier de celui-ci. Il garde son propre historique.⇒Put another GitHub project in a folder of this one. It keeps its own history.
Pas encore téléchargé⇒Not downloaded yet
Version différente de celle enregistrée⇒Different version from the saved one
En conflit⇒In conflict
Retirer le sous-projet « ⇒Remove the subproject “
 » ?\n\nSon dossier disparaît de ce projet, mais il reste sur GitHub et peut être remis. Enregistrez ensuite le changement.⇒”?\n\nIts folder leaves this project, but it stays on GitHub and can be put back. Then save the change.
Le sous-projet est retiré. Enregistrez le changement dans « Changements ».⇒The subproject is removed. Save the change in “Changes”.
Aucun sous-projet.⇒No subprojects.
Ajouter un sous-projet⇒Add a subproject
Adresse du projet GitHub⇒GitHub project address
Dossier dans ce projet⇒Folder in this project
ex. : modules/menu⇒e.g. modules/menu
Le sous-projet est ajouté. Enregistrez-le dans « Changements ».⇒The subproject is added. Save it in “Changes”.
Le projet sera téléchargé dans ce dossier. Il faut ensuite l'enregistrer.⇒The project will be downloaded into this folder. Then you need to save it.
Mettre à jour les sous-projets⇒Update the subprojects
Les sous-projets sont à jour.⇒The subprojects are up to date.
Dossiers de travail⇒Working folders
Ouvrez une autre branche dans un autre dossier, pour travailler sur deux branches en même temps.⇒Open another branch in another folder, to work on two branches at the same time.
Branche « ⇒Branch “
 · Dossier principal⇒ · Main folder
 · Ouvert dans Sloop⇒ · Open in Sloop
 · Dossier introuvable⇒ · Folder not found
Ouvrir dans Sloop⇒Open in Sloop
Retirer le dossier de travail « ⇒Remove the working folder “
 » ?\n\nSes fichiers iront dans la corbeille de l'application. La branche et son historique restent.⇒”?\n\nIts files will go to the app's own trash. The branch and its history stay.
Le dossier de travail est retiré. Ses fichiers sont dans la corbeille de l'application.⇒The working folder is removed. Its files are in the app's own trash.
Nouveau dossier de travail⇒New working folder
Branche (nouvelle ou existante)⇒Branch (new or existing)
ex. : essai-menu⇒e.g. menu-test
Nouveau dossier⇒New folder
ex. : C:\\Projets\\mon-site-essai⇒e.g. C:\\Projects\\my-site-test
Le dossier de travail est créé : ⇒The working folder is created: 
\nIl est dans la liste des dépôts. Cliquez sur « Ouvrir dans Sloop » pour y travailler.⇒\nIt is in the repository list. Click “Open in Sloop” to work in it.
Le dossier doit être nouveau ou vide. La branche y sera ouverte.⇒The folder must be new or empty. The branch will be opened in it.
Pas encore enregistré⇒Not saved yet
Ce fichier est vide.⇒This file is empty.
Message⇒Message
Regrouper avec celui du dessus⇒Combine with the one above
Les enregistrements sont réorganisés. L'ancienne version est gardée dans « Retrouver un travail perdu ».⇒The saves are reorganized. The old version is kept in “Recover lost work”.
Recherche en cours. Version remise dans votre dossier : « ⇒Search in progress. Version put back in your folder: “
). Testez votre projet, puis répondez.⇒). Test your project, then answer.
 Encore environ ⇒ About 
 étapes.⇒ more steps.
 étape.⇒ more step.
Le problème est apparu avec cet enregistrement :\n« ⇒The problem appeared with this save:\n“
\nFichiers changés : ⇒\nChanged files: 
\nVotre dossier est revenu comme avant la recherche.⇒\nYour folder is back to how it was before the search.
Impossible de trouver l'enregistrement exact : trop de versions n'ont pas pu être testées. Votre dossier est revenu comme avant la recherche.⇒The exact save could not be found: too many versions could not be tested. Your folder is back to how it was before the search.
La recherche est arrêtée. Votre dossier est revenu comme avant.⇒The search is stopped. Your folder is back to how it was.
Une recherche de problème est en cours. Terminez-la ou arrêtez-la d'abord (onglet « Outils »).⇒A problem search is in progress. Finish it or stop it first (“Tools” tab).
Il n'y a encore aucun enregistrement à corriger.⇒There is no save to fix yet.
Ce dernier enregistrement est déjà sur GitHub. Le corriger créerait deux versions différentes : faites plutôt un nouvel enregistrement.⇒This last save is already on GitHub. Fixing it would create two different versions: make a new save instead.
Écrivez un nouveau message ou cochez des fichiers à ajouter.⇒Write a new message or tick files to add.
Cette mise de côté n'existe plus.⇒This no longer exists.
Faites d'abord un premier enregistrement.⇒Make a first save first.
Il n'y a aucun changement à mettre de côté.⇒There are no changes to set aside.
Fichier inconnu.⇒Unknown file.
Choisissez au moins une version enregistrée.⇒Choose at least one saved version.
Impossible de savoir qui a écrit ce fichier : il n'existe pas dans cette version, ou ce n'est pas un fichier texte.⇒Cannot tell who wrote this file: it does not exist in this version, or it is not a text file.
Ce nom d'étiquette n'est pas valide. Utilisez par exemple « v1.0 » (sans espace).⇒This tag name is not valid. Use for example “v1.0” (no spaces).
Une étiquette porte déjà ce nom.⇒A tag already has this name.
Choisissez au moins une étiquette.⇒Choose at least one tag.
Cette étiquette n'existe plus.⇒This tag no longer exists.
Cette sauvegarde n'existe plus.⇒This backup no longer exists.
Ce modèle n'est pas valide. Utilisez par exemple « *.mp4 » ou « videos/** ».⇒This pattern is not valid. Use for example “*.mp4” or “videos/**”.
Git LFS n'est pas installé sur cet ordinateur.⇒Git LFS is not installed on this computer.
Cette branche n'existe plus.⇒This branch no longer exists.
C'est une fusion : utilisez plutôt « Fusionner ici » dans « Branches ».⇒This is a merge: use “Merge here” in “Branches” instead.
Ce changement entre en conflit avec vos fichiers. Rien n'a été modifié.⇒This change conflicts with your files. Nothing was changed.
La liste a changé entre-temps. Rouvrez « Réorganiser » et recommencez.⇒The list changed in the meantime. Reopen “Reorganize” and start again.
Il n'y a aucun enregistrement à réorganiser.⇒There are no saves to reorganize.
Ces enregistrements contiennent une fusion : ils ne peuvent pas être réorganisés.⇒These saves contain a merge: they cannot be reorganized.
Chaque enregistrement doit garder un message.⇒Each save must keep a message.
Une recherche est déjà en cours.⇒A search is already in progress.
Enregistrez ou mettez de côté vos changements d'abord : la recherche remplace les fichiers du dossier par d'anciennes versions.⇒Save or set aside your changes first: the search replaces the folder's files with older versions.
Choisissez une version plus ancienne que la version actuelle.⇒Choose a version older than the current one.
Aucune recherche en cours.⇒No search in progress.
Réponse inconnue.⇒Unknown answer.
Des fichiers ont été modifiés pendant le test. Annulez ces changements avant de répondre.⇒Files were changed during the test. Undo those changes before answering.
Ce dossier existe déjà dans le projet et n'est pas vide.⇒This folder already exists in the project and is not empty.
Ce sous-projet n'existe plus.⇒This subproject no longer exists.
Ce sous-projet a des changements qui ne sont pas enregistrés. Enregistrez-les ou annulez-les dans le sous-projet d'abord.⇒This subproject has unsaved changes. Save or undo them in the subproject first.
Choisissez un dossier complet, par exemple C:\\Projets\\mon-site-essai.⇒Choose a full folder path, for example C:\\Projects\\my-site-test.
Ce dossier existe déjà et n'est pas vide. Choisissez un nouveau nom de dossier.⇒This folder already exists and is not empty. Choose a new folder name.
Cette branche est déjà ouverte dans un autre dossier de travail.⇒This branch is already open in another working folder.
Ce dossier de travail n'existe plus.⇒This working folder no longer exists.
Ouvrez d'abord un autre dossier dans Sloop : celui-ci est ouvert.⇒First open another folder in Sloop: this one is open.
Ce dossier de travail a des changements qui ne sont pas enregistrés. Enregistrez-les d'abord.⇒This working folder has unsaved changes. Save them first.
Impossible de déplacer ce dossier. Il est peut-être ouvert dans un autre programme.\n%s⇒Cannot move this folder. It may be open in another program.\n%s
Mis de côté par Sloop⇒Set aside by Sloop
(Aucune différence entre ces deux versions.)⇒(No difference between these two versions.)
(Fichier binaire : les deux versions sont différentes, mais leur contenu ne peut pas être montré.)⇒(Binary file: the two versions are different, but their content cannot be shown.)
Outils⇒Tools
Ça marche⇒It works
Ça ne marche pas⇒It doesn't work
Je ne peux pas tester⇒I can't test
Arrêter la recherche⇒Stop the search
Réorganiser les enregistrements⇒Reorganize the saves
Du plus ancien au plus récent. Changez les messages, ou cochez « Regrouper avec celui du dessus » pour fondre un enregistrement dans le précédent.⇒From oldest to newest. Change the messages, or tick “Combine with the one above” to fold a save into the previous one.
Appliquer⇒Apply
Récupérer cette version⇒Recover this version
Remettre ces changements dans votre dossier.⇒Put these changes back in your folder.
Jeter ces changements. Sloop en garde une copie.⇒Discard these changes. Sloop keeps a copy.
Mettre cette étiquette sur GitHub.⇒Put this tag on GitHub.
Supprimer cette étiquette. Les fichiers ne changent pas.⇒Delete this tag. The files do not change.
Ce type de fichier n'ira plus dans Git LFS.⇒This file type will no longer go to Git LFS.
Confier ce type de fichier à Git LFS.⇒Give this file type to Git LFS.
Copier cet enregistrement dans la branche actuelle.⇒Copy this save into the current branch.
Retirer ce sous-projet. Il reste sur GitHub.⇒Remove this subproject. It stays on GitHub.
Ouvrir ce dossier dans Sloop.⇒Open this folder in Sloop.
Retirer ce dossier de travail. Ses fichiers vont dans la corbeille de l'application.⇒Remove this working folder. Its files go to the app's own trash.
 » (⇒” (
Tout cocher⇒Tick all
Tout décocher⇒Untick all
Fichiers à ajouter (facultatif)⇒Files to add (optional)
Fichiers à mettre de côté⇒Files to set aside
Aucun changement en cours : il n'y a rien à mettre de côté pour l'instant. Modifiez ou ajoutez un fichier, il apparaîtra ici.⇒No changes in progress: there is nothing to set aside for now. Change or add a file and it will appear here.
Mettre de côté 1 fichier⇒Set aside 1 file
Mettre de côté ⇒Set aside 
Clé privée⇒Private key
Jeton GitHub⇒GitHub token
Clé Amazon (AWS)⇒Amazon key (AWS)
Clé ou secret Google⇒Google key or secret
Clé secrète d'API⇒Secret API key
Jeton Slack⇒Slack token
Mot de passe ou clé écrit dans le fichier⇒Password or key written in the file
Fichier qui contient souvent des mots de passe⇒File that often contains passwords
Attention : ce qui va partir semble contenir des mots de passe ou des clés.⇒Warning: what is about to go out seems to contain passwords or keys.
Attention : un fichier est trop gros pour GitHub.⇒Warning: a file is too big for GitHub.
Sur GitHub, n'importe qui pourrait les lire et s'en servir. Retirez le fichier des envois, ou vérifiez qu'il ne s'agit que d'un exemple.⇒On GitHub, anyone could read and use them. Take the file out of what is pushed, or check that it is only an example.
Retirer ce fichier des envois⇒Take this file out of the push
 » de tous les enregistrements pas encore envoyés ?\n\nLe fichier reste sur votre ordinateur, mais Sloop ne l'enverra plus (il est ajouté au fichier « .gitignore »). Une copie de l'ancienne version est gardée.⇒” out of all the saves not pushed yet?\n\nThe file stays on your computer, but Sloop will no longer push it (it is added to the “.gitignore” file). A copy of the old version is kept.
 » est retiré des envois. Il reste sur votre ordinateur.⇒” is taken out of the push. It stays on your computer.
 » est retiré des envois. Il n'y a plus rien à envoyer.⇒” is taken out of the push. There is nothing left to push.
 Mo · ⇒ MB · 
GitHub refuse les fichiers de plus de 100 Mo. Confiez ce type de fichier à Git LFS (onglet « Outils »).⇒GitHub refuses files over 100 MB. Give this file type to Git LFS (“Tools” tab).
J'ai vérifié : envoyer quand même⇒I have checked: push anyway
Ajoute ⇒Add 
Modifie ⇒Update 
Supprime ⇒Remove 
Renomme ⇒Rename 
Règle le conflit dans ⇒Resolve the conflict in 
et⇒and
autres fichiers⇒other files
Annuler ce changement⇒Undo this change
Annuler « ⇒Undo “
 » ?\n\nSloop crée un nouvel enregistrement qui défait ce changement. L'historique reste intact : vous pourrez l'annuler à son tour.⇒”?\n\nSloop creates a new save that reverses this change. The history stays intact: you can undo it in turn.
Le changement est annulé par un nouvel enregistrement. Envoyez-le quand vous voulez.⇒The change is undone by a new save. Push it whenever you like.
Régler le conflit : ⇒Resolve the conflict: 
(Ce côté a supprimé le fichier.)⇒(This side deleted the file.)
(Fichier binaire : le contenu ne peut pas être montré.)⇒(Binary file: the content cannot be shown.)
Votre version⇒Your version
Version reçue⇒Incoming version
Votre version est gardée.⇒Your version is kept.
La version reçue est gardée.⇒The incoming version is kept.
Les deux versions sont gardées, l'une après l'autre. Relisez le fichier si besoin.⇒Both versions are kept, one after the other. Reread the file if needed.
Le conflit est réglé.⇒The conflict is resolved.
Quand tous les conflits sont réglés, enregistrez pour terminer la fusion.⇒When all conflicts are resolved, save to finish the merge.
Monter cet enregistrement⇒Move this save up
Descendre cet enregistrement⇒Move this save down
Retirer cet enregistrement⇒Remove this save
Annuler cet enregistrement⇒Undo this save
Annuler le dernier enregistrement « ⇒Undo the last save “
 » ?\n\nSes changements reviennent dans « Changements » : rien n'est perdu sur votre ordinateur.⇒”?\n\nIts changes go back to “Changes”: nothing is lost on your computer.
Le dernier enregistrement est annulé. Ses changements sont de retour dans « Changements ».⇒The last save is undone. Its changes are back in “Changes”.
Défaire le dernier enregistrement. Les fichiers restent comme ils sont.⇒Undo the last save. The files stay as they are.
Enregistrer seulement une partie d'un fichier⇒Save only part of a file
Aucun fichier modifié pour l'instant.⇒No modified file for now.
Choisir un fichier modifié…⇒Choose a modified file…
Fichier modifié⇒Modified file
Partie⇒Part
Ce fichier est le seul de tous vos enregistrements : il ne peut pas être retiré.⇒This file is the only one in all your saves: it cannot be taken out.
Cet enregistrement est déjà sur GitHub : utilisez plutôt « Annuler ce changement » dans l'Historique.⇒This save is already on GitHub: use “Undo this change” in the History instead.
C'est le tout premier enregistrement : il ne peut pas être annulé.⇒This is the very first save: it cannot be undone.
Une étiquette est posée sur cet enregistrement. Supprimez-la d'abord dans « Étiquettes ».⇒A tag is on this save. Delete it first in “Tags”.
C'est une fusion : elle ne peut pas être annulée ici. Utilisez plutôt « Revenir à cette version ».⇒This is a merge: it cannot be undone here. Use “Go back to this version” instead.
Ce changement a été modifié depuis : l'annuler entre en conflit avec vos fichiers. Rien n'a été modifié.⇒This change has been modified since: undoing it conflicts with your files. Nothing was changed.
Ce changement est déjà annulé : il n'y a rien à défaire.⇒This change is already undone: there is nothing to undo.
Ce fichier n'est plus en conflit.⇒This file is no longer in conflict.
Un des deux côtés a supprimé ce fichier : choisissez une des deux versions.⇒One of the two sides deleted this file: choose one of the two versions.
Le fichier contient encore des marques de conflit (<<<<<<< ou >>>>>>>). Retirez-les d'abord.⇒The file still contains conflict marks (<<<<<<< or >>>>>>>). Remove them first.
Choisissez un fichier déjà enregistré et modifié.⇒Choose a file that is already saved and modified.
Ce fichier n'a pas de changement qui puisse être coupé en parties (fichier binaire, ou aucun changement).⇒This file has no change that can be split into parts (binary file, or no change).
Écrivez en quelques mots ce que vous avez changé.⇒Write in a few words what you changed.
Ces parties ne peuvent pas être enregistrées seules. Enregistrez le fichier entier.⇒These parts cannot be saved on their own. Save the whole file.
Enregistrez ou mettez de côté vos changements d'abord : changer l'ordre ou retirer un enregistrement modifie les fichiers.⇒Save or set aside your changes first: changing the order or removing a save changes the files.
Gardez au moins un enregistrement. Pour tout défaire, utilisez « Revenir à cette version ».⇒Keep at least one save. To undo everything, use “Go back to this version”.
Dans cet ordre, deux enregistrements changent les mêmes lignes : Git ne peut pas les rejouer. Rien n'a été modifié.⇒In this order, two saves change the same lines: Git cannot replay them. Nothing was changed.
Annule « %s »⇒Undo “%s”
Le même endroit du fichier a été changé des deux côtés. Choisissez ce que vous gardez.⇒The same place in the file was changed on both sides. Choose what you keep.
J'ai corrigé le fichier moi-même⇒I fixed the file myself
Garder les deux⇒Keep both
Garder la version reçue⇒Keep the incoming version
Garder ma version⇒Keep my version
Changer l'ordre ou retirer un enregistrement change aussi les fichiers de votre dossier. Sloop garde une copie de l'ancienne version.⇒Changing the order or removing a save also changes the files in your folder. Sloop keeps a copy of the old version.
Chercher un message, un auteur ou un nom de fichier⇒Search a message, an author or a file name
Chercher dans l'historique⇒Search the history
Ce fichier est en conflit.⇒This file is in conflict.
Régler ce conflit…⇒Resolve this conflict…
Aucun enregistrement ne correspond à cette recherche.⇒No save matches this search.
ligne⇒line
Choisir⇒Choose
Aucun fichier dans ce dépôt pour l'instant.⇒No files in this repository yet.
Ouvrir les fichiers du projet, comme dans l'Explorateur, et choisir celui à comparer.⇒Open the project files, as in Explorer, and choose the one to compare.
Aucun fichier choisi⇒No file chosen
Choisir un fichier…⇒Choose a file…
Utiliser ce message⇒Use this message
 octet⇒ byte
 octets⇒ bytes
 Ko⇒ KB
 Mo⇒ MB
dans le dossier⇒in the folder
 ligne⇒ line
 lignes⇒ lines
 ligne ajoutée⇒ line added
 lignes ajoutées⇒ lines added
 ligne enlevée⇒ line removed
 lignes enlevées⇒ lines removed
nouvelle version du fichier⇒new version of the file
 : ⇒: 
 en ⇒ to 
 ligne modifiée⇒ line changed
 lignes modifiées⇒ lines changed
Cochez au moins une ligne.⇒Tick at least one line.
Ligne ajoutée⇒Added line
Ligne enlevée⇒Removed line
Un fichier contient plusieurs changements ? Cochez les lignes à enregistrer maintenant, une par une ou par partie. Les autres restent dans « Changements ».⇒A file has several changes? Tick the lines to save now, one by one or by part. The others stay in “Changes”.
Enregistrer les lignes cochées⇒Save the ticked lines
Les lignes cochées sont enregistrées et envoyées. Les autres restent dans « Changements ».⇒The ticked lines are saved and pushed. The others stay in “Changes”.
Les lignes cochées sont enregistrées. Les autres restent dans « Changements ».⇒The ticked lines are saved. The others stay in “Changes”.
Toutes les lignes⇒All lines
lignes cochées⇒lines ticked
ligne cochée⇒line ticked
Décochez les lignes à garder pour plus tard : elles resteront dans « Changements ».⇒Untick the lines to keep for later: they will stay in “Changes”.
Les lignes cochées de « %s » ne peuvent pas être enregistrées seules. Cochez toute la partie, ou enregistrez le fichier entier.⇒The ticked lines of “%s” cannot be saved on their own. Tick the whole part, or save the whole file.
 cochés⇒ ticked
 coché⇒ ticked
 fichiers cochés⇒ files ticked
1 fichier coché⇒1 file ticked
Plus⇒More
Choisissez le dossier de votre projet avec « + Ajouter un dépôt ». Sloop le surveille pour vous.⇒Choose your project folder with “+ Add a repository”. Sloop watches it for you.
Dans « Changements », cochez les fichiers, écrivez ce que vous avez changé (ou cliquez sur « Utiliser ce message »), puis « Enregistrer sur mon ordinateur ».⇒In “Changes”, tick the files, write what you changed (or click “Use this message”), then “Save on my computer”.
Cliquez sur « Envoyer » pour mettre vos enregistrements en sécurité sur GitHub. Vous choisissez ce qui part.⇒Click “Push” to keep your saves safe on GitHub. You choose what goes.
Ajoutez d'abord un dépôt.⇒Add a repository first.
Envoi sur GitHub…⇒Pushing to GitHub…
Enregistrement…⇒Saving…
Récupération de la dernière version…⇒Getting the latest version…
Actualisation…⇒Refreshing…
Copie du dépôt depuis GitHub…⇒Copying the repository from GitHub…
Synchronisation avec GitHub…⇒Syncing with GitHub…
Vérification avant l'envoi…⇒Checking before pushing…
Envoi des étiquettes…⇒Pushing tags…
Fusion des branches…⇒Merging branches…
Recherche…⇒Searching…
Enregistrement et envoi sur GitHub…⇒Saving and pushing to GitHub…
Travail en cours…⇒Working…
Ne fermez pas Sloop.⇒Don't close Sloop.
Reliez d'abord ce dépôt à GitHub avec « Lien GitHub ». Ensuite, « Envoyer » met vos enregistrements en sécurité.⇒First link this repository to GitHub with “GitHub link”. Then “Push” keeps your saves safe.
fonction %s ajoutée⇒function %s added
fonction %s modifiée⇒function %s changed
fonction %s enlevée⇒function %s removed
fonctions %s ajoutées⇒functions %s added
fonctions %s modifiées⇒functions %s changed
fonctions %s enlevées⇒functions %s removed
classe %s ajoutée⇒class %s added
classe %s modifiée⇒class %s changed
classe %s enlevée⇒class %s removed
classes %s ajoutées⇒classes %s added
classes %s modifiées⇒classes %s changed
classes %s enlevées⇒classes %s removed
style %s ajouté⇒style %s added
style %s modifié⇒style %s changed
style %s enlevé⇒style %s removed
styles %s ajoutés⇒styles %s added
styles %s modifiés⇒styles %s changed
styles %s enlevés⇒styles %s removed
élément %s ajouté⇒element %s added
élément %s modifié⇒element %s changed
élément %s enlevé⇒element %s removed
éléments %s ajoutés⇒elements %s added
éléments %s modifiés⇒elements %s changed
éléments %s enlevés⇒elements %s removed
variable %s ajoutée⇒variable %s added
variable %s modifiée⇒variable %s changed
variable %s enlevée⇒variable %s removed
variables %s ajoutées⇒variables %s added
variables %s modifiées⇒variables %s changed
variables %s enlevées⇒variables %s removed
import %s ajouté⇒import %s added
import %s modifié⇒import %s changed
import %s enlevé⇒import %s removed
imports %s ajoutés⇒imports %s added
imports %s modifiés⇒imports %s changed
imports %s enlevés⇒imports %s removed
réglage %s ajouté⇒setting %s added
réglage %s modifié⇒setting %s changed
réglage %s enlevé⇒setting %s removed
réglages %s ajoutés⇒settings %s added
réglages %s modifiés⇒settings %s changed
réglages %s enlevés⇒settings %s removed
titre %s ajouté⇒title %s added
titre %s modifié⇒title %s changed
titre %s enlevé⇒title %s removed
titres %s ajoutés⇒titles %s added
titres %s modifiés⇒titles %s changed
titres %s enlevés⇒titles %s removed
classe CSS %s ajoutée⇒CSS class %s added
classe CSS %s modifiée⇒CSS class %s changed
classe CSS %s enlevée⇒CSS class %s removed
classes CSS %s ajoutées⇒CSS classes %s added
classes CSS %s modifiées⇒CSS classes %s changed
classes CSS %s enlevées⇒CSS classes %s removed
%d commentaire ajouté⇒%d comment added
%d commentaire modifié⇒%d comment changed
%d commentaire enlevé⇒%d comment removed
%d commentaires ajoutés⇒%d comments added
%d commentaires modifiés⇒%d comments changed
%d commentaires enlevés⇒%d comments removed
titre %s changé en %s⇒title %s changed to %s
 ; ⇒; 
Script Python⇒Python script
Script JavaScript⇒JavaScript script
Script TypeScript⇒TypeScript script
Fichier de réglages JSON⇒JSON settings file
Fichier de réglages YAML⇒YAML settings file
Script PHP⇒PHP script
Script Windows⇒Windows script
Script PowerShell⇒PowerShell script
Script Shell⇒Shell script
table %s ajoutée⇒table %s added
table %s modifiée⇒table %s changed
table %s enlevée⇒table %s removed
tables %s ajoutées⇒tables %s added
tables %s modifiées⇒tables %s changed
tables %s enlevées⇒tables %s removed
%d à %d⇒%d to %d
ligne %s⇒line %s
lignes %s⇒lines %s
Afficher les fenêtres guide⇒Show the guide windows
Voir tout le guide⇒See the whole guide
J'ai compris⇒Got it
Guide de cette page⇒Guide for this page
Guide de cette fenêtre⇒Guide for this window
Guide : ⇒Guide: 
Ouvre la fenêtre guide qui explique les fonctions de cette page.⇒Opens the guide window that explains this page's functions.
Les fenêtres guide sont affichées : un bouton « ? » en haut de chaque fenêtre et « Guide de cette page », juste avant « Enregistrer sur mon ordinateur » (sur l'écran des dépôts : en bas à gauche).⇒The guide windows are shown: a “?” button at the top of each window and “Guide for this page”, just before “Save to my computer” (on the repositories screen: bottom left).
Fichier chargé :⇒File loaded:
Chargement de « ⇒Loading “
Fenêtres guide⇒Guide windows
Affiche ou masque les fenêtres guide de chaque page et les boutons « ? ».⇒Shows or hides the guide windows of each page and the “?” buttons.
Les fenêtres guide sont masquées. Pour les revoir : le bouton « Fenêtres guide » à droite de la ligne des onglets, ou la case dans ⚙ Réglages du projet.⇒The guide windows are hidden. To see them again: the “Guide windows” button at the right end of the tab row, or the box in ⚙ Project settings.
Glissez ici pour déplacer la fenêtre⇒Drag here to move the window
Outils utiles⇒Useful tools
Outils avancés⇒Advanced tools
Étiquettes, gros fichiers, prendre d'une autre branche, réorganiser, chercher un problème, sous-projets et dossiers de travail.⇒Tags, large files, take from another branch, reorder, find a problem, sub-projects and work folders.
Les outils les plus utiles au quotidien : corriger, mettre de côté, comparer, enregistrer une partie, retrouver un travail perdu.⇒The most useful everyday tools: fix, set aside, compare, save part of a file, find lost work.
Analyse des fichiers en cours…⇒Analysing the files…
Message prêt⇒Message ready
Ouvrir⇒Open
Ouvrir ce fichier dans son programme habituel (Bloc-notes, VS Code…).⇒Open this file in its usual program (Notepad, VS Code…).
Afficher dans l'Explorateur⇒Show in Explorer
Montrer ce fichier dans l'explorateur de fichiers de l'ordinateur.⇒Show this file in the computer's file explorer.
Une colonne⇒One column
Côte à côte⇒Side by side
Revenir à une seule colonne, avec les cases pour choisir les lignes.⇒Go back to a single column, with the boxes to choose lines.
Voir l'ancienne version à gauche et la nouvelle à droite.⇒See the old version on the left and the new one on the right.
Annuler mes changements⇒Undo my changes
Remettre ce fichier comme au dernier enregistrement. Votre version est copiée dans la corbeille de l'application.⇒Put this file back as it was at the last save. Your version is copied to the app's trash.
Annuler mes changements sur ce fichier⇒Undo my changes to this file
Annuler mes changements sur ⇒Undo my changes to 
Retirer le nouveau fichier « ⇒Remove the new file “
 » ?\n\nIl n'a jamais été enregistré. Une copie est gardée dans la corbeille de l'application.⇒”?\n\nIt was never saved. A copy is kept in the app's trash.
Annuler vos changements dans « ⇒Undo your changes in “
 » ?\n\nLe fichier revient comme au dernier enregistrement. Votre version actuelle est copiée dans la corbeille de l'application.⇒”?\n\nThe file goes back to how it was at the last save. Your current version is copied to the app's trash.
Les changements de « ⇒The changes to “
 » sont annulés.⇒” are undone.
Copie de votre version : ⇒Copy of your version: 
 » est affiché dans l'explorateur de fichiers.⇒” is shown in the file explorer.
 » est ouvert dans son programme habituel.⇒” is open in its usual program.
Avant (dernier enregistrement)⇒Before (last save)
Maintenant⇒Now
Aucune ligne de texte à comparer.⇒No text lines to compare.
Pour choisir les lignes à enregistrer, cliquez sur « Une colonne ».⇒To choose the lines to save, click “One column”.
Cliquez pour voir les changements ; double-cliquez pour ouvrir le fichier.⇒Click to see the changes; double-click to open the file.
Ouvrir dans mon éditeur⇒Open in my editor
Demande de fusion sur GitHub⇒Pull request on GitHub
La page « Demande de fusion » de GitHub s'ouvre dans votre navigateur.⇒GitHub's “Pull request” page opens in your browser.
Choisissez au moins un fichier modifié.⇒Choose at least one changed file.
Ce fichier est en conflit : utilisez plutôt « Régler ce conflit… ».⇒This file is in conflict: use “Resolve this conflict…” instead.
Impossible de retirer « %s ». Il est peut-être ouvert dans un autre programme.\n%s⇒Cannot remove “%s”. It may be open in another program.\n%s
Ce fichier n'est pas dans le projet.⇒This file is not in the project.
Impossible d'ouvrir ce fichier : ⇒Cannot open this file: 
Ignorer les espaces⇒Ignore spaces
Cacher les changements qui ne touchent que les espaces et les retraits, pour voir seulement ceux qui comptent.⇒Hide changes that only touch spaces and indentation, to see only the ones that matter.
Tout le fichier⇒Whole file
Plus de lignes autour⇒More lines around
Montrer tout le fichier, avec les changements en couleur.⇒Show the whole file, with the changes in colour.
Montrer plus de lignes avant et après chaque changement.⇒Show more lines before and after each change.
Affichage normal⇒Normal view
Revenir à l'affichage habituel : 3 lignes autour de chaque changement, espaces compris, avec les cases pour choisir les lignes.⇒Go back to the usual view: 3 lines around each change, spaces included, with the boxes to choose lines.
Pour choisir les lignes à enregistrer, cliquez sur « Affichage normal ».⇒To choose the lines to save, click “Normal view”.
Demandes de fusion⇒Pull requests
Thème⇒Theme
Voir la nouvelle version⇒See the new version
Ne plus me prévenir pour cette version⇒Don't remind me about this version
Déposez ici pour ajouter au projet⇒Drop here to add to the project
Prévenir quand une nouvelle version de Sloop existe⇒Tell me when a new version of Sloop exists
Vérifier maintenant⇒Check now
Demandes de fusion sur GitHub⇒Pull requests on GitHub
Les demandes ouvertes pour ce dépôt. Pendant que Sloop est ouvert, il regarde toutes les 5 minutes et vous prévient quand une vérification échoue ou qu'une relecture arrive.⇒The open requests for this repository. While Sloop is open, it looks every 5 minutes and tells you when a check fails or a review arrives.
Voir toutes sur GitHub⇒See all on GitHub
Thème : automatique (comme Windows)⇒Theme: automatic (like Windows)
Thème : clair⇒Theme: light
Thème : sombre⇒Theme: dark
Cliquez pour changer.⇒Click to change.
Une nouvelle version de Sloop est disponible : ⇒A new version of Sloop is available: 
 (vous avez ⇒ (you have 
Vous avez la dernière version de Sloop (⇒You have the latest version of Sloop (
Impossible de savoir s'il existe une nouvelle version. Vérifiez votre connexion internet.⇒Unable to tell whether a new version exists. Check your internet connection.
✓ Vérifications réussies⇒✓ Checks passed
✗ Vérifications échouées⇒✗ Checks failed
Vérifications en cours…⇒Checks running…
Aucune vérification⇒No checks
✓ Approuvée⇒✓ Approved
Changements demandés⇒Changes requested
Commentée⇒Commented
En attente de relecture⇒Waiting for review
Aucune demande de fusion ouverte. Pour en créer une : ouvrez « Branches », puis « Demande de fusion sur GitHub » à côté de la branche.⇒No open pull requests. To create one: open “Branches”, then “Pull request on GitHub” next to the branch.
n° ⇒#
Brouillon⇒Draft
Ouvrir sur GitHub⇒Open on GitHub
Nouvelle demande de fusion : ⇒New pull request: 
Demande de fusion ⇒Pull request 
 : les vérifications ont échoué.⇒: the checks failed.
 : les vérifications ont réussi.⇒: the checks passed.
 : elle a été approuvée.⇒: it was approved.
 : des changements sont demandés.⇒: changes are requested.
 : un commentaire est arrivé.⇒: a comment arrived.
Dans le dossier : ⇒In the folder: 
Dans le dossier principal du projet⇒In the project's main folder
Trop de fichiers d'un coup (plus de 5 000). Ajoutez-les en plusieurs fois.⇒Too many files at once (over 5,000). Add them in several goes.
Impossible de lire « ⇒Unable to read “
Ouvrez d'abord un projet, puis glissez vos fichiers dans la fenêtre.⇒Open a project first, then drag your files into the window.
Aucun fichier à ajouter (un dossier vide ne peut pas être ajouté).⇒No files to add (an empty folder cannot be added).
Ces fichiers sont trop gros pour être glissés d'un coup (plus de 400 Mo). Utilisez « Ajouter des fichiers ou des dossiers ».⇒These files are too big to drag at once (over 400 MB). Use “Add files or folders”.
\n\nLes remplacer ? Sloop garde une copie des anciens dans la corbeille de l'application.\n(Annuler : seuls les nouveaux fichiers sont ajoutés.)⇒\n\nReplace them? Sloop keeps a copy of the old ones in the app's own trash.\n(Cancel: only the new files are added.)
Rien n'a été ajouté : ces fichiers sont déjà dans le projet.⇒Nothing was added: these files are already in the project.
 (dossier « ⇒ (folder “
1 fichier ajouté au projet⇒1 file added to the project
 fichiers ajoutés au projet⇒ files added to the project
 Enregistrez-les dans l'onglet « Changements ».⇒ Save them in the “Changes” tab.
\nCopie des anciens fichiers : ⇒\nCopy of the old files: 
(Seuls des espaces ont changé dans ce fichier.)⇒(Only spaces changed in this file.)
(Seuls des espaces sont différents entre ces deux versions.)⇒(Only spaces differ between these two versions.)
Ce dossier n'est pas dans le projet.⇒This folder is not in the project.
Aucun fichier à ajouter.⇒No files to add.
Ce nom de fichier ne peut pas être ajouté : %s⇒This file name cannot be added: %s
Ce fichier n'est pas dans le projet : %s⇒This file is not in the project: %s
Un dossier porte déjà ce nom : %s⇒A folder already has this name: %s
Le fichier « %s » n'a pas pu être lu.⇒The file “%s” could not be read.
Trop de données d'un coup. Ajoutez moins de fichiers à la fois.⇒Too much data at once. Add fewer files at a time.
Ce projet n'est pas relié à GitHub.⇒This project is not linked to GitHub.
GitHub refuse l'accès. Reconnectez votre compte GitHub dans les réglages, puis réessayez.⇒GitHub refuses access. Reconnect your GitHub account in the settings, then try again.
GitHub ne trouve pas ce dépôt, ou votre compte n'y a pas accès.⇒GitHub can't find this repository, or your account has no access to it.
GitHub n'a pas répondu correctement (code %s). Réessayez plus tard.⇒GitHub did not answer correctly (code %s). Try again later.
↶ Annuler⇒↶ Undo
↷ Refaire⇒↷ Redo
Co-auteurs⇒Co-authors
Co-auteurs de cet enregistrement⇒Co-authors of this save
Cochez les personnes qui ont travaillé avec vous. GitHub les montrera à côté de vous dans l'historique.⇒Tick the people who worked with you. GitHub will show them next to you in the history.
Autre personne : nom et courriel⇒Another person: name and email
Aucun co-auteur⇒No co-authors
Regarder sur GitHub toutes les 20 minutes s'il y a du nouveau⇒Check GitHub every 20 minutes for anything new
Annulation de la dernière action…⇒Undoing the last action…
Nouvelle exécution de l'action…⇒Redoing the action…
Annuler ⇒Undo 
 (Ctrl + Z)⇒ (Ctrl + Z)
Refaire ⇒Redo 
 (Maj + Ctrl + Z)⇒ (Shift + Ctrl + Z)
Image trop grosse pour être montrée (plus de 20 Mo).⇒Image too big to show (over 20 MB).
N'existe pas dans cette version.⇒Does not exist in this version.
Les zones claires ont changé ; ce qui est noir n'a pas changé.⇒Light areas have changed; what is black has not changed.
Les deux images n'ont pas la même taille : la comparaison des zones est approximative.⇒The two images are not the same size: the comparison of areas is approximate.
Différences⇒Differences
Avant⇒Before
Après⇒After
C'est refait : ⇒Redone: 
C'est annulé : ⇒Undone: 
 Pour le refaire : Maj + Ctrl + Z.⇒ To redo it: Shift + Ctrl + Z.
1 nouvel enregistrement est sur GitHub.⇒1 new save is on GitHub.
 nouveaux enregistrements sont sur GitHub.⇒ new saves are on GitHub.
 Cliquez sur « Récupérer » pour les recevoir.⇒ Click “Pull” to get them.
Avec :⇒With:
Personne d'autre n'a encore enregistré dans ce dépôt. Ajoutez une personne ci-dessous.⇒Nobody else has saved in this repository yet. Add a person below.
Écrivez le nom puis le courriel entre < >, par exemple : Marie Tremblay <marie@exemple.com>⇒Write the name then the email between < >, for example: Marie Tremblay <marie@example.com>
Vous avez arrêté l'opération. Rien n'est abîmé : vous pouvez la recommencer quand vous voulez.⇒You stopped the operation. Nothing is damaged: you can start it again whenever you want.
Co-auteur invalide : indiquez un nom et un courriel, par exemple « Marie Tremblay <marie@exemple.com> ».⇒Invalid co-author: give a name and an email, for example “Marie Tremblay <marie@example.com>”.
Ce fichier n'est pas une image.⇒This file is not an image.
Il n'y a rien à annuler pour le moment.⇒There is nothing to undo for now.
Il n'y a rien à refaire.⇒There is nothing to redo.
D'autres changements ont eu lieu depuis cette action : elle ne peut plus être défaite ainsi. Utilisez l'Historique, ou Outils › Retrouver un travail perdu.⇒Other changes have happened since this action: it can no longer be undone this way. Use the History, or Tools › Find lost work.
Cet enregistrement est déjà sur GitHub : il ne peut plus être défait ici. Utilisez plutôt Historique › Annuler ce changement.⇒This save is already on GitHub: it can no longer be undone here. Use History › Undo this change instead.
Vos changements en cours touchent les mêmes fichiers : enregistrez-les ou mettez-les de côté, puis recommencez.⇒Your current changes touch the same files: save them or put them aside, then try again.
l'enregistrement « %s »⇒the save “%s”
la correction du dernier enregistrement⇒fixing the last save
l'annulation du dernier enregistrement⇒undoing the last save
l'annulation d'un changement de l'historique⇒undoing a change from the history
la prise d'un enregistrement d'une autre branche⇒taking a save from another branch
la réorganisation des enregistrements⇒reorganising the saves
la fusion de la branche « %s »⇒merging the branch “%s”
la récupération depuis GitHub⇒the pull from GitHub
la création de la branche « %s »⇒creating the branch “%s”
la création de l'étiquette « %s »⇒creating the tag “%s”
la suppression de la branche « %s »⇒deleting the branch “%s”
le renommage de la branche « %s »⇒renaming the branch “%s”
la suppression de l'étiquette « %s »⇒deleting the tag “%s”
le passage à la branche « %s »⇒switching to the branch “%s”
l'annulation des changements de %d fichier(s)⇒undoing the changes to %d file(s)
la suppression de %d fichier(s)⇒deleting %d file(s)
l'ajout de %d fichier(s) glissé(s)⇒adding %d dragged file(s)
la mise de côté de vos changements⇒putting your changes aside
la suppression de changements mis de côté⇒deleting changes put aside
Arrêter l'envoi, la récupération ou la copie en cours. Rien n'est abîmé.⇒Stop the push, pull or copy in progress. Nothing is damaged.
Supprimer les branches déjà fusionnées⇒Delete branches already merged
Supprimer les branches déjà fusionnées (⇒Delete branches already merged (
Supprimer ces ⇒Delete these 
 branches déjà fusionnées dans « ⇒ branches already merged into “
 » ?\n\n⇒”?\n\n
\n\nLeur travail est déjà dans la branche actuelle : rien n'est perdu. Ctrl + Z les remet.⇒\n\nTheir work is already in the current branch: nothing is lost. Ctrl + Z brings them back.
Les supprimer aussi sur GitHub ?\n\nOK : aussi sur GitHub (cela ne pourra pas être annulé avec Ctrl + Z).\nAnnuler : seulement sur cet ordinateur.⇒Delete them on GitHub too?\n\nOK: on GitHub too (this cannot be undone with Ctrl + Z).\nCancel: only on this computer.
1 branche supprimée⇒1 branch deleted
 branches supprimées⇒ branches deleted
 (aussi sur GitHub : ⇒ (also on GitHub: 
\nGardées, car pas encore fusionnées : ⇒\nKept, because not merged yet: 
Compte GitHub pour ce projet (vide : votre compte habituel)⇒GitHub account for this project (empty: your usual account)
Nom du compte, par exemple : nordily⇒Account name, for example: nordily
Ce nom de compte GitHub n'est pas valide. Écrivez seulement le nom du compte, par exemple « nordily ».⇒This GitHub account name is not valid. Write only the account name, for example “nordily”.
Aucune branche à supprimer : elles ne sont pas toutes fusionnées dans la branche actuelle.⇒No branch to delete: they are not all merged into the current branch.
la suppression de %d branche(s) déjà fusionnée(s)⇒deleting %d already merged branch(es)
Cacher ce message jusqu'au prochain lancement de Sloop.⇒Hide this message until Sloop is started again.
Ajouter cette personne aux co-auteurs.⇒Add this person to the co-authors.
Relire tout de suite les demandes de fusion sur GitHub.⇒Read the pull requests on GitHub again right now.
Garder ces co-auteurs pour le prochain enregistrement.⇒Keep these co-authors for the next save.
Voir tout le texte⇒Show the full text
Réduire le texte⇒Show less
Afficher ou réduire la description complète de ce changement.⇒Show or hide the full description of this change.
Préférences…⇒Preferences…
Préférences de Sloop⇒Sloop preferences
Préférences de Sloop (pour tous vos projets)⇒Sloop preferences (for all your projects)
Ces cases s'appliquent tout de suite, sans « Enregistrer ».⇒These boxes take effect right away, without “Save”.
Ouvrir les préférences de Sloop : fenêtres guide, nouvelles versions, nouveautés sur GitHub.⇒Open Sloop's preferences: guide windows, new versions, news on GitHub.
ancienne ligne %d⇒old line %d
Remettre comme avant⇒Put back as before
Remettre comme avant : cette ligne revient comme dans le dernier enregistrement. Une copie du fichier va dans la corbeille de Sloop.⇒Put back as before: this line goes back to how it was in the last save. A copy of the file goes to Sloop's trash.
Remis comme avant. Une copie du fichier est dans la corbeille de Sloop.⇒Put back as before. A copy of the file is in Sloop's trash.
Choisissez une ligne d'un fichier modifié.⇒Choose a line of a modified file.
Aucune ligne à remettre.⇒No line to put back.
Ces lignes ne peuvent pas être remises seules. Choisissez toute la partie, ou « Annuler mes changements ».⇒These lines cannot be put back alone. Choose the whole part, or “Undo my changes”.
Ce dépôt n'est pas encore relié à GitHub, alors Sloop ne sait pas où envoyer ou d'où récupérer.\n\nVoulez-vous le relier maintenant ? (Lien GitHub)⇒This repository is not linked to GitHub yet, so Sloop does not know where to send to or get from.\n\nDo you want to link it now? (GitHub link)
Ce dépôt n'est pas encore relié à GitHub, alors Sloop ne sait pas où envoyer ou d'où récupérer.\n\nVoulez-vous le relier maintenant ? (Lien GitHub)⇒Este repositorio aún no está vinculado a GitHub, así que Sloop no sabe adónde enviar ni de dónde recibir.\n\n¿Quiere vincularlo ahora? (Vínculo GitHub)
ligne effacée, ancienne ligne %d⇒line erased, old line %d
Pas encore sauvegardés dans VS Code : ⇒Not saved yet in VS Code: 
Pas encore sauvegardé dans VS Code : ⇒Not saved yet in VS Code: 
Sloop lit les fichiers sur le disque : ces changements n'apparaissent pas ici tant qu'ils ne sont pas sauvegardés. Dans VS Code, faites Ctrl + S (ou Fichier › Tout enregistrer), puis revenez ici.⇒Sloop reads the files on the disk: these changes don't show here until they are saved. In VS Code, press Ctrl + S (or File › Save All), then come back here.
» est ouvert dans un onglet de VS Code.⇒” is open in a VS Code tab.
""".strip("\n").split("\n")]

# ---------- Espagnol : même principe que l'anglais ----------
ESPAGNOL = [l.split("⇒") for l in r"""
Changer de dépôt⇒Cambiar de repositorio
Branche⇒Rama
Récupérer⇒Recibir
Récupérer ces fichiers⇒Recuperar
Envoyer⇒Enviar
Vérifier le serveur⇒Comprobar el servidor
Actualiser⇒Actualizar
Réglages⇒Ajustes
Synchroniser avec GitHub⇒Sincronizar con GitHub
Fermer le message⇒Cerrar el mensaje
Mes dépôts Git⇒Mis repositorios Git
+ Ajouter un dépôt⇒+ Añadir un repositorio
Chercher un dépôt⇒Buscar un repositorio
Fichiers du projet⇒Archivos del proyecto
Changements⇒Cambios
Historique⇒Historial
Récupérer des fichiers disparus⇒Recuperar archivos desaparecidos
Ajouter des fichiers ou des dossiers⇒Añadir archivos o carpetas
Annuler la fusion en cours⇒Cancelar la fusión en curso
Supprimer⇒Eliminar
Remettre⇒Restaurar
Qu'avez-vous changé ?⇒¿Qué ha cambiado?
Ex. : Corrige le formulaire de contact⇒Ej.: Corrige el formulario de contacto
Enregistrer et envoyer⇒Guardar y enviar
Enregistrer seulement⇒Solo guardar
Annuler⇒Cancelar
Choisir des fichiers ou des dossiers⇒Elegir archivos o carpetas
Ajouter⇒Añadir
Tout mettre sur cette branche⇒Poner todo en esta rama
Voir sur GitHub⇒Ver en GitHub
Fermer⇒Cerrar
Ajouter un dépôt⇒Añadir un repositorio
Créer un nouveau dépôt⇒Crear un repositorio nuevo
Un nouveau projet vide, avec le nom de votre choix.⇒Un proyecto nuevo y vacío, con el nombre que usted elija.
Depuis mon ordinateur⇒Desde mi ordenador
Un dossier déjà présent sur ce PC, suivi par Git ou non.⇒Una carpeta que ya está en este PC, seguida por Git o no.
Depuis GitHub ou un autre serveur⇒Desde GitHub u otro servidor
Copie un dépôt en ligne sur ce PC, à partir de son adresse.⇒Copia un repositorio en línea a este PC a partir de su dirección.
Connectez l'application à votre compte GitHub pour retrouver vos dépôts en ligne et les copier sur cet ordinateur. Une fenêtre de connexion GitHub peut s'ouvrir. L'application ne conserve ni votre mot de passe ni votre connexion.⇒Conecte la aplicación a su cuenta de GitHub para encontrar sus repositorios en línea y copiarlos a este ordenador. Puede abrirse una ventana de inicio de sesión de GitHub. La aplicación no guarda ni su contraseña ni su sesión.
Copier dans⇒Copiar en
Votre nom et votre courriel accompagnent chaque enregistrement. Ils serviront à tous vos dépôts.⇒Su nombre y su correo acompañan cada guardado. Se usarán para todos sus repositorios.
Votre nom⇒Su nombre
Votre courriel⇒Su correo
Plus tard⇒Más tarde
Se connecter à GitHub⇒Iniciar sesión en GitHub
Nouveau⇒Nuevo
Modifié⇒Modificado
Supprimé⇒Eliminado
Renommé⇒Renombrado
Conflit⇒Conflicto
L'application est arrêtée. Relancez Sloop ; vous pouvez fermer cette page.⇒La aplicación se ha detenido. Vuelva a abrir Sloop; puede cerrar esta página.
Aucun résultat⇒Sin resultados
Aucun dépôt pour l'instant⇒Aún no hay repositorios
Essayez un autre nom.⇒Pruebe otro nombre.
Cliquez sur « + Ajouter un dépôt » pour commencer.⇒Haga clic en «+ Añadir un repositorio» para empezar.
Retirer⇒Quitar
Pas encore relié à un serveur⇒Aún no vinculado a un servidor
Conflit à régler⇒Conflicto por resolver
 à envoyer⇒ por enviar
 à récupérer⇒ por recibir
Aucun changement⇒Sin cambios
Branche ⇒Rama 
Aucune branche⇒Ninguna rama
\nS'il a été déplacé, retirez-le de la liste puis ajoutez-le à son nouvel emplacement.⇒\nSi se ha movido, quítelo de la lista y luego añádalo desde su nueva ubicación.
Retirer ⇒Quitar 
 de la liste⇒ de la lista
+ Ajouter un dépôt…⇒+ Añadir un repositorio…
Retirer « ⇒¿Quitar «
 » de la liste ?\n\nLe dossier et ses fichiers restent sur votre ordinateur et sur le serveur.⇒» de la lista?\n\nLa carpeta y sus archivos se quedan en su ordenador y en el servidor.
« ⇒«
 » est retiré de la liste.⇒» se ha quitado de la lista.
Pas encore d'adresse distante⇒Aún no hay dirección remota
(aucune branche)⇒(ninguna rama)
+ Nouvelle branche…⇒+ Nueva rama…
 fichiers retirés de la liste.⇒ archivos quitados de la lista.
 fichier retiré de la liste.⇒ archivo quitado de la lista.
Aucun enregistrement pour l'instant.⇒Aún no hay ningún guardado.
Inclure ⇒Incluir 
Retirer de la liste (le fichier reste sur votre ordinateur)⇒Quitar de la lista (el archivo se queda en su ordenador)
 » est retiré de la liste. Le fichier n'est pas effacé.⇒» se ha quitado de la lista. El archivo no se ha borrado.
Aucun changement affiché, mais des fichiers sont retirés de la liste. Cliquez sur « Remettre » pour les revoir.⇒No se muestra ningún cambio, pero hay archivos quitados de la lista. Haga clic en «Restaurar» para volver a verlos.
Aucun changement sur cet ordinateur.⇒No hay cambios en este ordenador.
 Un doute ? Cliquez sur « Vérifier le serveur ».⇒ ¿Tiene dudas? Haga clic en «Comprobar el servidor».
 sur ⇒ de 
Ajoutez une adresse distante dans Réglages⇒Añada una dirección remota en Ajustes
Vos changements s'afficheront ici.⇒Sus cambios aparecerán aquí.
Ces ⇒Estos 
 fichiers seront SUPPRIMÉS⇒ archivos serán ELIMINADOS
Ce fichier sera SUPPRIMÉ⇒Este archivo será ELIMINADO
 du dépôt⇒ del repositorio
 et de GitHub (ou de votre serveur)⇒ y de GitHub (o de su servidor)
\n… et ⇒\n… y 
 autres⇒ más
\n\nContinuer ? Pour les garder, annulez puis décochez-les.⇒\n\n¿Continuar? Para conservarlos, cancele y desmárquelos.
Écrivez un message qui décrit vos changements.⇒Escriba un mensaje que describa sus cambios.
C'est enregistré et envoyé.⇒Guardado y enviado.
C'est enregistré sur votre ordinateur.⇒Guardado en su ordenador.
C'est envoyé.⇒Enviado.
Vous avez la dernière version.⇒Tiene la última versión.
Annuler la fusion ? Les corrections de conflit déjà faites seront perdues.⇒¿Cancelar la fusión? Se perderán las correcciones de conflicto ya hechas.
Fusion annulée.⇒Fusión cancelada.
Les fichiers sont de retour dans la liste, non cochés.⇒Los archivos vuelven a estar en la lista, sin marcar.
Document texte⇒Documento de texto
Document Markdown⇒Documento Markdown
Document PDF⇒Documento PDF
Document Word⇒Documento Word
Feuille Excel⇒Hoja de Excel
Présentation⇒Presentación
Page web⇒Página web
Feuille de style⇒Hoja de estilo
Dossier⇒Carpeta
Fichier ⇒Archivo 
Fichier⇒Archivo
Ko⇒KB
Mo⇒MB
Go⇒GB
 o⇒ B
Précédent⇒Atrás
Suivant⇒Adelante
Dossier parent⇒Carpeta superior
Icônes⇒Iconos
Emplacements⇒Ubicaciones
Fichiers et dossiers⇒Archivos y carpetas
Cliquez dans le vide pour taper un chemin⇒Haga clic en el espacio vacío para escribir una ruta
Chemin du dossier⇒Ruta de la carpeta
Rechercher dans ⇒Buscar en 
Nom⇒Nombre
État⇒Estado
Modifié le⇒Fecha de modificación
Taille⇒Tamaño
Aucun résultat.⇒Sin resultados.
Ce dossier est vide.⇒Esta carpeta está vacía.
 éléments⇒ elementos
 élément⇒ elemento
 (2000 affichés, utilisez la recherche)⇒ (2000 mostrados, use la búsqueda)
Vider la sélection⇒Vaciar la selección
Détails⇒Detalles
Aucun fichier dans ce dépôt pour l'instant. Ajoutez des fichiers, puis enregistrez-les dans l'onglet « Changements ».⇒Aún no hay archivos en este repositorio. Añada archivos y luego guárdelos en la pestaña «Cambios».
Renommer⇒Renombrar
Aide⇒Ayuda
Version⇒Versión
À jour⇒Al día
Renommer le dossier⇒Renombrar la carpeta
Renommer le fichier⇒Renombrar el archivo
Nouveau nom⇒Nuevo nombre
C'est renommé. Enregistrez ce changement dans l'onglet « Changements ».⇒Renombrado. Guarde este cambio en la pestaña «Cambios».
Supprimer ⇒Eliminar 
 fichiers⇒ archivos
Supprimer 1 fichier⇒Eliminar 1 archivo
\nVous pouvez les récupérer dans : ⇒\nPuede recuperarlos en: 
Retirer de la liste seulement⇒Solo quitar de la lista
Les fichiers restent sur votre ordinateur.⇒Los archivos se quedan en su ordenador.
Retiré de la liste. Rien n'est effacé.⇒Quitado de la lista. No se ha borrado nada.
Supprimer de l'ordinateur⇒Eliminar del ordenador
Les fichiers quittent le projet et vont dans la corbeille de l'application.⇒Los archivos salen del proyecto y van a la papelera propia de la aplicación.
C'est supprimé de votre ordinateur.⇒Eliminado de su ordenador.
 Les fichiers marqués « Supprimé » étaient déjà dans le dépôt : enregistrez et envoyez pour les retirer aussi du serveur.⇒ Los archivos marcados «Eliminado» ya estaban en el repositorio: guarde y envíe para quitarlos también del servidor.
 Cliquez sur « Envoyer » pour les retirer aussi du serveur.⇒ Haga clic en «Enviar» para quitarlos también del servidor.
 Ils restent visibles dans l'historique.⇒ Siguen visibles en el historial.
Retirer du dépôt seulement⇒Solo quitar del repositorio
C'est retiré du dépôt et enregistré.⇒Quitado del repositorio y guardado.
Supprimer du dépôt et de l'ordinateur⇒Eliminar del repositorio y del ordenador
Les fichiers vont dans la corbeille de l'application.⇒Los archivos van a la papelera propia de la aplicación.
C'est supprimé et enregistré.⇒Eliminado y guardado.
Nouvelle branche⇒Nueva rama
Créer⇒Crear
Nom de la branche⇒Nombre de la rama
ex. : page-contact⇒ej.: pagina-contacto
Branche créée.⇒Rama creada.
Vous êtes sur « ⇒Está en «
 ».⇒».
Dossier…⇒Carpeta…
Fichier…⇒Archivo…
Parcourir⇒Examinar
Ce choix contient ⇒Esta selección contiene 
 fichiers à copier dans le projet. Continuer ?⇒ archivos para copiar al proyecto. ¿Continuar?
Ces fichiers existent déjà dans le projet :\n⇒Estos archivos ya existen en el proyecto:\n
\n\nLes remplacer ?⇒\n\n¿Reemplazarlos?
 dans le projet.⇒ en el proyecto.
Ajout en cours…⇒Añadiendo…
Ajout en cours⇒Añadiendo
Supprimé sur le serveur, encore sur votre ordinateur⇒Eliminado en el servidor, todavía en su ordenador
Enregistré ici, jamais arrivé sur le serveur⇒Guardado aquí, nunca llegó al servidor
Jamais enregistré⇒Nunca guardado
Retiré de la liste ou du dépôt⇒Quitado de la lista o del repositorio
Ignoré par le fichier .gitignore⇒Ignorado por el archivo .gitignore
Ce dossier contient son propre dépôt Git, son contenu n'est donc pas envoyé. Le cocher l'intègre au projet.⇒Esta carpeta contiene su propio repositorio Git, por eso su contenido no se envía. Marcarla la integra en el proyecto.
 éléments ne sont pas sur le serveur⇒ elementos no están en el servidor
 élément n'est pas sur le serveur⇒ elemento no está en el servidor
Vos fichiers sont sur une autre branche⇒Sus archivos están en otra rama
Tout est bien sur le serveur⇒Todo está en el servidor
Dossier vérifié : ⇒Carpeta comprobada: 
\nServeur : ⇒\nServidor: 
, branche « ⇒, rama «
 », ⇒», 
 fichier⇒ archivo
fichier⇒archivo
Le serveur affiche d'abord la branche « ⇒El servidor muestra primero la rama «
 », mais vos envois vont sur « ⇒», pero sus envíos van a «
 ». C'est pourquoi vos fichiers peuvent sembler absents.⇒». Por eso sus archivos pueden parecer ausentes.
Vérification du serveur…⇒Comprobando el servidor…
Envoi en cours…⇒Enviando…
Certains fichiers ne sont pas encore sur le serveur.⇒Algunos archivos aún no están en el servidor.
C'est envoyé et vérifié : les fichiers choisis sont sur le serveur.⇒Enviado y comprobado: los archivos elegidos están en el servidor.
Réunir vos fichiers avec la branche « ⇒¿Unir sus archivos con la rama «
 » et les y envoyer ?⇒» y enviarlos allí?
Vos fichiers sont maintenant sur la branche « ⇒Sus archivos están ahora en la rama «
Ces fichiers ne sont plus dans le projet, mais Git en garde une copie. Cochez ceux que vous voulez retrouver.⇒Estos archivos ya no están en el proyecto, pero Git guarda una copia. Marque los que quiera recuperar.
Aucun fichier disparu dans l'historique de cette branche. Vérifiez aussi les autres branches.⇒No hay archivos desaparecidos en el historial de esta rama. Revise también las otras ramas.
Supprimé de l'ordinateur, encore dans le dépôt⇒Eliminado del ordenador, todavía en el repositorio
Supprimé du dépôt le ⇒Eliminado del repositorio el 
 fichiers sont de retour⇒ archivos han vuelto
1 fichier est de retour⇒1 archivo ha vuelto
Aucun fichier récupéré⇒Ningún archivo recuperado
 sur votre ordinateur.⇒ en su ordenador.
 Pour les remettre sur le serveur, écrivez un message et cliquez sur « Enregistrer et envoyer ».⇒ Para volver a ponerlos en el servidor, escriba un mensaje y haga clic en «Guardar y enviar».
Remet les fichiers disparus⇒Restaura los archivos desaparecidos
Privé⇒Privado
, vide⇒, vacío
, modifié le ⇒, modificado el 
Échec⇒Error
Sur cet ordinateur⇒En este ordenador
Aucun dépôt sur ce compte pour l'instant.⇒Aún no hay repositorios en esta cuenta.
Copier sur cet ordinateur (⇒Copiar a este ordenador (
Enregistrer⇒Guardar
Copier sur cet ordinateur⇒Copiar a este ordenador
Arrêter⇒Detener
Terminer⇒Terminar
Connexion à GitHub…⇒Conectando con GitHub…
Réessayer⇒Reintentar
Connecté au compte « ⇒Conectado a la cuenta «
 » : ⇒»: 
dépôt⇒repositorio
dépôts⇒repositorios
 sur GitHub, dont ⇒ en GitHub, de los cuales 
 sur cet ordinateur.⇒ en este ordenador.
 Cochez ceux que vous voulez copier ici.⇒ Marque los que quiera copiar aquí.
Recherche des nouveautés en ligne…⇒Buscando novedades en línea…
Impossible de vérifier : ⇒No se pudo comprobar: 
Copie…⇒Copiando…
Copie de « ⇒Copiando «
 »…⇒»…
dépôt copié⇒repositorio copiado
dépôts copiés⇒repositorios copiados
C'est enregistré. ⇒Guardado. 
Copie arrêtée. ⇒Copia detenida. 
\nÉchec :\n⇒\nError:\n
Arrêt après la copie en cours…⇒Deteniendo después de la copia en curso…
\n  … et ⇒\n  … y 
synchronisation en cours…⇒sincronizando…
Synchroniser « ⇒Sincronizando «
 » va supprimer des fichiers.\n⇒» va a eliminar archivos.\n
\nDe cet ordinateur, car ils ont été supprimés sur GitHub :\n⇒\nDe este ordenador, porque se eliminaron en GitHub:\n
\nDe GitHub, car vous les avez supprimés ici :\n⇒\nDe GitHub, porque usted los eliminó aquí:\n
\nContinuer ?⇒\n¿Continuar?
rien n'a été modifié. ⇒no se ha modificado nada. 
Pour remettre ces fichiers sur GitHub, utilisez « Vérifier le serveur ». ⇒Para volver a poner estos archivos en GitHub, use «Comprobar el servidor». 
Pour retrouver ici les fichiers supprimés, utilisez « Récupérer des fichiers disparus ».⇒Para recuperar aquí los archivos eliminados, use «Recuperar archivos desaparecidos».
Le contenu en ligne change en ce moment. Réessayez dans un instant.⇒El contenido en línea está cambiando ahora mismo. Vuelva a intentarlo en un momento.
synchronisation interrompue.\n⇒sincronización interrumpida.\n
pas encore relié à GitHub. Utilisez « Réglages » pour le créer en ligne.⇒aún no vinculado a GitHub. Use «Ajustes» para crearlo en línea.
nouveauté récupérée⇒novedad recibida
nouveautés récupérées⇒novedades recibidas
enregistrement envoyé⇒guardado enviado
enregistrements envoyés⇒guardados enviados
déjà synchronisé⇒ya sincronizado
 changements ne sont pas encore enregistrés⇒ cambios aún no están guardados
1 changement n'est pas encore enregistré⇒1 cambio aún no está guardado
. Allez dans l'onglet « Changements ».⇒. Vaya a la pestaña «Cambios».
Nom du dépôt⇒Nombre del repositorio
ex. : mon-site⇒ej.: mi-sitio
Placer dans⇒Ubicación
Dossier de destination⇒Carpeta de destino
Ce nom ne peut pas être utilisé sur GitHub. Utilisez des lettres, des chiffres et des tirets.⇒Este nombre no se puede usar en GitHub. Use letras, números y guiones.
Le dépôt est créé sur votre ordinateur, mais pas sur GitHub.\n⇒El repositorio se ha creado en su ordenador, pero no en GitHub.\n
\nPour réessayer : « Réglages », puis « Créer ce dépôt sur GitHub ».⇒\nPara reintentarlo: «Ajustes» y luego «Crear este repositorio en GitHub».
Ajouter un dépôt depuis mon ordinateur⇒Añadir un repositorio desde mi ordenador
Chemin du dossier ou du fichier⇒Ruta de la carpeta o del archivo
Ce dossier n'est pas encore suivi par Git :\n⇒Esta carpeta aún no está seguida por Git:\n
\n\nCommencer à le suivre ?⇒\n\n¿Empezar a seguirla?
Copier depuis une adresse⇒Copiar desde una dirección
Copier⇒Copiar
Adresse du dépôt⇒Dirección del repositorio
https://github.com/nom/projet.git⇒https://github.com/nombre/proyecto.git
Copie en cours…⇒Copiando…
Qui peut le voir ?⇒¿Quién puede verlo?
Privé : vous seul⇒Privado: solo usted
Public : tout le monde⇒Público: todo el mundo
Créer aussi ce dépôt sur GitHub⇒Crear también este repositorio en GitHub
Nom sur GitHub : ⇒Nombre en GitHub: 
Création sur GitHub… Une fenêtre de connexion peut s'ouvrir.⇒Creando en GitHub… Puede abrirse una ventana de inicio de sesión.
 » existe déjà sur votre compte GitHub.\n\nRelier ce projet au dépôt existant ? Pour utiliser un autre nom, annulez.⇒» ya existe en su cuenta de GitHub.\n\n¿Vincular este proyecto con el repositorio existente? Para usar otro nombre, cancele.
Rien n'a été créé sur GitHub, car le nom « ⇒No se ha creado nada en GitHub, porque el nombre «
 » est déjà pris. Choisissez un autre nom.⇒» ya está ocupado. Elija otro nombre.
Le projet est relié à « ⇒El proyecto está vinculado a «
 »⇒»
 » est créé sur GitHub⇒» se ha creado en GitHub
 (privé).⇒ (privado).
 Vérifiez votre nom et votre courriel : ils accompagnent chaque enregistrement.⇒ Compruebe su nombre y su correo: acompañan cada guardado.
Créer sur GitHub⇒Crear en GitHub
Retirer ce projet de la liste⇒Quitar este proyecto de la lista
Créer ce dépôt sur GitHub⇒Crear este repositorio en GitHub
L'adresse sera remplie pour vous.⇒La dirección se rellenará por usted.
Réglages de « ⇒Ajustes de «
Réglages du projet⇒Ajustes del proyecto
Nom affiché dans l'application⇒Nombre mostrado en la aplicación
Adresse du dépôt sur GitHub ou un autre serveur⇒Dirección del repositorio en GitHub u otro servidor
Le dépôt est prêt.⇒El repositorio está listo.
Réglages enregistrés.⇒Ajustes guardados.
Le dépôt est ajouté. Vérifiez ces réglages avant votre premier envoi. Votre nom et votre courriel accompagnent chaque enregistrement.⇒El repositorio se ha añadido. Compruebe estos ajustes antes de su primer envío. Su nombre y su correo acompañan cada guardado.
L'application a été relancée. Rechargez cette page.⇒La aplicación se ha reiniciado. Recargue esta página.
changement⇒cambio
changements⇒cambios
 (introuvable)⇒ (no encontrado)
Projet⇒Proyecto
Dossier personnel⇒Carpeta personal
Bureau⇒Escritorio
Téléchargements⇒Descargas
Choisir des fichiers⇒Elegir archivos
Choisir un fichier⇒Elegir un archivo
Choisir un dossier⇒Elegir una carpeta
Git a signalé une erreur sans détail.⇒Git ha señalado un error sin detalles.
Ce dossier contient son propre dépôt Git⇒Esta carpeta contiene su propio repositorio Git
Peut contenir un secret⇒Puede contener un secreto
(aucune différence de contenu)⇒(ninguna diferencia de contenido)
(ce fichier n'est plus sur votre ordinateur)⇒(este archivo ya no está en su ordenador)
(lien ou dossier : aperçu non disponible)⇒(enlace o carpeta: vista previa no disponible)
(image ou fichier binaire : aperçu non disponible)⇒(imagen o archivo binario: vista previa no disponible)
(fichier binaire : aperçu non disponible)⇒(archivo binario: vista previa no disponible)
(fichier vide)⇒(archivo vacío)
Git n'est pas connecté à GitHub sur cet ordinateur. Réessayez et connectez-vous dans la fenêtre qui s'ouvre. Si aucune fenêtre ne s'ouvre, réinstallez Git pour Windows avec l'option « Git Credential Manager ».⇒Git no está conectado a GitHub en este ordenador. Vuelva a intentarlo e inicie sesión en la ventana que se abre. Si no se abre ninguna ventana, reinstale Git para Windows con la opción «Git Credential Manager».
Dossier introuvable⇒Carpeta no encontrada
Sloop est ouvert :⇒Sloop está abierto:
Cette fenêtre se ferme toute seule quand vous fermez la page dans le navigateur.⇒Esta ventana se cierra sola cuando cierra la página en el navegador.
Le serveur contient des changements que vous n'avez pas. Cliquez sur « Récupérer », puis sur « Envoyer ».⇒El servidor tiene cambios que usted no tiene. Haga clic en «Recibir» y luego en «Enviar».
Connexion refusée par le serveur. Connectez-vous une première fois dans un terminal avec « git push » (ou « gh auth login » pour GitHub), puis réessayez.⇒El servidor ha rechazado la conexión. Inicie sesión una primera vez en un terminal con «git push» (o «gh auth login» para GitHub) y vuelva a intentarlo.
Git ne connaît pas encore votre nom. Ouvrez « Réglages » et indiquez votre nom et votre courriel.⇒Git aún no conoce su nombre. Abra «Ajustes» e indique su nombre y su correo.
Serveur injoignable. Vérifiez votre connexion internet et l'adresse distante.⇒No se puede contactar con el servidor. Compruebe su conexión a internet y la dirección remota.
Dépôt distant introuvable. Vérifiez l'adresse dans « Réglages » et vos droits d'accès.⇒Repositorio remoto no encontrado. Compruebe la dirección en «Ajustes» y sus permisos de acceso.
Des fichiers non enregistrés seraient écrasés. Enregistrez-les d'abord, puis recommencez.⇒Se sobrescribirían archivos no guardados. Guárdelos primero y vuelva a empezar.
Les deux versions modifient les mêmes lignes. Corrigez les fichiers marqués « Conflit », puis enregistrez.⇒Las dos versiones cambian las mismas líneas. Corrija los archivos marcados «Conflicto» y luego guarde.
Le dépôt distant et votre dossier n'ont pas d'historique commun. Vérifiez que l'adresse distante est la bonne.⇒El repositorio remoto y su carpeta no tienen historial común. Compruebe que la dirección remota es la correcta.
Fichier de plus de 50 Mo⇒Archivo de más de 50 MB
Ce fichier n'a plus de changement.⇒Este archivo ya no tiene cambios.
Cochez au moins un fichier.⇒Marque al menos un archivo.
Ce fichier n'est plus dans le projet.⇒Este archivo ya no está en el proyecto.
Terminez d'abord la fusion en cours.⇒Termine primero la fusión en curso.
Votre connexion à GitHub a expiré. Réessayez : une fenêtre de connexion devrait s'ouvrir.⇒Su sesión de GitHub ha caducado. Vuelva a intentarlo: debería abrirse una ventana de inicio de sesión.
Nom de dépôt invalide.⇒Nombre de repositorio no válido.
Ce projet est déjà relié à un serveur.⇒Este proyecto ya está vinculado a un servidor.
Réponse inattendue de GitHub. Vérifiez votre compte avant de réessayer.⇒Respuesta inesperada de GitHub. Compruebe su cuenta antes de volver a intentarlo.
Impossible de récupérer : ⇒No se pudo recuperar: 
Aucune adresse distante. Ajoutez-la dans « Réglages ».⇒No hay dirección remota. Añádala en «Ajustes».
Vous n'êtes sur aucune branche. Choisissez-en une d'abord.⇒No está en ninguna rama. Elija una primero.
Une fusion est en cours. Corrigez les fichiers marqués « Conflit », puis enregistrez.⇒Hay una fusión en curso. Corrija los archivos marcados «Conflicto» y luego guarde.
Vous êtes déjà sur la branche affichée par le serveur.⇒Ya está en la rama que muestra el servidor.
Ce nom n'est pas valide.⇒Este nombre no es válido.
Cet élément n'est plus dans le projet.⇒Este elemento ya no está en el proyecto.
Un dossier ne peut pas être déplacé dans lui-même.⇒Una carpeta no se puede mover dentro de sí misma.
Ce fichier n'est plus sur votre ordinateur.⇒Este archivo ya no está en su ordenador.
Ce nom ne peut pas être utilisé. Évitez les caractères < > : " / \\ | ? * et le point à la fin.⇒Este nombre no se puede usar. Evite los caracteres < > : " / \\ | ? * y el punto al final.
La fenêtre de sélection n'est pas disponible ici. Collez le chemin à la main.⇒La ventana de selección no está disponible aquí. Pegue la ruta a mano.
Cochez au moins un fichier ou un dossier.⇒Marque al menos un archivo o una carpeta.
Aucun fichier à enregistrer dans ce choix : dossier vide ou déjà à jour. Git n'enregistre pas les dossiers vides.⇒No hay archivos que guardar en esta selección: la carpeta está vacía o ya al día. Git no guarda carpetas vacías.
Ce dossier n'est plus un dépôt Git lisible⇒Esta carpeta ya no es un repositorio Git legible
Dépôt inconnu.⇒Repositorio desconocido.
Git n'est pas installé. Téléchargez-le sur https://git-scm.com, puis relancez Sloop.⇒Git no está instalado. Descárguelo en https://git-scm.com y vuelva a abrir Sloop.
Git n'est pas installé, ou ce dossier n'existe plus.⇒Git no está instalado, o esta carpeta ya no existe.
Git n'a pas répondu à temps. Vérifiez votre connexion et votre authentification.⇒Git no respondió a tiempo. Compruebe su conexión y su inicio de sesión.
Ce dossier n'existe pas : ⇒Esta carpeta no existe: 
Dossier : valeur invalide.⇒Carpeta: valor no válido.
Adresse : valeur invalide.⇒Dirección: valor no válido.
Branche : valeur invalide.⇒Rama: valor no válido.
Chemin : valeur invalide.⇒Ruta: valor no válido.
Identité : valeur invalide.⇒Identidad: valor no válido.
Adresse distante : valeur invalide.⇒Dirección remota: valor no válido.
GitHub est injoignable. Vérifiez votre connexion internet, puis réessayez.⇒No se puede contactar con GitHub. Compruebe su conexión a internet y vuelva a intentarlo.
GitHub a refusé la demande (code %d). Réessayez plus tard.⇒GitHub ha rechazado la solicitud (código %d). Vuelva a intentarlo más tarde.
Un autre dossier porte déjà ce nom : ⇒Otra carpeta ya tiene este nombre: 
Ce dépôt est introuvable sur votre compte GitHub.⇒Este repositorio no se encuentra en su cuenta de GitHub.
Votre connexion GitHub n'a pas le droit de créer un dépôt. Créez-le sur https://github.com/new, puis collez son adresse dans « Réglages ».⇒Su sesión de GitHub no tiene permiso para crear un repositorio. Créelo en https://github.com/new y luego pegue su dirección en «Ajustes».
Ajoute les fichiers manquants⇒Añade los archivos que faltan
Remet les fichiers sur le serveur⇒Vuelve a poner los archivos en el servidor
Retire ⇒Quita 
%d fichiers⇒%d archivos
Un élément porte déjà ce nom : ⇒Un elemento ya tiene este nombre: 
\nChoisissez un autre dossier.⇒\nElija otra carpeta.
« %s » existe déjà et n'est pas vide. Pour l'utiliser, choisissez « Depuis mon ordinateur ».⇒«%s» ya existe y no está vacío. Para usarlo, elija «Desde mi ordenador».
Ce fichier appartient à Git et ne peut pas être ajouté : ⇒Este archivo pertenece a Git y no se puede añadir: 
Impossible de lire ce dossier : %s⇒No se puede leer esta carpeta: %s
%d fichier(s) à vérifier laissé(s) décoché(s).⇒%d archivo(s) por revisar se dejaron sin marcar.
. Ces fichiers sont déjà à jour, ou ignorés par le fichier .gitignore.⇒. Estos archivos ya están al día, o los ignora el archivo .gitignore.
Adresse invalide.⇒Dirección no válida.
Ce dossier n'existe plus : ⇒Esta carpeta ya no existe: 
\n\nDétail de Git :\n⇒\n\nDetalle de Git:\n
GitHub n'a pas donné la liste de vos dépôts (code %d). Réessayez plus tard.⇒GitHub no ha dado la lista de sus repositorios (código %d). Vuelva a intentarlo más tarde.
GitHub n'a pas pu créer le dépôt (code %d). %s⇒GitHub no ha podido crear el repositorio (código %d). %s
Cet emplacement est déjà à l'intérieur d'un autre dépôt Git : ⇒Esta ubicación ya está dentro de otro repositorio Git: 
Deux éléments choisis portent le même nom : ⇒Dos elementos elegidos tienen el mismo nombre: 
Impossible de copier ce fichier, un dossier porte déjà ce nom : ⇒No se puede copiar este archivo, una carpeta ya tiene este nombre: 
Windows ou votre système refuse l'accès à ce dossier : ⇒Windows o su sistema niega el acceso a esta carpeta: 
Le conflit n'est pas encore corrigé dans : ⇒El conflicto aún no está corregido en: 
Impossible de supprimer « %s ». Il est peut-être ouvert dans un autre programme.\n%d fichier(s) déjà déplacé(s) dans : %s\n%s⇒No se puede eliminar «%s». Quizás esté abierto en otro programa.\n%d archivo(s) ya movido(s) a: %s\n%s
Ce dossier contient le projet lui-même : ⇒Esta carpeta contiene el propio proyecto: 
Ce dossier ne peut pas être ajouté : ⇒Esta carpeta no se puede añadir: 
Ce fichier ne peut pas être ajouté : ⇒Este archivo no se puede añadir: 
Introuvable : ⇒No encontrado: 
Impossible de copier ici, le nom est déjà pris : ⇒No se puede copiar aquí, el nombre ya está ocupado: 
Rien à enregistrer pour : ⇒Nada que guardar para: 
Session expirée. Rechargez la page.⇒Sesión caducada. Recargue la página.
Erreur inattendue : %s⇒Error inesperado: %s
 et %d autres⇒ y %d más
Enregistré sur votre ordinateur, mais pas envoyé.\n⇒Guardado en su ordenador, pero no enviado.\n
Action inconnue.⇒Acción desconocida.
Dépôt ouvert⇒Repositorio abierto
Changer⇒Cambiar
Choisir un dépôt⇒Elegir un repositorio
Ouvert⇒Abierto
Changer de dépôt. Dépôt ouvert : ⇒Cambiar de repositorio. Repositorio abierto: 
Vos fichiers ont le vent en poupe.⇒Sus archivos navegan viento en popa.
Git n'est pas connecté à GitHub sur cet ordinateur. Installez « GitHub CLI » (https://cli.github.com), tapez « gh auth login » dans un terminal, puis réessayez.⇒Git no está conectado a GitHub en este ordenador. Instale «GitHub CLI» (https://cli.github.com), escriba «gh auth login» en un terminal y vuelva a intentarlo.
Sloop s'est arrêté à cause d'une erreur. Copiez ce message :\n\n⇒Sloop se ha detenido por un error. Copie este mensaje:\n\n
Lien GitHub⇒Vínculo GitHub
Lien avec GitHub⇒Vínculo con GitHub
Votre compte⇒Su cuenta
Ce dépôt⇒Este repositorio
Dépôt sur GitHub⇒Repositorio en GitHub
compte/nom, ou adresse complète⇒cuenta/nombre, o dirección completa
Changer de compte⇒Cambiar de cuenta
Se déconnecter⇒Cerrar sesión
Tester le lien⇒Probar el vínculo
Enregistrer le lien⇒Guardar el vínculo
Délier⇒Desvincular
Vérification du compte…⇒Comprobando la cuenta…
Connecté à GitHub : ⇒Conectado a GitHub: 
Pas connecté à GitHub.⇒No ha iniciado sesión en GitHub.
Connexion… Une fenêtre GitHub peut s'ouvrir.⇒Conectando… Puede abrirse una ventana de GitHub.
Se déconnecter de GitHub sur cet ordinateur ?\n\nTous les programmes qui utilisent Git devront se reconnecter. Vos fichiers et vos dépôts ne changent pas.⇒¿Cerrar sesión de GitHub en este ordenador?\n\nTodos los programas que usan Git tendrán que volver a iniciar sesión. Sus archivos y repositorios no cambian.
Vous êtes déconnecté de GitHub.⇒Ha cerrado sesión en GitHub.
Relié à ⇒Vinculado a 
Pas encore relié. Choisissez un dépôt existant ou créez-le sur GitHub.⇒Aún no vinculado. Elija un repositorio existente o créelo en GitHub.
Test du lien…⇒Probando el vínculo…
Enregistrement du lien…⇒Guardando el vínculo…
Le lien est enregistré et fonctionne.⇒El vínculo está guardado y funciona.
Délier ce projet de GitHub ?\n\nVos fichiers restent sur votre ordinateur et sur GitHub, mais vous ne pourrez plus envoyer ni récupérer tant qu'il n'est pas relié de nouveau.⇒¿Desvincular este proyecto de GitHub?\n\nSus archivos se quedan en su ordenador y en GitHub, pero no podrá enviar ni recibir hasta que se vuelva a vincular.
Ce projet n'est plus relié à GitHub.⇒Este proyecto ya no está vinculado a GitHub.
Remplacer le lien actuel ?\n\nAncien : ⇒¿Reemplazar el vínculo actual?\n\nAnterior: 
\nNouveau : ⇒\nNuevo: 
\n\nVos prochains envois iront vers le nouveau dépôt.⇒\n\nSus próximos envíos irán al nuevo repositorio.
Le lien fonctionne : vous pouvez récupérer et envoyer.⇒El vínculo funciona: puede recibir y enviar.
Le lien fonctionne, mais votre compte peut seulement lire ce dépôt, pas y envoyer de fichiers.⇒El vínculo funciona, pero su cuenta solo puede leer este repositorio, no enviarle archivos.
Le lien fonctionne en lecture. Connectez-vous pour vérifier le droit d'envoyer.⇒El vínculo funciona en lectura. Inicie sesión para comprobar el permiso de envío.
N'écrivez pas de mot de passe ni de clé dans l'adresse. Utilisez « Se connecter à GitHub ».⇒No escriba ninguna contraseña ni clave en la dirección. Use «Iniciar sesión en GitHub».
La connexion vient du programme « GitHub CLI ». Pour vous déconnecter, tapez « gh auth logout » dans un terminal.⇒La sesión viene del programa «GitHub CLI». Para cerrarla, escriba «gh auth logout» en un terminal.
Écrivez le nom ou l'adresse du dépôt.⇒Escriba el nombre o la dirección del repositorio.
Type⇒Tipo
Image ⇒Imagen 
Application⇒Aplicación
Public⇒Público
Enregistrer sur mon ordinateur⇒Guardar en mi ordenador
Cochez d'abord, dans « Fichiers du projet », les fichiers ou dossiers à enregistrer.⇒Marque primero, en «Archivos del proyecto», los archivos o carpetas que quiere guardar.
1 fichier enregistré dans :\n⇒1 archivo guardado en:\n
 fichiers enregistrés dans :\n⇒ archivos guardados en:\n
\nAbsents de votre ordinateur, non enregistrés : ⇒\nNo están en su ordenador, no guardados: 
Choisissez un dossier en dehors du projet.⇒Elija una carpeta fuera del proyecto.
Ces fichiers ne sont pas sur votre ordinateur. Récupérez-les d'abord avec « Récupérer des fichiers disparus ».⇒Estos archivos no están en su ordenador. Recupérelos primero con «Recuperar archivos desaparecidos».
Mettre à jour⇒Poner al día
Une version plus récente existe là d'où vous l'avez ajouté. Cliquez sur « Mettre à jour ».⇒Existe una versión más reciente en el lugar de donde lo añadió. Haga clic en «Poner al día».
Ces fichiers ont aussi été modifiés dans le projet, sans être enregistrés :\n⇒Estos archivos también se modificaron en el proyecto, sin guardar:\n
\n\nLes remplacer par la nouvelle version ?⇒\n\n¿Reemplazarlos por la nueva versión?
1 fichier mis à jour depuis son emplacement d'origine. Enregistrez-le dans l'onglet « Changements ».⇒1 archivo puesto al día desde su ubicación original. Guárdelo en la pestaña «Cambios».
 fichiers mis à jour depuis leur emplacement d'origine. Enregistrez-les dans l'onglet « Changements ».⇒ archivos puestos al día desde su ubicación original. Guárdelos en la pestaña «Cambios».
Aucune mise à jour pour ce choix.⇒No hay novedades para esta selección.
Origine⇒Origen
\nVient de : ⇒\nViene de: 
Nouvelle version⇒Nueva versión
Revenir à cette version⇒Volver a esta versión
Remettre tout le projet comme il était le ⇒¿Volver a poner todo el proyecto como estaba el 
 ?\n\n« ⇒?\n\n«
 »\n\nLes fichiers ajoutés depuis iront dans la corbeille de l'application. Rien n'est perdu : l'historique garde tout.\nEnsuite, enregistrez et envoyez pour garder ce retour en arrière.⇒»\n\nLos archivos añadidos desde entonces irán a la papelera de la aplicación. No se pierde nada: el historial lo guarda todo.\nLuego guarde y envíe para conservar esta vuelta atrás.
Le projet est revenu à cette version. Vérifiez les changements, puis enregistrez-les pour garder ce retour en arrière.⇒El proyecto ha vuelto a esta versión. Revise los cambios y luego guárdelos para conservar esta vuelta atrás.
Enregistrez ou retirez d'abord vos changements en cours (y compris ceux retirés de la liste) : ils seraient remplacés.⇒Guarde o quite primero sus cambios en curso (incluidos los quitados de la lista): se reemplazarían.
Le projet est déjà à cette version.⇒El proyecto ya está en esta versión.
Enregistrement inconnu.⇒Guardado desconocido.
La fenêtre de choix ne s'ouvre pas. Collez ici le chemin du dossier où enregistrer :⇒La ventana de selección no se abre. Pegue aquí la ruta de la carpeta donde guardar:
\nCopie : ⇒\nCopia: 
\nSur l'ordinateur : ⇒\nEn este ordenador: 
Vient de : ⇒Viene de: 
Copie : ⇒Copia: 
Sur l'ordinateur : ⇒En este ordenador: 
Branches⇒Ramas
Gérer les branches…⇒Gestionar ramas…
Branche actuelle : ⇒Rama actual: 
actuelle⇒actual
Déjà fusionnée⇒Ya fusionada
 à recevoir⇒ por recibir
Pas encore sur GitHub⇒Aún no está en GitHub
Aller sur cette branche⇒Ir a esta rama
Fusionner ici⇒Fusionar aquí
Seulement sur GitHub⇒Solo en GitHub
Récupérer cette branche⇒Traer esta rama
Supprimer sur GitHub⇒Eliminar en GitHub
Supprimer cette branche sur GitHub ?\n\n⇒¿Eliminar esta rama en GitHub?\n\n
\n\nPersonne ne pourra plus la récupérer.⇒\n\nNadie podrá recuperarla.
La branche est supprimée.⇒La rama está eliminada.
Fusionner cette branche dans la branche actuelle ?\n\n⇒¿Fusionar esta rama en la rama actual?\n\n
\n\nSes enregistrements seront ajoutés à la branche actuelle. Ensuite, cliquez sur « Envoyer » pour les mettre sur GitHub.⇒\n\nSus guardados se añadirán a la rama actual. Luego haga clic en «Enviar» para subirlos a GitHub.
La branche actuelle contient déjà tout cela : rien à fusionner.⇒La rama actual ya lo contiene todo: no hay nada que fusionar.
Des fichiers sont en conflit. Corrigez les fichiers marqués « Conflit » dans « Changements », puis enregistrez. Pour tout annuler : « Annuler la fusion en cours ».⇒Hay archivos en conflicto. Corrija los archivos marcados «Conflicto» en «Cambios» y luego guarde. Para deshacerlo todo: «Cancelar la fusión en curso».
La fusion est faite. Cliquez sur « Envoyer » pour la mettre sur GitHub.⇒La fusión está hecha. Haga clic en «Enviar» para subirla a GitHub.
Nouveau nom de la branche :⇒Nuevo nombre de la rama:
La branche est renommée. Le prochain envoi la mettra sur GitHub sous ce nom.⇒La rama está renombrada. El próximo envío la subirá a GitHub con este nombre.
Supprimer cette branche de l'ordinateur ?\n\n⇒¿Eliminar esta rama del ordenador?\n\n
Supprimer aussi cette branche sur GitHub ?\n\n⇒¿Eliminar también esta rama en GitHub?\n\n
Cette branche a des enregistrements qui ne sont dans aucune autre branche. Ils seront perdus.\n\nLa supprimer quand même ?⇒Esta rama tiene guardados que no están en ninguna otra rama. Se perderán.\n\n¿Eliminarla de todos modos?
Ce nom ne convient pas. Utilisez des lettres, des chiffres et des tirets, sans espace.⇒Este nombre no sirve. Use letras, números y guiones, sin espacios.
Enregistrez ou retirez d'abord vos changements en cours : la fusion pourrait les mélanger.⇒Guarde o quite primero sus cambios en curso: la fusión podría mezclarlos.
Cette branche n'existe pas.⇒Esta rama no existe.
On ne peut pas fusionner une branche dans elle-même.⇒No se puede fusionar una rama consigo misma.
Une branche porte déjà ce nom.⇒Ya hay una rama con este nombre.
Allez d'abord sur une autre branche : on ne peut pas supprimer la branche où l'on se trouve.⇒Vaya primero a otra rama: no se puede eliminar la rama en la que está.
Glisser pour changer la largeur. Double-clic : largeur d'origine.⇒Arrastre para cambiar el ancho. Doble clic: ancho original.
Répertoire de sauvegarde⇒Carpeta de copia de seguridad
Dossier où « Enregistrer sur mon ordinateur » s'ouvre⇒Carpeta donde se abre «Guardar en mi ordenador»
Valeur non valide.⇒Valor no válido.
 Les derniers changements de GitHub ont été pris aussi.⇒ También se incluyeron los últimos cambios de GitHub.
 GitHub n'a pas pu être joint : seule la version de l'ordinateur a été fusionnée.⇒ No se pudo contactar con GitHub: solo se fusionó la versión del ordenador.
 (Vérifié aussi sur GitHub.)⇒ (Comprobado también en GitHub.)
Envoyer sur GitHub⇒Enviar a GitHub
Cochez les enregistrements à envoyer sur la branche « ⇒Marque los guardados que se enviarán a la rama «
 ». Les plus anciens partent d'abord : cocher un enregistrement coche aussi ceux d'avant.⇒». Los más antiguos van primero: marcar un guardado marca también los anteriores.
(sans message)⇒(sin mensaje)
… et 1 autre fichier⇒… y 1 archivo más
… et ⇒… y 
 autres fichiers⇒ archivos más
1 enregistrement sera envoyé.⇒Se enviará 1 guardado.
 enregistrements seront envoyés.⇒ guardados se enviarán.
 seront envoyés ; les autres restent sur votre ordinateur.⇒ se enviarán; los demás se quedan en su ordenador.
Cochez au moins un enregistrement.⇒Marque al menos un guardado.
Rien à envoyer : tout est déjà sur GitHub.⇒Nada que enviar: todo está ya en GitHub.
Les enregistrements choisis sont envoyés. Les autres restent sur votre ordinateur.⇒Los guardados elegidos se han enviado. Los demás se quedan en su ordenador.
Enregistrement⇒Guardado
Correction⇒Corrección
Premier enregistrement⇒Primer guardado
Fusion⇒Fusión
Changement de branche⇒Cambio de rama
Retour en arrière⇒Vuelta atrás
Récupération⇒Recuperación
Changement pris d'une autre branche⇒Cambio tomado de otra rama
Réorganisation⇒Reorganización
Autre action⇒Otra acción
Avant une correction⇒Antes de una corrección
Avant une réorganisation⇒Antes de una reorganización
Changements mis de côté⇒Cambios apartados
Étiquette supprimée⇒Etiqueta eliminada
Corriger le dernier enregistrement⇒Corregir el último guardado
Changez le message du dernier enregistrement ou ajoutez-y un fichier oublié, tant qu'il n'est pas encore envoyé sur GitHub.⇒Cambie el mensaje del último guardado o añádale un archivo olvidado, mientras no se haya enviado a GitHub.
Cet enregistrement est déjà sur GitHub : il ne peut plus être corrigé. Faites plutôt un nouvel enregistrement.⇒Este guardado ya está en GitHub: ya no se puede corregir. Haga mejor un nuevo guardado.
Nouveau message⇒Nuevo mensaje
Corriger⇒Corregir
Le dernier enregistrement est corrigé. L'ancienne version est gardée dans « Retrouver un travail perdu ».⇒El último guardado está corregido. La versión anterior se guarda en «Recuperar un trabajo perdido».
Mettre de côté⇒Apartar
Rangez vos changements en cours pour retrouver un dossier propre, puis remettez-les plus tard.⇒Guarde sus cambios en curso para recuperar una carpeta limpia, y vuelva a ponerlos más tarde.
Nom (facultatif), ex. : essai du menu⇒Nombre (opcional), p. ej.: prueba del menú
Nom de la mise de côté⇒Nombre de lo apartado
Mettre de côté mes changements⇒Apartar mis cambios
Vos changements sont mis de côté. Le dossier est revenu au dernier enregistrement.⇒Sus cambios están apartados. La carpeta ha vuelto al último guardado.
Les changements sont remis dans votre dossier.⇒Los cambios han vuelto a su carpeta.
Les changements sont remis, mais certains fichiers sont en conflit. Corrigez les fichiers marqués « Conflit » dans « Changements ». La mise de côté est gardée.⇒Los cambios han vuelto, pero algunos archivos están en conflicto. Corrija los archivos marcados «Conflicto» en «Cambios». Lo apartado se conserva.
Jeter⇒Descartar
Jeter « ⇒¿Descartar «
 » ?\n\nSloop en garde une copie dans « Retrouver un travail perdu ».⇒»?\n\nSloop guarda una copia en «Recuperar un trabajo perdido».
La mise de côté est jetée. Une copie reste dans « Retrouver un travail perdu ».⇒Se ha descartado. Queda una copia en «Recuperar un trabajo perdido».
Rien n'est mis de côté.⇒No hay nada apartado.
Mis de côté⇒Apartado
Comparer deux versions d'un fichier⇒Comparar dos versiones de un archivo
Voyez ligne par ligne ce qui a changé entre deux versions, ou qui a écrit chaque ligne.⇒Vea línea por línea qué cambió entre dos versiones, o quién escribió cada línea.
Ancienne version⇒Versión anterior
Sur le disque, maintenant⇒En el disco, ahora
Comparer⇒Comparar
Comparer : ⇒Comparar: 
Qui a écrit chaque ligne⇒Quién escribió cada línea
Qui a écrit chaque ligne : ⇒Quién escribió cada línea: 
Étiquettes⇒Etiquetas
Marquez une version importante, par exemple « v1.0 ». Sur GitHub, une étiquette sert de base à une « Release » (une version à télécharger).⇒Marque una versión importante, por ejemplo «v1.0». En GitHub, una etiqueta sirve de base para una «Release» (una versión para descargar).
Nouvelle étiquette⇒Nueva etiqueta
Version à étiqueter⇒Versión que etiquetar
Créer l'étiquette⇒Crear la etiqueta
Nom de l'étiquette⇒Nombre de la etiqueta
Description (facultatif)⇒Descripción (opcional)
ex. : v1.0⇒p. ej.: v1.0
ex. : Première version publique⇒p. ej.: Primera versión pública
L'étiquette « ⇒La etiqueta «
 » est créée. Envoyez-la sur GitHub avec le bouton « Envoyer » de l'étiquette.⇒» está creada. Envíela a GitHub con el botón «Enviar» de la etiqueta.
 · Sur GitHub⇒ · En GitHub
 · Pas encore sur GitHub⇒ · Aún no en GitHub
 » est sur GitHub.⇒» está en GitHub.
Supprimer l'étiquette « ⇒¿Eliminar la etiqueta «
 » ici et sur GitHub ?\n\nLes fichiers ne changent pas.⇒» aquí y en GitHub?\n\nLos archivos no cambian.
 » ?\n\nLes fichiers ne changent pas.⇒»?\n\nLos archivos no cambian.
 » est supprimée. Les fichiers ne changent pas.⇒» está eliminada. Los archivos no cambian.
Aucune étiquette pour l'instant.⇒Aún no hay etiquetas.
Retrouver un travail perdu⇒Recuperar un trabajo perdido
Sloop garde une copie avant chaque correction, réorganisation ou suppression. Git garde aussi la trace de vos dernières actions.⇒Sloop guarda una copia antes de cada corrección, reorganización o eliminación. Git también guarda la huella de sus últimas acciones.
Récupérer dans une nouvelle branche⇒Recuperar en una rama nueva
Nom de la nouvelle branche⇒Nombre de la nueva rama
ex. : recuperation⇒p. ej.: recuperacion
Les fichiers récupérés seront dans cette nouvelle branche. Votre branche actuelle ne change pas.⇒Los archivos recuperados estarán en esta rama nueva. Su rama actual no cambia.
Sauvegarde⇒Copia de seguridad
Remettre ces changements⇒Volver a poner estos cambios
Les changements sont remis, mais certains fichiers sont en conflit. Corrigez les fichiers marqués « Conflit » dans « Changements ».⇒Los cambios han vuelto, pero algunos archivos están en conflicto. Corrija los archivos marcados «Conflicto» en «Cambios».
C'est récupéré dans la branche « ⇒Se ha recuperado en la rama «
 ». Choisissez-la dans la liste des branches pour la voir.⇒». Elíjala en la lista de ramas para verla.
Aucune sauvegarde pour l'instant.⇒Aún no hay copias de seguridad.
 · N'est plus dans aucune branche⇒ · Ya no está en ninguna rama
Rien pour l'instant.⇒Nada por ahora.
Sauvegardes faites par Sloop⇒Copias de seguridad hechas por Sloop
Dernières actions (journal de Git)⇒Últimas acciones (registro de Git)
Gros fichiers (Git LFS)⇒Archivos grandes (Git LFS)
GitHub refuse les fichiers de plus de 100 Mo. Git LFS les garde à part : choisissez les types de fichiers à lui confier, par exemple « *.mp4 ».⇒GitHub rechaza los archivos de más de 100 MB. Git LFS los guarda aparte: elija los tipos de archivo que confiarle, por ejemplo «*.mp4».
Git LFS n'est pas installé sur cet ordinateur. Il est inclus dans Git pour Windows ; sinon, téléchargez-le, installez-le puis rouvrez Sloop.⇒Git LFS no está instalado en este ordenador. Viene con Git para Windows; si no, descárguelo, instálelo y vuelva a abrir Sloop.
Télécharger Git LFS⇒Descargar Git LFS
Type de fichier, ex. : *.mp4⇒Tipo de archivo, p. ej.: *.mp4
Type de fichier pour Git LFS⇒Tipo de archivo para Git LFS
 » ira dans Git LFS. Enregistrez le fichier « .gitattributes » dans « Changements ».⇒» irá a Git LFS. Guarde el archivo «.gitattributes» en «Cambios».
Dans Git LFS⇒En Git LFS
 » ne va plus dans Git LFS. Enregistrez le fichier « .gitattributes » dans « Changements ».⇒» ya no va a Git LFS. Guarde el archivo «.gitattributes» en «Cambios».
Aucun type de fichier dans Git LFS.⇒Ningún tipo de archivo en Git LFS.
Types de fichiers confiés à Git LFS⇒Tipos de archivo confiados a Git LFS
 · Dans Git LFS⇒ · En Git LFS
Mettre les « *⇒Poner los «*
 » dans Git LFS⇒» en Git LFS
Gros fichiers du projet⇒Archivos grandes del proyecto
Prendre un changement d'une autre branche⇒Tomar un cambio de otra rama
Copiez un seul enregistrement d'une autre branche dans la branche « ⇒Copie un solo guardado de otra rama en la rama «
 », sans tout fusionner.⇒», sin fusionarlo todo.
Il n'y a pas d'autre branche.⇒No hay otra rama.
Choisir une branche…⇒Elegir una rama…
Prendre⇒Tomar
Prendre « ⇒¿Tomar «
 » dans la branche « ⇒» en la rama «
Le changement est pris. Il est enregistré dans « ⇒El cambio está tomado. Está guardado en «
 » ; envoyez-le quand vous voulez.⇒»; envíelo cuando quiera.
Cette branche n'a aucun changement que vous n'avez pas déjà.⇒Esta rama no tiene ningún cambio que usted no tenga ya.
Réorganiser les enregistrements pas encore envoyés⇒Reorganizar los guardados aún no enviados
Changez leurs messages ou regroupez plusieurs enregistrements en un seul. Vos fichiers ne changent pas.⇒Cambie sus mensajes o agrupe varios guardados en uno solo. Sus archivos no cambian.
1 enregistrement pas encore envoyé.⇒1 guardado aún no enviado.
 enregistrements pas encore envoyés.⇒ guardados aún no enviados.
Tout est déjà sur GitHub : il n'y a rien à réorganiser.⇒Todo está ya en GitHub: no hay nada que reorganizar.
Réorganiser⇒Reorganizar
Trouver quand un problème est apparu⇒Encontrar cuándo apareció un problema
Choisissez une version où tout marchait. Sloop remet d'anciennes versions une à une : vous testez et répondez, jusqu'à trouver l'enregistrement qui a causé le problème.⇒Elija una versión en la que todo funcionaba. Sloop vuelve a poner versiones anteriores una a una: usted prueba y responde, hasta encontrar el guardado que causó el problema.
Recherche en cours. Répondez dans la bande bleue en haut.⇒Búsqueda en curso. Responda en la banda azul de arriba.
Il faut au moins deux enregistrements.⇒Se necesitan al menos dos guardados.
Une version où tout marchait⇒Una versión en la que todo funcionaba
Commencer la recherche⇒Empezar la búsqueda
Commencer la recherche ?\n\nSloop va remettre d'anciennes versions des fichiers dans votre dossier. Testez votre projet à chaque étape. À la fin, tout revient comme maintenant.⇒¿Empezar la búsqueda?\n\nSloop pondrá versiones anteriores de los archivos en su carpeta. Pruebe su proyecto en cada paso. Al final, todo vuelve a estar como ahora.
Sous-projets⇒Subproyectos
Mettez un autre projet GitHub dans un dossier de celui-ci. Il garde son propre historique.⇒Ponga otro proyecto de GitHub en una carpeta de este. Conserva su propio historial.
Pas encore téléchargé⇒Aún no descargado
Version différente de celle enregistrée⇒Versión distinta de la guardada
En conflit⇒En conflicto
Retirer le sous-projet « ⇒¿Quitar el subproyecto «
 » ?\n\nSon dossier disparaît de ce projet, mais il reste sur GitHub et peut être remis. Enregistrez ensuite le changement.⇒»?\n\nSu carpeta desaparece de este proyecto, pero sigue en GitHub y se puede volver a poner. Después guarde el cambio.
Le sous-projet est retiré. Enregistrez le changement dans « Changements ».⇒El subproyecto está quitado. Guarde el cambio en «Cambios».
Aucun sous-projet.⇒Ningún subproyecto.
Ajouter un sous-projet⇒Añadir un subproyecto
Adresse du projet GitHub⇒Dirección del proyecto de GitHub
Dossier dans ce projet⇒Carpeta en este proyecto
ex. : modules/menu⇒p. ej.: modules/menu
Le sous-projet est ajouté. Enregistrez-le dans « Changements ».⇒El subproyecto está añadido. Guárdelo en «Cambios».
Le projet sera téléchargé dans ce dossier. Il faut ensuite l'enregistrer.⇒El proyecto se descargará en esta carpeta. Después hay que guardarlo.
Mettre à jour les sous-projets⇒Actualizar los subproyectos
Les sous-projets sont à jour.⇒Los subproyectos están al día.
Dossiers de travail⇒Carpetas de trabajo
Ouvrez une autre branche dans un autre dossier, pour travailler sur deux branches en même temps.⇒Abra otra rama en otra carpeta, para trabajar en dos ramas a la vez.
Branche « ⇒Rama «
 · Dossier principal⇒ · Carpeta principal
 · Ouvert dans Sloop⇒ · Abierta en Sloop
 · Dossier introuvable⇒ · Carpeta no encontrada
Ouvrir dans Sloop⇒Abrir en Sloop
Retirer le dossier de travail « ⇒¿Quitar la carpeta de trabajo «
 » ?\n\nSes fichiers iront dans la corbeille de l'application. La branche et son historique restent.⇒»?\n\nSus archivos irán a la papelera de la aplicación. La rama y su historial se quedan.
Le dossier de travail est retiré. Ses fichiers sont dans la corbeille de l'application.⇒La carpeta de trabajo está quitada. Sus archivos están en la papelera de la aplicación.
Nouveau dossier de travail⇒Nueva carpeta de trabajo
Branche (nouvelle ou existante)⇒Rama (nueva o existente)
ex. : essai-menu⇒p. ej.: prueba-menu
Nouveau dossier⇒Carpeta nueva
ex. : C:\\Projets\\mon-site-essai⇒p. ej.: C:\\Proyectos\\mi-sitio-prueba
Le dossier de travail est créé : ⇒La carpeta de trabajo está creada: 
\nIl est dans la liste des dépôts. Cliquez sur « Ouvrir dans Sloop » pour y travailler.⇒\nEstá en la lista de repositorios. Pulse «Abrir en Sloop» para trabajar en ella.
Le dossier doit être nouveau ou vide. La branche y sera ouverte.⇒La carpeta debe ser nueva o estar vacía. La rama se abrirá en ella.
Pas encore enregistré⇒Aún no guardado
Ce fichier est vide.⇒Este archivo está vacío.
Message⇒Mensaje
Regrouper avec celui du dessus⇒Agrupar con el de arriba
Les enregistrements sont réorganisés. L'ancienne version est gardée dans « Retrouver un travail perdu ».⇒Los guardados están reorganizados. La versión anterior se guarda en «Recuperar un trabajo perdido».
Recherche en cours. Version remise dans votre dossier : « ⇒Búsqueda en curso. Versión puesta en su carpeta: «
). Testez votre projet, puis répondez.⇒). Pruebe su proyecto y luego responda.
 Encore environ ⇒ Faltan unos 
 étapes.⇒ pasos.
 étape.⇒ paso.
Le problème est apparu avec cet enregistrement :\n« ⇒El problema apareció con este guardado:\n«
\nFichiers changés : ⇒\nArchivos cambiados: 
\nVotre dossier est revenu comme avant la recherche.⇒\nSu carpeta ha vuelto a estar como antes de la búsqueda.
Impossible de trouver l'enregistrement exact : trop de versions n'ont pas pu être testées. Votre dossier est revenu comme avant la recherche.⇒No se pudo encontrar el guardado exacto: demasiadas versiones no se pudieron probar. Su carpeta ha vuelto a estar como antes de la búsqueda.
La recherche est arrêtée. Votre dossier est revenu comme avant.⇒La búsqueda está detenida. Su carpeta ha vuelto a estar como antes.
Une recherche de problème est en cours. Terminez-la ou arrêtez-la d'abord (onglet « Outils »).⇒Hay una búsqueda de problema en curso. Termínela o deténgala primero (pestaña «Herramientas»).
Il n'y a encore aucun enregistrement à corriger.⇒Aún no hay ningún guardado que corregir.
Ce dernier enregistrement est déjà sur GitHub. Le corriger créerait deux versions différentes : faites plutôt un nouvel enregistrement.⇒Este último guardado ya está en GitHub. Corregirlo crearía dos versiones distintas: haga mejor un nuevo guardado.
Écrivez un nouveau message ou cochez des fichiers à ajouter.⇒Escriba un mensaje nuevo o marque archivos que añadir.
Cette mise de côté n'existe plus.⇒Esto ya no existe.
Faites d'abord un premier enregistrement.⇒Haga primero un primer guardado.
Il n'y a aucun changement à mettre de côté.⇒No hay ningún cambio que apartar.
Fichier inconnu.⇒Archivo desconocido.
Choisissez au moins une version enregistrée.⇒Elija al menos una versión guardada.
Impossible de savoir qui a écrit ce fichier : il n'existe pas dans cette version, ou ce n'est pas un fichier texte.⇒No se puede saber quién escribió este archivo: no existe en esta versión, o no es un archivo de texto.
Ce nom d'étiquette n'est pas valide. Utilisez par exemple « v1.0 » (sans espace).⇒Este nombre de etiqueta no es válido. Use por ejemplo «v1.0» (sin espacios).
Une étiquette porte déjà ce nom.⇒Ya hay una etiqueta con este nombre.
Choisissez au moins une étiquette.⇒Elija al menos una etiqueta.
Cette étiquette n'existe plus.⇒Esta etiqueta ya no existe.
Cette sauvegarde n'existe plus.⇒Esta copia de seguridad ya no existe.
Ce modèle n'est pas valide. Utilisez par exemple « *.mp4 » ou « videos/** ».⇒Este modelo no es válido. Use por ejemplo «*.mp4» o «videos/**».
Git LFS n'est pas installé sur cet ordinateur.⇒Git LFS no está instalado en este ordenador.
Cette branche n'existe plus.⇒Esta rama ya no existe.
C'est une fusion : utilisez plutôt « Fusionner ici » dans « Branches ».⇒Es una fusión: use mejor «Fusionar aquí» en «Ramas».
Ce changement entre en conflit avec vos fichiers. Rien n'a été modifié.⇒Este cambio entra en conflicto con sus archivos. No se ha modificado nada.
La liste a changé entre-temps. Rouvrez « Réorganiser » et recommencez.⇒La lista ha cambiado mientras tanto. Vuelva a abrir «Reorganizar» y empiece de nuevo.
Il n'y a aucun enregistrement à réorganiser.⇒No hay ningún guardado que reorganizar.
Ces enregistrements contiennent une fusion : ils ne peuvent pas être réorganisés.⇒Estos guardados contienen una fusión: no se pueden reorganizar.
Chaque enregistrement doit garder un message.⇒Cada guardado debe conservar un mensaje.
Une recherche est déjà en cours.⇒Ya hay una búsqueda en curso.
Enregistrez ou mettez de côté vos changements d'abord : la recherche remplace les fichiers du dossier par d'anciennes versions.⇒Guarde o aparte sus cambios primero: la búsqueda sustituye los archivos de la carpeta por versiones anteriores.
Choisissez une version plus ancienne que la version actuelle.⇒Elija una versión más antigua que la actual.
Aucune recherche en cours.⇒Ninguna búsqueda en curso.
Réponse inconnue.⇒Respuesta desconocida.
Des fichiers ont été modifiés pendant le test. Annulez ces changements avant de répondre.⇒Se modificaron archivos durante la prueba. Deshaga esos cambios antes de responder.
Ce dossier existe déjà dans le projet et n'est pas vide.⇒Esta carpeta ya existe en el proyecto y no está vacía.
Ce sous-projet n'existe plus.⇒Este subproyecto ya no existe.
Ce sous-projet a des changements qui ne sont pas enregistrés. Enregistrez-les ou annulez-les dans le sous-projet d'abord.⇒Este subproyecto tiene cambios sin guardar. Guárdelos o deshágalos primero en el subproyecto.
Choisissez un dossier complet, par exemple C:\\Projets\\mon-site-essai.⇒Elija una carpeta completa, por ejemplo C:\\Proyectos\\mi-sitio-prueba.
Ce dossier existe déjà et n'est pas vide. Choisissez un nouveau nom de dossier.⇒Esta carpeta ya existe y no está vacía. Elija un nombre de carpeta nuevo.
Cette branche est déjà ouverte dans un autre dossier de travail.⇒Esta rama ya está abierta en otra carpeta de trabajo.
Ce dossier de travail n'existe plus.⇒Esta carpeta de trabajo ya no existe.
Ouvrez d'abord un autre dossier dans Sloop : celui-ci est ouvert.⇒Abra primero otra carpeta en Sloop: esta está abierta.
Ce dossier de travail a des changements qui ne sont pas enregistrés. Enregistrez-les d'abord.⇒Esta carpeta de trabajo tiene cambios sin guardar. Guárdelos primero.
Impossible de déplacer ce dossier. Il est peut-être ouvert dans un autre programme.\n%s⇒No se puede mover esta carpeta. Quizá esté abierta en otro programa.\n%s
Mis de côté par Sloop⇒Apartado por Sloop
(Aucune différence entre ces deux versions.)⇒(Ninguna diferencia entre estas dos versiones.)
(Fichier binaire : les deux versions sont différentes, mais leur contenu ne peut pas être montré.)⇒(Archivo binario: las dos versiones son distintas, pero su contenido no se puede mostrar.)
Outils⇒Herramientas
Ça marche⇒Funciona
Ça ne marche pas⇒No funciona
Je ne peux pas tester⇒No puedo probar
Arrêter la recherche⇒Detener la búsqueda
Réorganiser les enregistrements⇒Reorganizar los guardados
Du plus ancien au plus récent. Changez les messages, ou cochez « Regrouper avec celui du dessus » pour fondre un enregistrement dans le précédent.⇒Del más antiguo al más reciente. Cambie los mensajes, o marque «Agrupar con el de arriba» para fundir un guardado con el anterior.
Appliquer⇒Aplicar
Récupérer cette version⇒Recuperar esta versión
Remettre ces changements dans votre dossier.⇒Volver a poner estos cambios en su carpeta.
Jeter ces changements. Sloop en garde une copie.⇒Descartar estos cambios. Sloop guarda una copia.
Mettre cette étiquette sur GitHub.⇒Poner esta etiqueta en GitHub.
Supprimer cette étiquette. Les fichiers ne changent pas.⇒Eliminar esta etiqueta. Los archivos no cambian.
Ce type de fichier n'ira plus dans Git LFS.⇒Este tipo de archivo ya no irá a Git LFS.
Confier ce type de fichier à Git LFS.⇒Confiar este tipo de archivo a Git LFS.
Copier cet enregistrement dans la branche actuelle.⇒Copiar este guardado en la rama actual.
Retirer ce sous-projet. Il reste sur GitHub.⇒Quitar este subproyecto. Sigue en GitHub.
Ouvrir ce dossier dans Sloop.⇒Abrir esta carpeta en Sloop.
Retirer ce dossier de travail. Ses fichiers vont dans la corbeille de l'application.⇒Quitar esta carpeta de trabajo. Sus archivos van a la papelera de la aplicación.
 » (⇒» (
Tout cocher⇒Marcar todo
Tout décocher⇒Desmarcar todo
Fichiers à ajouter (facultatif)⇒Archivos que añadir (opcional)
Fichiers à mettre de côté⇒Archivos que apartar
Aucun changement en cours : il n'y a rien à mettre de côté pour l'instant. Modifiez ou ajoutez un fichier, il apparaîtra ici.⇒Ningún cambio en curso: por ahora no hay nada que apartar. Modifique o añada un archivo y aparecerá aquí.
Mettre de côté 1 fichier⇒Apartar 1 archivo
Mettre de côté ⇒Apartar 
Clé privée⇒Clave privada
Jeton GitHub⇒Token de GitHub
Clé Amazon (AWS)⇒Clave de Amazon (AWS)
Clé ou secret Google⇒Clave o secreto de Google
Clé secrète d'API⇒Clave secreta de API
Jeton Slack⇒Token de Slack
Mot de passe ou clé écrit dans le fichier⇒Contraseña o clave escrita en el archivo
Fichier qui contient souvent des mots de passe⇒Archivo que suele contener contraseñas
Attention : ce qui va partir semble contenir des mots de passe ou des clés.⇒Atención: lo que va a salir parece contener contraseñas o claves.
Attention : un fichier est trop gros pour GitHub.⇒Atención: un archivo es demasiado grande para GitHub.
Sur GitHub, n'importe qui pourrait les lire et s'en servir. Retirez le fichier des envois, ou vérifiez qu'il ne s'agit que d'un exemple.⇒En GitHub, cualquiera podría leerlas y usarlas. Quite el archivo de los envíos, o compruebe que solo es un ejemplo.
Retirer ce fichier des envois⇒Quitar este archivo de los envíos
 » de tous les enregistrements pas encore envoyés ?\n\nLe fichier reste sur votre ordinateur, mais Sloop ne l'enverra plus (il est ajouté au fichier « .gitignore »). Une copie de l'ancienne version est gardée.⇒» de todos los guardados aún no enviados?\n\nEl archivo se queda en su ordenador, pero Sloop ya no lo enviará (se añade al archivo «.gitignore»). Se guarda una copia de la versión anterior.
 » est retiré des envois. Il reste sur votre ordinateur.⇒» se ha quitado de los envíos. Se queda en su ordenador.
 » est retiré des envois. Il n'y a plus rien à envoyer.⇒» se ha quitado de los envíos. Ya no queda nada que enviar.
 Mo · ⇒ MB · 
GitHub refuse les fichiers de plus de 100 Mo. Confiez ce type de fichier à Git LFS (onglet « Outils »).⇒GitHub rechaza los archivos de más de 100 MB. Confíe este tipo de archivo a Git LFS (pestaña «Herramientas»).
J'ai vérifié : envoyer quand même⇒Lo he comprobado: enviar de todos modos
Ajoute ⇒Añade 
Modifie ⇒Modifica 
Supprime ⇒Elimina 
Renomme ⇒Renombra 
Règle le conflit dans ⇒Resuelve el conflicto en 
et⇒y
autres fichiers⇒archivos más
Annuler ce changement⇒Deshacer este cambio
Annuler « ⇒¿Deshacer «
 » ?\n\nSloop crée un nouvel enregistrement qui défait ce changement. L'historique reste intact : vous pourrez l'annuler à son tour.⇒»?\n\nSloop crea un nuevo guardado que deshace este cambio. El historial queda intacto: podrá deshacerlo a su vez.
Le changement est annulé par un nouvel enregistrement. Envoyez-le quand vous voulez.⇒El cambio se ha deshecho con un nuevo guardado. Envíelo cuando quiera.
Régler le conflit : ⇒Resolver el conflicto: 
(Ce côté a supprimé le fichier.)⇒(Este lado eliminó el archivo.)
(Fichier binaire : le contenu ne peut pas être montré.)⇒(Archivo binario: el contenido no se puede mostrar.)
Votre version⇒Su versión
Version reçue⇒Versión recibida
Votre version est gardée.⇒Se conserva su versión.
La version reçue est gardée.⇒Se conserva la versión recibida.
Les deux versions sont gardées, l'une après l'autre. Relisez le fichier si besoin.⇒Se conservan las dos versiones, una tras otra. Relea el archivo si hace falta.
Le conflit est réglé.⇒El conflicto está resuelto.
Quand tous les conflits sont réglés, enregistrez pour terminer la fusion.⇒Cuando todos los conflictos estén resueltos, guarde para terminar la fusión.
Monter cet enregistrement⇒Subir este guardado
Descendre cet enregistrement⇒Bajar este guardado
Retirer cet enregistrement⇒Quitar este guardado
Annuler cet enregistrement⇒Deshacer este guardado
Annuler le dernier enregistrement « ⇒¿Deshacer el último guardado «
 » ?\n\nSes changements reviennent dans « Changements » : rien n'est perdu sur votre ordinateur.⇒»?\n\nSus cambios vuelven a «Cambios»: no se pierde nada en su ordenador.
Le dernier enregistrement est annulé. Ses changements sont de retour dans « Changements ».⇒El último guardado está deshecho. Sus cambios han vuelto a «Cambios».
Défaire le dernier enregistrement. Les fichiers restent comme ils sont.⇒Deshacer el último guardado. Los archivos se quedan como están.
Enregistrer seulement une partie d'un fichier⇒Guardar solo una parte de un archivo
Aucun fichier modifié pour l'instant.⇒Ningún archivo modificado por ahora.
Choisir un fichier modifié…⇒Elegir un archivo modificado…
Fichier modifié⇒Archivo modificado
Partie⇒Parte
Ce fichier est le seul de tous vos enregistrements : il ne peut pas être retiré.⇒Este archivo es el único de todos sus guardados: no se puede quitar.
Cet enregistrement est déjà sur GitHub : utilisez plutôt « Annuler ce changement » dans l'Historique.⇒Este guardado ya está en GitHub: use mejor «Deshacer este cambio» en el Historial.
C'est le tout premier enregistrement : il ne peut pas être annulé.⇒Es el primer guardado: no se puede deshacer.
Une étiquette est posée sur cet enregistrement. Supprimez-la d'abord dans « Étiquettes ».⇒Hay una etiqueta en este guardado. Elimínela primero en «Etiquetas».
C'est une fusion : elle ne peut pas être annulée ici. Utilisez plutôt « Revenir à cette version ».⇒Es una fusión: no se puede deshacer aquí. Use mejor «Volver a esta versión».
Ce changement a été modifié depuis : l'annuler entre en conflit avec vos fichiers. Rien n'a été modifié.⇒Este cambio se ha modificado desde entonces: deshacerlo entra en conflicto con sus archivos. No se ha modificado nada.
Ce changement est déjà annulé : il n'y a rien à défaire.⇒Este cambio ya está deshecho: no hay nada que deshacer.
Ce fichier n'est plus en conflit.⇒Este archivo ya no está en conflicto.
Un des deux côtés a supprimé ce fichier : choisissez une des deux versions.⇒Uno de los dos lados eliminó este archivo: elija una de las dos versiones.
Le fichier contient encore des marques de conflit (<<<<<<< ou >>>>>>>). Retirez-les d'abord.⇒El archivo aún contiene marcas de conflicto (<<<<<<< o >>>>>>>). Quítelas primero.
Choisissez un fichier déjà enregistré et modifié.⇒Elija un archivo ya guardado y modificado.
Ce fichier n'a pas de changement qui puisse être coupé en parties (fichier binaire, ou aucun changement).⇒Este archivo no tiene cambios que se puedan dividir en partes (archivo binario, o sin cambios).
Écrivez en quelques mots ce que vous avez changé.⇒Escriba en pocas palabras qué cambió.
Ces parties ne peuvent pas être enregistrées seules. Enregistrez le fichier entier.⇒Estas partes no se pueden guardar solas. Guarde el archivo entero.
Enregistrez ou mettez de côté vos changements d'abord : changer l'ordre ou retirer un enregistrement modifie les fichiers.⇒Guarde o aparte sus cambios primero: cambiar el orden o quitar un guardado modifica los archivos.
Gardez au moins un enregistrement. Pour tout défaire, utilisez « Revenir à cette version ».⇒Conserve al menos un guardado. Para deshacerlo todo, use «Volver a esta versión».
Dans cet ordre, deux enregistrements changent les mêmes lignes : Git ne peut pas les rejouer. Rien n'a été modifié.⇒En este orden, dos guardados cambian las mismas líneas: Git no puede repetirlos. No se ha modificado nada.
Annule « %s »⇒Deshace «%s»
Le même endroit du fichier a été changé des deux côtés. Choisissez ce que vous gardez.⇒El mismo lugar del archivo se cambió en los dos lados. Elija qué conserva.
J'ai corrigé le fichier moi-même⇒Corregí el archivo yo mismo
Garder les deux⇒Conservar las dos
Garder la version reçue⇒Conservar la versión recibida
Garder ma version⇒Conservar mi versión
Changer l'ordre ou retirer un enregistrement change aussi les fichiers de votre dossier. Sloop garde une copie de l'ancienne version.⇒Cambiar el orden o quitar un guardado también cambia los archivos de su carpeta. Sloop guarda una copia de la versión anterior.
Chercher un message, un auteur ou un nom de fichier⇒Buscar un mensaje, un autor o un nombre de archivo
Chercher dans l'historique⇒Buscar en el historial
Ce fichier est en conflit.⇒Este archivo está en conflicto.
Régler ce conflit…⇒Resolver este conflicto…
Aucun enregistrement ne correspond à cette recherche.⇒Ningún guardado coincide con esta búsqueda.
ligne⇒línea
Choisir⇒Elegir
Aucun fichier dans ce dépôt pour l'instant.⇒Aún no hay archivos en este repositorio.
Ouvrir les fichiers du projet, comme dans l'Explorateur, et choisir celui à comparer.⇒Abrir los archivos del proyecto, como en el Explorador, y elegir el que comparar.
Aucun fichier choisi⇒Ningún archivo elegido
Choisir un fichier…⇒Elegir un archivo…
Utiliser ce message⇒Usar este mensaje
 octet⇒ byte
 octets⇒ bytes
 Ko⇒ KB
 Mo⇒ MB
dans le dossier⇒en la carpeta
 ligne⇒ línea
 lignes⇒ líneas
 ligne ajoutée⇒ línea añadida
 lignes ajoutées⇒ líneas añadidas
 ligne enlevée⇒ línea quitada
 lignes enlevées⇒ líneas quitadas
nouvelle version du fichier⇒nueva versión del archivo
 : ⇒: 
 en ⇒ a 
 ligne modifiée⇒ línea modificada
 lignes modifiées⇒ líneas modificadas
Cochez au moins une ligne.⇒Marque al menos una línea.
Ligne ajoutée⇒Línea añadida
Ligne enlevée⇒Línea quitada
Un fichier contient plusieurs changements ? Cochez les lignes à enregistrer maintenant, une par une ou par partie. Les autres restent dans « Changements ».⇒¿Un archivo tiene varios cambios? Marque las líneas que guardar ahora, una a una o por partes. Las demás se quedan en «Cambios».
Enregistrer les lignes cochées⇒Guardar las líneas marcadas
Les lignes cochées sont enregistrées et envoyées. Les autres restent dans « Changements ».⇒Las líneas marcadas se han guardado y enviado. Las demás se quedan en «Cambios».
Les lignes cochées sont enregistrées. Les autres restent dans « Changements ».⇒Las líneas marcadas se han guardado. Las demás se quedan en «Cambios».
Toutes les lignes⇒Todas las líneas
lignes cochées⇒líneas marcadas
ligne cochée⇒línea marcada
Décochez les lignes à garder pour plus tard : elles resteront dans « Changements ».⇒Desmarque las líneas que quiera dejar para más tarde: se quedarán en «Cambios».
Les lignes cochées de « %s » ne peuvent pas être enregistrées seules. Cochez toute la partie, ou enregistrez le fichier entier.⇒Las líneas marcadas de «%s» no se pueden guardar solas. Marque toda la parte o guarde el archivo entero.
 cochés⇒ marcados
 coché⇒ marcado
 fichiers cochés⇒ archivos marcados
1 fichier coché⇒1 archivo marcado
Plus⇒Más
Choisissez le dossier de votre projet avec « + Ajouter un dépôt ». Sloop le surveille pour vous.⇒Elija la carpeta de su proyecto con «+ Añadir un repositorio». Sloop la vigila por usted.
Dans « Changements », cochez les fichiers, écrivez ce que vous avez changé (ou cliquez sur « Utiliser ce message »), puis « Enregistrer sur mon ordinateur ».⇒En «Cambios», marque los archivos, escriba lo que cambió (o pulse «Usar este mensaje») y luego «Guardar en mi ordenador».
Cliquez sur « Envoyer » pour mettre vos enregistrements en sécurité sur GitHub. Vous choisissez ce qui part.⇒Pulse «Enviar» para poner sus guardados a salvo en GitHub. Usted elige lo que se envía.
Ajoutez d'abord un dépôt.⇒Añada primero un repositorio.
Envoi sur GitHub…⇒Enviando a GitHub…
Enregistrement…⇒Guardando…
Récupération de la dernière version…⇒Obteniendo la última versión…
Actualisation…⇒Actualizando…
Copie du dépôt depuis GitHub…⇒Copiando el repositorio desde GitHub…
Synchronisation avec GitHub…⇒Sincronizando con GitHub…
Vérification avant l'envoi…⇒Comprobando antes de enviar…
Envoi des étiquettes…⇒Enviando etiquetas…
Fusion des branches…⇒Fusionando ramas…
Recherche…⇒Buscando…
Enregistrement et envoi sur GitHub…⇒Guardando y enviando a GitHub…
Travail en cours…⇒Trabajando…
Ne fermez pas Sloop.⇒No cierre Sloop.
Reliez d'abord ce dépôt à GitHub avec « Lien GitHub ». Ensuite, « Envoyer » met vos enregistrements en sécurité.⇒Primero vincule este repositorio a GitHub con «Vínculo GitHub». Después, «Enviar» pone sus guardados a salvo.
fonction %s ajoutée⇒función %s añadida
fonction %s modifiée⇒función %s modificada
fonction %s enlevée⇒función %s eliminada
fonctions %s ajoutées⇒funciones %s añadidas
fonctions %s modifiées⇒funciones %s modificadas
fonctions %s enlevées⇒funciones %s eliminadas
classe %s ajoutée⇒clase %s añadida
classe %s modifiée⇒clase %s modificada
classe %s enlevée⇒clase %s eliminada
classes %s ajoutées⇒clases %s añadidas
classes %s modifiées⇒clases %s modificadas
classes %s enlevées⇒clases %s eliminadas
style %s ajouté⇒estilo %s añadido
style %s modifié⇒estilo %s modificado
style %s enlevé⇒estilo %s eliminado
styles %s ajoutés⇒estilos %s añadidos
styles %s modifiés⇒estilos %s modificados
styles %s enlevés⇒estilos %s eliminados
élément %s ajouté⇒elemento %s añadido
élément %s modifié⇒elemento %s modificado
élément %s enlevé⇒elemento %s eliminado
éléments %s ajoutés⇒elementos %s añadidos
éléments %s modifiés⇒elementos %s modificados
éléments %s enlevés⇒elementos %s eliminados
variable %s ajoutée⇒variable %s añadida
variable %s modifiée⇒variable %s modificada
variable %s enlevée⇒variable %s eliminada
variables %s ajoutées⇒variables %s añadidas
variables %s modifiées⇒variables %s modificadas
variables %s enlevées⇒variables %s eliminadas
import %s ajouté⇒importación %s añadida
import %s modifié⇒importación %s modificada
import %s enlevé⇒importación %s eliminada
imports %s ajoutés⇒importaciones %s añadidas
imports %s modifiés⇒importaciones %s modificadas
imports %s enlevés⇒importaciones %s eliminadas
réglage %s ajouté⇒ajuste %s añadido
réglage %s modifié⇒ajuste %s modificado
réglage %s enlevé⇒ajuste %s eliminado
réglages %s ajoutés⇒ajustes %s añadidos
réglages %s modifiés⇒ajustes %s modificados
réglages %s enlevés⇒ajustes %s eliminados
titre %s ajouté⇒título %s añadido
titre %s modifié⇒título %s modificado
titre %s enlevé⇒título %s eliminado
titres %s ajoutés⇒títulos %s añadidos
titres %s modifiés⇒títulos %s modificados
titres %s enlevés⇒títulos %s eliminados
classe CSS %s ajoutée⇒clase CSS %s añadida
classe CSS %s modifiée⇒clase CSS %s modificada
classe CSS %s enlevée⇒clase CSS %s eliminada
classes CSS %s ajoutées⇒clases CSS %s añadidas
classes CSS %s modifiées⇒clases CSS %s modificadas
classes CSS %s enlevées⇒clases CSS %s eliminadas
%d commentaire ajouté⇒%d comentario añadido
%d commentaire modifié⇒%d comentario modificado
%d commentaire enlevé⇒%d comentario eliminado
%d commentaires ajoutés⇒%d comentarios añadidos
%d commentaires modifiés⇒%d comentarios modificados
%d commentaires enlevés⇒%d comentarios eliminados
titre %s changé en %s⇒título %s cambiado a %s
 ; ⇒; 
Script Python⇒Script de Python
Script JavaScript⇒Script de JavaScript
Script TypeScript⇒Script de TypeScript
Fichier de réglages JSON⇒Archivo de ajustes JSON
Fichier de réglages YAML⇒Archivo de ajustes YAML
Script PHP⇒Script PHP
Script Windows⇒Script de Windows
Script PowerShell⇒Script de PowerShell
Script Shell⇒Script de shell
table %s ajoutée⇒tabla %s añadida
table %s modifiée⇒tabla %s modificada
table %s enlevée⇒tabla %s eliminada
tables %s ajoutées⇒tablas %s añadidas
tables %s modifiées⇒tablas %s modificadas
tables %s enlevées⇒tablas %s eliminadas
%d à %d⇒%d a %d
ligne %s⇒línea %s
lignes %s⇒líneas %s
Afficher les fenêtres guide⇒Mostrar las ventanas de guía
Voir tout le guide⇒Ver toda la guía
J'ai compris⇒Entendido
Guide de cette page⇒Guía de esta página
Guide de cette fenêtre⇒Guía de esta ventana
Guide : ⇒Guía: 
Ouvre la fenêtre guide qui explique les fonctions de cette page.⇒Abre la ventana de guía que explica las funciones de esta página.
Les fenêtres guide sont affichées : un bouton « ? » en haut de chaque fenêtre et « Guide de cette page », juste avant « Enregistrer sur mon ordinateur » (sur l'écran des dépôts : en bas à gauche).⇒Las ventanas de guía se muestran: un botón «?» arriba de cada ventana y «Guía de esta página», justo antes de «Guardar en mi ordenador» (en la pantalla de repositorios: abajo a la izquierda).
Fichier chargé :⇒Archivo cargado:
Chargement de « ⇒Cargando «
Fenêtres guide⇒Ventanas de guía
Affiche ou masque les fenêtres guide de chaque page et les boutons « ? ».⇒Muestra u oculta las ventanas de guía de cada página y los botones «?».
Les fenêtres guide sont masquées. Pour les revoir : le bouton « Fenêtres guide » à droite de la ligne des onglets, ou la case dans ⚙ Réglages du projet.⇒Las ventanas de guía están ocultas. Para volver a verlas: el botón «Ventanas de guía» a la derecha de la fila de pestañas, o la casilla en ⚙ Ajustes del proyecto.
Glissez ici pour déplacer la fenêtre⇒Arrastre aquí para mover la ventana
Outils utiles⇒Herramientas útiles
Outils avancés⇒Herramientas avanzadas
Étiquettes, gros fichiers, prendre d'une autre branche, réorganiser, chercher un problème, sous-projets et dossiers de travail.⇒Etiquetas, archivos grandes, tomar de otra rama, reorganizar, buscar un problema, subproyectos y carpetas de trabajo.
Les outils les plus utiles au quotidien : corriger, mettre de côté, comparer, enregistrer une partie, retrouver un travail perdu.⇒Las herramientas más útiles del día a día: corregir, apartar, comparar, guardar una parte, encontrar un trabajo perdido.
Analyse des fichiers en cours…⇒Analizando los archivos…
Message prêt⇒Mensaje listo
Ouvrir⇒Abrir
Ouvrir ce fichier dans son programme habituel (Bloc-notes, VS Code…).⇒Abrir este archivo en su programa habitual (Bloc de notas, VS Code…).
Afficher dans l'Explorateur⇒Mostrar en el Explorador
Montrer ce fichier dans l'explorateur de fichiers de l'ordinateur.⇒Mostrar este archivo en el explorador de archivos del ordenador.
Une colonne⇒Una columna
Côte à côte⇒Lado a lado
Revenir à une seule colonne, avec les cases pour choisir les lignes.⇒Volver a una sola columna, con las casillas para elegir líneas.
Voir l'ancienne version à gauche et la nouvelle à droite.⇒Ver la versión anterior a la izquierda y la nueva a la derecha.
Annuler mes changements⇒Deshacer mis cambios
Remettre ce fichier comme au dernier enregistrement. Votre version est copiée dans la corbeille de l'application.⇒Volver a poner este archivo como en el último guardado. Su versión se copia en la papelera de la aplicación.
Annuler mes changements sur ce fichier⇒Deshacer mis cambios en este archivo
Annuler mes changements sur ⇒Deshacer mis cambios en 
Retirer le nouveau fichier « ⇒¿Quitar el archivo nuevo «
 » ?\n\nIl n'a jamais été enregistré. Une copie est gardée dans la corbeille de l'application.⇒»?\n\nNunca se guardó. Se conserva una copia en la papelera de la aplicación.
Annuler vos changements dans « ⇒¿Deshacer sus cambios en «
 » ?\n\nLe fichier revient comme au dernier enregistrement. Votre version actuelle est copiée dans la corbeille de l'application.⇒»?\n\nEl archivo vuelve a estar como en el último guardado. Su versión actual se copia en la papelera de la aplicación.
Les changements de « ⇒Los cambios de «
 » sont annulés.⇒» se deshicieron.
Copie de votre version : ⇒Copia de su versión: 
 » est affiché dans l'explorateur de fichiers.⇒» se muestra en el explorador de archivos.
 » est ouvert dans son programme habituel.⇒» está abierto en su programa habitual.
Avant (dernier enregistrement)⇒Antes (último guardado)
Maintenant⇒Ahora
Aucune ligne de texte à comparer.⇒No hay líneas de texto que comparar.
Pour choisir les lignes à enregistrer, cliquez sur « Une colonne ».⇒Para elegir las líneas que guardar, pulse «Una columna».
Cliquez pour voir les changements ; double-cliquez pour ouvrir le fichier.⇒Pulse para ver los cambios; doble clic para abrir el archivo.
Ouvrir dans mon éditeur⇒Abrir en mi editor
Demande de fusion sur GitHub⇒Solicitud de fusión en GitHub
La page « Demande de fusion » de GitHub s'ouvre dans votre navigateur.⇒La página «Solicitud de fusión» de GitHub se abre en su navegador.
Choisissez au moins un fichier modifié.⇒Elija al menos un archivo modificado.
Ce fichier est en conflit : utilisez plutôt « Régler ce conflit… ».⇒Este archivo está en conflicto: use «Resolver este conflicto…».
Impossible de retirer « %s ». Il est peut-être ouvert dans un autre programme.\n%s⇒No se puede quitar «%s». Puede que esté abierto en otro programa.\n%s
Ce fichier n'est pas dans le projet.⇒Este archivo no está en el proyecto.
Impossible d'ouvrir ce fichier : ⇒No se puede abrir este archivo: 
Ignorer les espaces⇒Ignorar los espacios
Cacher les changements qui ne touchent que les espaces et les retraits, pour voir seulement ceux qui comptent.⇒Ocultar los cambios que solo tocan espacios y sangrías, para ver solo los que importan.
Tout le fichier⇒Todo el archivo
Plus de lignes autour⇒Más líneas alrededor
Montrer tout le fichier, avec les changements en couleur.⇒Mostrar todo el archivo, con los cambios en color.
Montrer plus de lignes avant et après chaque changement.⇒Mostrar más líneas antes y después de cada cambio.
Affichage normal⇒Vista normal
Revenir à l'affichage habituel : 3 lignes autour de chaque changement, espaces compris, avec les cases pour choisir les lignes.⇒Volver a la vista habitual: 3 líneas alrededor de cada cambio, espacios incluidos, con las casillas para elegir líneas.
Pour choisir les lignes à enregistrer, cliquez sur « Affichage normal ».⇒Para elegir las líneas a guardar, pulse «Vista normal».
Demandes de fusion⇒Solicitudes de fusión
Thème⇒Tema
Voir la nouvelle version⇒Ver la nueva versión
Ne plus me prévenir pour cette version⇒No avisarme más de esta versión
Déposez ici pour ajouter au projet⇒Suelte aquí para añadir al proyecto
Prévenir quand une nouvelle version de Sloop existe⇒Avisar cuando exista una nueva versión de Sloop
Vérifier maintenant⇒Comprobar ahora
Demandes de fusion sur GitHub⇒Solicitudes de fusión en GitHub
Les demandes ouvertes pour ce dépôt. Pendant que Sloop est ouvert, il regarde toutes les 5 minutes et vous prévient quand une vérification échoue ou qu'une relecture arrive.⇒Las solicitudes abiertas de este repositorio. Mientras Sloop está abierto, mira cada 5 minutos y le avisa cuando una comprobación falla o llega una revisión.
Voir toutes sur GitHub⇒Ver todas en GitHub
Thème : automatique (comme Windows)⇒Tema: automático (como Windows)
Thème : clair⇒Tema: claro
Thème : sombre⇒Tema: oscuro
Cliquez pour changer.⇒Pulse para cambiar.
Une nouvelle version de Sloop est disponible : ⇒Hay una nueva versión de Sloop disponible: 
 (vous avez ⇒ (usted tiene 
Vous avez la dernière version de Sloop (⇒Tiene la última versión de Sloop (
Impossible de savoir s'il existe une nouvelle version. Vérifiez votre connexion internet.⇒No se puede saber si existe una nueva versión. Compruebe su conexión a internet.
✓ Vérifications réussies⇒✓ Comprobaciones superadas
✗ Vérifications échouées⇒✗ Comprobaciones fallidas
Vérifications en cours…⇒Comprobaciones en curso…
Aucune vérification⇒Sin comprobaciones
✓ Approuvée⇒✓ Aprobada
Changements demandés⇒Cambios solicitados
Commentée⇒Comentada
En attente de relecture⇒Esperando revisión
Aucune demande de fusion ouverte. Pour en créer une : ouvrez « Branches », puis « Demande de fusion sur GitHub » à côté de la branche.⇒Ninguna solicitud de fusión abierta. Para crear una: abra «Ramas» y luego «Solicitud de fusión en GitHub» junto a la rama.
n° ⇒n.º 
Brouillon⇒Borrador
Ouvrir sur GitHub⇒Abrir en GitHub
Nouvelle demande de fusion : ⇒Nueva solicitud de fusión: 
Demande de fusion ⇒Solicitud de fusión 
 : les vérifications ont échoué.⇒: las comprobaciones fallaron.
 : les vérifications ont réussi.⇒: las comprobaciones se superaron.
 : elle a été approuvée.⇒: fue aprobada.
 : des changements sont demandés.⇒: se solicitan cambios.
 : un commentaire est arrivé.⇒: llegó un comentario.
Dans le dossier : ⇒En la carpeta: 
Dans le dossier principal du projet⇒En la carpeta principal del proyecto
Trop de fichiers d'un coup (plus de 5 000). Ajoutez-les en plusieurs fois.⇒Demasiados archivos a la vez (más de 5000). Añádalos en varias veces.
Impossible de lire « ⇒No se puede leer «
Ouvrez d'abord un projet, puis glissez vos fichiers dans la fenêtre.⇒Abra primero un proyecto y luego arrastre sus archivos a la ventana.
Aucun fichier à ajouter (un dossier vide ne peut pas être ajouté).⇒Ningún archivo que añadir (una carpeta vacía no se puede añadir).
Ces fichiers sont trop gros pour être glissés d'un coup (plus de 400 Mo). Utilisez « Ajouter des fichiers ou des dossiers ».⇒Estos archivos son demasiado grandes para arrastrarlos de una vez (más de 400 MB). Use «Añadir archivos o carpetas».
\n\nLes remplacer ? Sloop garde une copie des anciens dans la corbeille de l'application.\n(Annuler : seuls les nouveaux fichiers sont ajoutés.)⇒\n\n¿Reemplazarlos? Sloop guarda una copia de los antiguos en la papelera de la aplicación.\n(Cancelar: solo se añaden los archivos nuevos.)
Rien n'a été ajouté : ces fichiers sont déjà dans le projet.⇒No se añadió nada: estos archivos ya están en el proyecto.
 (dossier « ⇒ (carpeta «
1 fichier ajouté au projet⇒1 archivo añadido al proyecto
 fichiers ajoutés au projet⇒ archivos añadidos al proyecto
 Enregistrez-les dans l'onglet « Changements ».⇒ Guárdelos en la pestaña «Cambios».
\nCopie des anciens fichiers : ⇒\nCopia de los archivos antiguos: 
(Seuls des espaces ont changé dans ce fichier.)⇒(Solo cambiaron espacios en este archivo.)
(Seuls des espaces sont différents entre ces deux versions.)⇒(Solo los espacios difieren entre estas dos versiones.)
Ce dossier n'est pas dans le projet.⇒Esta carpeta no está en el proyecto.
Aucun fichier à ajouter.⇒Ningún archivo que añadir.
Ce nom de fichier ne peut pas être ajouté : %s⇒Este nombre de archivo no se puede añadir: %s
Ce fichier n'est pas dans le projet : %s⇒Este archivo no está en el proyecto: %s
Un dossier porte déjà ce nom : %s⇒Una carpeta ya tiene este nombre: %s
Le fichier « %s » n'a pas pu être lu.⇒No se pudo leer el archivo «%s».
Trop de données d'un coup. Ajoutez moins de fichiers à la fois.⇒Demasiados datos a la vez. Añada menos archivos cada vez.
Ce projet n'est pas relié à GitHub.⇒Este proyecto no está vinculado a GitHub.
GitHub refuse l'accès. Reconnectez votre compte GitHub dans les réglages, puis réessayez.⇒GitHub niega el acceso. Vuelva a conectar su cuenta de GitHub en los ajustes y vuelva a intentarlo.
GitHub ne trouve pas ce dépôt, ou votre compte n'y a pas accès.⇒GitHub no encuentra este repositorio, o su cuenta no tiene acceso.
GitHub n'a pas répondu correctement (code %s). Réessayez plus tard.⇒GitHub no respondió correctamente (código %s). Vuelva a intentarlo más tarde.
↶ Annuler⇒↶ Deshacer
↷ Refaire⇒↷ Rehacer
Co-auteurs⇒Coautores
Co-auteurs de cet enregistrement⇒Coautores de este guardado
Cochez les personnes qui ont travaillé avec vous. GitHub les montrera à côté de vous dans l'historique.⇒Marque las personas que trabajaron con usted. GitHub las mostrará a su lado en el historial.
Autre personne : nom et courriel⇒Otra persona: nombre y correo
Aucun co-auteur⇒Ningún coautor
Regarder sur GitHub toutes les 20 minutes s'il y a du nouveau⇒Mirar en GitHub cada 20 minutos si hay novedades
Annulation de la dernière action…⇒Deshaciendo la última acción…
Nouvelle exécution de l'action…⇒Rehaciendo la acción…
Annuler ⇒Deshacer 
 (Ctrl + Z)⇒ (Ctrl + Z)
Refaire ⇒Rehacer 
 (Maj + Ctrl + Z)⇒ (Mayús + Ctrl + Z)
Image trop grosse pour être montrée (plus de 20 Mo).⇒Imagen demasiado grande para mostrarla (más de 20 MB).
N'existe pas dans cette version.⇒No existe en esta versión.
Les zones claires ont changé ; ce qui est noir n'a pas changé.⇒Las zonas claras cambiaron; lo que está en negro no cambió.
Les deux images n'ont pas la même taille : la comparaison des zones est approximative.⇒Las dos imágenes no tienen el mismo tamaño: la comparación de zonas es aproximada.
Différences⇒Diferencias
Avant⇒Antes
Après⇒Después
C'est refait : ⇒Rehecho: 
C'est annulé : ⇒Deshecho: 
 Pour le refaire : Maj + Ctrl + Z.⇒ Para rehacerlo: Mayús + Ctrl + Z.
1 nouvel enregistrement est sur GitHub.⇒1 nuevo guardado está en GitHub.
 nouveaux enregistrements sont sur GitHub.⇒ nuevos guardados están en GitHub.
 Cliquez sur « Récupérer » pour les recevoir.⇒ Pulse «Recibir» para recibirlos.
Avec :⇒Con:
Personne d'autre n'a encore enregistré dans ce dépôt. Ajoutez une personne ci-dessous.⇒Nadie más ha guardado aún en este repositorio. Añada una persona abajo.
Écrivez le nom puis le courriel entre < >, par exemple : Marie Tremblay <marie@exemple.com>⇒Escriba el nombre y luego el correo entre < >, por ejemplo: Marie Tremblay <marie@ejemplo.com>
Vous avez arrêté l'opération. Rien n'est abîmé : vous pouvez la recommencer quand vous voulez.⇒Detuvo la operación. Nada se ha dañado: puede volver a empezarla cuando quiera.
Co-auteur invalide : indiquez un nom et un courriel, par exemple « Marie Tremblay <marie@exemple.com> ».⇒Coautor no válido: indique un nombre y un correo, por ejemplo «Marie Tremblay <marie@ejemplo.com>».
Ce fichier n'est pas une image.⇒Este archivo no es una imagen.
Il n'y a rien à annuler pour le moment.⇒No hay nada que deshacer por ahora.
Il n'y a rien à refaire.⇒No hay nada que rehacer.
D'autres changements ont eu lieu depuis cette action : elle ne peut plus être défaite ainsi. Utilisez l'Historique, ou Outils › Retrouver un travail perdu.⇒Han ocurrido otros cambios desde esta acción: ya no se puede deshacer así. Use el Historial, o Herramientas › Recuperar un trabajo perdido.
Cet enregistrement est déjà sur GitHub : il ne peut plus être défait ici. Utilisez plutôt Historique › Annuler ce changement.⇒Este guardado ya está en GitHub: ya no se puede deshacer aquí. Use mejor Historial › Deshacer este cambio.
Vos changements en cours touchent les mêmes fichiers : enregistrez-les ou mettez-les de côté, puis recommencez.⇒Sus cambios en curso tocan los mismos archivos: guárdelos o apártelos y vuelva a intentarlo.
l'enregistrement « %s »⇒el guardado «%s»
la correction du dernier enregistrement⇒la corrección del último guardado
l'annulation du dernier enregistrement⇒la anulación del último guardado
l'annulation d'un changement de l'historique⇒la anulación de un cambio del historial
la prise d'un enregistrement d'une autre branche⇒la toma de un guardado de otra rama
la réorganisation des enregistrements⇒la reorganización de los guardados
la fusion de la branche « %s »⇒la fusión de la rama «%s»
la récupération depuis GitHub⇒la recepción desde GitHub
la création de la branche « %s »⇒la creación de la rama «%s»
la création de l'étiquette « %s »⇒la creación de la etiqueta «%s»
la suppression de la branche « %s »⇒la eliminación de la rama «%s»
le renommage de la branche « %s »⇒el cambio de nombre de la rama «%s»
la suppression de l'étiquette « %s »⇒la eliminación de la etiqueta «%s»
le passage à la branche « %s »⇒el cambio a la rama «%s»
l'annulation des changements de %d fichier(s)⇒la anulación de los cambios de %d archivo(s)
la suppression de %d fichier(s)⇒la eliminación de %d archivo(s)
l'ajout de %d fichier(s) glissé(s)⇒la adición de %d archivo(s) arrastrado(s)
la mise de côté de vos changements⇒el apartado de sus cambios
la suppression de changements mis de côté⇒la eliminación de cambios apartados
Arrêter l'envoi, la récupération ou la copie en cours. Rien n'est abîmé.⇒Detener el envío, la recepción o la copia en curso. Nada se daña.
Supprimer les branches déjà fusionnées⇒Eliminar las ramas ya fusionadas
Supprimer les branches déjà fusionnées (⇒Eliminar las ramas ya fusionadas (
Supprimer ces ⇒¿Eliminar estas 
 branches déjà fusionnées dans « ⇒ ramas ya fusionadas en «
 » ?\n\n⇒»?\n\n
\n\nLeur travail est déjà dans la branche actuelle : rien n'est perdu. Ctrl + Z les remet.⇒\n\nSu trabajo ya está en la rama actual: no se pierde nada. Ctrl + Z las devuelve.
Les supprimer aussi sur GitHub ?\n\nOK : aussi sur GitHub (cela ne pourra pas être annulé avec Ctrl + Z).\nAnnuler : seulement sur cet ordinateur.⇒¿Eliminarlas también en GitHub?\n\nAceptar: también en GitHub (no se podrá deshacer con Ctrl + Z).\nCancelar: solo en este ordenador.
1 branche supprimée⇒1 rama eliminada
 branches supprimées⇒ ramas eliminadas
 (aussi sur GitHub : ⇒ (también en GitHub: 
\nGardées, car pas encore fusionnées : ⇒\nConservadas, porque aún no están fusionadas: 
Compte GitHub pour ce projet (vide : votre compte habituel)⇒Cuenta de GitHub para este proyecto (vacío: su cuenta habitual)
Nom du compte, par exemple : nordily⇒Nombre de la cuenta, por ejemplo: nordily
Ce nom de compte GitHub n'est pas valide. Écrivez seulement le nom du compte, par exemple « nordily ».⇒Este nombre de cuenta de GitHub no es válido. Escriba solo el nombre de la cuenta, por ejemplo «nordily».
Aucune branche à supprimer : elles ne sont pas toutes fusionnées dans la branche actuelle.⇒Ninguna rama que eliminar: no todas están fusionadas en la rama actual.
la suppression de %d branche(s) déjà fusionnée(s)⇒la eliminación de %d rama(s) ya fusionada(s)
Cacher ce message jusqu'au prochain lancement de Sloop.⇒Ocultar este mensaje hasta el próximo inicio de Sloop.
Ajouter cette personne aux co-auteurs.⇒Añadir esta persona a los coautores.
Relire tout de suite les demandes de fusion sur GitHub.⇒Volver a leer ahora mismo las solicitudes de fusión en GitHub.
Garder ces co-auteurs pour le prochain enregistrement.⇒Conservar estos coautores para el próximo guardado.
Voir tout le texte⇒Ver todo el texto
Réduire le texte⇒Ver menos
Afficher ou réduire la description complète de ce changement.⇒Mostrar u ocultar la descripción completa de este cambio.
Préférences…⇒Preferencias…
Préférences de Sloop⇒Preferencias de Sloop
Préférences de Sloop (pour tous vos projets)⇒Preferencias de Sloop (para todos sus proyectos)
Ces cases s'appliquent tout de suite, sans « Enregistrer ».⇒Estas casillas se aplican enseguida, sin «Guardar».
Ouvrir les préférences de Sloop : fenêtres guide, nouvelles versions, nouveautés sur GitHub.⇒Abrir las preferencias de Sloop: ventanas de guía, nuevas versiones, novedades en GitHub.
ancienne ligne %d⇒antigua línea %d
Remettre comme avant⇒Dejar como antes
Remettre comme avant : cette ligne revient comme dans le dernier enregistrement. Une copie du fichier va dans la corbeille de Sloop.⇒Dejar como antes: esta línea vuelve a estar como en el último guardado. Una copia del archivo va a la papelera de Sloop.
Remis comme avant. Une copie du fichier est dans la corbeille de Sloop.⇒Dejado como antes. Hay una copia del archivo en la papelera de Sloop.
Choisissez une ligne d'un fichier modifié.⇒Elija una línea de un archivo modificado.
Aucune ligne à remettre.⇒Ninguna línea que restaurar.
Ces lignes ne peuvent pas être remises seules. Choisissez toute la partie, ou « Annuler mes changements ».⇒Estas líneas no pueden restaurarse solas. Elija toda la parte, o «Deshacer mis cambios».
ligne effacée, ancienne ligne %d⇒línea borrada, antigua línea %d
Pas encore sauvegardés dans VS Code : ⇒Aún sin guardar en VS Code: 
Pas encore sauvegardé dans VS Code : ⇒Aún sin guardar en VS Code: 
Sloop lit les fichiers sur le disque : ces changements n'apparaissent pas ici tant qu'ils ne sont pas sauvegardés. Dans VS Code, faites Ctrl + S (ou Fichier › Tout enregistrer), puis revenez ici.⇒Sloop lee los archivos del disco: estos cambios no aparecen aquí hasta que se guardan. En VS Code, pulse Ctrl + S (o Archivo › Guardar todo) y vuelva aquí.
» est ouvert dans un onglet de VS Code.⇒» está abierto en una pestaña de VS Code.
""".strip("\n").split("\n")]
# Phrases assemblées par morceaux dans la page
ANGLAIS_CODE = [
    ('" coché"+(n>1?"s":"")', '" ticked"'),
    ('" copié"+(r.copied>1?"s":"")', '" copied"'),
    ('", donc pas envoyé"+(k>1?"s":"")', '", so not pushed"'),
    (r'" :\n"+gone', r'":\n"+gone'),
    ('r.conflict?"conflit"', 'r.conflict?"conflict"'),
    ("(n>1?b:a)", "(n===1?a:b)"), ('"fr-CA"', '"en-CA"'), ('"fr"', '"en"'), ('<html lang="fr">', '<html lang="en">'),
]
ESPAGNOL_CODE = [
    ('" coché"+(n>1?"s":"")', '" marcado"+(n===1?"":"s")'),
    ('" copié"+(r.copied>1?"s":"")', '" copiado"+(r.copied===1?"":"s")'),
    ('", donc pas envoyé"+(k>1?"s":"")', '", así que no enviado"+(k===1?"":"s")'),
    (r'" :\n"+gone', r'":\n"+gone'),
    ('r.conflict?"conflit"', 'r.conflict?"conflicto"'),
    ("(n>1?b:a)", "(n===1?a:b)"), ('"fr-CA"', '"es-ES"'), ('"fr"', '"es"'), ('<html lang="fr">', '<html lang="es">'),
]
LANGUES = {"en": (ANGLAIS, ANGLAIS_CODE), "es": (ESPAGNOL, ESPAGNOL_CODE)}
CHAMPS = {"error", "warning", "failed", "warn", "diff", "text", "undo", "done", "next"}


# ---------- Guide complet (fenêtre « ? ») : français, anglais, espagnol ----------
# Ce texte est ajouté à la page APRÈS la traduction automatique : il n'est donc jamais modifié par ANGLAIS.

def _g(texte):
    """Petit format : **gras**, `code`, échappement HTML."""
    texte = html.escape(texte, quote=False)
    texte = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", texte)
    return re.sub(r"`(.+?)`", r"<code>\1</code>", texte)


# ---------- Images du guide (schémas dessinés, dans les 3 langues, aux couleurs du thème) ----------

_SL = {  # textes des schémas : (français, anglais, espagnol)
    "v1": ("1. Vous tapez", "1. You type", "1. Escribe"),
    "v1b": ("les couleurs apparaissent", "the colours appear", "aparecen los colores"),
    "v2": ("2. Vous sauvegardez", "2. File saved", "2. Lo guarda"),
    "v2b": ("sur le disque", "on the disk", "en el disco"),
    "v3": ("3. Vous enregistrez", "3. You save", "3. Al historial"),
    "v3b": ("avec votre nom", "with your name", "con su nombre"),
    "v4": ("4. Vous envoyez", "4. You push", "4. Envía"),
    "v4b": ("sur GitHub", "to GitHub", "a GitHub"),
    "vk2": ("Ctrl + S", "Ctrl + S", "Ctrl + S"),
    "vk34": ("le bouton ✓ fait 3 et 4 d'un clic", "the ✓ button does 3 and 4 in one click", "el botón ✓ hace 3 y 4 de un clic"),
    "dossier": ("Votre dossier", "Your folder", "Su carpeta"),
    "dossier2": ("les fichiers où vous travaillez", "the files you work on", "sus archivos de trabajo"),
    "enreg": ("Vos enregistrements", "Your saves", "Sus guardados"),
    "enreg2": ("sur votre ordinateur", "on your computer", "en su ordenador"),
    "github2": ("en ligne, à l'abri", "online, kept safe", "en línea, a salvo"),
    "b_enreg": ("Enregistrer", "Save", "Guardar"),
    "b_envoyer": ("Envoyer", "Push", "Enviar"),
    "b_recup": ("Récupérer", "Pull", "Recibir"),
    "z_haut": ("Barre du haut : dépôt, synchroniser, lien, thème, réglages, aide, langue",
               "Top bar: repository, sync, link, theme, settings, help, language",
               "Barra superior: repositorio, sincronizar, ajustes, ayuda, idioma"),
    "z_onglets": ("Les 4 onglets : Fichiers, Changements, Historique, Outils",
                  "The 4 tabs: Files, Changes, History, Tools",
                  "Las 4 pestañas: Archivos, Cambios, Historial, Herramientas"),
    "z_cadre": ("Cadre GitHub : branches, récupérer, envoyer", "GitHub frame: branches, pull, push",
                "Marco GitHub: ramas, recibir, enviar"),
    "z_contenu": ("Le contenu de l'onglet choisi", "The content of the chosen tab", "El contenido de la pestaña elegida"),
    "z_msg": ("Les messages de Sloop apparaissent ici", "Sloop's messages appear here", "Los mensajes de Sloop aparecen aquí"),
    "main": ("main (branche principale)", "main (main branch)", "main (rama principal)"),
    "idee": ("nouvelle-idee", "new-idea", "nueva-idea"),
    "creer": ("1. Créer la branche", "1. Create the branch", "1. Crear la rama"),
    "travail": ("2. Enregistrer dessus", "2. Save on it", "2. Guardar en ella"),
    "fusion": ("3. Fusionner dans main", "3. Merge into main", "3. Fusionar en main"),
    "intacte": ("main reste intacte pendant l'essai", "main stays untouched during the trial",
                "main queda intacta durante la prueba"),
    "votre": ("Votre version", "Your version", "Su versión"),
    "recue": ("Version reçue", "Received version", "Versión recibida"),
    "ligne_v": ("Bonjour à tous", "Hello everyone", "Hola a todos"),
    "ligne_r": ("Salut tout le monde", "Hi everybody", "Buenas a todos"),
    "meme": ("Même ligne, changée des deux côtés", "Same line, changed on both sides", "Misma línea, cambiada en los dos lados"),
    "garder_m": ("Garder la mienne", "Keep mine", "Conservar la mía"),
    "garder_r": ("Garder la reçue", "Keep received", "Conservar la recibida"),
    "garder_d": ("Garder les deux", "Keep both", "Conservar las dos"),
    "ctrlz": ("Ctrl + Z : défait la dernière action, pas encore envoyée",
              "Ctrl + Z: undoes the last action, not pushed yet",
              "Ctrl + Z: deshace la última acción, aún no enviada"),
    "annch": ("« Annuler ce changement » : ajoute un enregistrement qui défait l'ancien",
              "“Undo this change”: adds a save that undoes the old one",
              "«Deshacer este cambio»: añade un guardado que deshace el antiguo"),
    "e_a": ("Ajoute le menu", "Add the menu", "Añade el menú"),
    "e_b": ("Change les couleurs", "Change the colours", "Cambia los colores"),
    "e_c": ("Annule « Change les couleurs »", "Undo “Change the colours”", "Deshace «Cambia los colores»"),
    "historique_garde": ("L'historique garde tout", "The history keeps everything", "El historial lo guarda todo"),
    "avant": ("Avant", "Before", "Antes"),
    "apres": ("Maintenant", "Now", "Ahora"),
    "retire": ("ligne retirée", "line removed", "línea quitada"),
    "ajoutee": ("ligne ajoutée", "line added", "línea añadida"),
    "num": ("numéro de ligne", "line number", "número de línea"),
    "case": ("case : n'enregistrer que ces lignes", "box: save only these lines", "casilla: guardar solo estas líneas"),
    "cote": ("Côte à côte", "Side by side", "Lado a lado"),
    "diffs": ("Différences", "Differences", "Diferencias"),
    "diffs2": ("ce qui a changé s'allume", "what changed lights up", "lo que cambió se ilumina"),
    "titre": ("Titre : une ligne courte", "Title: one short line", "Título: una línea corta"),
    "desc": ("Description : le détail, sur plusieurs lignes", "Description: the details, on several lines",
             "Descripción: el detalle, en varias líneas"),
    "coaut": ("Co-auteurs : ceux qui ont travaillé avec vous", "Co-authors: those who worked with you",
              "Coautores: quienes trabajaron con usted"),
    "m_titre": ("Corrige le menu du site", "Fix the site menu", "Corrige el menú del sitio"),
    "m_l1": ("- index.html : lien Contact réparé", "- index.html: Contact link fixed", "- index.html: enlace Contacto arreglado"),
    "m_l2": ("- style.css : menu lisible sur téléphone", "- style.css: menu readable on phones",
             "- style.css: menú legible en el teléfono"),
    "voirtout": ("Voir tout le texte", "Show the full text", "Ver todo el texto"),
    "hist_l": ("Dans l'Historique : titre, description complète, auteur et date",
               "In the History: title, full description, author and date",
               "En el Historial: título, descripción completa, autor y fecha"),
    "fusionnee": ("déjà fusionnée : peut partir", "already merged: can go", "ya fusionada: puede irse"),
    "actuelle": ("branche actuelle : gardée", "current branch: kept", "rama actual: se conserva"),
    "pasfus": ("pas fusionnée : gardée", "not merged: kept", "no fusionada: se conserva"),
    "nettoyer": ("Supprimer les branches déjà fusionnées", "Delete branches already merged",
                 "Eliminar las ramas ya fusionadas"),
    "envoi": ("Envoi vers GitHub…", "Pushing to GitHub…", "Enviando a GitHub…"),
    "arreter": ("Arrêter", "Stop", "Detener"),
    "arr2": ("Trop long ? « Arrêter » coupe l'opération. Rien n'est abîmé, vous pouvez recommencer.",
             "Too long? “Stop” ends the operation. Nothing is damaged; you can start again.",
             "¿Demasiado largo? «Detener» corta la operación. Nada se estropea; puede volver a empezar."),
}
_SLI = {"fr": 0, "en": 1, "es": 2}


def _schema(nom, lg):
    """Un schéma SVG simple, pour montrer d'un coup d'œil ce que le texte explique."""
    i = _SLI.get(lg, 0)
    t = lambda k: html.escape(_SL[k][i])

    def txt(x, y, k, c="t", a="start", w="400", s=13):
        return '<text x="%d" y="%d" class="z-%s" text-anchor="%s" font-weight="%s" font-size="%d">%s</text>' % (
            x, y, c, a, w, s, t(k) if k in _SL else html.escape(k))

    def boite(x, y, w, h, c="b", r=10):
        return '<rect x="%d" y="%d" width="%d" height="%d" rx="%d" class="z-%s"/>' % (x, y, w, h, r, c)

    def fleche(x1, y1, x2, y2, c="ln"):
        return '<line x1="%d" y1="%d" x2="%d" y2="%d" class="z-%s" marker-end="url(#gfa-%s)"/>' % (x1, y1, x2, y2, c, nom)

    def point(x, y, c="pt"):
        return '<circle cx="%d" cy="%d" r="7" class="z-%s"/>' % (x, y, c)

    W, H, p = 640, 200, []
    if nom == "trajet":
        H = 190
        for n, (x, k1, k2) in enumerate(((10, "dossier", "dossier2"), (235, "enreg", "enreg2"), (460, "GitHub", "github2"))):
            p += [boite(x, 30, 170, 78, "a" if n == 2 else "b"), txt(x + 85, 62, k1, a="middle", w="700", s=15),
                  txt(x + 85, 84, k2, "m", "middle", s=12)]
        p += [fleche(182, 58, 230, 58), txt(206, 22, "b_enreg", "k", "middle", "700", 12),
              fleche(407, 58, 455, 58), txt(431, 22, "b_envoyer", "k", "middle", "700", 12),
              '<path d="M545 112 C545 165 95 165 95 116" class="z-ln2" marker-end="url(#gfa-%s)"/>' % nom,
              txt(320, 178, "b_recup", "k", "middle", "700", 12)]
    elif nom == "vscode":
        H = 165
        for n, (k1, k2) in enumerate((("v1", "v1b"), ("v2", "v2b"), ("v3", "v3b"), ("v4", "v4b"))):
            x = 6 + n * 159
            p += [boite(x, 20, 138, 70, "a" if n == 3 else "b"), txt(x + 69, 50, k1, a="middle", w="700", s=13),
                  txt(x + 69, 71, k2, "m", "middle", s=11)]
            if n < 3:
                p.append(fleche(x + 140, 55, x + 157, 55))
        p += [txt(234, 108, "vk2", "k", "middle", "700", 12),
              '<path d="M324 100 L324 116 L622 116 L622 100" class="z-ln2" fill="none"/>',
              txt(473, 140, "vk34", "k", "middle", "700", 12)]
    elif nom == "ecran":
        H = 320
        p += [boite(10, 10, 400, 300, "b", 8), '<rect x="10" y="10" width="400" height="34" rx="8" class="z-bar"/>',
              '<rect x="10" y="30" width="400" height="14" class="z-bar"/>']
        for x in (60, 150, 290, 330, 360, 385):
            p.append('<rect x="%d" y="19" width="%d" height="16" rx="4" class="z-barb"/>' % (x, 70 if x == 150 else 18))
        for n, x in enumerate((24, 104, 184, 264)):
            p.append('<rect x="%d" y="54" width="%d" height="8" rx="3" class="z-%s"/>' % (x, 60, "acc" if n == 0 else "ln3"))
        p += ['<rect x="70" y="74" width="280" height="24" rx="6" class="z-bar"/>']
        for x in (82, 150, 220, 290):
            p.append('<rect x="%d" y="82" width="45" height="8" rx="3" class="z-barb"/>' % x)
        p += [boite(24, 108, 372, 150, "bg", 6)]
        for y in (122, 142, 162, 182, 202):
            p.append('<rect x="36" y="%d" width="%d" height="9" rx="3" class="z-ln3"/>' % (y, 300 if y % 40 else 220))
        p += ['<rect x="110" y="272" width="200" height="22" rx="11" class="z-bar"/>']
        zones = ((210, 27, "z_haut"), (300, 58, "z_onglets"), (350, 86, "z_cadre"), (396, 175, "z_contenu"), (310, 283, "z_msg"))
        for n, (x, y, k) in enumerate(zones, 1):
            ty = 26 + (n - 1) * 62
            p += ['<line x1="%d" y1="%d" x2="438" y2="%d" class="z-ln3s"/>' % (x, y, ty - 4),
                  '<circle cx="450" cy="%d" r="11" class="z-num"/>' % (ty - 4),
                  '<text x="450" y="%d" class="z-numt" text-anchor="middle" font-weight="700" font-size="12">%d</text>' % (ty, n)]
            mots, lignes, cur = _SL[k][i].split(" "), [], ""
            for m in mots:
                if len(cur) + len(m) > 25 and cur:
                    lignes.append(cur)
                    cur = m
                else:
                    cur = (cur + " " + m).strip()
            lignes.append(cur)
            for j, l in enumerate(lignes[:4]):
                p.append('<text x="468" y="%d" class="z-t" font-size="12">%s</text>' % (ty + j * 15, html.escape(l)))
    elif nom == "branches":
        H = 200
        p += ['<line x1="30" y1="130" x2="610" y2="130" class="z-ln"/>',
              '<path d="M150 130 C190 130 190 60 230 60 L430 60 C470 60 470 130 510 130" class="z-ln2"/>']
        for x in (60, 110, 150, 300, 510, 570):
            p.append(point(x, 130))
        for x in (260, 340, 400):
            p.append(point(x, 60, "pt2"))
        p += ['<rect x="470" y="140" width="0" height="0"/>', txt(30, 160, "main", "t", w="700"),
              txt(260, 40, "idee", "k2", w="700"), txt(150, 185, "creer", "m", "middle", s=12),
              txt(340, 90, "travail", "m", "middle", s=12), txt(510, 185, "fusion", "m", "middle", s=12),
              txt(330, 155, "intacte", "m", "middle", s=12)]
    elif nom == "conflit":
        H = 210
        p += [txt(320, 22, "meme", "m", "middle", s=12),
              boite(20, 34, 280, 92, "add"), txt(36, 58, "votre", "t", w="700"),
              '<text x="36" y="92" class="z-t" font-family="monospace" font-size="14">%s</text>' % t("ligne_v"),
              boite(340, 34, 280, 92, "del"), txt(356, 58, "recue", "t", w="700"),
              '<text x="356" y="92" class="z-t" font-family="monospace" font-size="14">%s</text>' % t("ligne_r")]
        for n, (x, k) in enumerate(((40, "garder_m"), (240, "garder_r"), (440, "garder_d"))):
            p += [boite(x, 150, 160, 36, "btn", 8), txt(x + 80, 173, k, "bt", "middle", "700")]
    elif nom == "annuler":
        H = 230
        p += [txt(20, 24, "ctrlz", "t", w="700"), '<line x1="40" y1="70" x2="300" y2="70" class="z-ln"/>']
        for x in (60, 140, 220):
            p.append(point(x, 70))
        p += ['<circle cx="290" cy="70" r="7" class="z-ptx"/>', '<path d="M286 60 C272 38 238 40 228 58" class="z-ln2" marker-end="url(#gfa-%s)"/>' % nom,
              txt(20, 120, "annch", "t", w="700"), '<line x1="40" y1="150" x2="560" y2="150" class="z-ln"/>']
        for x, k in ((70, "e_a"), (250, "e_b")):
            p += [point(x, 150), txt(x, 178, k, "m", "middle", s=12)]
        p += [point(450, 150, "pt2"), txt(450, 178, "e_c", "k2", "middle", "700", 12),
              txt(320, 212, "historique_garde", "m", "middle", s=12)]
    elif nom == "diff":
        H = 200
        rows = (("12", " ", "  <h1>Bienvenue</h1>", "b"), ("13", "-", "  <p>Ouvert le lundi</p>", "del"),
                ("13", "+", "  <p>Ouvert du lundi au samedi</p>", "add"), ("14", " ", "  <img src=\"logo.png\">", "b"))
        for n, (num, s, code, c) in enumerate(rows):
            y = 20 + n * 34
            p += [boite(20, y, 400, 30, c, 4),
                  '<text x="34" y="%d" class="z-m" font-family="monospace" font-size="12">%s</text>' % (y + 20, num),
                  '<text x="64" y="%d" class="z-t" font-family="monospace" font-size="13">%s %s</text>' % (y + 20, s, html.escape(code))]
            if c != "b":
                p.append('<rect x="392" y="%d" width="16" height="16" rx="3" class="z-chk"/>' % (y + 7))
        p += ['<line x1="430" y1="69" x2="470" y2="69" class="z-ln3s"/>', txt(476, 73, "retire", "kd", w="700"),
              '<line x1="430" y1="103" x2="470" y2="103" class="z-ln3s"/>', txt(476, 107, "ajoutee", "ka", w="700"),
              '<line x1="40" y1="158" x2="40" y2="176" class="z-ln3s"/>', txt(28, 192, "num", "m", s=12),
              '<line x1="400" y1="158" x2="400" y2="176" class="z-ln3s"/>', txt(250, 192, "case", "m", s=12)]
    elif nom == "images":
        H = 152

        def dessin(x, y, chg):
            r = [boite(x, y, 120, 90, "bg", 6), '<circle cx="%d" cy="%d" r="18" class="z-sun"/>' % (x + 34, y + 30),
                 '<path d="M%d %d l30 -34 l22 22 l14 -14 l34 26 z" class="z-mont"/>' % (x + 4, y + 86)]
            if chg:
                r.append('<rect x="%d" y="%d" width="26" height="20" rx="3" class="z-maison"/>' % (x + 82, y + 18))
            return r
        p += [txt(150, 22, "cote", "t", "middle", "700")] + dessin(20, 34, False) + dessin(160, 34, True)
        p += [txt(80, 142, "avant", "m", "middle", s=12), txt(220, 142, "apres", "m", "middle", s=12),
              txt(470, 22, "diffs", "t", "middle", "700"), boite(410, 34, 120, 90, "dark", 6),
              '<rect x="492" y="52" width="26" height="20" rx="3" class="z-glow"/>',
              txt(470, 142, "diffs2", "m", "middle", s=12), fleche(300, 79, 400, 79)]
    elif nom == "message":
        H = 250
        p += [boite(20, 16, 380, 150, "b", 8),
              '<text x="36" y="44" class="z-t" font-weight="700" font-size="14">%s</text>' % t("m_titre"),
              '<text x="36" y="80" class="z-t" font-size="13">%s</text>' % t("m_l1"),
              '<text x="36" y="100" class="z-t" font-size="13">%s</text>' % t("m_l2"),
              boite(36, 128, 96, 24, "chip", 12), '<text x="84" y="145" class="z-t" text-anchor="middle" font-size="12">Marie L.</text>',
              boite(140, 128, 92, 24, "chip", 12), '<text x="186" y="145" class="z-t" text-anchor="middle" font-size="12">Paul R.</text>']
        for y, k in ((40, "titre"), (90, "desc"), (140, "coaut")):
            p += ['<line x1="404" y1="%d" x2="424" y2="%d" class="z-ln3s"/>' % (y, y)]
            mots, lignes, cur = _SL[k][i].split(" "), [], ""
            for m in mots:
                if len(cur) + len(m) > 26 and cur:
                    lignes.append(cur)
                    cur = m
                else:
                    cur = (cur + " " + m).strip()
            lignes.append(cur)
            for j, l in enumerate(lignes[:3]):
                p.append('<text x="430" y="%d" class="z-t" font-size="12">%s</text>' % (y + 4 + j * 15, html.escape(l)))
        p += [txt(20, 196, "hist_l", "m", s=12), boite(20, 204, 380, 40, "bg", 6),
              '<text x="32" y="221" class="z-t" font-weight="600" font-size="12">%s</text>' % t("m_titre"),
              '<text x="32" y="237" class="z-k" font-size="11" text-decoration="underline">%s</text>' % t("voirtout")]
    elif nom == "nettoyer":
        H = 200
        for n, (k, c, nm) in enumerate((("actuelle", "b", "main"), ("fusionnee", "fade", "ancien-menu"),
                                        ("fusionnee", "fade", "correction-logo"), ("pasfus", "b", "essai-couleurs"))):
            y = 14 + n * 38
            p += [boite(20, y, 300, 32, c, 6), '<text x="34" y="%d" class="z-t" font-weight="700" font-size="13">%s</text>' % (y + 21, nm),
                  txt(340, y + 21, k, "kd" if c == "fade" else "m", w="700" if c == "fade" else "400", s=12)]
        p += [boite(20, 166, 300, 30, "btn", 8), txt(170, 186, "nettoyer", "bt", "middle", "700", 12)]
    elif nom == "arreter":
        H = 130
        p += ['<rect x="120" y="14" width="400" height="52" rx="26" class="z-bar"/>',
              '<circle cx="152" cy="40" r="10" class="z-spin"/>',
              '<text x="174" y="45" class="z-baron" font-weight="700" font-size="14">%s</text>' % t("envoi"),
              '<rect x="410" y="25" width="90" height="30" rx="15" class="z-stop"/>',
              '<text x="455" y="45" class="z-stopt" text-anchor="middle" font-weight="700" font-size="13">%s</text>' % t("arreter"),
              txt(320, 100, "arr2", "m", "middle", s=12)]
    else:
        return ""
    defs = ('<defs><marker id="gfa-%s" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
            '<path d="M0 0L10 5L0 10z" class="z-arr"/></marker></defs>' % nom)
    return '<svg class="gsv" viewBox="0 0 %d %d" role="img" aria-hidden="true">%s%s</svg>' % (W, H, defs, "".join(p))


_IMAGES = {  # section : [(schéma, position, (légende fr, en, es))]
 "debut": [("trajet", 4, ("Le trajet de votre travail. « Enregistrer » garde une photo de vos fichiers sur votre ordinateur ; « Envoyer » la met sur GitHub ; « Récupérer » ramène ce qui a changé en ligne.",
                          "How your work travels. “Save” keeps a snapshot of your files on your computer; “Push” puts it on GitHub; “Pull” brings back what changed online.",
                          "El camino de su trabajo. «Guardar» conserva una foto de sus archivos en su ordenador; «Enviar» la pone en GitHub; «Recibir» trae lo que cambió en línea."))],
 "vscode": [("vscode", 2, ("Le chemin d'un changement dans VS Code : vous tapez, vous sauvegardez, vous enregistrez, vous envoyez.",
                            "The path of a change in VS Code: you type, you save the file, you save to history, you push.",
                            "El camino de un cambio en VS Code: escribe, guarda el archivo, guarda en el historial, envía."))],
 "haut": [("ecran", 1, ("Le plan de l'écran. Chaque numéro est une zone : ce guide les explique dans le même ordre.",
                        "The screen map. Each number is an area; this guide explains them in the same order.",
                        "El plano de la pantalla. Cada número es una zona; esta guía las explica en el mismo orden."))],
 "github": [("arreter", 4, ("La bulle d'attente pendant un envoi ou une récupération. Le bouton « Arrêter » coupe l'opération sans rien abîmer.",
                            "The waiting bubble during a push or pull. The “Stop” button ends the operation without damaging anything.",
                            "La burbuja de espera durante un envío o una recepción. El botón «Detener» corta la operación sin estropear nada."))],
 "changements": [("diff", 2, ("Lire les différences. En rouge ce qui est retiré, en vert ce qui est ajouté ; le numéro dit à quelle ligne du fichier. Les cases permettent de n'enregistrer que certaines lignes.",
                              "Reading the differences. Red is what was removed, green what was added; the number says which line of the file. The boxes let you save only some lines.",
                              "Leer las diferencias. En rojo lo quitado, en verde lo añadido; el número indica la línea del archivo. Las casillas permiten guardar solo algunas líneas.")),
                 ("images", 8, ("Pour une image. « Côte à côte » montre l'avant et maintenant ; « Différences » éteint ce qui est pareil et allume seulement ce qui a changé.",
                                "For an image. “Side by side” shows before and now; “Differences” darkens what is the same and lights up only what changed.",
                                "Para una imagen. «Lado a lado» muestra el antes y el ahora; «Diferencias» oscurece lo igual e ilumina solo lo que cambió."))],
 "message": [("message", 2, ("Un bon message : un titre court sur la première ligne, puis le détail. Les co-auteurs s'ajoutent en bas. L'Historique affiche ensuite tout le texte (« Voir tout le texte »).",
                             "A good message: a short title on the first line, then the details. Co-authors are added at the bottom. The History then shows the whole text (“Show the full text”).",
                             "Un buen mensaje: un título corto en la primera línea y luego el detalle. Los coautores se añaden abajo. El Historial muestra después todo el texto («Ver todo el texto»)."))],
 "branches": [("branches", 1, ("Une branche est un chemin d'essai. Vous enregistrez dessus autant que vous voulez ; main ne change pas tant que vous ne fusionnez pas.",
                               "A branch is a trial path. You save on it as much as you like; main does not change until you merge.",
                               "Una rama es un camino de prueba. Guarde en ella cuanto quiera; main no cambia hasta que fusione.")),
              ("nettoyer", 4, ("Le nettoyage des branches : seules les branches déjà fusionnées partent. La branche actuelle et celles encore en travail sont gardées.",
                               "Cleaning up branches: only branches already merged go. The current branch and those still in progress are kept.",
                               "Limpieza de ramas: solo se van las ramas ya fusionadas. La rama actual y las que siguen en curso se conservan."))],
 "annuler": [("annuler", 2, ("Deux façons de revenir en arrière. Ctrl + Z efface la dernière action tant qu'elle n'est pas envoyée. « Annuler ce changement » ajoute un nouvel enregistrement : rien ne disparaît de l'historique.",
                             "Two ways to go back. Ctrl + Z erases the last action while it is not pushed. “Undo this change” adds a new save: nothing disappears from the history.",
                             "Dos maneras de volver atrás. Ctrl + Z borra la última acción mientras no esté enviada. «Deshacer este cambio» añade un guardado nuevo: nada desaparece del historial."))],
 "conflit": [("conflit", 1, ("Un conflit : la même ligne a changé chez vous et sur GitHub. Sloop ne choisit pas à votre place ; un clic suffit pour décider.",
                             "A conflict: the same line changed on your side and on GitHub. Sloop does not choose for you; one click decides.",
                             "Un conflicto: la misma línea cambió en su lado y en GitHub. Sloop no elige por usted; un clic basta para decidir."))],
}


_AJOUTS = {  # textes ajoutés au guide : section -> [(position, (fr, en, es))]
 "changements": [(3, ("**Les couleurs des lignes** : vert = ligne ajoutée, jaune = ligne modifiée (son ancien texte est écrit à droite, avec son ancien numéro), rouge barré = ligne enlevée ou effacée (tout son texte effacé), avec son ancien numéro. Dans VS Code, les changements pas encore sauvegardés ne sont pas vus par Sloop (il lit le disque) : une note jaune le rappelle, faites Ctrl + S. Le bouton **↩** d'une ligne la remet comme dans le dernier enregistrement ; une copie du fichier va d'abord dans la corbeille de Sloop.",
                      "**Line colours**: green = added line, yellow = modified line (its old text is written on the right, with its old number), red struck-through = removed line (with its old number). A line's **↩** button puts it back as in the last save; a copy of the file goes to Sloop's trash first.",
                      "**Colores de las líneas**: verde = línea añadida, amarillo = línea modificada (su texto antiguo aparece a la derecha, con su número antiguo), rojo tachado = línea quitada (con su número antiguo). El botón **↩** de una línea la deja como en el último guardado; antes, una copia del archivo va a la papelera de Sloop."))],
}


def _avec_images(sections, lg):
    """Ajoute les schémas aux bons endroits du guide (même place dans les trois langues)."""
    i = _SLI.get(lg, 0)
    out = []
    for cle, tit, blocs in sections:
        blocs = list(blocs)
        for nom, pos, leg in sorted(_IMAGES.get(cle, []), key=lambda x: -x[1]):
            blocs.insert(min(pos, len(blocs)), ("img", nom, leg[i]))
        for pos, txt in sorted(_AJOUTS.get(cle, []), key=lambda x: -x[0]):
            blocs.insert(min(pos, len(blocs)), txt[i])
        out.append((cle, tit, blocs))
    return out


def _guide(titre, sections, lg="fr"):
    """sections : [(clé, titre, [bloc, ...])] ; bloc = texte, [puces], [(gauche, droite), ...] pour un tableau,
    ("1.", [étapes]) pour une liste numérotée, ou ("!", texte) pour un encadré « bon à savoir »."""
    toc, corps, cles = [], [], {}
    for n, (cle, tit, blocs) in enumerate(sections, 1):
        cles["gs-" + cle] = n
        toc.append('<a href="#gs%d">%s</a>' % (n, _g(tit)))
        corps.append('<section id="gs%d"><h4>%s</h4>' % (n, _g(tit)))
        for b in blocs:
            if isinstance(b, str):
                corps.append("<p>%s</p>" % _g(b))
            elif isinstance(b, tuple) and b[0] == "img":
                corps.append('<figure class="gfig">%s<figcaption>%s</figcaption></figure>' % (_schema(b[1], lg), _g(b[2])))
            elif isinstance(b, tuple) and b[0] == "!":
                corps.append('<p class="gnote">%s</p>' % _g(b[1]))
            elif isinstance(b, tuple):
                corps.append("<ol>%s</ol>" % "".join("<li>%s</li>" % _g(x) for x in b[1]))
            elif b and isinstance(b[0], tuple):
                corps.append('<table>%s</table>' % "".join(
                    "<tr><th>%s</th><td>%s</td></tr>" % (_g(a), _g(c)) for a, c in b))
            else:
                corps.append("<ul>%s</ul>" % "".join("<li>%s</li>" % _g(x) for x in b))
        corps.append("</section>")
    return {"title": titre, "toc": "".join(toc), "body": "".join(corps), "keys": cles}


GFR = [
 ("debut", "Bienvenue dans Sloop", [
  "Sloop met vos fichiers en sécurité sur GitHub, sans aucune commande à taper. Ce guide part de zéro : lisez « Les mots à connaître » et « Premiers pas », puis revenez ici quand vous cherchez un bouton précis.",
  ("!", "Pas d'inquiétude : avec Sloop, presque tout se défait. **Ctrl + Z** annule la dernière action, et ce qui est supprimé passe d'abord par la **corbeille de l'application**."),
  "**Comment ça marche, en une image** : votre travail passe par trois endroits.",
  ("1.", ["**Votre dossier** : les fichiers sur lesquels vous travaillez, comme d'habitude.",
          "**Vos enregistrements** : quand vous cliquez sur « Enregistrer », Sloop garde une photo de vos fichiers sur votre ordinateur, avec un message.",
          "**GitHub** : quand vous cliquez sur « Envoyer », ces photos partent en ligne. Elles sont à l'abri, et d'autres peuvent travailler avec vous."]),
  "Dans l'autre sens, **Récupérer** ramène sur votre ordinateur ce qui a changé sur GitHub.",
  "**Ce qu'il vous faut** :",
  ["**Git**, installé sur l'ordinateur (gratuit, sur git-scm.com). Vous n'aurez jamais à l'utiliser vous-même : Sloop s'en occupe.",
   "Un **compte GitHub** (gratuit), pour envoyer vos fichiers en ligne.",
   "Sloop s'ouvre dans votre navigateur, mais tout se passe sur votre ordinateur : personne d'autre n'y a accès. Fermer l'onglet arrête Sloop."],
  ("!", "**Vous utilisez Visual Studio Code ?** L'extension Sloop (fichier Sloop-x.y.z.vsix) ouvre Sloop dans un onglet de VS Code, sur votre dossier : l'icône **Sloop** dans la barre de gauche, le bouton **Sloop** dans la barre du bas, ou **Ctrl + Alt + S**. Dans « Contrôle de code source », Sloop a aussi sa liste : fichiers changés, message proposé, Enregistrer et envoyer ; et des lettres en couleur à côté des fichiers dans l'Explorateur. Dans l'éditeur, les lignes changées sont surlignées : vert ajoutée, jaune modifiée, rouge enlevée."),
  "**Pour vous aider en chemin** :",
  ["Les **fenêtres guide** expliquent chaque page la première fois que vous l'ouvrez (voir « Vos préférences »).",
   "Passez la souris sur un bouton : une **info-bulle** dit ce qu'il fait.",
   "**F1** ouvre cette aide directement à la section de l'écran où vous êtes.",
   "Pendant une action longue (envoi, récupération, copie), une **bulle bleue** au milieu de la fenêtre dit ce que fait Sloop. Son bouton **Arrêter** l'interrompt sans rien abîmer."]]),
 ("mots", "Les mots à connaître", [
  "Sloop utilise peu de mots techniques. Les voici, du plus courant au plus rare.",
  [("Dépôt (ou projet)", "Un dossier suivi par Sloop, par exemple « Site-du-chalet ». Sloop garde l'historique de tout ce qui s'y passe."),
   ("Enregistrer", "Garder une photo de vos fichiers sur votre ordinateur, avec un message qui dit ce que vous avez changé. Un enregistrement ne part pas en ligne tout seul."),
   ("Envoyer", "Mettre vos enregistrements sur GitHub."),
   ("Récupérer", "Recevoir sur votre ordinateur ce qui a changé sur GitHub (par exemple le travail d'une autre personne)."),
   ("Historique", "La liste de tous les enregistrements, du plus récent au plus ancien. On peut toujours y revenir."),
   ("Branche", "Une version parallèle du projet, pour essayer une idée sans toucher à la version principale (souvent appelée `main`)."),
   ("Fusionner", "Ajouter le travail d'une branche dans une autre."),
   ("Conflit", "La même ligne d'un fichier a été changée de deux façons différentes. Sloop vous demande laquelle garder."),
   ("Demande de fusion", "Sur GitHub, une demande pour ajouter une branche à la branche principale, après relecture par une autre personne (en anglais : « pull request »)."),
   ("Étiquette", "Un nom posé sur une version importante, par exemple « v1.0 »."),
   ("Corbeille de l'application", "Le dossier où Sloop range une copie de tout ce qu'il supprime ou remplace. Rien n'y est effacé pour de bon.")]]),
 ("premiers", "Premiers pas : votre premier envoi", [
  "Suivez ces étapes une fois. Ensuite, le travail de tous les jours ne demande que deux clics.",
  ("1.", ["**Ajoutez votre dossier** : sur l'écran d'accueil, cliquez sur **+ Ajouter un dépôt**, puis **Depuis mon ordinateur**, et choisissez le dossier de votre projet.",
          "**Vérifiez votre nom et votre courriel** : Sloop les demande la première fois. Ils accompagnent chacun de vos enregistrements.",
          "**Reliez le dossier à GitHub** : cliquez sur **Lien GitHub**, puis **Se connecter à GitHub** (une fenêtre GitHub s'ouvre ; Sloop ne voit jamais votre mot de passe). Cliquez ensuite sur **Créer sur GitHub** pour créer le dépôt en ligne, privé ou public.",
          "**Ouvrez l'onglet « Changements »** : tous vos fichiers y sont, cochés et marqués « Nouveau ».",
          "**Écrivez un message**, par exemple « Première version du site », ou cliquez sur **Utiliser ce message** pour garder celui que Sloop propose.",
          "**Cliquez sur « Enregistrer et envoyer »**. Quand le message vert apparaît, vos fichiers sont sur GitHub."]),
  ("!", "Vous vous êtes trompé ? Cliquez sur **↶ Annuler** dans le message qui suit l'action, ou appuyez sur **Ctrl + Z**, tant que rien n'est parti sur GitHub.")]),
 ("jour", "Le travail de tous les jours", [
  "Une fois le projet relié à GitHub, la routine tient en quatre gestes.",
  ("1.", ["**En commençant** : cliquez sur **Récupérer**, surtout si quelqu'un d'autre travaille sur le projet. (Sloop regarde aussi tout seul toutes les 20 minutes et vous prévient quand il y a du nouveau.)",
          "**Travaillez** normalement dans vos fichiers, avec vos programmes habituels.",
          "**Dans « Changements »**, cliquez sur chaque fichier pour vérifier ce qui a changé : en vert ce qui est ajouté, en rouge ce qui est enlevé.",
          "**Écrivez un message** qui dit ce que vous avez fait, puis **Enregistrer et envoyer** (ou **Ctrl + Entrée**)."]),
  "**Les bonnes habitudes** :",
  ["Enregistrez souvent, par petites étapes : un enregistrement = une idée. C'est plus facile à relire et à défaire.",
   "Un bon message commence par un verbe et dit le « quoi » : « Ajoute la page contact », « Corrige le prix du forfait ».",
   "Pas d'Internet ? **Enregistrer seulement** garde votre travail sur l'ordinateur ; **Envoyer** le mettra sur GitHub plus tard."]]),
 ("depots", "Choisir, ajouter ou créer un dépôt", [
  "L'écran d'accueil liste vos dépôts. Depuis un dépôt ouvert, revenez-y avec **Changer**, à côté du nom du dépôt.",
  [("Chercher un dépôt", "Tapez quelques lettres pour filtrer la liste, puis cliquez sur un dépôt pour l'ouvrir."),
   ("+ Ajouter un dépôt › Depuis mon ordinateur", "Un dossier déjà présent sur votre ordinateur, suivi par Git ou non."),
   ("+ Ajouter un dépôt › Depuis GitHub ou un autre serveur", "Copie sur votre ordinateur un dépôt en ligne, à partir de son adresse."),
   ("+ Ajouter un dépôt › Créer un nouveau dépôt", "Un projet vide, avec le nom de votre choix. Cochez **Créer aussi ce dépôt sur GitHub**, puis choisissez **Privé** (vous seul) ou **Public** (tout le monde)."),
   ("Retirer ce projet de la liste", "Dans « Réglages du projet » : le projet disparaît de Sloop, mais **aucun fichier n'est effacé**.")],
  ("!", "Vous avez déjà des dépôts sur GitHub ? **Synchroniser avec GitHub**, dans la barre du haut, vous propose de les copier sur votre ordinateur en une fois.")]),
 ("haut", "La barre du haut", [
  "Cette barre bleu marine est toujours visible. De gauche à droite :",
  [("Sloop __VERSION__", "Le nom et le numéro de votre version de Sloop."),
   ("Dépôt ouvert · Changer", "Le dépôt affiché. **Changer** ouvre la liste de vos dépôts."),
   ("Synchroniser avec GitHub", "Récupère en une fois les dernières versions de **tous** vos dépôts, et peut copier sur votre ordinateur ceux que vous n'avez pas encore. La première fois, Sloop demande de vous connecter à GitHub et votre nom."),
   ("Lien GitHub", "Votre compte GitHub et le lien de ce dépôt avec GitHub (voir « Lien GitHub et comptes »)."),
   ("◐ (Thème)", "Les couleurs : automatique (comme Windows), clair ou sombre. Chaque clic passe au suivant."),
   ("⚙ (Réglages)", "Les réglages du dépôt ouvert (voir « Réglages du projet »)."),
   ("? (Aide)", "Ouvre cette aide. **F1** l'ouvre à la bonne section."),
   ("Français / English / Español", "La langue de Sloop.")],
  "Quand une nouvelle version de Sloop existe, une bande s'affiche sous cette barre : **Voir la nouvelle version**, **Plus tard** ou **Ne plus me prévenir pour cette version**."]),
 ("github", "Le cadre GitHub : envoyer, récupérer, suivre", [
  "Sous la barre du haut, le cadre bleu marine regroupe tout ce qui touche à votre dépôt **en ligne**.",
  [("GitHub (nuage)", "Ouvre la page du dépôt sur GitHub, à la branche en cours. Il s'active quand le dépôt est relié à GitHub."),
   ("Branches", "Ouvre la fenêtre des branches (voir « Les branches »)."),
   ("main (liste)", "La branche en cours. Choisissez-en une autre, **+ Nouvelle branche…** pour en créer une, ou **Gérer les branches…**."),
   ("Demandes de fusion (2)", "Pour un dépôt sur GitHub : les demandes ouvertes, avec leurs **vérifications** (réussies, échouées, en cours) et leur **relecture** (approuvée, changements demandés, en attente). **Ouvrir sur GitHub** permet de les lire ou de les accepter. Un point rose sur le bouton signale un problème."),
   ("Récupérer", "Reçoit ce qui a changé sur GitHub. Le chiffre, par exemple « Récupérer (2) », dit combien d'enregistrements vous attendent."),
   ("Envoyer (1)", "Ouvre la liste des enregistrements pas encore envoyés, avec leurs fichiers. Cochez ceux à envoyer (les plus anciens partent d'abord), puis **Envoyer**."),
   ("Vérifier le serveur", "Compare votre ordinateur avec GitHub et dit si tout y est (voir « Vérifier le serveur »)."),
   ("Actualiser", "Relit le dépôt et l'état de GitHub.")],
  "**Sloop vous tient au courant** :",
  ["Toutes les 20 minutes, il regarde s'il y a du nouveau sur GitHub et vous prévient (« 2 nouveaux enregistrements sont sur GitHub »). Il ne change rien à vos fichiers : c'est vous qui cliquez sur **Récupérer**.",
   "Toutes les 5 minutes, il suit vos demandes de fusion et vous prévient quand une vérification échoue, qu'une relecture ou une nouvelle demande arrive.",
   "Avant chaque envoi, il vérifie qu'aucun mot de passe ni fichier trop gros ne part (voir « Annuler, protéger et retrouver »)."]]),
 ("fichiers", "Écran « Fichiers du projet »", [
  "À quoi sert cet écran : voir et ranger les fichiers du projet, comme dans l'Explorateur Windows. À gauche, les dossiers principaux ; au centre, le contenu du dossier ouvert.",
  [("← → ↑", "Dossier précédent, suivant, ou dossier parent."),
   ("Chemin", "Où vous êtes. Cliquez dans le vide pour taper un chemin."),
   ("Rechercher dans…", "Trouve un fichier par son nom, dans tous les sous-dossiers."),
   ("Tout cocher / Vider la sélection", "Coche tous les éléments affichés, ou décoche tout."),
   ("Renommer", "Renomme l'élément coché (un seul à la fois)."),
   ("Supprimer", "**Retirer du dépôt seulement** (le fichier reste sur votre ordinateur, mais n'est plus suivi) ou **Supprimer du dépôt et de l'ordinateur** (il va dans la corbeille de l'application). Dans les deux cas, l'ancienne version reste dans l'historique."),
   ("Mettre à jour (3)", "Apparaît quand un fichier ajouté a changé là d'où il vient (deux flèches bleues à côté de son nom). Copie la nouvelle version dans le projet ; il reste à l'enregistrer."),
   ("Icônes / Détails", "Grandes icônes, ou liste avec l'état, l'origine, la date, le type et la taille. Glissez le bord d'un titre de colonne pour l'élargir ; un double-clic remet la largeur d'origine.")],
  "**Sur la même ligne que le chemin du dépôt**, trois boutons agissent sur votre ordinateur :",
  [("Enregistrer sur mon ordinateur", "Copie les éléments cochés vers un dossier de votre choix (une clé USB, par exemple). Rien n'est écrasé : une copie qui existe déjà devient « nom (2) »."),
   ("Récupérer des fichiers disparus", "Retrouve les fichiers supprimés dont l'historique garde une copie."),
   ("Ajouter des fichiers ou des dossiers", "Copie dans le projet des fichiers venant d'ailleurs sur votre ordinateur. Sloop retient d'où ils viennent.")],
  "**Trois gestes pratiques** :",
  ["**Double-cliquez sur un fichier** pour lire son contenu, avec le numéro de chaque ligne. **Ouvrir dans mon éditeur** et **Afficher dans l'Explorateur** l'ouvrent hors de Sloop.",
   "**Glissez des fichiers ou des dossiers** depuis l'Explorateur dans la fenêtre de Sloop : ils sont copiés dans le dossier affiché. Si un fichier existe déjà, Sloop demande avant de le remplacer et garde l'ancien dans la corbeille.",
   "**La colonne « État »** dit où en est chaque fichier : À jour, Modifié, Nouveau, Supprimé, Renommé, Conflit, ou Nouvelle version."],
  ("!", "Après avoir ajouté, renommé ou supprimé des fichiers, allez dans « Changements » pour les enregistrer : tant que ce n'est pas fait, rien n'est gardé dans l'historique.")]),
 ("changements", "Écran « Changements »", [
  "À quoi sert cet écran : relire ce que vous avez changé depuis le dernier enregistrement, puis l'enregistrer et l'envoyer. À gauche, la liste des fichiers ; à droite, ce qui a changé dans le fichier choisi.",
  ("1.", ["**Cliquez sur un fichier** : la bande « ✓ Fichier chargé » confirme lequel est affiché. Chaque ligne montre son numéro ; en vert ce qui est ajouté, en rouge ce qui est enlevé.",
          "**Choisissez ce qui part** : décochez un fichier entier, ou seulement certaines lignes (chaque ligne changée a sa case ; **Toutes les lignes** coche ou décoche tout le fichier). Ce qui n'est pas coché reste ici pour plus tard.",
          "**Écrivez le message** (voir la section suivante).",
          "**Enregistrer et envoyer**, ou **Enregistrer seulement** si vous enverrez plus tard."]),
  "**La liste des fichiers** :",
  ["Chaque fichier a sa case et son état : Modifié, Nouveau, Supprimé, Renommé ou Conflit. Le compteur dit par exemple « 2 sur 3 cochés ».",
   "**Tout cocher / Tout décocher** coche ou décoche toute la liste.",
   "Les suppressions ne sont **jamais cochées d'avance** : cochez-les vous-même si vous voulez qu'elles partent sur GitHub.",
   "Le **↺** au bout d'une ligne annule vos changements de ce fichier ; le **×** retire le fichier de la liste (il reste sur votre ordinateur).",
   "Double-cliquez sur un nom pour ouvrir le fichier dans votre éditeur."],
  "**Les boutons au-dessus du fichier affiché** :",
  [("Ouvrir / Afficher dans l'Explorateur", "Ouvre le fichier dans votre éditeur habituel, ou montre le dossier où il se trouve. Les scripts (.py, .bat…) s'ouvrent pour être modifiés, jamais lancés."),
   ("Côte à côte / Une colonne", "L'ancienne version à gauche, la nouvelle à droite ; **Une colonne** revient à l'affichage où l'on choisit les lignes."),
   ("Ignorer les espaces", "Cache les changements qui ne touchent que les espaces et les retraits, pour voir ceux qui comptent."),
   ("Plus de lignes autour / Tout le fichier", "Montre 10, puis 30 lignes autour de chaque changement, puis tout le fichier. **Affichage normal** revient aux 3 lignes habituelles."),
   ("Annuler mes changements", "Remet le fichier comme au dernier enregistrement, après confirmation. Votre version est copiée dans la corbeille de l'application."),
   ("Régler ce conflit…", "Apparaît pour un fichier en conflit (voir « Régler un conflit »).")],
  "**Pour une image** (PNG, JPG, GIF, WebP, SVG…), l'ancienne et la nouvelle version s'affichent côte à côte, avec leur taille. **Différences** les superpose : ce qui a changé apparaît en clair, le reste en noir.",
  ("!", "Pour cocher des lignes une par une, il faut l'affichage normal : une colonne, espaces compris, 3 lignes autour. Une note le rappelle quand ce n'est pas le cas.")]),
 ("message", "Écrire le message et ajouter des co-auteurs", [
  "Le message est ce que vous lirez dans six mois pour comprendre ce qui s'est passé. Prenez dix secondes pour le soigner.",
  [("Qu'avez-vous changé ?", "Sloop propose en gris un message détaillé : un résumé, puis une ligne par fichier (lignes ajoutées, modifiées ou enlevées, groupées comme « lignes 1 à 8, 12 »), et ce qui a changé dans le code (fonctions, variables, styles, titres, réglages…). Il suit les fichiers et les lignes que vous cochez."),
   ("Analyse des fichiers en cours… / ✓ Message prêt", "La pastille à côté du titre dit si le message proposé est encore en préparation ou s'il est complet."),
   ("Utiliser ce message", "Garde le message proposé. Vous pouvez ensuite le modifier."),
   ("Co-auteurs", "Ajoute les personnes qui ont travaillé avec vous : cochez-les dans la liste (celles qui ont déjà enregistré dans ce dépôt), ou écrivez « Nom <courriel> » puis **Ajouter**. Leurs noms s'affichent sous le message, avec un ✕ pour les retirer. GitHub les montre à côté de vous dans l'historique."),
   ("Enregistrer et envoyer", "Enregistre ce qui est coché, puis l'envoie sur GitHub. C'est le bouton de tous les jours. Raccourci : **Ctrl + Entrée**."),
   ("Enregistrer seulement", "Enregistre sur votre ordinateur sans envoyer.")],
  "**Exemples de bons messages** : « Ajoute la page contact », « Corrige l'adresse dans le pied de page », « Remplace le logo par la version bleue ». Évitez « modif » ou « test » : ils ne vous diront rien plus tard."]),
 ("historique", "Écran « Historique »", [
  "À quoi sert cet écran : retrouver tout ce qui a été enregistré, du plus récent au plus ancien, avec le message, l'auteur, la date et un court code.",
  ["**Le dessin à gauche** montre les branches : chaque point est un enregistrement, chaque couleur une branche ; deux traits qui se rejoignent montrent une fusion.",
   "**Les étiquettes** donnent le nom des branches : en bleu foncé sur votre ordinateur, en clair sur GitHub (par exemple « origin/main »).",
   "**La description complète** est affichée sous le titre de chaque enregistrement. Si elle est longue, cliquez sur « Voir tout le texte » pour la lire en entier, puis sur « Réduire le texte ».",
   "**La case de recherche** trouve un enregistrement par son message, son auteur ou le nom d'un fichier."],
  [("Annuler ce changement", "Crée un nouvel enregistrement qui défait celui-ci, même s'il est déjà sur GitHub. L'historique reste intact, et vous pouvez annuler l'annulation de la même façon."),
   ("Revenir à cette version", "Remet **tout le projet** comme il était à ce moment, après confirmation. Les fichiers ajoutés depuis vont dans la corbeille de l'application. Le retour apparaît ensuite dans « Changements » : enregistrez-le pour le garder.")],
  ("!", "Avant « Revenir à cette version », enregistrez ou mettez de côté vos changements en cours : sinon Sloop refuse, pour ne rien écraser.")]),
 ("branches", "Les branches", [
  "À quoi servent les branches : essayer une idée à part, sans toucher à la version principale. Quand l'idée est bonne, on la **fusionne** ; sinon, on supprime la branche.",
  ("1.", ["Cliquez sur **Branches** (ou **Ctrl + B**), puis **Nouvelle branche** et donnez-lui un nom, par exemple « nouveau-menu ».",
          "Travaillez et enregistrez comme d'habitude : tout va dans cette branche.",
          "Quand c'est prêt, revenez sur la branche principale (**Aller sur cette branche**), puis cliquez sur **Fusionner ici** à côté de votre branche."]),
  [("Aller sur cette branche", "Affiche les fichiers de cette branche."),
   ("Fusionner ici", "Ajoute le travail de cette branche à la branche actuelle, y compris les derniers changements faits sur GitHub : pas besoin de « Récupérer » avant. Ensuite, **Envoyer** met la fusion sur GitHub."),
   ("Demande de fusion sur GitHub", "Pour une branche déjà envoyée (autre que la principale) : ouvre la page GitHub où une autre personne pourra relire votre travail avant de l'accepter."),
   ("Renommer", "Change le nom de la branche. Le prochain envoi la met sur GitHub sous ce nom."),
   ("Supprimer", "Supprime la branche de l'ordinateur, et de GitHub si vous le confirmez. Sloop prévient si du travail serait perdu."),
   ("Supprimer les branches déjà fusionnées (3)", "En bas de la fenêtre : supprime d'un coup les branches dont tout le travail est déjà dans la branche actuelle. La branche principale n'est jamais touchée. Sloop demande s'il faut aussi les supprimer sur GitHub."),
   ("Récupérer cette branche / Supprimer sur GitHub", "Pour une branche qui existe seulement sur GitHub : la copier sur l'ordinateur, ou la supprimer en ligne.")],
  "Les étiquettes disent où en est chaque branche : actuelle, Déjà fusionnée, « 2 à envoyer », « 1 à recevoir », Pas encore sur GitHub.",
  ("!", "Avant de changer de branche ou de fusionner, enregistrez ou mettez de côté vos changements en cours. Une branche supprimée sur l'ordinateur revient avec **Ctrl + Z**.")]),
 ("outils", "Écran « Outils »", [
  "À quoi sert cet écran : les fonctions moins courantes, rangées en deux sous-menus. **Outils utiles** contient les cinq dont on a le plus souvent besoin ; **Outils avancés**, les autres. Sloop se souvient du dernier choisi.",
  ("!", "Avant toute opération qui change l'historique ou jette quelque chose, Sloop garde une copie. Tout se retrouve dans « Retrouver un travail perdu »."),
  "**Outils utiles** :",
  [("Corriger le dernier enregistrement", "Change son message ou y ajoute des fichiers oubliés, tant qu'il n'est pas envoyé. **Annuler cet enregistrement** le défait : ses changements reviennent dans « Changements »."),
   ("Mettre de côté", "Range vos changements en cours et remet le dossier au dernier enregistrement, par exemple pour changer de branche. **Remettre** les ramène ; **Jeter** les supprime (Sloop en garde une copie)."),
   ("Comparer deux versions d'un fichier", "**Choisir un fichier…**, puis deux versions (ou « Sur le disque, maintenant »), puis **Comparer**. Les boutons **Côte à côte**, **Ignorer les espaces**, **Plus de lignes autour** et **Affichage normal** marchent comme dans « Changements » ; les images s'affichent côte à côte. **Qui a écrit chaque ligne** montre l'auteur et la date de chaque ligne."),
   ("Enregistrer seulement une partie d'un fichier", "Cochez les lignes à enregistrer maintenant ; les autres restent dans « Changements »."),
   ("Retrouver un travail perdu", "Liste les copies faites par Sloop et les dernières actions. **Récupérer cette version** remet un état perdu dans une nouvelle branche, sans toucher à la branche actuelle.")],
  "**Outils avancés** :",
  [("Étiquettes", "Marquent une version importante (« v1.0 »). **Envoyer** met l'étiquette sur GitHub, où elle sert à publier une version (« Release »)."),
   ("Gros fichiers (Git LFS)", "GitHub refuse les fichiers de plus de 100 Mo. Ajoutez leur type (« *.mp4 ») pour qu'ils soient gardés à part, puis enregistrez le fichier « .gitattributes »."),
   ("Prendre un changement d'une autre branche", "Copie un seul enregistrement d'une autre branche dans la branche actuelle, sans tout fusionner."),
   ("Réorganiser les enregistrements pas encore envoyés", "Changez leurs messages, regroupez-les, changez leur ordre (↑ ↓) ou retirez-en un."),
   ("Trouver quand un problème est apparu", "Choisissez une version où tout marchait, puis **Commencer la recherche**. À chaque étape, testez et répondez **Ça marche**, **Ça ne marche pas** ou **Je ne peux pas tester**. Sloop trouve l'enregistrement fautif, puis remet tout comme avant."),
   ("Sous-projets", "Placent un autre projet GitHub dans un dossier de celui-ci."),
   ("Dossiers de travail", "Ouvrent une autre branche dans un autre dossier, pour travailler sur deux branches en même temps.")]]),
 ("annuler", "Annuler, protéger et retrouver", [
  "Sloop est construit pour qu'une erreur ne coûte jamais votre travail. Voici, du plus simple au plus complet, comment revenir en arrière.",
  ("1.", ["**Ctrl + Z** (ou **↶ Annuler** dans le message qui suit une action) défait la dernière action : un enregistrement, une correction, une fusion, une récupération, une suppression de fichiers, de branches ou d'étiquette, un renommage, un changement de branche, une mise de côté, des fichiers glissés. **Maj + Ctrl + Z** (ou **↷ Refaire**) la refait.",
          "**Annuler mes changements** (ou **↺**) dans « Changements » remet un fichier comme au dernier enregistrement.",
          "**Annuler ce changement** dans « Historique » défait un ancien enregistrement, même s'il est déjà sur GitHub.",
          "**Récupérer des fichiers disparus** ramène les fichiers supprimés qui avaient été enregistrés.",
          "**Outils › Retrouver un travail perdu** retrouve les copies de sécurité que Sloop fait avant chaque opération risquée."]),
  ("!", "Ce qui est déjà envoyé sur GitHub ne se défait pas avec Ctrl + Z, car d'autres personnes ont pu le recevoir. Sloop le dit et vous propose « Historique › Annuler ce changement »."),
  "**Ce que Sloop vérifie pour vous** :",
  [("Avant chaque envoi", "Sloop cherche les mots de passe, les clés (GitHub, Google, Amazon…), les fichiers comme « .env » et les fichiers de plus de 100 Mo. S'il en trouve, une bande rouge s'affiche : **Retirer ce fichier des envois** l'enlève (il reste sur votre ordinateur), ou cochez **J'ai vérifié : envoyer quand même**."),
   ("La corbeille de l'application", "Tout ce que Sloop supprime ou remplace y est copié d'abord. Le message qui suit l'action donne son emplacement."),
   ("Arrêter", "Le bouton de la bulle bleue interrompt un envoi, une récupération ou une copie. Une copie arrêtée ne laisse pas de dossier à moitié rempli.")],
  ("!", "Un mot de passe est déjà parti sur GitHub ? Changez-le tout de suite : le retirer ensuite ne suffit pas, d'autres ont pu le copier.")]),
 ("conflit", "Régler un conflit", [
  "Un conflit arrive quand la même partie d'un fichier a changé à deux endroits, par exemple sur votre ordinateur et sur GitHub. Ce n'est pas une panne : Sloop vous demande simplement de choisir.",
  ("1.", ["Dans « Changements », cliquez sur le fichier marqué « Conflit », puis sur **Régler ce conflit…**.",
          "La fenêtre montre les deux versions, côte à côte. Choisissez **Garder ma version**, **Garder la version reçue** ou **Garder les deux** (l'une après l'autre).",
          "Vous préférez mélanger à la main ? Corrigez le fichier dans votre éditeur, puis **J'ai corrigé le fichier moi-même**.",
          "Quand tous les conflits sont réglés, enregistrez : la fusion est terminée."]),
  ("!", "Vous préférez tout laisser tomber ? **Annuler la fusion en cours**, à côté du chemin du dépôt, remet tout comme avant la fusion.")]),
 ("disparus", "Récupérer des fichiers disparus", [
  "Un fichier a disparu du projet ? S'il avait été enregistré au moins une fois, il se retrouve.",
  ("1.", ["Dans « Fichiers du projet », cliquez sur **Récupérer des fichiers disparus**.",
          "Pour chaque fichier, Sloop dit quand et pourquoi il a disparu.",
          "Cochez ceux que vous voulez (ou **Tout cocher**), puis **Récupérer ces fichiers**."]),
  "Les fichiers reviennent au même endroit. Enregistrez-les ensuite dans « Changements ».",
  ("!", "Un fichier jamais enregistré ne peut pas être récupéré par l'historique. Regardez alors dans la corbeille de l'application… et enregistrez souvent.")]),
 ("serveur", "Vérifier le serveur", [
  "Ce bouton répond à la question « Tout mon travail est-il bien sur GitHub ? ». Le titre de la fenêtre donne la réponse :",
  [("Tout est bien sur le serveur", "Rien à faire."),
   ("3 éléments ne sont pas sur le serveur", "La liste montre chaque élément absent et pourquoi. Cochez-les (ou **Tout cocher**), puis **Envoyer**."),
   ("Vos fichiers sont sur une autre branche", "GitHub affiche d'abord une autre branche que la vôtre. **Tout mettre sur cette branche** réunit vos fichiers avec celle que GitHub montre.")],
  "**Voir sur GitHub** ouvre la page du dépôt ; **Fermer** ferme la fenêtre."]),
 ("lien", "Lien GitHub et comptes", [
  "Le bouton **Lien GitHub** ouvre la fenêtre « Lien avec GitHub », en deux parties.",
  [("Votre compte", "**Se connecter à GitHub** : une fenêtre GitHub s'ouvre ; Sloop ne voit et ne garde jamais votre mot de passe. **Changer de compte** ou **Se déconnecter** au besoin."),
   ("Ce dépôt › Dépôt sur GitHub", "Tapez compte/nom (par exemple `nordily/mon-site`) ou collez l'adresse complète."),
   ("Enregistrer le lien", "Relie le dépôt à cette adresse."),
   ("Tester le lien", "Vérifie que l'adresse répond et que vous avez le droit d'envoyer."),
   ("Créer sur GitHub", "Crée le dépôt en ligne pour vous, privé ou public."),
   ("Délier", "Coupe le lien. Rien n'est effacé, ni sur votre ordinateur ni sur GitHub.")],
  "**Plusieurs comptes GitHub ?** (par exemple un compte personnel et un compte d'entreprise) Indiquez le compte à utiliser dans **Réglages du projet › Compte GitHub pour ce projet**. Chaque projet peut ainsi avoir le sien."]),
 ("reglages", "Réglages du projet", [
  "Le bouton ⚙ ouvre « Réglages du projet », pour le dépôt ouvert.",
  [("Nom affiché dans l'application", "Le nom montré dans Sloop. Le dossier n'est pas renommé."),
   ("Adresse du dépôt sur GitHub ou un autre serveur", "La même adresse que dans « Lien GitHub »."),
   ("Votre nom / Votre courriel", "Apparaissent dans l'historique comme auteur de vos enregistrements."),
   ("Répertoire de sauvegarde", "Le dossier où « Enregistrer sur mon ordinateur » s'ouvre toujours pour ce projet (**Parcourir** pour le choisir). Vide : le dernier dossier utilisé."),
   ("Compte GitHub pour ce projet", "Le compte à utiliser pour ce projet seulement, si vous en avez plusieurs ; Sloop propose ceux déjà connectés sur l'ordinateur. Vide : votre compte habituel. Au prochain envoi, une fenêtre peut s'ouvrir pour vous connecter à ce compte."),
   ("Créer ce dépôt sur GitHub", "Apparaît si le dépôt n'est pas encore relié : l'adresse est remplie pour vous."),
   ("Retirer ce projet de la liste", "Le projet disparaît de Sloop, sans effacer de fichier.")],
  "**Enregistrer** garde les réglages ; **Annuler** ferme sans rien changer.",
  "**En bas de la fenêtre**, le cadre « Préférences de Sloop » regroupe les réglages valables pour tous vos projets : fenêtres guide, nouveautés sur GitHub toutes les 20 minutes, nouvelles versions de Sloop. Voir « Vos préférences »."]),
 ("preferences", "Vos préférences", [
  "Ces réglages valent pour tous vos projets. Ils sont en bas de la fenêtre **Réglages du projet** (bouton ⚙ en haut), dans le cadre « Préférences de Sloop ». Depuis cette aide, le bouton **Préférences…** les ouvre. Une case cochée ou décochée s'applique tout de suite.",
  [("Fenêtres guide", "La première fois que vous ouvrez une page ou une fenêtre, une fenêtre guide explique ses fonctions. Glissez son titre pour la déplacer ; un double-clic la remet au centre. Pour la revoir : le bouton **?** de chaque fenêtre, ou **Guide de cette page**. Pour les afficher ou les masquer : le bouton **Fenêtres guide**, à droite des onglets."),
   ("Thème ◐", "Automatique (comme Windows), clair ou sombre."),
   ("Langue", "Français, English ou Español, en haut à droite."),
   ("Prévenir quand une nouvelle version de Sloop existe", "Dans les préférences. **Vérifier maintenant** regarde tout de suite."),
   ("Regarder sur GitHub toutes les 20 minutes s'il y a du nouveau", "Dans les préférences. Décochez pour que Sloop ne regarde que lorsque vous cliquez sur « Récupérer » ou « Actualiser ».")]]),
 ("vscode", "Sloop dans Visual Studio Code", [
  "L'extension Sloop met Sloop à l'intérieur de VS Code : vous écrivez votre code, et au même endroit vous voyez ce qui a changé, vous choisissez quoi garder et vous l'envoyez sur GitHub. Le même Sloop fait le travail : même message proposé, même corbeille, mêmes réglages.",
  ("1.", ["**Installer** : sortez Sloop-x.y.z.vsix du fichier Sloop-extension-VSCode.zip. Dans VS Code : **Extensions** (Ctrl + Maj + X) › les trois points **…** › **Installer à partir de VSIX…**, choisissez le fichier, puis **Recharger**.",
          "**Ouvrir Sloop** : le **voilier** dans la barre de gauche › **Ouvrir Sloop**, ou **Ctrl + Alt + S**, ou **Sloop** dans la barre du bas. Sloop s'ouvre dans un onglet ; tout ce guide s'y applique.",
          "**Au premier lancement**, Sloop propose de cacher le Git intégré de VS Code pour n'avoir qu'une liste. Pour revenir en arrière : commande **Sloop : Remettre le Git de VS Code** (Ctrl + Maj + P)."]),
  "**Le chemin d'un changement** : vous tapez (les couleurs apparaissent), vous sauvegardez (Ctrl + S), vous enregistrez, vous envoyez. Le bouton **✓** de « Contrôle de code source » fait les deux dernières étapes d'un seul clic.",
  [("Contrôle de code source (Ctrl + Maj + G)", "Le message proposé par Sloop, à réécrire si vous voulez, et les boutons : ✓ enregistrer et envoyer ; **…** › Enregistrer seulement, Envoyer, Récupérer."),
   ("Sloop : Changements", "Chaque fichier et chaque ligne changés, avec une case : coché part dans le prochain enregistrement, décoché attend le suivant. Clic sur une ligne : VS Code la montre. **↩** : la remet comme avant."),
   ("Les couleurs de l'éditeur", "Vert = ligne ajoutée ; jaune = modifiée, avec « ◂ avant : … » à droite ; trait rouge = une ligne enlevée juste au-dessus ; fond rouge = ligne effacée (vide)."),
   ("Remettre une ligne", "Le lien **↩ Remettre comme avant** au-dessus de la ligne, la bulle, **Ctrl + Alt + Z**, ou clic droit. Rien n'est sauvegardé : Ctrl + Z l'annule."),
   ("Sloop : Derniers enregistrements", "Les derniers enregistrements, avec l'auteur et la date. Nuage jaune = pas encore envoyé. Le bouton liste numérotée choisit combien en voir. Clic sur un fichier : maintenant à gauche, l'enregistrement à droite."),
   ("Les lettres de l'Explorateur", "N nouveau, M modifié, S supprimé, R renommé, C conflit."),
   ("Ouvrir dans mon éditeur", "Dans VS Code, le fichier s'ouvre dans un onglet de VS Code.")],
  ("!", "Sloop lit les fichiers **sur le disque**. Un changement pas encore sauvegardé dans VS Code n'apparaît pas dans l'onglet Sloop : une note jaune le rappelle. Faites **Ctrl + S**, puis revenez."),
  "**Réglages** : Fichier › Préférences › Paramètres, tapez « sloop » (dans VS Code ou dans le navigateur, surlignage, liens ↩, nombre d'enregistrements montrés, Python à utiliser). **Aide dans VS Code** : le bouton **?** de chaque liste Sloop, celui de Contrôle de code source et le lien **? Aide** de la bulle d'une ligne colorée ouvrent le guide illustré complet, directement à la bonne partie ; **F1** dans une liste Sloop fait de même. Cette page-ci : commande **Sloop : Aide de Sloop (F1 dans Sloop)**."]),
 ("probleme", "Si quelque chose ne va pas", [
  "Les messages de Sloop disent toujours quoi faire. Voici les cas les plus fréquents.",
  [("« Pas connecté à GitHub » / « Connexion refusée »", "**Lien GitHub › Se connecter à GitHub**. Si vous avez plusieurs comptes, vérifiez **Compte GitHub pour ce projet** dans les réglages."),
   ("« Le serveur contient des changements que vous n'avez pas »", "Cliquez sur **Récupérer**, puis à nouveau sur **Envoyer**."),
   ("« Pas encore d'adresse distante »", "Cliquez sur **Lien GitHub** pour relier le dépôt. Un clic sur **Envoyer** ou **Récupérer** vous le propose aussi."),
   ("Un fichier est marqué « Conflit »", "Voir « Régler un conflit »."),
   ("« Des fichiers non enregistrés seraient écrasés »", "Enregistrez vos changements, ou mettez-les de côté (Outils), puis recommencez."),
   ("Une action est trop longue", "Cliquez sur **Arrêter** dans la bulle bleue. Rien n'est abîmé ; recommencez quand la connexion est meilleure."),
   ("Windows dit qu'il y a une menace", "C'est une fausse alerte, fréquente avec les petits logiciels sans signature. Prenez plutôt « Sloop-Windows-dossier.zip » sur la page de la version, décompressez-le et lancez Sloop.exe."),
   ("« L'application est arrêtée »", "Relancez Sloop ; vous pouvez fermer la page."),
   ("« Session expirée »", "Rechargez la page (touche **F5**).")],
  ("!", "Une erreur inattendue ? Le message contient un « Détail de Git » : copiez-le si vous demandez de l'aide.")]),
 ("raccourcis", "Raccourcis clavier", [
  "Ils marchent quand aucune fenêtre n'est ouverte par-dessus. Sur Mac, utilisez Cmd à la place de Ctrl. **Ctrl + /** ouvre cette liste.",
  [("Ctrl + Z", "Annuler la dernière action (sauf quand vous écrivez dans un champ : il annule alors votre texte)."),
   ("Maj + Ctrl + Z ou Ctrl + Y", "Refaire l'action annulée."),
   ("Ctrl + 1, 2, 3, 4", "Fichiers du projet, Changements, Historique, Outils."),
   ("Ctrl + G", "Aller au champ « Qu'avez-vous changé ? »."),
   ("Ctrl + Entrée", "Dans ce champ : enregistrer et envoyer."),
   ("Ctrl + P / Maj + Ctrl + P", "Envoyer sur GitHub / Récupérer depuis GitHub."),
   ("Ctrl + B", "Fenêtre des branches."),
   ("Maj + Ctrl + F", "Dossier du projet dans l'Explorateur."),
   ("↑ ↓, Entrée, Retour arrière", "Dans les fichiers : passer d'un fichier à l'autre, ouvrir, revenir au dossier parent."),
   ("Ctrl + clic / Maj + clic", "Cocher plusieurs fichiers / une suite de fichiers."),
   ("F1", "Aide à la section de l'écran où vous êtes."),
   ("Échap", "Fermer la fenêtre ouverte.")]]),
]


GEN = [
 ("debut", "Welcome to Sloop", [
  "Sloop keeps your files safe on GitHub, without a single command to type. This guide starts from zero: read “Words to know” and “First steps”, then come back here whenever you look for a specific button.",
  ("!", "No worries: with Sloop, almost everything can be undone. **Ctrl + Z** undoes the last action, and anything deleted goes first through the **app's own trash**."),
  "**How it works, in one picture**: your work goes through three places.",
  ("1.", ["**Your folder**: the files you work on, as usual.",
          "**Your saves**: when you click “Save”, Sloop keeps a snapshot of your files on your computer, with a message.",
          "**GitHub**: when you click “Push”, those snapshots go online. They are safe, and others can work with you."]),
  "The other way round, **Pull** brings to your computer what changed on GitHub.",
  "**What you need**:",
  ["**Git**, installed on the computer (free, at git-scm.com). You will never use it yourself: Sloop takes care of it.",
   "A **GitHub account** (free), to put your files online.",
   "Sloop opens in your browser, but everything happens on your computer: nobody else can reach it. Closing the tab stops Sloop."],
  ("!", "**Do you use Visual Studio Code?** The Sloop extension (file Sloop-x.y.z.vsix) opens Sloop in a VS Code tab, on your folder: the **Sloop** icon in the left bar, the **Sloop** button in the status bar, or **Ctrl + Alt + S**. In “Source Control”, Sloop also has its list: changed files, the proposed message, Save and push; and coloured letters next to files in the Explorer. In the editor, changed lines are highlighted: green added, yellow modified, red removed."),
  "**Help along the way**:",
  ["**Guide windows** explain each page the first time you open it (see “Your preferences”).",
   "Hover over a button: a **tooltip** says what it does.",
   "**F1** opens this help right at the section of the screen you are on.",
   "During a long action (push, pull, copy), a **blue bubble** in the middle of the window says what Sloop is doing. Its **Stop** button interrupts it without damaging anything."]]),
 ("mots", "Words to know", [
  "Sloop uses few technical words. Here they are, from the most common to the rarest.",
  [("Repository (or project)", "A folder followed by Sloop, for example “Cottage-site”. Sloop keeps the history of everything that happens in it."),
   ("Save", "Keep a snapshot of your files on your computer, with a message saying what you changed. A save does not go online by itself."),
   ("Push", "Put your saves on GitHub."),
   ("Pull", "Get on your computer what changed on GitHub (for example someone else's work)."),
   ("History", "The list of all saves, newest first. You can always go back to them."),
   ("Branch", "A parallel version of the project, to try an idea without touching the main version (often called `main`)."),
   ("Merge", "Add a branch's work into another one."),
   ("Conflict", "The same line of a file was changed in two different ways. Sloop asks you which one to keep."),
   ("Pull request", "On GitHub, a request to add a branch to the main branch, after review by someone else."),
   ("Tag", "A name put on an important version, for example “v1.0”."),
   ("App's own trash", "The folder where Sloop keeps a copy of everything it deletes or replaces. Nothing in it is deleted for good.")]]),
 ("premiers", "First steps: your first push", [
  "Follow these steps once. After that, everyday work takes only two clicks.",
  ("1.", ["**Add your folder**: on the home screen, click **+ Add a repository**, then **From my computer**, and choose your project folder.",
          "**Check your name and email**: Sloop asks for them the first time. They go with each of your saves.",
          "**Link the folder to GitHub**: click **GitHub link**, then **Sign in to GitHub** (a GitHub window opens; Sloop never sees your password). Then click **Create on GitHub** to create the online repository, private or public.",
          "**Open the “Changes” tab**: all your files are there, ticked and marked “New”.",
          "**Write a message**, for example “First version of the site”, or click **Use this message** to keep the one Sloop suggests.",
          "**Click “Save and push”**. When the green message appears, your files are on GitHub."]),
  ("!", "Made a mistake? Click **↶ Undo** in the message after the action, or press **Ctrl + Z**, as long as nothing has gone to GitHub.")]),
 ("jour", "Everyday work", [
  "Once the project is linked to GitHub, the routine is four steps.",
  ("1.", ["**When you start**: click **Pull**, especially if someone else works on the project. (Sloop also checks by itself every 20 minutes and tells you when there is something new.)",
          "**Work** in your files as usual, with your usual programs.",
          "**In “Changes”**, click each file to check what changed: green is added, red is removed.",
          "**Write a message** saying what you did, then **Save and push** (or **Ctrl + Enter**)."]),
  "**Good habits**:",
  ["Save often, in small steps: one save = one idea. It is easier to read and to undo.",
   "A good message starts with a verb and says “what”: “Add the contact page”, “Fix the package price”.",
   "No Internet? **Save only** keeps your work on the computer; **Push** will put it on GitHub later."]]),
 ("depots", "Pick, add or create a repository", [
  "The home screen lists your repositories. From an open repository, go back to it with **Change**, next to the repository name.",
  [("Search repositories", "Type a few letters to filter the list, then click a repository to open it."),
   ("+ Add a repository › From my computer", "A folder already on your computer, followed by Git or not."),
   ("+ Add a repository › From GitHub or another server", "Copies an online repository to your computer, from its address."),
   ("+ Add a repository › Create a new repository", "An empty project, with the name you choose. Tick **Also create this repository on GitHub**, then choose **Private** (only you) or **Public** (everyone)."),
   ("Remove this project from the list", "In “Project settings”: the project disappears from Sloop, but **no file is deleted**.")],
  ("!", "Already have repositories on GitHub? **Sync with GitHub**, in the top bar, offers to copy them all to your computer at once.")]),
 ("haut", "The top bar", [
  "This navy bar is always visible. From left to right:",
  [("Sloop __VERSION__", "The name and number of your version of Sloop."),
   ("Current repository · Change", "The repository shown. **Change** opens the list of your repositories."),
   ("Sync with GitHub", "Pulls the latest versions of **all** your repositories at once, and can copy to your computer the ones you don't have yet. The first time, Sloop asks you to sign in to GitHub and for your name."),
   ("GitHub link", "Your GitHub account and this repository's link with GitHub (see “GitHub link and accounts”)."),
   ("◐ (Theme)", "The colours: automatic (like Windows), light or dark. Each click moves to the next."),
   ("⚙ (Settings)", "The settings of the open repository (see “Project settings”)."),
   ("? (Help)", "Opens this help. **F1** opens it at the right section."),
   ("Français / English / Español", "Sloop's language.")],
  "When a new version of Sloop exists, a band appears under this bar: **See the new version**, **Later** or **Don't remind me about this version**."]),
 ("github", "The GitHub group: push, pull, follow", [
  "Under the top bar, the navy group holds everything about your **online** repository.",
  [("GitHub (cloud)", "Opens the repository page on GitHub, at the current branch. It turns on when the repository is linked to GitHub."),
   ("Branches", "Opens the branches window (see “Branches”)."),
   ("main (list)", "The current branch. Choose another, **+ New branch…** to create one, or **Manage branches…**."),
   ("Pull requests (2)", "For a repository on GitHub: the open requests, with their **checks** (passed, failed, running) and their **review** (approved, changes requested, waiting). **Open on GitHub** lets you read or accept them. A pink dot on the button signals a problem."),
   ("Pull", "Gets what changed on GitHub. The number, for example “Pull (2)”, says how many saves are waiting for you."),
   ("Push (1)", "Opens the list of saves not pushed yet, with their files. Tick the ones to push (the oldest go first), then **Push**."),
   ("Check server", "Compares your computer with GitHub and says whether everything is there (see “Check server”)."),
   ("Refresh", "Reads the repository and GitHub's state again.")],
  "**Sloop keeps you informed**:",
  ["Every 20 minutes, it checks GitHub for anything new and tells you (“2 new saves are on GitHub”). It changes nothing in your files: you click **Pull** yourself.",
   "Every 5 minutes, it follows your pull requests and tells you when a check fails, or a review or a new request arrives.",
   "Before each push, it checks that no password or oversized file is leaving (see “Undo, protect and find”)."]]),
 ("fichiers", "The “Project files” screen", [
  "What this screen is for: seeing and organising the project's files, as in Windows Explorer. On the left, the main folders; in the middle, the content of the open folder.",
  [("← → ↑", "Previous folder, next folder, or parent folder."),
   ("Path", "Where you are. Click in the empty space to type a path."),
   ("Search in…", "Finds a file by name, in all subfolders."),
   ("Tick all / Clear selection", "Ticks every item shown, or unticks everything."),
   ("Rename", "Renames the ticked item (one at a time)."),
   ("Delete", "**Remove from the repository only** (the file stays on your computer, but is no longer followed) or **Delete from the repository and the computer** (it goes to the app's own trash). Either way, the old version stays in the history."),
   ("Update (3)", "Appears when an added file changed where it comes from (two blue arrows next to its name). Copies the new version into the project; it still has to be saved."),
   ("Icons / Details", "Large icons, or a list with status, origin, date, type and size. Drag the edge of a column title to widen it; a double-click restores the original width.")],
  "**On the same line as the repository path**, three buttons act on your computer:",
  [("Save to my computer", "Copies the ticked items to a folder of your choice (a USB stick, for example). Nothing is overwritten: an existing copy becomes “name (2)”."),
   ("Recover missing files", "Finds deleted files that the history still has a copy of."),
   ("Add files or folders", "Copies into the project files from elsewhere on your computer. Sloop remembers where they come from.")],
  "**Three handy moves**:",
  ["**Double-click a file** to read its content, with each line's number. **Open in my editor** and **Show in Explorer** open it outside Sloop.",
   "**Drag files or folders** from Explorer into the Sloop window: they are copied into the folder shown. If a file already exists, Sloop asks before replacing it and keeps the old one in the trash.",
   "**The “Status” column** says where each file stands: Up to date, Modified, New, Deleted, Renamed, Conflict, or New version."],
  ("!", "After adding, renaming or deleting files, go to “Changes” to save them: until then, nothing is kept in the history.")]),
 ("changements", "The “Changes” screen", [
  "What this screen is for: reviewing what you changed since the last save, then saving and pushing it. On the left, the list of files; on the right, what changed in the chosen file.",
  ("1.", ["**Click a file**: the “✓ File loaded” band confirms which one is shown. Each line shows its number; green is added, red is removed.",
          "**Choose what goes**: untick a whole file, or only some lines (each changed line has its box; **All lines** ticks or unticks the whole file). Whatever is not ticked stays here for later.",
          "**Write the message** (see the next section).",
          "**Save and push**, or **Save only** if you will push later."]),
  "**The list of files**:",
  ["Each file has its box and its status: Modified, New, Deleted, Renamed or Conflict. The counter says, for example, “2 of 3 ticked”.",
   "**Tick all / Untick all** ticks or unticks the whole list.",
   "Deletions are **never ticked in advance**: tick them yourself if you want them to reach GitHub.",
   "The **↺** at the end of a row undoes your changes to that file; the **×** takes the file off the list (it stays on your computer).",
   "Double-click a name to open the file in your editor."],
  "**The buttons above the file shown**:",
  [("Open / Show in Explorer", "Opens the file in your usual editor, or shows the folder it is in. Scripts (.py, .bat…) open for editing, never run."),
   ("Side by side / One column", "The old version on the left, the new one on the right; **One column** goes back to the view where you choose lines."),
   ("Ignore spaces", "Hides changes that only touch spaces and indentation, to see the ones that matter."),
   ("More lines around / Whole file", "Shows 10, then 30 lines around each change, then the whole file. **Normal view** goes back to the usual 3 lines."),
   ("Undo my changes", "Puts the file back as it was at the last save, after confirming. Your version is copied to the app's own trash."),
   ("Resolve this conflict…", "Appears for a file in conflict (see “Resolve a conflict”).")],
  "**For an image** (PNG, JPG, GIF, WebP, SVG…), the old and new versions are shown side by side, with their size. **Differences** lays one over the other: what changed shows up light, the rest black.",
  ("!", "To tick lines one by one, you need the normal view: one column, spaces included, 3 lines around. A note reminds you when that is not the case.")]),
 ("message", "Write the message and add co-authors", [
  "The message is what you will read in six months to understand what happened. Take ten seconds to get it right.",
  [("What did you change?", "Sloop suggests a detailed message in grey: a summary, then one line per file (lines added, modified or removed, grouped like “lines 1 to 8, 12”), and what changed in the code (functions, variables, styles, headings, settings…). It follows the files and lines you tick."),
   ("Analysing the files… / ✓ Message ready", "The badge next to the title says whether the suggested message is still being prepared or is complete."),
   ("Use this message", "Keeps the suggested message. You can then edit it."),
   ("Co-authors", "Adds the people who worked with you: tick them in the list (those who already saved in this repository), or type “Name <email>” then **Add**. Their names appear under the message, with a ✕ to remove them. GitHub shows them next to you in the history."),
   ("Save and push", "Saves what is ticked, then pushes it to GitHub. This is the everyday button. Shortcut: **Ctrl + Enter**."),
   ("Save only", "Saves on your computer without pushing.")],
  "**Examples of good messages**: “Add the contact page”, “Fix the address in the footer”, “Replace the logo with the blue version”. Avoid “changes” or “test”: they will tell you nothing later."]),
 ("historique", "The “History” screen", [
  "What this screen is for: finding everything that was saved, newest first, with the message, the author, the date and a short code.",
  ["**The drawing on the left** shows the branches: each dot is a save, each colour a branch; two lines that join show a merge.",
   "**The labels** give branch names: dark blue on your computer, light on GitHub (for example “origin/main”).",
   "**The full description** is shown under the title of each save. If it is long, click “Show the full text” to read all of it, then “Show less”.",
   "**The search box** finds a save by its message, its author or a file name."],
  [("Undo this change", "Creates a new save that undoes this one, even if it is already on GitHub. The history stays intact, and you can undo the undo the same way."),
   ("Go back to this version", "Puts **the whole project** back as it was at that moment, after confirming. Files added since go to the app's own trash. The change then appears in “Changes”: save it to keep it.")],
  ("!", "Before “Go back to this version”, save or set aside your current changes: otherwise Sloop refuses, so as not to overwrite anything.")]),
 ("branches", "Branches", [
  "What branches are for: trying an idea on the side, without touching the main version. When the idea is good, you **merge** it; otherwise, you delete the branch.",
  ("1.", ["Click **Branches** (or **Ctrl + B**), then **New branch** and give it a name, for example “new-menu”.",
          "Work and save as usual: everything goes into that branch.",
          "When it is ready, go back to the main branch (**Switch to this branch**), then click **Merge here** next to your branch."]),
  [("Switch to this branch", "Shows the files of this branch."),
   ("Merge here", "Adds this branch's work to the current branch, including the latest changes made on GitHub: no need to “Pull” first. Then **Push** puts the merge on GitHub."),
   ("Pull request on GitHub", "For a branch already pushed (other than the main one): opens the GitHub page where someone else can review your work before accepting it."),
   ("Rename", "Changes the branch name. The next push puts it on GitHub under that name."),
   ("Delete", "Deletes the branch from the computer, and from GitHub if you confirm. Sloop warns you if work would be lost."),
   ("Delete branches already merged (3)", "At the bottom of the window: deletes at once the branches whose work is all in the current branch already. The main branch is never touched. Sloop asks whether to delete them on GitHub too."),
   ("Get this branch / Delete on GitHub", "For a branch that exists only on GitHub: copy it to the computer, or delete it online.")],
  "The labels say where each branch stands: current, Already merged, “2 to push”, “1 to pull”, Not on GitHub yet.",
  ("!", "Before switching branches or merging, save or set aside your current changes. A branch deleted on the computer comes back with **Ctrl + Z**.")]),
 ("outils", "The “Tools” screen", [
  "What this screen is for: the less common functions, in two sub-menus. **Useful tools** holds the five you need most often; **Advanced tools**, the others. Sloop remembers the last one chosen.",
  ("!", "Before any operation that changes the history or throws something away, Sloop keeps a copy. Everything can be found in “Recover lost work”."),
  "**Useful tools**:",
  [("Fix the last save", "Changes its message or adds forgotten files, as long as it is not pushed. **Undo this save** undoes it: its changes come back to “Changes”."),
   ("Set aside", "Puts your current changes away and returns the folder to the last save, for example to switch branches. **Put back** brings them back; **Discard** deletes them (Sloop keeps a copy)."),
   ("Compare two versions of a file", "**Choose a file…**, then two versions (or “On disk, now”), then **Compare**. The **Side by side**, **Ignore spaces**, **More lines around** and **Normal view** buttons work as in “Changes”; images are shown side by side. **Who wrote each line** shows the author and date of each line."),
   ("Save only part of a file", "Tick the lines to save now; the others stay in “Changes”."),
   ("Recover lost work", "Lists the copies made by Sloop and the latest actions. **Recover this version** puts a lost state into a new branch, without touching the current branch.")],
  "**Advanced tools**:",
  [("Tags", "Mark an important version (“v1.0”). **Push** puts the tag on GitHub, where it is used to publish a version (“Release”)."),
   ("Large files (Git LFS)", "GitHub refuses files over 100 MB. Add their type (“*.mp4”) so they are kept apart, then save the “.gitattributes” file."),
   ("Take a change from another branch", "Copies a single save from another branch into the current branch, without merging everything."),
   ("Reorganize the saves not pushed yet", "Change their messages, combine them, change their order (↑ ↓) or remove one."),
   ("Find when a problem appeared", "Choose a version where everything worked, then **Start the search**. At each step, test and answer **It works**, **It doesn't work** or **I can't test**. Sloop finds the faulty save, then puts everything back as before."),
   ("Subprojects", "Put another GitHub project inside a folder of this one."),
   ("Working folders", "Open another branch in another folder, to work on two branches at the same time.")]]),
 ("annuler", "Undo, protect and find", [
  "Sloop is built so that a mistake never costs you your work. Here, from the simplest to the most complete, is how to go back.",
  ("1.", ["**Ctrl + Z** (or **↶ Undo** in the message after an action) undoes the last action: a save, a fix, a merge, a pull, deleting files, branches or a tag, a rename, a branch switch, setting aside, dragged files. **Shift + Ctrl + Z** (or **↷ Redo**) redoes it.",
          "**Undo my changes** (or **↺**) in “Changes” puts a file back as it was at the last save.",
          "**Undo this change** in “History” undoes an old save, even if it is already on GitHub.",
          "**Recover missing files** brings back deleted files that had been saved.",
          "**Tools › Recover lost work** finds the safety copies Sloop makes before each risky operation."]),
  ("!", "What is already pushed to GitHub is not undone with Ctrl + Z, because other people may have received it. Sloop says so and suggests “History › Undo this change”."),
  "**What Sloop checks for you**:",
  [("Before each push", "Sloop looks for passwords, keys (GitHub, Google, Amazon…), files like “.env” and files over 100 MB. If it finds any, a red band appears: **Take this file out of the push** removes it (it stays on your computer), or tick **I have checked: push anyway**."),
   ("The app's own trash", "Everything Sloop deletes or replaces is copied there first. The message after the action gives its location."),
   ("Stop", "The button in the blue bubble interrupts a push, a pull or a copy. A stopped copy leaves no half-filled folder.")],
  ("!", "A password has already gone to GitHub? Change it right away: removing it afterwards is not enough, others may have copied it.")]),
 ("conflit", "Resolve a conflict", [
  "A conflict happens when the same part of a file changed in two places, for example on your computer and on GitHub. It is not a breakdown: Sloop simply asks you to choose.",
  ("1.", ["In “Changes”, click the file marked “Conflict”, then **Resolve this conflict…**.",
          "The window shows both versions, side by side. Choose **Keep my version**, **Keep the incoming version** or **Keep both** (one after the other).",
          "Prefer to mix them by hand? Fix the file in your editor, then **I fixed the file myself**.",
          "When all conflicts are resolved, save: the merge is done."]),
  ("!", "Rather drop it all? **Cancel the current merge**, next to the repository path, puts everything back as before the merge.")]),
 ("disparus", "Recover missing files", [
  "A file has disappeared from the project? If it was saved at least once, it can be found.",
  ("1.", ["In “Project files”, click **Recover missing files**.",
          "For each file, Sloop says when and why it disappeared.",
          "Tick the ones you want (or **Tick all**), then **Recover**."]),
  "The files come back to the same place. Then save them in “Changes”.",
  ("!", "A file that was never saved cannot be recovered from the history. Look in the app's own trash… and save often.")]),
 ("serveur", "Check server", [
  "This button answers the question “Is all my work really on GitHub?”. The window title gives the answer:",
  [("Everything is on the server", "Nothing to do."),
   ("3 items are not on the server", "The list shows each missing item and why. Tick them (or **Tick all**), then **Push**."),
   ("Your files are on another branch", "GitHub shows another branch first. **Move everything to this branch** brings your files together with the one GitHub shows.")],
  "**View on GitHub** opens the repository page; **Close** closes the window."]),
 ("lien", "GitHub link and accounts", [
  "The **GitHub link** button opens the “GitHub link” window, in two parts.",
  [("Your account", "**Sign in to GitHub**: a GitHub window opens; Sloop never sees nor keeps your password. **Switch account** or **Sign out** if needed."),
   ("This repository › Repository on GitHub", "Type account/name (for example `nordily/my-site`) or paste the full address."),
   ("Save link", "Links the repository to that address."),
   ("Test link", "Checks that the address answers and that you are allowed to push."),
   ("Create on GitHub", "Creates the online repository for you, private or public."),
   ("Unlink", "Cuts the link. Nothing is deleted, neither on your computer nor on GitHub.")],
  "**Several GitHub accounts?** (for example a personal one and a business one) Set the account to use in **Project settings › GitHub account for this project**. Each project can thus have its own."]),
 ("reglages", "Project settings", [
  "The ⚙ button opens “Project settings”, for the open repository.",
  [("Name shown in the app", "The name shown in Sloop. The folder is not renamed."),
   ("Repository address on GitHub or another server", "The same address as in “GitHub link”."),
   ("Your name / Your email", "Shown in the history as the author of your saves."),
   ("Backup folder", "The folder where “Save to my computer” always opens for this project (**Browse** to choose it). Empty: the last folder used."),
   ("GitHub account for this project", "The account to use for this project only, if you have several; Sloop suggests those already signed in on the computer. Empty: your usual account. On the next push, a window may open to sign you in to that account."),
   ("Create this repository on GitHub", "Appears if the repository is not linked yet: the address is filled in for you."),
   ("Remove this project from the list", "The project disappears from Sloop, without deleting any file.")],
  "**Save** keeps the settings; **Cancel** closes without changing anything.",
  "**At the bottom of the window**, the “Sloop preferences” frame holds the settings for all your projects: guide windows, news on GitHub every 20 minutes, new Sloop versions. See “Your preferences”."]),
 ("preferences", "Your preferences", [
  "These settings apply to all your projects. They are at the bottom of the **Project settings** window (⚙ button at the top), in the “Sloop preferences” frame. From this help, the **Preferences…** button opens them. Ticking or unticking a box takes effect right away.",
  [("Guide windows", "The first time you open a page or a window, a guide window explains its functions. Drag its title to move it; a double-click puts it back in the centre. To see it again: the **?** button of each window, or **Guide for this page**. To show or hide them: the **Guide windows** button, to the right of the tabs."),
   ("Theme ◐", "Automatic (like Windows), light or dark."),
   ("Language", "Français, English or Español, at the top right."),
   ("Tell me when a new version of Sloop exists", "In the preferences. **Check now** looks right away."),
   ("Check GitHub every 20 minutes for anything new", "In the preferences. Untick it so that Sloop only checks when you click “Pull” or “Refresh”.")]]),
 ("vscode", "Sloop in Visual Studio Code", [
  "The Sloop extension puts Sloop inside VS Code: you write your code and, in the same place, see what changed, choose what to keep and push it to GitHub. The same Sloop does the work: same suggested message, same trash, same settings.",
  ("1.", ["**Install**: take Sloop-x.y.z.vsix out of Sloop-extension-VSCode.zip. In VS Code: **Extensions** (Ctrl + Shift + X) › the three dots **…** › **Install from VSIX…**, choose the file, then **Reload**.",
          "**Open Sloop**: the **sailboat** in the left bar › **Open Sloop**, or **Ctrl + Alt + S**, or **Sloop** in the status bar. Sloop opens in a tab; this whole guide applies there.",
          "**On first launch**, Sloop offers to hide VS Code's built-in Git so there is only one list. To undo it: command **Sloop: Restore VS Code Git** (Ctrl + Shift + P)."]),
  "**The path of a change**: you type (the colours appear), you save the file (Ctrl + S), you save to history, you push. The **✓** button in “Source Control” does the last two steps in one click.",
  [("Source Control (Ctrl + Shift + G)", "The message suggested by Sloop, which you can rewrite, and the buttons: ✓ save and push; **…** › Save only, Push, Pull."),
   ("Sloop: Changes", "Every changed file and line, with a box: checked goes into the next save, unchecked waits for the following one. Click a line: VS Code shows it. **↩**: puts it back as before."),
   ("Editor colours", "Green = added line; yellow = modified, with “◂ before: …” on the right; red line = a line removed just above; red background = erased line (empty)."),
   ("Putting a line back", "The **↩ Put back as before** link above the line, the hover, **Ctrl + Alt + Z**, or right-click. Nothing is saved: Ctrl + Z undoes it."),
   ("Sloop: Latest saves", "The latest saves, with author and date. Yellow cloud = not pushed yet. The numbered-list button chooses how many to show. Click a file: now on the left, the save on the right."),
   ("Explorer letters", "A added, M modified, D deleted, R renamed, C conflict."),
   ("Open in my editor", "In VS Code, the file opens in a VS Code tab.")],
  ("!", "Sloop reads the files **on the disk**. A change not yet saved in VS Code does not show in the Sloop tab: a yellow note reminds you. Press **Ctrl + S**, then come back."),
  "**Settings**: File › Preferences › Settings, type “sloop” (in VS Code or in the browser, highlighting, ↩ links, number of saves shown, Python to use). **Help in VS Code**: the **?** button of each Sloop list, the one in Source Control and the **? Help** link in a coloured line's hover open the full illustrated guide right at the matching part; **F1** in a Sloop list does the same. This page: command **Sloop: Sloop help (F1 in Sloop)**."]),
 ("probleme", "If something goes wrong", [
  "Sloop's messages always say what to do. Here are the most frequent cases.",
  [("“Not connected to GitHub” / “Connection refused”", "**GitHub link › Sign in to GitHub**. If you have several accounts, check **GitHub account for this project** in the settings."),
   ("“The server has changes you don't have”", "Click **Pull**, then **Push** again."),
   ("“No remote address yet”", "Click **GitHub link** to link the repository."),
   ("A file is marked “Conflict”", "See “Resolve a conflict”."),
   ("“Unsaved files would be overwritten”", "Save your changes, or set them aside (Tools), then try again."),
   ("An action takes too long", "Click **Stop** in the blue bubble. Nothing is damaged; try again when the connection is better."),
   ("Windows says there is a threat", "It is a false alarm, common with small unsigned programs. Take “Sloop-Windows-dossier.zip” from the version page instead, unzip it and run Sloop.exe."),
   ("“The app has stopped”", "Restart Sloop; you can close the page."),
   ("“Session expired”", "Reload the page (**F5** key).")],
  ("!", "An unexpected error? The message contains a “Git details” part: copy it if you ask for help.")]),
 ("raccourcis", "Keyboard shortcuts", [
  "They work when no window is open on top. On a Mac, use Cmd instead of Ctrl. **Ctrl + /** opens this list.",
  [("Ctrl + Z", "Undo the last action (except when you are typing in a box: it then undoes your text)."),
   ("Shift + Ctrl + Z or Ctrl + Y", "Redo the undone action."),
   ("Ctrl + 1, 2, 3, 4", "Project files, Changes, History, Tools."),
   ("Ctrl + G", "Go to the “What did you change?” box."),
   ("Ctrl + Enter", "In that box: save and push."),
   ("Ctrl + P / Shift + Ctrl + P", "Push to GitHub / Pull from GitHub."),
   ("Ctrl + B", "Branches window."),
   ("Shift + Ctrl + F", "Project folder in Explorer."),
   ("↑ ↓, Enter, Backspace", "In the files: move from one file to another, open, go back to the parent folder."),
   ("Ctrl + click / Shift + click", "Tick several files / a run of files."),
   ("F1", "Help at the section of the screen you are on."),
   ("Esc", "Close the open window.")]]),
]


GES = [
 ("debut", "Bienvenido a Sloop", [
  "Sloop pone sus archivos a salvo en GitHub, sin escribir ningún comando. Esta guía empieza desde cero: lea «Palabras clave» y «Primeros pasos», y vuelva aquí cuando busque un botón concreto.",
  ("!", "Tranquilo: con Sloop, casi todo se puede deshacer. **Ctrl + Z** deshace la última acción, y lo que se elimina pasa primero por la **papelera de la aplicación**."),
  "**Cómo funciona, en una imagen**: su trabajo pasa por tres lugares.",
  ("1.", ["**Su carpeta**: los archivos con los que trabaja, como siempre.",
          "**Sus guardados**: cuando pulsa «Guardar», Sloop guarda una foto de sus archivos en su ordenador, con un mensaje.",
          "**GitHub**: cuando pulsa «Enviar», esas fotos se suben a internet. Quedan a salvo, y otras personas pueden trabajar con usted."]),
  "En sentido contrario, **Recibir** trae a su ordenador lo que cambió en GitHub.",
  "**Lo que necesita**:",
  ["**Git**, instalado en el ordenador (gratis, en git-scm.com). Nunca tendrá que usarlo usted: Sloop se encarga.",
   "Una **cuenta de GitHub** (gratis), para subir sus archivos.",
   "Sloop se abre en su navegador, pero todo ocurre en su ordenador: nadie más tiene acceso. Cerrar la pestaña detiene Sloop."],
  ("!", "**¿Usa Visual Studio Code?** La extensión Sloop (archivo Sloop-x.y.z.vsix) abre Sloop en una pestaña de VS Code, en su carpeta: el icono **Sloop** de la barra izquierda, el botón **Sloop** de la barra inferior, o **Ctrl + Alt + S**. En «Control de código fuente», Sloop también tiene su lista: archivos cambiados, mensaje propuesto, Guardar y enviar; y letras de color junto a los archivos en el Explorador. En el editor, las líneas cambiadas se resaltan: verde añadida, amarillo modificada, rojo quitada."),
  "**Ayuda por el camino**:",
  ["Las **ventanas de guía** explican cada página la primera vez que la abre (vea «Sus preferencias»).",
   "Pase el ratón sobre un botón: una **información emergente** dice lo que hace.",
   "**F1** abre esta ayuda directamente en la sección de la pantalla donde está.",
   "Durante una acción larga (envío, recepción, copia), una **burbuja azul** en el centro de la ventana dice lo que hace Sloop. Su botón **Detener** la interrumpe sin dañar nada."]]),
 ("mots", "Palabras clave", [
  "Sloop usa pocas palabras técnicas. Aquí están, de la más común a la más rara.",
  [("Repositorio (o proyecto)", "Una carpeta seguida por Sloop, por ejemplo «Sitio-del-chalet». Sloop guarda el historial de todo lo que pasa en ella."),
   ("Guardar", "Guardar una foto de sus archivos en su ordenador, con un mensaje que dice lo que cambió. Un guardado no se sube solo a internet."),
   ("Enviar", "Subir sus guardados a GitHub."),
   ("Recibir", "Traer a su ordenador lo que cambió en GitHub (por ejemplo el trabajo de otra persona)."),
   ("Historial", "La lista de todos los guardados, del más reciente al más antiguo. Siempre se puede volver a ellos."),
   ("Rama", "Una versión paralela del proyecto, para probar una idea sin tocar la versión principal (a menudo llamada `main`)."),
   ("Fusionar", "Añadir el trabajo de una rama a otra."),
   ("Conflicto", "La misma línea de un archivo se cambió de dos maneras distintas. Sloop le pregunta cuál conservar."),
   ("Solicitud de fusión", "En GitHub, una petición para añadir una rama a la rama principal, tras la revisión de otra persona (en inglés: «pull request»)."),
   ("Etiqueta", "Un nombre puesto a una versión importante, por ejemplo «v1.0»."),
   ("Papelera de la aplicación", "La carpeta donde Sloop guarda una copia de todo lo que elimina o reemplaza. Nada se borra de ella para siempre.")]]),
 ("premiers", "Primeros pasos: su primer envío", [
  "Siga estos pasos una vez. Después, el trabajo diario solo pide dos clics.",
  ("1.", ["**Añada su carpeta**: en la pantalla de inicio, pulse **+ Añadir un repositorio**, luego **Desde mi ordenador**, y elija la carpeta de su proyecto.",
          "**Compruebe su nombre y su correo**: Sloop los pide la primera vez. Acompañan cada uno de sus guardados.",
          "**Vincule la carpeta con GitHub**: pulse **Vínculo GitHub** y luego **Iniciar sesión en GitHub** (se abre una ventana de GitHub; Sloop nunca ve su contraseña). Pulse después **Crear en GitHub** para crear el repositorio en línea, privado o público.",
          "**Abra la pestaña «Cambios»**: todos sus archivos están ahí, marcados y con el estado «Nuevo».",
          "**Escriba un mensaje**, por ejemplo «Primera versión del sitio», o pulse **Usar este mensaje** para conservar el que propone Sloop.",
          "**Pulse «Guardar y enviar»**. Cuando aparece el mensaje verde, sus archivos están en GitHub."]),
  ("!", "¿Se equivocó? Pulse **↶ Deshacer** en el mensaje que sigue a la acción, o **Ctrl + Z**, mientras nada se haya enviado a GitHub.")]),
 ("jour", "El trabajo de cada día", [
  "Una vez vinculado el proyecto con GitHub, la rutina cabe en cuatro gestos.",
  ("1.", ["**Al empezar**: pulse **Recibir**, sobre todo si otra persona trabaja en el proyecto. (Sloop también mira solo cada 20 minutos y le avisa cuando hay novedades.)",
          "**Trabaje** en sus archivos como siempre, con sus programas habituales.",
          "**En «Cambios»**, pulse cada archivo para comprobar lo que cambió: en verde lo añadido, en rojo lo quitado.",
          "**Escriba un mensaje** que diga lo que hizo, y luego **Guardar y enviar** (o **Ctrl + Intro**)."]),
  "**Buenas costumbres**:",
  ["Guarde a menudo, en pasos pequeños: un guardado = una idea. Es más fácil de releer y de deshacer.",
   "Un buen mensaje empieza con un verbo y dice el «qué»: «Añade la página de contacto», «Corrige el precio del paquete».",
   "¿Sin internet? **Solo guardar** conserva su trabajo en el ordenador; **Enviar** lo subirá a GitHub más tarde."]]),
 ("depots", "Elegir, añadir o crear un repositorio", [
  "La pantalla de inicio muestra sus repositorios. Desde un repositorio abierto, vuelva a ella con **Cambiar**, junto al nombre del repositorio.",
  [("Buscar un repositorio", "Escriba unas letras para filtrar la lista y pulse un repositorio para abrirlo."),
   ("+ Añadir un repositorio › Desde mi ordenador", "Una carpeta que ya está en su ordenador, seguida por Git o no."),
   ("+ Añadir un repositorio › Desde GitHub u otro servidor", "Copia en su ordenador un repositorio en línea, a partir de su dirección."),
   ("+ Añadir un repositorio › Crear un repositorio nuevo", "Un proyecto vacío, con el nombre que elija. Marque **Crear también este repositorio en GitHub** y elija **Privado** (solo usted) o **Público** (todo el mundo)."),
   ("Quitar este proyecto de la lista", "En «Ajustes del proyecto»: el proyecto desaparece de Sloop, pero **no se borra ningún archivo**.")],
  ("!", "¿Ya tiene repositorios en GitHub? **Sincronizar con GitHub**, en la barra superior, le propone copiarlos todos en su ordenador de una vez.")]),
 ("haut", "La barra superior", [
  "Esta barra azul marino siempre está visible. De izquierda a derecha:",
  [("Sloop __VERSION__", "El nombre y el número de su versión de Sloop."),
   ("Repositorio abierto · Cambiar", "El repositorio mostrado. **Cambiar** abre la lista de sus repositorios."),
   ("Sincronizar con GitHub", "Recibe de una vez las últimas versiones de **todos** sus repositorios, y puede copiar en su ordenador los que aún no tiene. La primera vez, Sloop le pide iniciar sesión en GitHub y su nombre."),
   ("Vínculo GitHub", "Su cuenta de GitHub y el vínculo de este repositorio con GitHub (vea «Vínculo GitHub y cuentas»)."),
   ("◐ (Tema)", "Los colores: automático (como Windows), claro u oscuro. Cada clic pasa al siguiente."),
   ("⚙ (Ajustes)", "Los ajustes del repositorio abierto (vea «Ajustes del proyecto»)."),
   ("? (Ayuda)", "Abre esta ayuda. **F1** la abre en la sección adecuada."),
   ("Français / English / Español", "El idioma de Sloop.")],
  "Cuando existe una nueva versión de Sloop, aparece una banda bajo esta barra: **Ver la nueva versión**, **Más tarde** o **No avisarme más de esta versión**."]),
 ("github", "El grupo GitHub: enviar, recibir, seguir", [
  "Bajo la barra superior, el grupo azul marino reúne todo lo que toca a su repositorio **en línea**.",
  [("GitHub (nube)", "Abre la página del repositorio en GitHub, en la rama actual. Se activa cuando el repositorio está vinculado con GitHub."),
   ("Ramas", "Abre la ventana de las ramas (vea «Las ramas»)."),
   ("main (lista)", "La rama actual. Elija otra, **+ Nueva rama…** para crear una, o **Gestionar ramas…**."),
   ("Solicitudes de fusión (2)", "Para un repositorio en GitHub: las solicitudes abiertas, con sus **comprobaciones** (superadas, fallidas, en curso) y su **revisión** (aprobada, cambios solicitados, en espera). **Abrir en GitHub** permite leerlas o aceptarlas. Un punto rosa en el botón señala un problema."),
   ("Recibir", "Trae lo que cambió en GitHub. El número, por ejemplo «Recibir (2)», dice cuántos guardados le esperan."),
   ("Enviar (1)", "Abre la lista de los guardados aún no enviados, con sus archivos. Marque los que quiere enviar (los más antiguos salen primero) y luego **Enviar**."),
   ("Comprobar el servidor", "Compara su ordenador con GitHub y dice si todo está ahí (vea «Comprobar el servidor»)."),
   ("Actualizar", "Vuelve a leer el repositorio y el estado de GitHub.")],
  "**Sloop le mantiene informado**:",
  ["Cada 20 minutos, mira si hay novedades en GitHub y le avisa («2 nuevos guardados están en GitHub»). No cambia nada en sus archivos: es usted quien pulsa **Recibir**.",
   "Cada 5 minutos, sigue sus solicitudes de fusión y le avisa cuando una comprobación falla, o llega una revisión o una solicitud nueva.",
   "Antes de cada envío, comprueba que no salga ninguna contraseña ni ningún archivo demasiado grande (vea «Deshacer, proteger y encontrar»)."]]),
 ("fichiers", "La pantalla «Archivos del proyecto»", [
  "Para qué sirve esta pantalla: ver y ordenar los archivos del proyecto, como en el Explorador de Windows. A la izquierda, las carpetas principales; en el centro, el contenido de la carpeta abierta.",
  [("← → ↑", "Carpeta anterior, siguiente o carpeta superior."),
   ("Ruta", "Dónde está. Pulse en el espacio vacío para escribir una ruta."),
   ("Buscar en…", "Encuentra un archivo por su nombre, en todas las subcarpetas."),
   ("Marcar todo / Vaciar la selección", "Marca todos los elementos mostrados, o lo desmarca todo."),
   ("Renombrar", "Cambia el nombre del elemento marcado (uno cada vez)."),
   ("Eliminar", "**Solo quitar del repositorio** (el archivo se queda en su ordenador, pero ya no se sigue) o **Eliminar del repositorio y del ordenador** (va a la papelera de la aplicación). En ambos casos, la versión anterior queda en el historial."),
   ("Poner al día (3)", "Aparece cuando un archivo añadido cambió en su lugar de origen (dos flechas azules junto a su nombre). Copia la nueva versión en el proyecto; luego hay que guardarla."),
   ("Iconos / Detalles", "Iconos grandes, o una lista con el estado, el origen, la fecha, el tipo y el tamaño. Arrastre el borde de un título de columna para ensancharla; un doble clic devuelve el ancho original.")],
  "**En la misma línea que la ruta del repositorio**, tres botones actúan en su ordenador:",
  [("Guardar en mi ordenador", "Copia los elementos marcados en una carpeta de su elección (una memoria USB, por ejemplo). Nada se sobrescribe: una copia que ya existe pasa a llamarse «nombre (2)»."),
   ("Recuperar archivos desaparecidos", "Encuentra los archivos eliminados de los que el historial guarda una copia."),
   ("Añadir archivos o carpetas", "Copia en el proyecto archivos que vienen de otro lugar de su ordenador. Sloop recuerda de dónde vienen.")],
  "**Tres gestos prácticos**:",
  ["**Haga doble clic en un archivo** para leer su contenido, con el número de cada línea. **Abrir en mi editor** y **Mostrar en el Explorador** lo abren fuera de Sloop.",
   "**Arrastre archivos o carpetas** desde el Explorador a la ventana de Sloop: se copian en la carpeta mostrada. Si un archivo ya existe, Sloop pregunta antes de reemplazarlo y guarda el antiguo en la papelera.",
   "**La columna «Estado»** dice cómo está cada archivo: Al día, Modificado, Nuevo, Eliminado, Renombrado, Conflicto o Nueva versión."],
  ("!", "Después de añadir, renombrar o eliminar archivos, vaya a «Cambios» para guardarlos: mientras no lo haga, nada queda en el historial.")]),
 ("changements", "La pantalla «Cambios»", [
  "Para qué sirve esta pantalla: revisar lo que cambió desde el último guardado, y luego guardarlo y enviarlo. A la izquierda, la lista de archivos; a la derecha, lo que cambió en el archivo elegido.",
  ("1.", ["**Pulse un archivo**: la banda «✓ Archivo cargado» confirma cuál se muestra. Cada línea muestra su número; en verde lo añadido, en rojo lo quitado.",
          "**Elija lo que sale**: desmarque un archivo entero, o solo algunas líneas (cada línea cambiada tiene su casilla; **Todas las líneas** marca o desmarca todo el archivo). Lo que no está marcado se queda aquí para más tarde.",
          "**Escriba el mensaje** (vea la sección siguiente).",
          "**Guardar y enviar**, o **Solo guardar** si enviará más tarde."]),
  "**La lista de archivos**:",
  ["Cada archivo tiene su casilla y su estado: Modificado, Nuevo, Eliminado, Renombrado o Conflicto. El contador dice por ejemplo «2 de 3 marcados».",
   "**Marcar todo / Desmarcar todo** marca o desmarca toda la lista.",
   "Las eliminaciones **nunca vienen marcadas**: márquelas usted si quiere que lleguen a GitHub.",
   "El **↺** al final de una fila deshace sus cambios de ese archivo; la **×** quita el archivo de la lista (se queda en su ordenador).",
   "Haga doble clic en un nombre para abrir el archivo en su editor."],
  "**Los botones encima del archivo mostrado**:",
  [("Abrir / Mostrar en el Explorador", "Abre el archivo en su editor habitual, o muestra la carpeta donde está. Los scripts (.py, .bat…) se abren para editarlos, nunca se ejecutan."),
   ("Lado a lado / Una columna", "La versión antigua a la izquierda, la nueva a la derecha; **Una columna** vuelve a la vista donde se eligen líneas."),
   ("Ignorar los espacios", "Oculta los cambios que solo tocan espacios y sangrías, para ver los que importan."),
   ("Más líneas alrededor / Todo el archivo", "Muestra 10, luego 30 líneas alrededor de cada cambio, y luego todo el archivo. **Vista normal** vuelve a las 3 líneas habituales."),
   ("Deshacer mis cambios", "Deja el archivo como en el último guardado, tras confirmar. Su versión se copia en la papelera de la aplicación."),
   ("Resolver este conflicto…", "Aparece para un archivo en conflicto (vea «Resolver un conflicto»).")],
  "**Para una imagen** (PNG, JPG, GIF, WebP, SVG…), la versión antigua y la nueva se muestran lado a lado, con su tamaño. **Diferencias** las superpone: lo que cambió aparece claro, el resto en negro.",
  ("!", "Para marcar líneas una a una, hace falta la vista normal: una columna, espacios incluidos, 3 líneas alrededor. Una nota lo recuerda cuando no es así.")]),
 ("message", "Escribir el mensaje y añadir coautores", [
  "El mensaje es lo que leerá dentro de seis meses para entender qué pasó. Tómese diez segundos para cuidarlo.",
  [("¿Qué ha cambiado?", "Sloop propone en gris un mensaje detallado: un resumen, luego una línea por archivo (líneas añadidas, modificadas o quitadas, agrupadas como «líneas 1 a 8, 12»), y lo que cambió en el código (funciones, variables, estilos, títulos, ajustes…). Sigue los archivos y las líneas que marque."),
   ("Analizando los archivos… / ✓ Mensaje listo", "La etiqueta junto al título dice si el mensaje propuesto aún se está preparando o si está completo."),
   ("Usar este mensaje", "Conserva el mensaje propuesto. Luego puede modificarlo."),
   ("Coautores", "Añade las personas que trabajaron con usted: márquelas en la lista (las que ya guardaron en este repositorio), o escriba «Nombre <correo>» y luego **Añadir**. Sus nombres aparecen bajo el mensaje, con una ✕ para quitarlos. GitHub las muestra a su lado en el historial."),
   ("Guardar y enviar", "Guarda lo marcado y luego lo envía a GitHub. Es el botón de cada día. Atajo: **Ctrl + Intro**."),
   ("Solo guardar", "Guarda en su ordenador sin enviar.")],
  "**Ejemplos de buenos mensajes**: «Añade la página de contacto», «Corrige la dirección del pie de página», «Reemplaza el logotipo por la versión azul». Evite «cambios» o «prueba»: no le dirán nada más tarde."]),
 ("historique", "La pantalla «Historial»", [
  "Para qué sirve esta pantalla: encontrar todo lo que se guardó, del más reciente al más antiguo, con el mensaje, el autor, la fecha y un código corto.",
  ["**El dibujo de la izquierda** muestra las ramas: cada punto es un guardado, cada color una rama; dos trazos que se unen muestran una fusión.",
   "**Las etiquetas** dan el nombre de las ramas: en azul oscuro en su ordenador, en claro en GitHub (por ejemplo «origin/main»).",
   "**La descripción completa** aparece bajo el título de cada guardado. Si es larga, pulse «Ver todo el texto» para leerla entera y luego «Ver menos».",
   "**La casilla de búsqueda** encuentra un guardado por su mensaje, su autor o el nombre de un archivo."],
  [("Deshacer este cambio", "Crea un guardado nuevo que deshace este, aunque ya esté en GitHub. El historial queda intacto, y puede deshacer la anulación de la misma manera."),
   ("Volver a esta versión", "Deja **todo el proyecto** como estaba en ese momento, tras confirmar. Los archivos añadidos desde entonces van a la papelera de la aplicación. El cambio aparece luego en «Cambios»: guárdelo para conservarlo.")],
  ("!", "Antes de «Volver a esta versión», guarde o aparte sus cambios en curso: si no, Sloop se niega, para no sobrescribir nada.")]),
 ("branches", "Las ramas", [
  "Para qué sirven las ramas: probar una idea aparte, sin tocar la versión principal. Si la idea es buena, se **fusiona**; si no, se elimina la rama.",
  ("1.", ["Pulse **Ramas** (o **Ctrl + B**), luego **Nueva rama** y póngale un nombre, por ejemplo «nuevo-menu».",
          "Trabaje y guarde como siempre: todo va a esa rama.",
          "Cuando esté lista, vuelva a la rama principal (**Ir a esta rama**) y pulse **Fusionar aquí** junto a su rama."]),
  [("Ir a esta rama", "Muestra los archivos de esta rama."),
   ("Fusionar aquí", "Añade el trabajo de esta rama a la rama actual, incluidos los últimos cambios hechos en GitHub: no hace falta «Recibir» antes. Luego **Enviar** sube la fusión a GitHub."),
   ("Solicitud de fusión en GitHub", "Para una rama ya enviada (que no sea la principal): abre la página de GitHub donde otra persona podrá revisar su trabajo antes de aceptarlo."),
   ("Renombrar", "Cambia el nombre de la rama. El próximo envío la sube a GitHub con ese nombre."),
   ("Eliminar", "Elimina la rama del ordenador, y de GitHub si lo confirma. Sloop avisa si se perdería trabajo."),
   ("Eliminar las ramas ya fusionadas (3)", "Abajo de la ventana: elimina de una vez las ramas cuyo trabajo ya está todo en la rama actual. La rama principal nunca se toca. Sloop pregunta si hay que eliminarlas también en GitHub."),
   ("Traer esta rama / Eliminar en GitHub", "Para una rama que solo existe en GitHub: copiarla en el ordenador, o eliminarla en línea.")],
  "Las etiquetas dicen cómo está cada rama: actual, Ya fusionada, «2 por enviar», «1 por recibir», Aún no está en GitHub.",
  ("!", "Antes de cambiar de rama o de fusionar, guarde o aparte sus cambios en curso. Una rama eliminada en el ordenador vuelve con **Ctrl + Z**.")]),
 ("outils", "La pantalla «Herramientas»", [
  "Para qué sirve esta pantalla: las funciones menos habituales, en dos submenús. **Herramientas útiles** reúne las cinco que más se necesitan; **Herramientas avanzadas**, las demás. Sloop recuerda la última elegida.",
  ("!", "Antes de cualquier operación que cambie el historial o descarte algo, Sloop guarda una copia. Todo se encuentra en «Recuperar un trabajo perdido»."),
  "**Herramientas útiles**:",
  [("Corregir el último guardado", "Cambia su mensaje o le añade archivos olvidados, mientras no esté enviado. **Deshacer este guardado** lo anula: sus cambios vuelven a «Cambios»."),
   ("Apartar", "Guarda a un lado sus cambios en curso y devuelve la carpeta al último guardado, por ejemplo para cambiar de rama. **Restaurar** los trae de vuelta; **Descartar** los elimina (Sloop guarda una copia)."),
   ("Comparar dos versiones de un archivo", "**Elegir un archivo…**, luego dos versiones (o «En el disco, ahora») y luego **Comparar**. Los botones **Lado a lado**, **Ignorar los espacios**, **Más líneas alrededor** y **Vista normal** funcionan como en «Cambios»; las imágenes se muestran lado a lado. **Quién escribió cada línea** muestra el autor y la fecha de cada línea."),
   ("Guardar solo una parte de un archivo", "Marque las líneas que guardará ahora; las demás se quedan en «Cambios»."),
   ("Recuperar un trabajo perdido", "Muestra las copias hechas por Sloop y las últimas acciones. **Recuperar esta versión** pone un estado perdido en una rama nueva, sin tocar la rama actual.")],
  "**Herramientas avanzadas**:",
  [("Etiquetas", "Marcan una versión importante («v1.0»). **Enviar** sube la etiqueta a GitHub, donde sirve para publicar una versión («Release»)."),
   ("Archivos grandes (Git LFS)", "GitHub rechaza los archivos de más de 100 MB. Añada su tipo («*.mp4») para que se guarden aparte, y luego guarde el archivo «.gitattributes»."),
   ("Tomar un cambio de otra rama", "Copia un solo guardado de otra rama en la rama actual, sin fusionarlo todo."),
   ("Reorganizar los guardados aún no enviados", "Cambie sus mensajes, agrúpelos, cambie su orden (↑ ↓) o quite uno."),
   ("Encontrar cuándo apareció un problema", "Elija una versión donde todo funcionaba y luego **Empezar la búsqueda**. En cada paso, pruebe y responda **Funciona**, **No funciona** o **No puedo probar**. Sloop encuentra el guardado culpable y luego lo deja todo como antes."),
   ("Subproyectos", "Ponen otro proyecto de GitHub en una carpeta de este."),
   ("Carpetas de trabajo", "Abren otra rama en otra carpeta, para trabajar en dos ramas a la vez.")]]),
 ("annuler", "Deshacer, proteger y encontrar", [
  "Sloop está hecho para que un error nunca le cueste su trabajo. Estas son, de la más sencilla a la más completa, las formas de volver atrás.",
  ("1.", ["**Ctrl + Z** (o **↶ Deshacer** en el mensaje que sigue a una acción) deshace la última acción: un guardado, una corrección, una fusión, una recepción, la eliminación de archivos, ramas o una etiqueta, un cambio de nombre, un cambio de rama, apartar, archivos arrastrados. **Mayús + Ctrl + Z** (o **↷ Rehacer**) la rehace.",
          "**Deshacer mis cambios** (o **↺**) en «Cambios» deja un archivo como en el último guardado.",
          "**Deshacer este cambio** en «Historial» deshace un guardado antiguo, aunque ya esté en GitHub.",
          "**Recuperar archivos desaparecidos** trae los archivos eliminados que se habían guardado.",
          "**Herramientas › Recuperar un trabajo perdido** encuentra las copias de seguridad que Sloop hace antes de cada operación arriesgada."]),
  ("!", "Lo que ya está enviado a GitHub no se deshace con Ctrl + Z, porque otras personas pueden haberlo recibido. Sloop lo dice y propone «Historial › Deshacer este cambio»."),
  "**Lo que Sloop comprueba por usted**:",
  [("Antes de cada envío", "Sloop busca contraseñas, claves (GitHub, Google, Amazon…), archivos como «.env» y archivos de más de 100 MB. Si encuentra alguno, aparece una banda roja: **Quitar este archivo de los envíos** lo retira (se queda en su ordenador), o marque **Lo he comprobado: enviar de todos modos**."),
   ("La papelera de la aplicación", "Todo lo que Sloop elimina o reemplaza se copia antes allí. El mensaje que sigue a la acción indica su ubicación."),
   ("Detener", "El botón de la burbuja azul interrumpe un envío, una recepción o una copia. Una copia detenida no deja una carpeta a medio llenar.")],
  ("!", "¿Una contraseña ya se fue a GitHub? Cámbiela enseguida: quitarla después no basta, otros pueden haberla copiado.")]),
 ("conflit", "Resolver un conflicto", [
  "Un conflicto ocurre cuando la misma parte de un archivo cambió en dos lugares, por ejemplo en su ordenador y en GitHub. No es una avería: Sloop solo le pide que elija.",
  ("1.", ["En «Cambios», pulse el archivo marcado «Conflicto» y luego **Resolver este conflicto…**.",
          "La ventana muestra las dos versiones, lado a lado. Elija **Conservar mi versión**, **Conservar la versión recibida** o **Conservar las dos** (una tras otra).",
          "¿Prefiere mezclarlas a mano? Corrija el archivo en su editor y luego **Corregí el archivo yo mismo**.",
          "Cuando todos los conflictos estén resueltos, guarde: la fusión está terminada."]),
  ("!", "¿Prefiere dejarlo todo? **Cancelar la fusión en curso**, junto a la ruta del repositorio, lo deja todo como antes de la fusión.")]),
 ("disparus", "Recuperar archivos desaparecidos", [
  "¿Ha desaparecido un archivo del proyecto? Si se guardó al menos una vez, se puede recuperar.",
  ("1.", ["En «Archivos del proyecto», pulse **Recuperar archivos desaparecidos**.",
          "Para cada archivo, Sloop dice cuándo y por qué desapareció.",
          "Marque los que quiere (o **Marcar todo**) y luego **Recuperar**."]),
  "Los archivos vuelven al mismo lugar. Guárdelos después en «Cambios».",
  ("!", "Un archivo que nunca se guardó no se puede recuperar desde el historial. Mire entonces en la papelera de la aplicación… y guarde a menudo.")]),
 ("serveur", "Comprobar el servidor", [
  "Este botón responde a la pregunta «¿Está todo mi trabajo en GitHub?». El título de la ventana da la respuesta:",
  [("Todo está en el servidor", "Nada que hacer."),
   ("3 elementos no están en el servidor", "La lista muestra cada elemento ausente y por qué. Márquelos (o **Marcar todo**) y luego **Enviar**."),
   ("Sus archivos están en otra rama", "GitHub muestra primero otra rama. **Poner todo en esta rama** reúne sus archivos con la que muestra GitHub.")],
  "**Ver en GitHub** abre la página del repositorio; **Cerrar** cierra la ventana."]),
 ("lien", "Vínculo GitHub y cuentas", [
  "El botón **Vínculo GitHub** abre la ventana «Vínculo con GitHub», en dos partes.",
  [("Su cuenta", "**Iniciar sesión en GitHub**: se abre una ventana de GitHub; Sloop nunca ve ni guarda su contraseña. **Cambiar de cuenta** o **Cerrar sesión** si hace falta."),
   ("Este repositorio › Repositorio en GitHub", "Escriba cuenta/nombre (por ejemplo `nordily/mi-sitio`) o pegue la dirección completa."),
   ("Guardar el vínculo", "Vincula el repositorio con esa dirección."),
   ("Probar el vínculo", "Comprueba que la dirección responde y que tiene permiso para enviar."),
   ("Crear en GitHub", "Crea el repositorio en línea por usted, privado o público."),
   ("Desvincular", "Corta el vínculo. No se borra nada, ni en su ordenador ni en GitHub.")],
  "**¿Varias cuentas de GitHub?** (por ejemplo una personal y otra de empresa) Indique la cuenta que se usará en **Ajustes del proyecto › Cuenta de GitHub para este proyecto**. Así cada proyecto puede tener la suya."]),
 ("reglages", "Ajustes del proyecto", [
  "El botón ⚙ abre «Ajustes del proyecto», para el repositorio abierto.",
  [("Nombre mostrado en la aplicación", "El nombre que se ve en Sloop. La carpeta no se renombra."),
   ("Dirección del repositorio en GitHub u otro servidor", "La misma dirección que en «Vínculo GitHub»."),
   ("Su nombre / Su correo", "Aparecen en el historial como autor de sus guardados."),
   ("Carpeta de copia de seguridad", "La carpeta donde «Guardar en mi ordenador» se abre siempre para este proyecto (**Examinar** para elegirla). Vacío: la última carpeta usada."),
   ("Cuenta de GitHub para este proyecto", "La cuenta que se usará solo para este proyecto, si tiene varias; Sloop propone las que ya están conectadas en el ordenador. Vacío: su cuenta habitual. En el próximo envío, puede abrirse una ventana para conectarle a esa cuenta."),
   ("Crear este repositorio en GitHub", "Aparece si el repositorio aún no está vinculado: la dirección se rellena por usted."),
   ("Quitar este proyecto de la lista", "El proyecto desaparece de Sloop, sin borrar ningún archivo.")],
  "**Guardar** conserva los ajustes; **Cancelar** cierra sin cambiar nada.",
  "**Abajo de la ventana**, el marco «Preferencias de Sloop» reúne los ajustes válidos para todos sus proyectos: ventanas de guía, novedades en GitHub cada 20 minutos, nuevas versiones de Sloop. Vea «Sus preferencias»."]),
 ("preferences", "Sus preferencias", [
  "Estos ajustes valen para todos sus proyectos. Están abajo de la ventana **Ajustes del proyecto** (botón ⚙ arriba), en el marco «Preferencias de Sloop». Desde esta ayuda, el botón **Preferencias…** los abre. Marcar o desmarcar una casilla se aplica enseguida.",
  [("Ventanas de guía", "La primera vez que abre una página o una ventana, una ventana de guía explica sus funciones. Arrastre su título para moverla; un doble clic la devuelve al centro. Para volver a verla: el botón **?** de cada ventana, o **Guía de esta página**. Para mostrarlas u ocultarlas: el botón **Ventanas de guía**, a la derecha de las pestañas."),
   ("Tema ◐", "Automático (como Windows), claro u oscuro."),
   ("Idioma", "Français, English o Español, arriba a la derecha."),
   ("Avisar cuando exista una nueva versión de Sloop", "En las preferencias. **Comprobar ahora** mira enseguida."),
   ("Mirar en GitHub cada 20 minutos si hay novedades", "En las preferencias. Desmárquelo para que Sloop solo mire cuando pulse «Recibir» o «Actualizar».")]]),
 ("vscode", "Sloop en Visual Studio Code", [
  "La extensión Sloop pone Sloop dentro de VS Code: escribe su código y, en el mismo sitio, ve lo que cambió, elige qué conservar y lo envía a GitHub. El mismo Sloop hace el trabajo: mismo mensaje propuesto, misma papelera, mismos ajustes.",
  ("1.", ["**Instalar**: saque Sloop-x.y.z.vsix del archivo Sloop-extension-VSCode.zip. En VS Code: **Extensiones** (Ctrl + Mayús + X) › los tres puntos **…** › **Instalar desde VSIX…**, elija el archivo y luego **Recargar**.",
          "**Abrir Sloop**: el **velero** de la barra izquierda › **Abrir Sloop**, o **Ctrl + Alt + S**, o **Sloop** en la barra inferior. Sloop se abre en una pestaña; toda esta guía se aplica allí.",
          "**La primera vez**, Sloop propone ocultar el Git integrado de VS Code para tener una sola lista. Para volver atrás: comando **Sloop: Restaurar el Git de VS Code** (Ctrl + Mayús + P)."]),
  "**El camino de un cambio**: escribe (aparecen los colores), guarda el archivo (Ctrl + S), guarda en el historial, envía. El botón **✓** de «Control de código fuente» hace los dos últimos pasos de un clic.",
  [("Control de código fuente (Ctrl + Mayús + G)", "El mensaje propuesto por Sloop, que puede reescribir, y los botones: ✓ guardar y enviar; **…** › Solo guardar, Enviar, Recibir."),
   ("Sloop: cambios", "Cada archivo y cada línea cambiados, con una casilla: marcado va en el próximo guardado, desmarcado espera al siguiente. Clic en una línea: VS Code la muestra. **↩**: la deja como antes."),
   ("Colores del editor", "Verde = línea añadida; amarillo = modificada, con «◂ antes: …» a la derecha; raya roja = una línea quitada justo encima; fondo rojo = línea borrada (vacía)."),
   ("Dejar una línea como antes", "El enlace **↩ Dejar como antes** encima de la línea, la burbuja, **Ctrl + Alt + Z** o clic derecho. No se guarda nada: Ctrl + Z lo deshace."),
   ("Sloop: últimos guardados", "Los últimos guardados, con autor y fecha. Nube amarilla = aún no enviado. El botón de lista numerada elige cuántos ver. Clic en un archivo: ahora a la izquierda, el guardado a la derecha."),
   ("Letras del Explorador", "N nuevo, M modificado, E eliminado, R renombrado, C conflicto."),
   ("Abrir en mi editor", "En VS Code, el archivo se abre en una pestaña de VS Code.")],
  ("!", "Sloop lee los archivos **del disco**. Un cambio aún sin guardar en VS Code no aparece en la pestaña Sloop: una nota amarilla lo recuerda. Pulse **Ctrl + S** y vuelva."),
  "**Ajustes**: Archivo › Preferencias › Configuración, escriba «sloop» (en VS Code o en el navegador, resaltado, enlaces ↩, número de guardados mostrados, Python a usar). **Ayuda en VS Code**: el botón **?** de cada lista Sloop, el de Control de código fuente y el enlace **? Ayuda** de la burbuja de una línea coloreada abren la guía ilustrada completa directamente en la parte correspondiente; **F1** en una lista Sloop hace lo mismo. Esta página: comando **Sloop: Ayuda de Sloop (F1 en Sloop)**."]),
 ("probleme", "Si algo va mal", [
  "Los mensajes de Sloop siempre dicen qué hacer. Estos son los casos más frecuentes.",
  [("«No está conectado a GitHub» / «Conexión rechazada»", "**Vínculo GitHub › Iniciar sesión en GitHub**. Si tiene varias cuentas, compruebe **Cuenta de GitHub para este proyecto** en los ajustes."),
   ("«El servidor tiene cambios que usted no tiene»", "Pulse **Recibir** y luego otra vez **Enviar**."),
   ("«Aún no hay dirección remota»", "Pulse **Vínculo GitHub** para vincular el repositorio."),
   ("Un archivo está marcado «Conflicto»", "Vea «Resolver un conflicto»."),
   ("«Se sobrescribirían archivos no guardados»", "Guarde sus cambios, o apártelos (Herramientas), y vuelva a intentarlo."),
   ("Una acción tarda demasiado", "Pulse **Detener** en la burbuja azul. Nada se daña; vuelva a intentarlo cuando la conexión sea mejor."),
   ("Windows dice que hay una amenaza", "Es una falsa alarma, frecuente con los programas pequeños sin firma. Tome mejor «Sloop-Windows-dossier.zip» en la página de la versión, descomprímalo y abra Sloop.exe."),
   ("«La aplicación está detenida»", "Vuelva a abrir Sloop; puede cerrar la página."),
   ("«Sesión caducada»", "Recargue la página (tecla **F5**).")],
  ("!", "¿Un error inesperado? El mensaje contiene un «Detalle de Git»: cópielo si pide ayuda.")]),
 ("raccourcis", "Atajos de teclado", [
  "Funcionan cuando no hay ninguna ventana abierta encima. En Mac, use Cmd en lugar de Ctrl. **Ctrl + /** abre esta lista.",
  [("Ctrl + Z", "Deshacer la última acción (salvo cuando escribe en un campo: entonces deshace su texto)."),
   ("Mayús + Ctrl + Z o Ctrl + Y", "Rehacer la acción deshecha."),
   ("Ctrl + 1, 2, 3, 4", "Archivos del proyecto, Cambios, Historial, Herramientas."),
   ("Ctrl + G", "Ir al campo «¿Qué ha cambiado?»."),
   ("Ctrl + Intro", "En ese campo: guardar y enviar."),
   ("Ctrl + P / Mayús + Ctrl + P", "Enviar a GitHub / Recibir desde GitHub."),
   ("Ctrl + B", "Ventana de las ramas."),
   ("Mayús + Ctrl + F", "Carpeta del proyecto en el Explorador."),
   ("↑ ↓, Intro, Retroceso", "En los archivos: pasar de un archivo a otro, abrir, volver a la carpeta superior."),
   ("Ctrl + clic / Mayús + clic", "Marcar varios archivos / una serie de archivos."),
   ("F1", "Ayuda en la sección de la pantalla donde está."),
   ("Esc", "Cerrar la ventana abierta.")]]),
]


GUIDE = {"fr": _guide("Guide de Sloop __VERSION__", _avec_images(GFR, "fr"), "fr"),
         "en": _guide("Sloop __VERSION__ guide", _avec_images(GEN, "en"), "en"),
         "es": _guide("Guía de Sloop __VERSION__", _avec_images(GES, "es"), "es")}


# ---------- Info-bulles : (libellé français du bouton, français, anglais, espagnol) ----------
# Le libellé sert à retrouver le bouton dans chaque langue. Un libellé qui finit par une espace est un début de texte.
BULLES = [
 ("Utiliser ce message", "Mettre dans la case le message proposé en gris. Vous pouvez ensuite le modifier.", "Put the suggested grey message in the box. You can then edit it.", "Poner en la casilla el mensaje propuesto en gris. Luego puede modificarlo."),
 ("Annuler ce changement", "Créer un nouvel enregistrement qui défait celui-ci, même s'il est déjà sur GitHub. L'historique reste intact.", "Create a new save that undoes this one, even if it is already on GitHub. The history stays intact.", "Crear un guardado nuevo que deshace este, aunque ya esté en GitHub. El historial queda intacto."),
 ("Régler ce conflit", "Voir les deux versions côte à côte et choisir celle que vous gardez.", "See both versions side by side and choose the one you keep.", "Ver las dos versiones lado a lado y elegir la que conserva."),
 ("Garder ma version", "Garder votre version du fichier. La version reçue est mise de côté.", "Keep your version of the file. The incoming version is set aside.", "Conservar su versión del archivo. La versión recibida se aparta."),
 ("Garder la version reçue", "Garder la version reçue. La vôtre est mise de côté.", "Keep the incoming version. Yours is set aside.", "Conservar la versión recibida. La suya se aparta."),
 ("Garder les deux", "Mettre les deux versions l'une après l'autre dans le fichier. Vous les arrangerez ensuite.", "Put both versions one after the other in the file. You will tidy them up afterwards.", "Poner las dos versiones una tras otra en el archivo. Luego las ordenará."),
 ("J'ai corrigé le fichier moi-même", "Vous avez déjà corrigé le fichier dans votre éditeur : Sloop le marque comme réglé.", "You already fixed the file in your editor: Sloop marks it as resolved.", "Ya corrigió el archivo en su editor: Sloop lo marca como resuelto."),
 ("Retirer ce fichier des envois", "Enlever ce fichier des enregistrements pas encore envoyés. Il reste sur votre ordinateur.", "Take this file out of the saves not pushed yet. It stays on your computer.", "Quitar este archivo de los guardados aún no enviados. Se queda en su ordenador."),
 ("Enregistrer les lignes cochées", "Enregistrer seulement les lignes cochées de ce fichier.", "Save only the ticked lines of this file.", "Guardar solo las líneas marcadas de este archivo."),
 ("Outils", "Les fonctions moins courantes, en deux sous-menus : Outils utiles et Outils avancés (Ctrl + 4).", "The less common functions, in two sub-menus: Useful tools and Advanced tools (Ctrl + 4).", "Las funciones menos habituales, en dos submenús: Herramientas útiles y Herramientas avanzadas (Ctrl + 4)."),
 ("Corriger", "Remplacer le dernier enregistrement par sa version corrigée, s'il n'est pas encore envoyé. L'ancienne est gardée.", "Replace the last save with its fixed version, if it is not pushed yet. The old one is kept.", "Reemplazar el último guardado por su versión corregida, si aún no se envió. Se guarda la antigua."),
 ("Mettre de côté mes changements", "Ranger les changements en cours et remettre le dossier au dernier enregistrement.", "Put the current changes away and bring the folder back to the last save.", "Guardar los cambios en curso y devolver la carpeta al último guardado."),
 ("Comparer", "Montrer ce qui change entre les deux versions : en vert ce qui est ajouté, en rouge ce qui est enlevé.", "Show what changes between the two versions: green is added, red is removed.", "Mostrar lo que cambia entre las dos versiones: en verde lo añadido, en rojo lo quitado."),
 ("Qui a écrit chaque ligne", "Montrer l'auteur et la date de chaque ligne, dans la version de droite.", "Show the author and date of each line, in the right-hand version.", "Mostrar el autor y la fecha de cada línea, en la versión de la derecha."),
 ("Nouvelle étiquette", "Marquer une version, par exemple « v1.0 ».", "Mark a version, for example “v1.0”.", "Marcar una versión, por ejemplo «v1.0»."),
 ("Récupérer cette version", "Remettre cet état dans une nouvelle branche. Votre branche actuelle ne change pas.", "Put this state into a new branch. Your current branch does not change.", "Poner este estado en una rama nueva. Su rama actual no cambia."),
 ("Remettre ces changements", "Remettre ces changements mis de côté dans votre dossier.", "Put these set-aside changes back in your folder.", "Volver a poner estos cambios apartados en su carpeta."),
 ("Télécharger Git LFS", "Ouvrir le site de Git LFS dans le navigateur.", "Open the Git LFS website in the browser.", "Abrir el sitio de Git LFS en el navegador."),
 ("Réorganiser", "Changer les messages ou regrouper les enregistrements pas encore envoyés.", "Change the messages or combine the saves not pushed yet.", "Cambiar los mensajes o agrupar los guardados aún no enviados."),
 ("Commencer la recherche", "Essayer d'anciennes versions une à une, avec vous, pour trouver celle qui a causé le problème.", "Try old versions one by one, with you, to find the one that caused the problem.", "Probar versiones antiguas una a una, con usted, para encontrar la que causó el problema."),
 ("Ça marche", "Le problème n'est pas dans cette version.", "The problem is not in this version.", "El problema no está en esta versión."),
 ("Ça ne marche pas", "Le problème est déjà dans cette version.", "The problem is already in this version.", "El problema ya está en esta versión."),
 ("Je ne peux pas tester", "Passer cette version : Sloop en essaie une autre.", "Skip this version: Sloop tries another one.", "Saltar esta versión: Sloop prueba otra."),
 ("Arrêter la recherche", "Arrêter et remettre le dossier comme avant la recherche.", "Stop and put the folder back as it was before the search.", "Detener y dejar la carpeta como antes de la búsqueda."),
 ("Ajouter un sous-projet", "Télécharger un autre projet GitHub dans un dossier de celui-ci.", "Download another GitHub project into a folder of this one.", "Descargar otro proyecto de GitHub en una carpeta de este."),
 ("Mettre à jour les sous-projets", "Télécharger les sous-projets dans la version enregistrée.", "Download the subprojects at the saved version.", "Descargar los subproyectos en la versión guardada."),
 ("Nouveau dossier de travail", "Ouvrir une branche dans un nouveau dossier.", "Open a branch in a new folder.", "Abrir una rama en una carpeta nueva."),
 ("Regrouper avec celui du dessus", "Fondre cet enregistrement dans celui du dessus : il n'en restera qu'un, avec le message du dessus.", "Fold this save into the one above: only one will remain, with the message above.", "Fundir este guardado con el de arriba: solo quedará uno, con el mensaje de arriba."),
 ("Appliquer", "Réécrire ces enregistrements comme indiqué. Sloop garde une copie de l'ancienne version.", "Rewrite these saves as shown. Sloop keeps a copy of the old version.", "Reescribir estos guardados como se indica. Sloop guarda una copia de la versión anterior."),
 ("Créer l'étiquette", "Créer l'étiquette sur l'ordinateur. Envoyez-la ensuite sur GitHub.", "Create the tag on the computer. Then push it to GitHub.", "Crear la etiqueta en el ordenador. Después envíela a GitHub."),
 ("Changer de dépôt", "Ouvrir la liste de vos dépôts pour en ouvrir, en ajouter ou en créer un.", "Open the list of your repositories to open, add or create one.", "Abrir la lista de sus repositorios para abrir, añadir o crear uno."),
 ("Synchroniser avec GitHub", "Récupérer en une fois les dernières versions de tous vos dépôts, et copier ceux que vous n'avez pas encore.", "Pull the latest versions of all your repositories at once, and copy the ones you don't have yet.", "Recibir de una vez las últimas versiones de todos sus repositorios, y copiar los que aún no tiene."),
 ("Lien GitHub", "Votre compte GitHub, et le lien de ce dépôt avec GitHub : relier, tester, créer en ligne ou délier.", "Your GitHub account, and this repository's link with GitHub: link, test, create online or unlink.", "Su cuenta de GitHub y el vínculo de este repositorio con GitHub: vincular, probar, crear en línea o desvincular."),
 ("Aide", "Ouvrir le guide de Sloop. F1 l'ouvre à la section de l'écran où vous êtes ; Ctrl + / montre les raccourcis.", "Open the Sloop guide. F1 opens it at the section of the screen you are on; Ctrl + / shows the shortcuts.", "Abrir la guía de Sloop. F1 la abre en la sección de la pantalla donde está; Ctrl + / muestra los atajos."),
 ("Réglages", "Les réglages du projet : nom affiché, adresse sur GitHub, votre nom et courriel, dossier de sauvegarde et compte GitHub.", "The project settings: display name, GitHub address, your name and email, backup folder and GitHub account.", "Los ajustes del proyecto: nombre mostrado, dirección en GitHub, su nombre y correo, carpeta de copia y cuenta de GitHub."),
 ("Langue / Language / Idioma", "Changer la langue de Sloop.", "Change Sloop's language.", "Cambiar el idioma de Sloop."),
 ("Actualiser", "Relire les fichiers du projet et l'état de GitHub.", "Read the project files and GitHub's state again.", "Volver a leer los archivos del proyecto y el estado de GitHub."),
 ("+ Ajouter un dépôt", "Ajouter un dossier de votre ordinateur, copier un dépôt en ligne ou en créer un nouveau.", "Add a folder from your computer, copy an online repository or create a new one.", "Añadir una carpeta de su ordenador, copiar un repositorio en línea o crear uno nuevo."),
 ("Chercher un dépôt", "Tapez quelques lettres pour filtrer la liste.", "Type a few letters to filter the list.", "Escriba algunas letras para filtrar la lista."),
 ("Fichiers du projet", "Vos fichiers et dossiers, comme dans l'Explorateur. Vous pouvez y glisser des fichiers (Ctrl + 1).", "Your files and folders, as in Explorer. You can drag files into it (Ctrl + 1).", "Sus archivos y carpetas, como en el Explorador. Puede arrastrar archivos aquí (Ctrl + 1)."),
 ("Changements", "Relire ce qui a changé, choisir les fichiers et les lignes, puis enregistrer et envoyer (Ctrl + 2).", "Review what changed, choose files and lines, then save and push (Ctrl + 2).", "Revisar lo que cambió, elegir archivos y líneas, y luego guardar y enviar (Ctrl + 2)."),
 ("Historique", "Tous les enregistrements, avec le dessin des branches, la date et l'auteur (Ctrl + 3).", "Every save, with the branch drawing, the date and the author (Ctrl + 3).", "Todos los guardados, con el dibujo de las ramas, la fecha y el autor (Ctrl + 3)."),
 ("Branche", "La branche en cours. Choisissez-en une autre, ou créez-en une nouvelle.", "The current branch. Choose another one, or create a new one.", "La rama actual. Elija otra o cree una nueva."),
 ("Récupérer", "Recevoir ce qui a changé sur GitHub. Le chiffre dit combien d'enregistrements vous attendent (Maj + Ctrl + P).", "Get what changed on GitHub. The number says how many saves are waiting for you (Shift + Ctrl + P).", "Recibir lo que cambió en GitHub. El número dice cuántos guardados le esperan (Mayús + Ctrl + P)."),
 ("Envoyer", "Choisir parmi les enregistrements pas encore envoyés, puis les mettre sur GitHub (Ctrl + P).", "Choose among the saves not pushed yet, then put them on GitHub (Ctrl + P).", "Elegir entre los guardados aún no enviados y subirlos a GitHub (Ctrl + P)."),
 ("Vérifier le serveur", "Comparer votre ordinateur avec GitHub et dire si tout votre travail y est.", "Compare your computer with GitHub and say whether all your work is there.", "Comparar su ordenador con GitHub y decir si todo su trabajo está ahí."),
 ("Annuler la fusion en cours", "Tout remettre comme avant la fusion. Les corrections de conflit déjà faites sont perdues.", "Put everything back as before the merge. Conflict fixes already made are lost.", "Dejarlo todo como antes de la fusión. Se pierden las correcciones de conflicto ya hechas."),
 ("Enregistrer sur mon ordinateur", "Copier les éléments cochés dans un dossier de votre choix. Le projet ne change pas, et rien n'est écrasé.", "Copy the ticked items to a folder of your choice. The project doesn't change, and nothing is overwritten.", "Copiar los elementos marcados en una carpeta de su elección. El proyecto no cambia y nada se sobrescribe."),
 ("Récupérer des fichiers disparus", "Retrouver les fichiers supprimés dont l'historique garde une copie.", "Find deleted files that the history still has a copy of.", "Encontrar los archivos eliminados de los que el historial guarda una copia."),
 ("Ajouter des fichiers ou des dossiers", "Copier dans le projet des fichiers venant d'ailleurs sur votre ordinateur. Vous pouvez aussi les glisser dans la fenêtre.", "Copy into the project files from elsewhere on your computer. You can also drag them into the window.", "Copiar al proyecto archivos de otro lugar de su ordenador. También puede arrastrarlos a la ventana."),
 ("Fermer le message", "Fermer ce message.", "Close this message.", "Cerrar este mensaje."),
 ("Précédent", "Dossier précédent.", "Previous folder.", "Carpeta anterior."),
 ("Suivant", "Dossier suivant.", "Next folder.", "Carpeta siguiente."),
 ("Dossier parent", "Remonter d'un dossier (touche Retour arrière).", "Go up one folder (Backspace key).", "Subir una carpeta (tecla Retroceso)."),
 ("Chemin du dossier", "Où vous êtes. Cliquez dans le vide pour taper un chemin.", "Where you are. Click the empty area to type a path.", "Dónde está. Haga clic en el espacio vacío para escribir una ruta."),
 ("Rechercher dans ", "Trouver un fichier par son nom, dans tous les sous-dossiers.", "Find a file by name, in every subfolder.", "Buscar un archivo por su nombre, en todas las subcarpetas."),
 ("Tout cocher", "Cocher tous les éléments affichés.", "Tick every item shown.", "Marcar todos los elementos mostrados."),
 ("Tout décocher", "Décocher tous les éléments.", "Untick every item.", "Desmarcar todos los elementos."),
 ("Mettre à jour", "Copier dans le projet la nouvelle version des fichiers marqués de deux flèches bleues. Cochez-en pour ne mettre à jour que ceux-là.", "Copy into the project the new version of the files marked with two blue arrows. Tick some to update only those.", "Copiar al proyecto la nueva versión de los archivos marcados con dos flechas azules. Marque algunos para poner al día solo esos."),
 ("Renommer", "Renommer l'élément coché (un seul à la fois).", "Rename the ticked item (one at a time).", "Renombrar el elemento marcado (uno a la vez)."),
 ("Supprimer", "Retirer ou supprimer les éléments cochés. Sloop demande toujours de confirmer, et Ctrl + Z les remet.", "Remove or delete the ticked items. Sloop always asks to confirm, and Ctrl + Z brings them back.", "Quitar o eliminar los elementos marcados. Sloop siempre pide confirmar, y Ctrl + Z los devuelve."),
 ("Icônes", "Afficher de grandes icônes.", "Show large icons.", "Mostrar iconos grandes."),
 ("Détails", "Afficher une liste avec l'état, l'origine, la date, le type et la taille.", "Show a list with status, origin, date, type and size.", "Mostrar una lista con estado, origen, fecha, tipo y tamaño."),
 ("Vider la sélection", "Décocher tout.", "Untick everything.", "Desmarcar todo."),
 ("Remettre", "Remettre dans la liste les fichiers que vous en aviez retirés.", "Put back in the list the files you removed from it.", "Volver a poner en la lista los archivos que quitó."),
 ("Retirer de la liste (le fichier reste sur votre ordinateur)", "Retirer ce fichier de la liste. Il reste sur votre ordinateur.", "Take this file off the list. It stays on your computer.", "Quitar este archivo de la lista. Sigue en su ordenador."),
 ("Ex. : Corrige le formulaire de contact", "Une phrase courte qui commence par un verbe et dit ce que vous avez changé. Elle apparaîtra dans l'historique (Ctrl + G).", "A short sentence that starts with a verb and says what you changed. It will appear in the history (Ctrl + G).", "Una frase corta que empieza con un verbo y dice lo que cambió. Aparecerá en el historial (Ctrl + G)."),
 ("Enregistrer et envoyer", "Enregistrer les fichiers et lignes cochés, puis les envoyer sur GitHub (Ctrl + Entrée).", "Save the ticked files and lines, then push them to GitHub (Ctrl + Enter).", "Guardar los archivos y líneas marcados y luego enviarlos a GitHub (Ctrl + Intro)."),
 ("Enregistrer seulement", "Enregistrer sur votre ordinateur sans envoyer. « Envoyer » les mettra sur GitHub plus tard.", "Save on your computer without pushing. “Push” will put them on GitHub later.", "Guardar en su ordenador sin enviar. «Enviar» los subirá a GitHub más tarde."),
 ("Récupérer ces fichiers", "Remettre les fichiers cochés dans le projet, au même endroit.", "Put the ticked files back in the project, in the same place.", "Volver a poner los archivos marcados en el proyecto, en el mismo lugar."),
 ("Tout mettre sur cette branche", "Réunir vos fichiers avec la branche que GitHub affiche, puis les envoyer.", "Join your files with the branch GitHub shows, then push them.", "Unir sus archivos con la rama que muestra GitHub y luego enviarlos."),
 ("GitHub", "Ouvrir la page du dépôt sur GitHub, à la branche en cours.", "Open the repository page on GitHub, at the current branch.", "Abrir la página del repositorio en GitHub, en la rama actual."),
 ("Voir sur GitHub", "Ouvrir la page du dépôt dans votre navigateur.", "Open the repository's page in your browser.", "Abrir la página del repositorio en su navegador."),
 ("Créer un nouveau dépôt", "Créer un projet vide, sur votre ordinateur et, si vous voulez, sur GitHub.", "Create an empty project, on your computer and, if you want, on GitHub.", "Crear un proyecto vacío, en su ordenador y, si quiere, en GitHub."),
 ("Depuis mon ordinateur", "Ajouter un dossier qui est déjà sur votre ordinateur.", "Add a folder that is already on your computer.", "Añadir una carpeta que ya está en su ordenador."),
 ("Depuis GitHub ou un autre serveur", "Copier sur votre ordinateur un dépôt en ligne.", "Copy an online repository onto your computer.", "Copiar a su ordenador un repositorio en línea."),
 ("Retirer ce projet de la liste", "Retirer ce projet de Sloop. Aucun fichier n'est effacé.", "Remove this project from Sloop. No file is erased.", "Quitar este proyecto de Sloop. No se borra ningún archivo."),
 ("Retirer du dépôt seulement", "Les fichiers restent sur votre ordinateur, mais Sloop ne les suit et ne les envoie plus.", "The files stay on your computer, but Sloop no longer follows or pushes them.", "Los archivos se quedan en su ordenador, pero Sloop ya no los sigue ni los envía."),
 ("Supprimer du dépôt et de l'ordinateur", "Les fichiers vont dans la corbeille de l'application. Ctrl + Z les remet.", "The files go to the app's own trash. Ctrl + Z brings them back.", "Los archivos van a la papelera de la aplicación. Ctrl + Z los devuelve."),
 ("Retirer de la liste seulement", "Les fichiers restent sur votre ordinateur.", "The files stay on your computer.", "Los archivos siguen en su ordenador."),
 ("Supprimer de l'ordinateur", "Les fichiers vont dans la corbeille de l'application. Ctrl + Z les remet.", "The files go to the app's own trash. Ctrl + Z brings them back.", "Los archivos van a la papelera de la aplicación. Ctrl + Z los devuelve."),
 ("Nouvelle branche", "Créer une branche à partir de la branche actuelle, pour essayer une idée à part.", "Create a branch from the current branch, to try an idea on the side.", "Crear una rama a partir de la actual, para probar una idea aparte."),
 ("Parcourir", "Choisir un dossier sur votre ordinateur.", "Choose a folder on your computer.", "Elegir una carpeta en su ordenador."),
 ("Fichier…", "Choisir un ou plusieurs fichiers.", "Choose one or more files.", "Elegir uno o varios archivos."),
 ("Dossier…", "Choisir un dossier entier.", "Choose a whole folder.", "Elegir una carpeta entera."),
 ("Se connecter à GitHub", "Une fenêtre GitHub s'ouvre. Sloop ne voit et ne garde jamais votre mot de passe.", "A GitHub window opens. Sloop never sees nor keeps your password.", "Se abre una ventana de GitHub. Sloop nunca ve ni guarda su contraseña."),
 ("Changer de compte", "Vous connecter avec un autre compte GitHub.", "Sign in with another GitHub account.", "Iniciar sesión con otra cuenta de GitHub."),
 ("Se déconnecter", "Vous déconnecter de GitHub sur cet ordinateur.", "Sign out of GitHub on this computer.", "Cerrar sesión de GitHub en este ordenador."),
 ("Enregistrer le lien", "Relier ce dépôt à l'adresse choisie.", "Link this repository to the chosen address.", "Vincular este repositorio con la dirección elegida."),
 ("Tester le lien", "Vérifier que l'adresse fonctionne et que vous pouvez envoyer.", "Check that the address works and that you can push.", "Comprobar que la dirección funciona y que puede enviar."),
 ("Créer sur GitHub", "Créer ce dépôt en ligne, privé ou public.", "Create this repository online, private or public.", "Crear este repositorio en línea, privado o público."),
 ("Délier", "Couper le lien avec GitHub. Rien n'est effacé.", "Cut the link with GitHub. Nothing is erased.", "Cortar el vínculo con GitHub. No se borra nada."),
 ("Plus tard", "Fermer pour le moment.", "Close for now.", "Cerrar por ahora."),
 ("Créer ce dépôt sur GitHub", "Créer ce dépôt en ligne. L'adresse sera remplie pour vous.", "Create this repository online. The address will be filled in for you.", "Crear este repositorio en línea. La dirección se rellenará por usted."),
 ("Enregistrer", "Enregistrer ces réglages.", "Save these settings.", "Guardar estos ajustes."),
 ("Ajouter", "Ajouter les éléments choisis.", "Add the chosen items.", "Añadir los elementos elegidos."),
 ("Créer", "Créer avec ce nom.", "Create with this name.", "Crear con este nombre."),
 ("Nom affiché dans l'application", "Le nom montré dans Sloop. Le dossier n'est pas renommé.", "The name shown in Sloop. The folder is not renamed.", "El nombre que muestra Sloop. La carpeta no cambia de nombre."),
 ("Adresse du dépôt sur GitHub ou un autre serveur", "L'adresse où envoyer vos fichiers, par exemple https://github.com/nom/projet.git", "The address to push your files to, for example https://github.com/name/project.git", "La dirección a la que enviar sus archivos, por ejemplo https://github.com/nombre/proyecto.git"),
 ("Votre nom", "Apparaît dans l'historique comme auteur des enregistrements.", "Shown in the history as the author of saves.", "Aparece en el historial como autor de los guardados."),
 ("Compte GitHub pour ce projet (vide : votre compte habituel)", "Le compte GitHub à utiliser pour ce projet seulement, si vous en avez plusieurs. Vide : votre compte habituel.", "The GitHub account to use for this project only, if you have several. Empty: your usual account.", "La cuenta de GitHub que se usará solo para este proyecto, si tiene varias. Vacío: su cuenta habitual."),
 ("Supprimer les branches déjà fusionnées", "Supprimer d'un coup les branches dont tout le travail est déjà dans la branche actuelle.", "Delete at once the branches whose work is already all in the current branch.", "Eliminar de una vez las ramas cuyo trabajo ya está todo en la rama actual."),
 ("Votre courriel", "Apparaît dans l'historique avec votre nom.", "Shown in the history with your name.", "Aparece en el historial con su nombre."),
 ("Dépôt sur GitHub", "Choisissez un de vos dépôts ou collez son adresse.", "Pick one of your repositories or paste its address.", "Elija uno de sus repositorios o pegue su dirección."),
 ("compte/nom, ou adresse complète", "Choisissez un de vos dépôts ou collez son adresse.", "Pick one of your repositories or paste its address.", "Elija uno de sus repositorios o pegue su dirección."),
 ("Nom du dépôt", "Lettres, chiffres et tirets. Un dossier de ce nom sera créé.", "Letters, digits and hyphens. A folder with this name will be created.", "Letras, números y guiones. Se creará una carpeta con este nombre."),
 ("Placer dans", "Le dossier de votre ordinateur où créer le dépôt.", "The folder on your computer where the repository goes.", "La carpeta de su ordenador donde se crea el repositorio."),
 ("Copier dans", "Le dossier du projet où copier les fichiers.", "The project folder to copy the files into.", "La carpeta del proyecto donde copiar los archivos."),
 ("Revenir à cette version", "Remettre tout le projet comme il était à cet enregistrement. Le retour en arrière apparaît dans « Changements » ; l'historique garde tout.", "Put the whole project back as it was at this save. The rollback shows up in “Changes”; the history keeps everything.", "Volver a poner todo el proyecto como estaba en este guardado. La vuelta atrás aparece en «Cambios»; el historial lo guarda todo."),
 ("Branches", "Toutes vos branches : aller sur une branche, fusionner, renommer, supprimer, nettoyer celles déjà fusionnées (Ctrl + B).", "All your branches: switch, merge, rename, delete, clean up the ones already merged (Ctrl + B).", "Todas sus ramas: cambiar, fusionar, renombrar, eliminar, limpiar las ya fusionadas (Ctrl + B)."),
 ("Aller sur cette branche", "Afficher les fichiers de cette branche. Vos changements non enregistrés vous suivent.", "Show this branch's files. Your unsaved changes come along.", "Mostrar los archivos de esta rama. Sus cambios sin guardar le acompañan."),
 ("Co-auteurs", "Ajouter les personnes qui ont travaillé avec vous à cet enregistrement.", "Add the people who worked with you to this save.", "Añadir a este guardado las personas que trabajaron con usted."),
 ("Aucun co-auteur", "Retirer tous les co-auteurs de cet enregistrement.", "Remove all co-authors from this save.", "Quitar todos los coautores de este guardado."),
 ("Demandes de fusion", "Voir les demandes de fusion ouvertes sur GitHub pour ce dépôt, avec leurs vérifications et leur relecture.", "See the pull requests open on GitHub for this repository, with their checks and review.", "Ver las solicitudes de fusión abiertas en GitHub para este repositorio, con sus comprobaciones y su revisión."),
 ("Ignorer les espaces", "Cacher les changements qui ne touchent que les espaces et les retraits.", "Hide changes that only touch spaces and indentation.", "Ocultar los cambios que solo tocan espacios y sangrías."),
 ("Plus de lignes autour", "Montrer plus de lignes avant et après chaque changement.", "Show more lines before and after each change.", "Mostrar más líneas antes y después de cada cambio."),
 ("Tout le fichier", "Montrer tout le fichier, avec les changements en couleur.", "Show the whole file, with the changes in colour.", "Mostrar todo el archivo, con los cambios en color."),
 ("Affichage normal", "Revenir à 3 lignes autour de chaque changement, espaces compris, avec les cases pour choisir les lignes.", "Go back to 3 lines around each change, spaces included, with the boxes to choose lines.", "Volver a 3 líneas alrededor de cada cambio, espacios incluidos, con las casillas para elegir líneas."),
 ("Voir la nouvelle version", "Ouvrir la page de la nouvelle version de Sloop sur GitHub, pour la télécharger.", "Open the page of the new version of Sloop on GitHub, to download it.", "Abrir la página de la nueva versión de Sloop en GitHub, para descargarla."),
 ("Ne plus me prévenir pour cette version", "Ne plus afficher ce message pour cette version. Vous serez prévenu de la suivante.", "Stop showing this message for this version. You will be told about the next one.", "No volver a mostrar este mensaje para esta versión. Se le avisará de la siguiente."),
 ("Vérifier maintenant", "Regarder tout de suite sur GitHub s'il existe une nouvelle version de Sloop.", "Look on GitHub right now for a new version of Sloop.", "Mirar ahora mismo en GitHub si existe una nueva versión de Sloop."),
 ("Voir toutes sur GitHub", "Ouvrir la liste complète des demandes de fusion sur GitHub.", "Open the full list of pull requests on GitHub.", "Abrir la lista completa de solicitudes de fusión en GitHub."),
 ("Ouvrir sur GitHub", "Ouvrir cette demande de fusion sur GitHub, pour la lire, la commenter ou l'accepter.", "Open this pull request on GitHub, to read, comment on or accept it.", "Abrir esta solicitud de fusión en GitHub, para leerla, comentarla o aceptarla."),
 ("Demande de fusion sur GitHub", "Ouvrir GitHub pour demander que cette branche soit ajoutée à la branche principale, après relecture.", "Open GitHub to ask for this branch to be added to the main branch, after review.", "Abrir GitHub para pedir que esta rama se añada a la rama principal, tras revisarla."),
 ("Ouvrir dans mon éditeur", "Ouvrir ce fichier dans le programme que vous utilisez d'habitude pour le modifier.", "Open this file in the program you usually use to edit it.", "Abrir este archivo en el programa que usa habitualmente para editarlo."),
 ("Afficher dans l'Explorateur", "Ouvrir le dossier qui contient ce fichier, avec le fichier sélectionné.", "Open the folder that holds this file, with the file selected.", "Abrir la carpeta que contiene este archivo, con el archivo seleccionado."),
 ("Fusionner ici", "Ajouter le travail de cette branche à la branche actuelle. Ensuite, « Envoyer » met la fusion sur GitHub.", "Add this branch's work to the current branch. Then “Push” puts the merge on GitHub.", "Añadir el trabajo de esta rama a la actual. Luego «Enviar» sube la fusión a GitHub."),
 ("Récupérer cette branche", "Copier cette branche de GitHub sur votre ordinateur et aller dessus.", "Copy this branch from GitHub onto your computer and switch to it.", "Copiar esta rama de GitHub a su ordenador e ir a ella."),
 ("Supprimer sur GitHub", "Supprimer cette branche sur GitHub. Sloop demande de confirmer.", "Delete this branch on GitHub. Sloop asks you to confirm.", "Eliminar esta rama en GitHub. Sloop pide confirmación."),
 ("Répertoire de sauvegarde", "Le dossier où « Enregistrer sur mon ordinateur » s'ouvre toujours pour ce projet. Laissez vide pour reprendre le dernier dossier choisi.", "The folder where “Save to my computer” always opens for this project. Leave empty to use the last folder chosen.", "La carpeta donde «Guardar en mi ordenador» se abre siempre para este proyecto. Déjela vacía para usar la última carpeta elegida."),
 ("Annuler", "Fermer sans rien changer.", "Close without changing anything.", "Cerrar sin cambiar nada."),
 ("Fermer", "Fermer cette fenêtre (Échap).", "Close this window (Esc).", "Cerrar esta ventana (Esc)."),
 ("Arrêter", "Arrêter l'opération en cours. Rien n'est abîmé.", "Stop the operation in progress. Nothing is damaged.", "Detener la operación en curso. Nada se daña."),
 ("Réessayer", "Essayer de nouveau.", "Try again.", "Intentarlo de nuevo."),
 ("Différences", "Superposer les deux images : ce qui a changé apparaît en clair, le reste en noir.", "Lay one image over the other: what changed shows up light, the rest black.", "Superponer las dos imágenes: lo que cambió aparece claro, el resto en negro."),
 ("Côte à côte", "L'ancienne version à gauche, la nouvelle à droite.", "The old version on the left, the new one on the right.", "La versión antigua a la izquierda, la nueva a la derecha."),
 ("Fenêtres guide", "Afficher ou masquer les fenêtres qui expliquent chaque page, et les boutons « ? ».", "Show or hide the windows that explain each page, and the “?” buttons.", "Mostrar u ocultar las ventanas que explican cada página, y los botones «?»."),
 ("Guide de cette page", "Ouvrir la fenêtre guide qui explique la page affichée.", "Open the guide window that explains the page shown.", "Abrir la ventana de guía que explica la página mostrada."),
]
BULLES_CTX = {"sort": ("Trier par cette colonne. Cliquez de nouveau pour inverser l'ordre.", "Sort by this column. Click again to reverse the order.", "Ordenar por esta columna. Haga clic de nuevo para invertir el orden."),
              "crumb": ("Aller à ce dossier.", "Go to this folder.", "Ir a esta carpeta."),
              "nav": ("Ouvrir ce dossier.", "Open this folder.", "Abrir esta carpeta."),
              "toc": ("Aller à cette section du guide.", "Go to this section of the guide.", "Ir a esta sección de la guía."),
              "repo": ("Ouvrir ce dépôt.", "Open this repository.", "Abrir este repositorio.")}
BULLES_GUIDE = {"fr": ("Lire le guide en français", "Read the guide in French", "Leer la guía en francés"),
                "en": ("Lire le guide en anglais", "Read the guide in English", "Leer la guía en inglés"),
                "es": ("Lire le guide en espagnol", "Read the guide in Spanish", "Leer la guía en español")}


def _cle_bulle(texte):
    texte = re.sub(r"\s*\(\d+\)$", "", texte.strip())
    return texte[:-1] if texte.endswith("…") and len(texte) > 1 else texte


def bulles_json():
    """Info-bulles de la langue en cours, rangées par libellé affiché dans cette langue."""
    rang = {"fr": 1, "en": 2, "es": 3}[langue()]
    table = dict(LANGUES[langue()][0]) if langue() != "fr" else {}
    exactes, debuts = {}, {}
    for b in BULLES:
        lib = table.get(b[0], b[0])
        (debuts if b[0].endswith(" ") else exactes)[_cle_bulle(lib) if not b[0].endswith(" ") else lib] = b[rang]
    guide = {k: v[rang - 1] for k, v in BULLES_GUIDE.items()}
    ctx = {k: v[rang - 1] for k, v in BULLES_CTX.items()}
    return json.dumps({"exact": exactes, "debut": debuts, "guide": guide, "ctx": ctx}, ensure_ascii=False).replace("</", "<\\/")


def guide_json():
    return json.dumps(GUIDE, ensure_ascii=False).replace("</", "<\\/").replace("__VERSION__", VERSION)


def langue():
    lang = charger().get("lang")
    return lang if lang in LANGUES else "fr"


def T(texte):
    """Traduit un texte exact."""
    if langue() == "fr":
        return texte
    return next((tr for fr, tr in LANGUES[langue()][0] if fr == texte), texte)


def _regle(fr, en):
    fr, en = (x.replace("\\n", "\n").replace("\\\\", "\\") for x in (fr, en))
    while fr.endswith("%s") and en.endswith("%s"):
        fr, en = fr[:-2], en[:-2]
    motif = re.escape(fr).replace("%s", "(.+?)").replace("%d", r"(\d+)")
    morceaux = re.split("%[sd]", en)
    return re.compile(motif, re.S), lambda m: "".join(
        x + (m.group(i + 1) if i < len(morceaux) - 1 else "") for i, x in enumerate(morceaux))


# Les fragments très courts ne servent qu'à la page, jamais aux messages.
REGLES = {k: [_regle(fr, tr) for fr, tr in sorted(t, key=lambda x: -len(x[0])) if len(fr.strip()) > 11]
          for k, (t, _) in LANGUES.items()}


def traduire(v, cle=None):
    """Traduit les messages d'une réponse, jamais les noms de fichiers ni le contenu des fichiers."""
    if isinstance(v, dict):
        return {k: traduire(x, k) for k, x in v.items()}
    if isinstance(v, list):
        return [traduire(x) for x in v]
    if isinstance(v, str) and cle in CHAMPS and (cle not in ("diff", "text") or re.fullmatch(r"\([^\n]+\)", v)):
        tete, sep, detail = v.partition("\n\nDétail de Git :\n")
        for motif, rempl in REGLES.get(langue(), []):
            tete = motif.sub(rempl, tete)
        return tete + (T("\\n\\nDétail de Git :\\n").replace("\\n", "\n") + detail if sep else "")
    return v


def page():
    p = PAGE
    if langue() != "fr":
        table, code = LANGUES[langue()]
        for fr, tr in code:
            p = p.replace(fr, tr)
        for fr, tr in table:
            p = p.replace('"' + fr + '"', '"' + tr + '"').replace(">" + fr + "<", ">" + tr + "<")
    return p.replace("__GUIDE__", guide_json()).replace("__BULLES__", bulles_json()).replace("__LANG__", langue()).replace("__TOKEN__", TOKEN).replace("__VERSION__", VERSION).replace("__THEME__", theme())


def theme():
    t = charger().get("theme")
    return t if t in ("light", "dark") else "auto"


# ---------- Serveur (accessible uniquement depuis cet ordinateur) ----------

class Presence:
    """Sait quelles pages sont ouvertes, pour arrêter l'application quand la dernière se ferme."""
    DELAI_FERMETURE = 4     # laisse le temps de recharger la page
    DELAI_COUPURE = 60      # connexion perdue sans fermeture annoncée

    def __init__(self):
        self.verrou = threading.Lock()
        self.pages = {}
        self.fin = time.monotonic() + 180    # aucune page ouverte : ne pas rester caché en arrière-plan

    def arrive(self, page):
        with self.verrou:
            self.pages[page] = self.pages.get(page, 0) + 1
            self.fin = None

    def part(self, page, annonce):
        with self.verrou:
            if annonce:
                present = self.pages.pop(page, 0)
            else:
                present = self.pages.get(page, 0)
                if present > 1:
                    self.pages[page] = present - 1
                    return
                self.pages.pop(page, None)
            if present and not self.pages:
                self.fin = time.monotonic() + (self.DELAI_FERMETURE if annonce else self.DELAI_COUPURE)

    def surveiller(self, srv):
        while True:
            time.sleep(0.5)
            with self.verrou:
                echu = self.fin is not None and time.monotonic() >= self.fin
            if not echu:
                continue
            # Une opération Git en cours (un envoi, par exemple) se termine toujours avant l'arrêt.
            with LOCK:
                with self.verrou:
                    if self.fin is None or time.monotonic() < self.fin:
                        continue
                srv.shutdown()
                return


PRESENCE = Presence()


def code_message():
    """Le code de la page qui écrit le message proposé (« Ajoute 2 fichiers… »), dans la langue choisie.
    L'extension Visual Studio Code s'en sert pour proposer exactement le même message que la page."""
    js = max(re.findall(r"<script>(.*?)</script>", page(), re.S), key=len)
    blocs, cur = [], []
    for ligne in js.split("\n"):
        if ligne and not ligne[0].isspace() and cur:
            blocs.append("\n".join(cur))
            cur = []
        cur.append(ligne)
    blocs.append("\n".join(cur))
    voulus = (r"^const pl=", r"^function sugBuild\(", r"^const QW=", r"^function quoiTxt\(", r"^const type=",
              r"^const ext=", r"\bKIND=\{", r"^for\(const k in KIND\)")
    pris = [b for b in blocs if any(re.search(v, b) for v in voulus)]
    return "\n".join(pris) + "\n;globalThis.sloopMessage=sugBuild;\n"


class Serveur(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def repondre(self, code, corps, genre, cadre=False):
        corps = corps.encode("utf-8")
        self.send_response(code)
        # La page ne peut être affichée dans une autre page que par Visual Studio Code (onglet de l'extension Sloop).
        garde = (("Content-Security-Policy", "frame-ancestors 'self' vscode-webview: vscode-file:"),) if cadre else (("X-Frame-Options", "DENY"),)
        for k, v in (("Content-Type", genre + "; charset=utf-8"), ("Content-Length", str(len(corps))),
                     ("Cache-Control", "no-store"), *garde,
                     ("X-Content-Type-Options", "nosniff"), ("X-Depot-Git", "1")):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(corps)

    def hote_ok(self):
        port = self.server.server_address[1]
        return self.headers.get("Host") in ("127.0.0.1:%d" % port, "localhost:%d" % port)

    def do_GET(self):
        chemin, _, requete = self.path.partition("?")
        if chemin == "/message.js" and self.hote_ok():
            return self.repondre(200, code_message(), "text/javascript")
        if chemin != "/" or not self.hote_ok():
            return self.repondre(404, "Introuvable", "text/plain")
        self.repondre(200, page(), "text/html", cadre="vscode=1" in requete.split("&"))

    def vie(self):
        """Connexion gardée ouverte tant que la page est affichée."""
        page = self.headers.get("X-Page", "")[:64]
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        PRESENCE.arrive(page)
        try:
            while True:
                self.wfile.write(b".")
                self.wfile.flush()
                time.sleep(2)
        except OSError:
            pass
        finally:
            PRESENCE.part(page, False)

    def fermeture(self):
        try:
            d = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 1000)))
            if secrets.compare_digest(str(d["token"]), TOKEN):
                PRESENCE.part(str(d["page"])[:64], True)
        except (ValueError, KeyError, TypeError):
            pass
        self.repondre(200, "", "text/plain")

    def do_POST(self):
        if self.path == "/fermeture" and self.hote_ok():
            return self.fermeture()
        if not self.hote_ok() or not secrets.compare_digest(self.headers.get("X-Token", ""), TOKEN):
            return self.repondre(403, json.dumps({"error": T("Session expirée. Rechargez la page.")}), "application/json")
        if self.path == "/vie":
            return self.vie()
        try:
            d = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            if self.path == "/api/cancel":     # doit passer pendant qu'une autre action attend internet
                res = arreter()
            elif self.path in ("/api/pulls", "/api/newver"):     # lecture sur GitHub seulement : n'attend pas les autres
                res = api(self.path[len("/api/"):], d)
            else:
                with LOCK:
                    res = api(self.path[len("/api/"):], d)
        except Erreur as e:
            res = {"error": str(e)}
        except Exception as e:
            res = {"error": "Erreur inattendue : %s" % e}
        self.repondre(200, json.dumps(traduire(res) if langue() != "fr" else res), "application/json")


class ServeurLocal(ThreadingHTTPServer):
    # Sous Windows, cette option laisserait deux copies partager le même port.
    allow_reuse_address = os.name != "nt"

    def handle_error(self, request, client_address):
        # Une page fermée pendant une réponse n'est pas une erreur à afficher.
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)


def signaler(texte):
    """La fenêtre du terminal est réduite : une erreur doit s'afficher devant."""
    texte = traduire({"error": texte})["error"] if langue() != "fr" else texte
    if os.name == "nt":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, texte, "Sloop", 0x10 | 0x10000)
        return
    print(texte, file=sys.stderr)
    if sys.platform == "darwin":
        script = "on run a\ndisplay alert \"Sloop\" message (item 1 of a)\nend run"
        cmd = ["osascript", "-e", script, texte]
    else:
        cmd = ["zenity", "--error", "--no-markup", "--title=Sloop", "--text=" + texte]
    if AUTONOME and shutil.which(cmd[0]):
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def preparer():
    """Une application lancée par double-clic n'a pas le même environnement qu'un terminal."""
    if sys.platform == "darwin":
        chemins = os.environ.get("PATH", "").split(os.pathsep)
        os.environ["PATH"] = os.pathsep.join(chemins + [c for c in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin") if c not in chemins])
    if AUTONOME and sys.platform.startswith("linux"):
        # Git et le navigateur doivent utiliser les bibliothèques du système, pas celles de l'application.
        origine = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
        os.environ.pop("LD_LIBRARY_PATH", None)
        if origine:
            os.environ["LD_LIBRARY_PATH"] = origine


def git_present():
    if not shutil.which("git"):
        return False
    r = subprocess.run(["git", "--version"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return r.returncode == 0


def autotest():
    """Vérifie l'application fabriquée : page, serveur, Git et certificats."""
    if not git_present():
        return 2
    srv = ServeurLocal(("127.0.0.1", 0), Serveur)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d/" % srv.server_address[1]
    ouvrir = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
    if TOKEN not in ouvrir(url, timeout=10).read().decode("utf-8"):
        return 3
    req = urllib.request.Request(url + "api/repos", data=b"{}", headers={"X-Token": TOKEN})
    if "repos" not in json.loads(ouvrir(req, timeout=10).read()):
        return 4
    try:
        with urllib.request.urlopen("https://github.com", timeout=30, context=certificats()):
            pass
    except urllib.error.HTTPError:
        pass
    except OSError as e:
        return 5 if isinstance(getattr(e, "reason", e), ssl.SSLError) else 0
    return 0


def deja_ouvert(url):
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=3) as r:
            return r.headers.get("X-Depot-Git") == "1"
    except (OSError, ValueError):
        return False


def main():
    if not git_present():
        signaler("Git n'est pas installé. Téléchargez-le sur https://git-scm.com, puis relancez Sloop.")
        return
    try:
        srv = ServeurLocal(("127.0.0.1", PORT), Serveur)
    except OSError:
        url = "http://127.0.0.1:%d/" % PORT
        if deja_ouvert(url):
            webbrowser.open(url)
            return
        srv = ServeurLocal(("127.0.0.1", 0), Serveur)
    url = "http://127.0.0.1:%d/" % srv.server_address[1]
    print("Sloop est ouvert :", url)
    print("Cette fenêtre se ferme toute seule quand vous fermez la page dans le navigateur.")
    threading.Thread(target=PRESENCE.surveiller, args=(srv,), daemon=True).start()
    if "--sans-navigateur" not in sys.argv:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    if "--verifier" in sys.argv:
        sys.exit(0)     # le lanceur s'assure que le fichier se charge sans erreur
    if "--version" in sys.argv:
        print(VERSION)
        sys.exit(0)
    preparer()
    # Lancé sans terminal (.pyw), il n'y a nulle part où écrire.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    if "--autotest" in sys.argv:
        sys.exit(autotest())
    if len(sys.argv) in (4, 5) and sys.argv[1] == "--choisir":
        choisir(sys.argv[2], sys.argv[3], sys.argv[4] if len(sys.argv) == 5 else "")
        sys.exit(0)
    try:
        main()
    except Exception:
        import traceback
        signaler("Sloop s'est arrêté à cause d'une erreur. Copiez ce message :\n\n" + traceback.format_exc()[-1500:])
        sys.exit(1)
