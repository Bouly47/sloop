"""Tests exécutés sous Windows, Mac et Linux à chaque fabrication."""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
MAISON = Path(os.path.realpath(tempfile.mkdtemp()))
os.environ.update(HOME=str(MAISON), USERPROFILE=str(MAISON), DEPOT_GIT_CONFIG=str(MAISON / "config.json"),
                  GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=str(MAISON / "gitconfig"))
(MAISON / "gitconfig").write_text("[user]\nname = Test\nemail = test@exemple.ca\n[init]\ndefaultBranch = main\n", "utf-8")
sys.path.insert(0, str(RACINE))
import sloop as g  # noqa: E402


def git(dossier, *args):
    return subprocess.run(["git", *args], cwd=dossier, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT).stdout.decode("utf-8", "replace")


def vider(chemin):
    def forcer(f, p, _):
        os.chmod(p, stat.S_IWRITE)
        f(p)
    shutil.rmtree(chemin, onerror=forcer)


class Depot(unittest.TestCase):
    def setUp(self):
        self.t = Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(vider, self.t)
        git(self.t, "init", "--bare", "-b", "main", "serveur.git")
        self.d = self.t / "mon projet é"
        self.d.mkdir()
        self.r = g.api("add", {"path": str(self.d), "init": True})["repo"]
        self.a("settings", remote=str(self.t / "serveur.git"))

    def a(self, action, **k):
        return g.api(action, {"repo": self.r, **k})

    def ecrire(self, nom, texte="x"):
        p = self.d / nom
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(texte, "utf-8")

    def en_ligne(self):
        return {x for x in git(self.t / "serveur.git", "ls-tree", "-r", "-z", "--name-only", "main").split("\0") if x}

    def noms(self):
        return {f["path"]: f["state"] for f in self.a("state")["state"]["files"]}

    def test_chemin(self):
        self.assertTrue(os.path.samefile(self.r, self.d))

    def test_envoi_partiel(self):
        self.ecrire("été 1.txt")
        self.ecrire("autre.txt")
        r = self.a("commit", paths=["été 1.txt"], message="Premier", push=True)
        self.assertNotIn("warning", r)
        self.assertEqual(self.en_ligne(), {"été 1.txt"})
        self.assertEqual(self.noms(), {"autre.txt": "nouveau"})

    def test_ajout_de_dossiers(self):
        for n in ("un", "deux"):
            (self.t / n / "sous").mkdir(parents=True)
            (self.t / n / "sous" / "f.txt").write_text(n)
        r = self.a("import", paths=[str(self.t / "un"), str(self.t / "deux")])
        self.assertEqual(sorted(r["select"]), ["deux/sous/f.txt", "un/sous/f.txt"])
        self.assertTrue((self.d / "un" / "sous" / "f.txt").is_file())

    def test_fichier_du_projet(self):
        self.ecrire("docs/a.txt")
        self.assertEqual(self.a("import", paths=[str(self.d / "docs" / "a.txt")])["select"], ["docs/a.txt"])

    def test_renommer_supprimer_recuperer(self):
        self.ecrire("a.txt", "contenu")
        self.a("commit", paths=["a.txt"], message="a")
        self.a("rename", path="a.txt", to="dossier/b.txt")
        self.a("commit", paths=["dossier/b.txt"], message="b")
        r = self.a("trash", paths=["dossier/b.txt"])
        self.assertEqual(r["trashed"], 1)
        self.assertTrue((Path(r["trash"]) / "dossier" / "b.txt").is_file())
        self.a("commit", paths=["dossier/b.txt"], message="suppression")
        self.a("restore", paths=["dossier/b.txt"])
        self.assertEqual((self.d / "dossier" / "b.txt").read_text("utf-8"), "contenu")

    def test_synchroniser_demande_avant_de_supprimer(self):
        self.ecrire("a.txt")
        self.ecrire("b.txt")
        self.a("commit", paths=["a.txt", "b.txt"], message="ab", push=True)
        git(self.t, "clone", str(self.t / "serveur.git"), "copie")
        git(self.t / "copie", "rm", "a.txt")
        git(self.t / "copie", "commit", "-m", "retire a")
        git(self.t / "copie", "push")
        r = self.a("sync")
        self.assertEqual(r["confirm"]["local"], ["a.txt"])
        self.assertTrue((self.d / "a.txt").exists())
        self.a("resend", paths=["a.txt"])
        self.assertIn("a.txt", self.en_ligne())

    def test_noms_interdits(self):
        self.ecrire("a.txt")
        self.a("commit", paths=["a.txt"], message="a")
        for n in ("../x", "/x", "C:/x", ".git/x"):
            with self.assertRaises(g.Erreur):
                self.a("rename", path="a.txt", to=n)
        for n in ("a/b", "con", "x."):
            with self.assertRaises(g.Erreur):
                g.creer(n, str(self.t))

    def test_explorateur(self):
        self.ecrire("a.txt")
        r = self.a("list", path=str(self.d))
        self.assertEqual([e["name"] for e in r["entries"]], ["a.txt"])
        self.assertTrue(r["shortcuts"])

    def test_deux_langues(self):
        g.noter(lang="en")
        self.addCleanup(g.noter, lang="fr")
        self.assertIn(">Settings<", g.page())
        self.assertIn(">Recover<", g.page())
        self.assertIn("Sloop " + g.VERSION + " © 2026 Nordily", g.page())
        self.assertEqual(g.traduire({"error": "Dépôt inconnu."})["error"], "Unknown repository.")


    def test_espagnol(self):
        g.noter(lang="es")
        self.addCleanup(g.noter, lang="fr")
        p = g.page()
        self.assertIn(">Ajustes<", p)
        self.assertIn('<html lang="es">', p)
        self.assertIn("Guía de Sloop", p)
        self.assertEqual(g.traduire({"error": "Dépôt inconnu."})["error"], "Repositorio desconocido.")
        self.assertIn('"Recibir": "Recibir lo que cambió en GitHub', p)
        self.assertEqual(g.traduire({"error": "GitHub a refusé la demande (code 403). Réessayez plus tard."})["error"],
                         "GitHub ha rechazado la solicitud (código 403). Vuelva a intentarlo más tarde.")


    def test_bulles_et_f1(self):
        p = g.page()
        self.assertNotIn("__BULLES__", p)
        self.assertIn('"Récupérer": "Recevoir ce qui a changé sur GitHub', p)
        self.assertIn('e.key==="F1"', p)
        self.assertEqual(len(g.BULLES), len({b[0] for b in g.BULLES}))


    def test_enregistrer_sur_ordinateur(self):
        os.environ["SLOOP_SANS_EXPLORATEUR"] = "1"
        self.ecrire("a.txt")
        dest = Path(tempfile.mkdtemp())
        r = g.exporter(str(self.d), ["a.txt"], str(dest))
        self.assertEqual(r["copied"], 1)
        g.exporter(str(self.d), ["a.txt"], str(dest))
        self.assertTrue((dest / "a (2).txt").exists())
        with self.assertRaises(g.Erreur):
            g.exporter(str(self.d), ["a.txt"], str(self.d))
        self.assertEqual(Path(g.dernier_export(str(self.d))), dest.resolve())
        # Le répertoire de sauvegarde des Réglages passe avant le dernier dossier utilisé.
        sauvegarde = Path(tempfile.mkdtemp())
        g.choisir_sauvegarde(str(self.d), str(sauvegarde))
        self.assertEqual(Path(g.dernier_export(str(self.d))), sauvegarde.resolve())
        with self.assertRaises(g.Erreur):
            g.choisir_sauvegarde(str(self.d), str(self.d))
        g.choisir_sauvegarde(str(self.d), "")
        self.assertEqual(Path(g.dernier_export(str(self.d))), dest.resolve())


    def test_liens_et_mises_a_jour(self):
        src = Path(tempfile.mkdtemp())
        (src / "dos").mkdir()
        (src / "f.txt").write_text("1")
        (src / "dos" / "a.txt").write_text("a")
        g.importer(str(self.d), [str(src / "f.txt"), str(src / "dos")], False, False)
        self.assertEqual(g.mises_a_jour(str(self.d)), {})
        (src / "f.txt").write_text("22")
        (src / "dos" / "b.txt").write_text("b")
        self.assertEqual(sorted(g.mises_a_jour(str(self.d))), ["dos/b.txt", "f.txt"])
        self.assertEqual(g.mettre_a_jour(str(self.d), ["f.txt"]), {"exists": ["f.txt"]})
        r = g.mettre_a_jour(str(self.d), ["f.txt"], True)
        self.assertEqual(r["copied"], 1)
        self.assertEqual((self.d / "f.txt").read_text(), "22")
        self.assertEqual(sorted(g.mises_a_jour(str(self.d))), ["dos/b.txt"])
        o = g.api("tracked", {"repo": str(self.d)})["origins"]
        self.assertEqual(o["f.txt"], str((src / "f.txt").resolve()))
        self.assertEqual(o["dos"], str((src / "dos").resolve()))


    def test_dossier_commun_plus_recent(self):
        maison = Path(tempfile.mkdtemp()).resolve()
        # Path.home() lit HOME (Mac, Linux) ou USERPROFILE (Windows) : on remplace les deux le temps du test.
        for var in ("HOME", "USERPROFILE"):
            ancien = os.environ.get(var)
            os.environ[var] = str(maison)
            self.addCleanup(lambda v=var, a=ancien: os.environ.__setitem__(v, a) if a is not None else os.environ.pop(v, None))
        bureau = maison / "Desktop"
        v1 = bureau / "Sloop" / "v1" / "sloop"
        v1.mkdir(parents=True)
        (v1 / "LISEZ-MOI.md").write_text("1")
        vieux = time.time() - 100
        os.utime(v1 / "LISEZ-MOI.md", (vieux, vieux))
        g.importer(str(self.d), [str(v1 / "LISEZ-MOI.md")], False, False)
        g._INDEX.clear()
        v2 = bureau / "Sloop" / "v2" / "sloop"
        v2.mkdir(parents=True)
        (v2 / "LISEZ-MOI.md").write_text("2")
        c = g.dossier_commun(str(self.d))
        self.assertEqual(Path(c).resolve(), (bureau / "Sloop").resolve())
        g._INDEX.clear()
        trouves = g.plus_recents(str(self.d))
        self.assertEqual(list(trouves), ["LISEZ-MOI.md"])
        self.assertEqual(Path(trouves["LISEZ-MOI.md"]).resolve(), (v2 / "LISEZ-MOI.md").resolve())


    def test_revenir_a_une_version(self):
        self.ecrire("a.txt", "v1")
        g.git(str(self.d), "add", "-A")
        g.git(str(self.d), "commit", "-qm", "un")
        ancien = g.git(str(self.d), "rev-parse", "--short", "HEAD").strip()
        self.ecrire("a.txt", "v2")
        self.ecrire("b.txt", "neuf")
        g.git(str(self.d), "add", "-A")
        g.git(str(self.d), "commit", "-qm", "deux")
        r = g.revenir(str(self.d), ancien)
        self.assertEqual(r["removed"], 1)
        self.assertEqual((self.d / "a.txt").read_text(), "v1")
        self.assertFalse((self.d / "b.txt").exists())
        etats = {f["path"]: f["state"] for f in r["state"]["files"]}
        self.assertEqual(etats, {"a.txt": "modifie", "b.txt": "supprime"})
        with self.assertRaises(g.Erreur):
            g.revenir(str(self.d), ancien)  # des changements sont en cours
        with self.assertRaises(g.Erreur):
            g.revenir(str(self.d), "pas un code")


    def test_fenetre_de_choix_plan_b(self):
        from unittest import mock
        def introuvable(*a, **k):
            raise FileNotFoundError(2, "Le fichier spécifié est introuvable")
        def fenetre(mode, sortie, depart=""):
            Path(sortie).write_text('["choisi"]', "utf-8")
        with mock.patch.object(g.subprocess, "run", introuvable), mock.patch.object(g, "choisir", fenetre):
            self.assertEqual(g.parcourir("folder"), ["choisi"])
        def casse(*a, **k):
            raise RuntimeError("pas d'écran")
        with mock.patch.object(g.subprocess, "run", introuvable), mock.patch.object(g, "choisir", casse):
            with self.assertRaises(g.Erreur):
                g.parcourir("folder")


    def test_suivre_la_copie(self):
        os.environ["SLOOP_SANS_EXPLORATEUR"] = "1"
        self.ecrire("aide.html", "v1")
        g.git(str(self.d), "add", "-A")
        g.git(str(self.d), "commit", "-qm", "un")
        dest = Path(tempfile.mkdtemp())
        g.exporter(str(self.d), ["aide.html"], str(dest))
        self.assertEqual(Path(g.lire_liens(str(self.d))["copies"]["aide.html"]["src"]), (dest / "aide.html").resolve())
        self.assertEqual(g.mises_a_jour(str(self.d)), {})
        (dest / "aide.html").write_text("v2 dans la copie")
        self.assertEqual(list(g.mises_a_jour(str(self.d))), ["aide.html"])
        g.mettre_a_jour(str(self.d), ["aide.html"])
        self.assertEqual((self.d / "aide.html").read_text(), "v2 dans la copie")
        self.assertEqual(g.mises_a_jour(str(self.d)), {})


    def test_branches_fusion_et_suppression(self):
        r = str(self.d)
        self.ecrire("a.txt", "base\n")
        g.git(r, "add", "-A")
        g.git(r, "commit", "-qm", "un")
        principale = g.branche(r)
        g.git(r, "switch", "-q", "-c", "idee")
        self.ecrire("a.txt", "idee\n")
        g.git(r, "commit", "-qam", "idee")
        g.git(r, "switch", "-q", principale)
        noms = {b["name"] for b in g.branches(r)["local"]}
        self.assertEqual(noms, {principale, "idee"})
        # Pas fusionnée : Sloop demande avant de perdre des enregistrements.
        self.assertEqual(g.supprimer_branche(r, "idee"), {"unmerged": True})
        # Conflit : la fusion reste en cours, à corriger.
        self.ecrire("a.txt", "principale\n")
        g.git(r, "commit", "-qam", "principale")
        self.assertTrue(g.fusionner(r, "idee").get("conflict"))
        g.git(r, "merge", "--abort")
        # Sans conflit : fusion faite, puis la branche peut partir.
        g.git(r, "reset", "-q", "--hard", "HEAD~1")
        self.assertTrue(g.fusionner(r, "idee").get("merged"))
        self.assertTrue(g.fusionner(r, "idee").get("uptodate"))
        g.renommer_branche(r, "idee", "idee-2")
        g.supprimer_branche(r, "idee-2")
        self.assertEqual({b["name"] for b in g.branches(r)["local"]}, {principale})
        with self.assertRaises(g.Erreur):
            g.supprimer_branche(r, principale)


    def test_largeur_des_colonnes_par_projet(self):
        g.garder_colonnes(str(self.d), "sloop-colonnes-eo6", [270, 118, 466, 140, 120, 70])
        self.assertEqual(g.colonnes(str(self.d)), {"sloop-colonnes-eo6": [270, 118, 466, 140, 120, 70]})
        self.assertEqual(g.colonnes(str(self.d) + "-autre"), {})
        g.garder_colonnes(str(self.d), "sloop-colonnes-eo6", None)
        self.assertEqual(g.colonnes(str(self.d)), {})
        for mauvais in (["a"], [5], "x"):
            with self.assertRaises(g.Erreur):
                g.garder_colonnes(str(self.d), "sloop-colonnes-eo6", mauvais)


    def test_fusion_prend_les_changements_de_github(self):
        base = Path(tempfile.mkdtemp())
        srv, a, b = base / "srv.git", base / "A", base / "B"
        g.git(str(base), "init", "-q", "--bare", str(srv))
        for d in (a, b):
            g.git(str(base), "clone", "-q", str(srv), str(d))
            g.git(str(d), "config", "user.name", "X")
            g.git(str(d), "config", "user.email", "x@x")
        (a / "f.txt").write_text("base")
        g.git(str(a), "switch", "-q", "-c", "master")
        g.git(str(a), "add", "-A")
        g.git(str(a), "commit", "-qm", "base")
        g.git(str(a), "push", "-q", "-u", "origin", "master")
        g.git(str(a), "switch", "-q", "-c", "idee")
        g.git(str(b), "pull", "-q", "origin", "master")
        g.git(str(b), "switch", "-q", "master")
        (b / "autre.txt").write_text("de B")
        g.git(str(b), "add", "-A")
        g.git(str(b), "commit", "-qm", "modif de B")
        g.git(str(b), "push", "-q", "origin", "master")
        # Sans « Récupérer » sur master : la fusion va chercher la version de GitHub.
        r = g.fusionner(str(a), "master")
        self.assertTrue(r.get("merged") and r.get("online"))
        self.assertTrue((a / "autre.txt").exists())
        # Divergé : master de l'ordinateur et master de GitHub ont chacun un enregistrement.
        g.git(str(a), "switch", "-q", "master")
        (a / "local.txt").write_text("l")
        g.git(str(a), "add", "-A")
        g.git(str(a), "commit", "-qm", "local")
        g.git(str(a), "switch", "-q", "idee")
        (b / "encore.txt").write_text("e")
        g.git(str(b), "add", "-A")
        g.git(str(b), "commit", "-qm", "encore")
        g.git(str(b), "push", "-q", "origin", "master")
        g.fusionner(str(a), "master")
        self.assertTrue((a / "local.txt").exists() and (a / "encore.txt").exists())
        self.assertTrue(g.fusionner(str(a), "master").get("uptodate"))


    def test_envoyer_une_partie(self):
        base = Path(tempfile.mkdtemp())
        srv, a = base / "srv.git", base / "A"
        g.git(str(base), "init", "-q", "--bare", str(srv))
        g.git(str(base), "clone", "-q", str(srv), str(a))
        g.git(str(a), "config", "user.name", "X")
        g.git(str(a), "config", "user.email", "x@x")
        g.git(str(a), "switch", "-q", "-c", "master")
        for n in ("un", "deux", "trois"):
            (a / (n + ".txt")).write_text(n)
            g.git(str(a), "add", "-A")
            g.git(str(a), "commit", "-qm", n)
        attente = g.a_envoyer(str(a))
        self.assertEqual([c["subject"] for c in attente], ["trois", "deux", "un"])
        self.assertEqual(attente[0]["files"], [{"state": "A", "path": "trois.txt"}])
        g.envoyer_jusqua(str(a), attente[1]["hash"])  # « un » et « deux » seulement
        self.assertEqual([c["subject"] for c in g.a_envoyer(str(a))], ["trois"])
        g.envoyer_jusqua(str(a), None)
        self.assertEqual(g.a_envoyer(str(a)), [])
        with self.assertRaises(g.Erreur):
            (a / "q.txt").write_text("q")
            g.git(str(a), "add", "-A")
            g.git(str(a), "commit", "-qm", "q")
            g.envoyer_jusqua(str(a), "0" * 40)


    # ---------- Outils (1.4.0) ----------

    def enr(self, nom, texte, message, push=False):
        self.ecrire(nom, texte)
        return self.a("commit", paths=[nom], message=message, push=push)

    def test_outil_corriger_et_sauvegarde(self):
        self.enr("a.txt", "1", "Premier", push=True)
        with self.assertRaises(g.Erreur):
            self.a("amend", message="Nouveau")      # déjà envoyé
        self.enr("b.txt", "1", "Deuxiem")
        self.ecrire("oubli.txt", "o")
        self.a("amend", message="Deuxième", paths=["oubli.txt"])
        t = self.a("tools")["tools"]
        self.assertEqual(t["last"]["message"], "Deuxième")
        self.assertIn("oubli.txt", g.suivis(self.r))
        self.assertEqual([b["kind"] for b in t["backups"]], ["correction"])
        self.assertTrue(any(x["kind"] == "amend" for x in t["reflog"]))
        perdu = t["backups"][0]
        self.assertEqual(perdu["subject"], "Deuxiem")
        r = self.a("backup", ref=perdu["ref"], name="ancienne")
        self.assertIn("ancienne", r["state"]["branches"])

    def test_outil_mettre_de_cote(self):
        self.enr("a.txt", "1", "Premier")
        self.ecrire("a.txt", "2")
        self.ecrire("neuf.txt", "n")
        self.a("stash", message="Essai")
        self.assertEqual(self.noms(), {})
        c = self.a("tools")["tools"]["stashes"]
        self.assertEqual((c[0]["subject"], c[0]["count"]), ("Essai", 2))
        self.a("stashapply", hash=c[0]["hash"])
        self.assertEqual(self.noms(), {"a.txt": "modifie", "neuf.txt": "nouveau"})
        self.a("stash", message="Deux")
        h = self.a("tools")["tools"]["stashes"][0]["hash"]
        self.a("stashdrop", hash=h)
        t = self.a("tools")["tools"]
        self.assertEqual(t["stashes"], [])
        jete = [x for x in t["backups"] if x["hash"] == h]
        self.assertEqual(len(jete), 1)
        self.a("backup", ref=jete[0]["ref"])
        self.assertIn("a.txt", self.noms())

    def test_outil_comparer_et_auteurs(self):
        self.enr("p.txt", "un\ndeux\n", "V1")
        self.enr("p.txt", "un\nDEUX\ntrois\n", "V2")
        v = self.a("fileversions", path="p.txt")["versions"]
        self.assertEqual([x["subject"] for x in v], ["V2", "V1"])
        d = self.a("compare", path="p.txt", a=v[1]["hash"], b=v[0]["hash"])["diff"]
        self.assertIn("-deux", d)
        self.assertIn("+trois", d)
        self.ecrire("p.txt", "un\nDEUX\ntrois\nquatre\n")
        self.assertIn("+quatre", self.a("compare", path="p.txt", a=v[0]["hash"], b="")["diff"])
        lignes = self.a("blame", path="p.txt", ref="")["lines"]
        self.assertEqual([x["subject"] for x in lignes[:3]], ["V1", "V2", "V2"])
        self.assertTrue(lignes[3]["new"])
        with self.assertRaises(g.Erreur):
            self.a("compare", path="../x", a=v[0]["hash"], b="")

    def test_outil_etiquettes(self):
        self.enr("a.txt", "1", "Premier", push=True)
        self.a("tag", name="v1.0", hash="", message="Première version")
        with self.assertRaises(g.Erreur):
            self.a("tag", name="v 1", hash="")
        st = self.a("state")["state"]
        self.assertEqual(st["log"][0]["tags"], ["v1.0"])
        self.assertEqual(self.a("tagsremote")["remote"], [])
        self.a("tagpush", names=["v1.0"])
        self.assertEqual(self.a("tagsremote")["remote"], ["v1.0"])
        self.a("tagdelete", name="v1.0", remote=True)
        self.assertEqual(self.a("tagsremote")["remote"], [])
        self.assertEqual(self.a("tools")["tools"]["tags"], [])

    def test_outil_prendre_et_reorganiser(self):
        self.enr("a.txt", "1", "Base", push=True)
        self.a("branch", branch="essai")
        self.enr("b.txt", "b", "Sur essai")
        self.a("switch", branch="main")
        lst = self.a("picklist", branch="essai")["commits"]
        self.assertEqual([c["subject"] for c in lst], ["Sur essai"])
        self.a("pick", hash=lst[0]["hash"])
        self.assertTrue((self.d / "b.txt").exists())
        self.assertEqual(self.a("picklist", branch="essai")["commits"], [])
        self.enr("c.txt", "c", "Trois")
        self.enr("d.txt", "d", "Quatre")
        att = list(reversed(g.a_envoyer(self.r)))
        self.assertEqual(len(att), 3)
        plan = [{"hash": att[0]["hash"], "message": "Pris de essai"},
                {"hash": att[1]["hash"], "message": "C et D"},
                {"hash": att[2]["hash"], "message": "", "join": True}]
        self.a("tag", name="v2", hash=att[2]["hash"], message="Deux")
        self.a("reorder", plan=plan)
        self.assertEqual(g.etiquettes(self.r)[0]["hash"], git(self.d, "rev-parse", "HEAD").strip())
        self.assertEqual([c["subject"] for c in g.a_envoyer(self.r)], ["C et D", "Pris de essai"])
        self.assertEqual(self.noms(), {})
        self.assertTrue((self.d / "d.txt").exists())
        with self.assertRaises(g.Erreur):
            self.a("reorder", plan=plan)

    def test_outil_recherche_du_probleme(self):
        for i in range(1, 9):
            self.enr("n.txt", "bon %d" % i if i < 6 else "mauvais %d" % i, "Version %d" % i)
        log = self.a("state")["state"]["log"]
        premier = log[-1]["full"]
        r = self.a("bisectstart", good=premier)
        self.assertTrue(r["state"]["bisect"])
        with self.assertRaises(g.Erreur):
            self.a("commit", paths=["n.txt"], message="non")
        for _ in range(10):
            ok = (self.d / "n.txt").read_text().startswith("bon")
            r = self.a("bisectanswer", answer="good" if ok else "bad")
            if "found" in r:
                break
        self.assertEqual(r["found"]["subject"], "Version 6")
        self.assertIsNone(r["state"]["bisect"])
        self.assertEqual(r["state"]["branch"], "main")
        self.a("bisectstart", good=premier)
        self.assertEqual(self.a("bisectstop")["state"]["branch"], "main")
        # Sans le texte de Git (il change selon les versions), Sloop trouve quand même le résultat.
        git(self.d, "bisect", "start", "HEAD", premier)
        for _ in range(10):
            if g._premier_mauvais(self.r, ""):
                break
            ok = (self.d / "n.txt").read_text().startswith("bon")
            git(self.d, "bisect", "good" if ok else "bad")
        h = g._premier_mauvais(self.r, "")
        self.assertEqual(git(self.d, "log", "-1", "--format=%s", h).strip(), "Version 6")
        git(self.d, "bisect", "reset")

    def test_outil_sous_projets(self):
        self.enr("a.txt", "1", "Base", push=True)
        autre = self.t / "autre"
        autre.mkdir()
        git(autre, "init", "-q", "-b", "main")
        (autre / "lib.txt").write_text("lib")
        git(autre, "add", ".")
        git(autre, "commit", "-qm", "lib")
        git(self.d, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(autre), "lib")
        s = self.a("tools")["tools"]["subs"]
        self.assertEqual([(x["path"], x["state"]) for x in s], [("lib", "ok")])
        self.assertEqual(set(self.noms()), {".gitmodules", "lib"})
        self.a("subremove", path="lib")
        self.assertEqual(self.a("tools")["tools"]["subs"], [])
        with self.assertRaises(g.Erreur):
            self.a("subadd", url="pas une adresse", path="x")

    def test_outil_dossiers_de_travail(self):
        self.enr("a.txt", "1", "Base", push=True)
        wt = self.t / "essai"
        r = self.a("wtadd", branch="essai", path=str(wt), new=True)
        self.assertTrue(os.path.samefile(r["path"], wt))
        w = self.a("tools")["tools"]["worktrees"]
        self.assertEqual([x["branch"] for x in w], ["main", "essai"])
        (wt / "x.txt").write_text("x")
        with self.assertRaises(g.Erreur):
            self.a("wtremove", path=w[1]["path"])
        (wt / "x.txt").unlink()
        r = self.a("wtremove", path=w[1]["path"])
        self.assertFalse(wt.exists())
        self.assertTrue(Path(r["trash"], "essai", "a.txt").exists())
        self.assertEqual(len(self.a("tools")["tools"]["worktrees"]), 1)

    def test_outil_gros_fichiers(self):
        self.enr("a.txt", "1", "Base")
        t = self.a("tools")["tools"]["lfs"]
        if not t["present"]:
            self.skipTest("Git LFS absent")
        self.a("lfstrack", pattern="*.mp4")
        self.assertEqual(self.a("tools")["tools"]["lfs"]["patterns"], ["*.mp4"])
        with self.assertRaises(g.Erreur):
            self.a("lfstrack", pattern="a b")
        self.a("lfsuntrack", pattern="*.mp4")
        self.assertEqual(self.a("tools")["tools"]["lfs"]["patterns"], [])

    # ---------- 1.5.0 ----------

    def test_v15_verifier_avant_envoi_et_retirer(self):
        self.enr("a.txt", "1", "Base", push=True)
        self.ecrire(".env", "CLE=1")
        self.ecrire("config.py", 'password = "Tr3sSecret!"\ncle = "ghp_' + "a" * 36 + '"\n')
        self.a("commit", paths=[".env", "config.py"], message="Config")
        r = self.a("pushcheck")
        genres = sorted((x["path"], x["kind"]) for x in r["alerts"])
        self.assertEqual(genres, [(".env", "fichier"), ("config.py", "github"), ("config.py", "motdepasse")])
        self.assertNotIn("Tr3sSecret", str(r))
        self.a("purge", path=".env")
        self.assertEqual([x["path"] for x in self.a("pushcheck")["alerts"]], ["config.py", "config.py"])
        self.assertTrue((self.d / ".env").exists())
        self.assertIn("/.env", (self.d / ".gitignore").read_text())
        self.assertNotIn(".env", git(self.d, "ls-tree", "-r", "--name-only", "HEAD"))
        self.assertTrue(any(b["kind"] == "retrait" for b in self.a("tools")["tools"]["backups"]))

    def test_v15_annuler(self):
        self.enr("a.txt", "un\n", "Base", push=True)
        self.enr("a.txt", "deux\n", "Deux", push=True)
        h = self.a("state")["state"]["log"][0]["full"]
        self.a("undo", hash=h)
        self.assertEqual((self.d / "a.txt").read_text(), "un\n")
        self.assertEqual(self.a("state")["state"]["log"][0]["subject"], "Annule « Deux »")
        with self.assertRaises(g.Erreur):
            self.a("undo", hash=h)          # déjà annulé
        self.enr("b.txt", "b", "Oups")
        self.a("undolast")
        self.assertEqual(self.noms(), {"b.txt": "nouveau"})
        self.assertEqual(self.a("state")["state"]["log"][0]["subject"], "Annule « Deux »")
        self.a("push")
        with self.assertRaises(g.Erreur):
            self.a("undolast")

    def test_v15_regler_un_conflit(self):
        self.enr("p.txt", "base\n", "Base", push=True)
        self.a("branch", branch="autre")
        self.enr("p.txt", "autre\n", "Sur autre")
        self.a("switch", branch="main")
        self.enr("p.txt", "main\n", "Sur main")
        r = g.api("brmerge", {"repo": self.r, "branch": "autre"})
        self.assertEqual(self.noms().get("p.txt"), "conflit")
        v = self.a("conflict", path="p.txt")
        self.assertEqual((v["mine"].replace("\r\n", "\n"), v["theirs"].replace("\r\n", "\n")), ("main\n", "autre\n"))
        self.a("resolve", path="p.txt", choice="both")
        t = (self.d / "p.txt").read_text()
        self.assertIn("main", t)
        self.assertIn("autre", t)
        self.assertNotEqual(self.noms().get("p.txt"), "conflit")

    def test_v15_enregistrer_une_partie(self):
        self.enr("p.txt", "".join("ligne %d\n" % i for i in range(1, 31)), "Base")
        lignes = ["ligne %d\n" % i for i in range(1, 31)]
        lignes[1] = "DEUX\n"
        lignes[27] = "VINGT-HUIT\n"
        self.ecrire("p.txt", "".join(lignes))
        m = self.a("hunks", path="p.txt")["hunks"]
        self.assertEqual(len(m), 2)
        tout0 = [[0, i] for i, l in enumerate(m[0].rstrip("\n").split("\n")[1:]) if l[:1] in "+-"]
        self.a("commitparts", path="p.txt", lines=tout0, message="Seulement le début")
        self.assertIn("DEUX", git(self.d, "show", "HEAD:p.txt"))
        self.assertNotIn("VINGT-HUIT", git(self.d, "show", "HEAD:p.txt"))
        self.assertIn("VINGT-HUIT", (self.d / "p.txt").read_text())
        self.assertEqual(self.noms(), {"p.txt": "modifie"})
        self.assertEqual(len(self.a("hunks", path="p.txt")["hunks"]), 1)

    def test_v15_changer_l_ordre_et_retirer(self):
        self.enr("a.txt", "a", "Base", push=True)
        self.enr("b.txt", "b", "B")
        self.enr("c.txt", "c", "C")
        self.enr("d.txt", "d", "D")
        att = list(reversed(g.a_envoyer(self.r)))
        plan = [{"hash": att[2]["hash"], "message": "D d'abord"}, {"hash": att[0]["hash"], "message": "B"},
                {"hash": att[1]["hash"], "message": "C", "drop": True}]
        self.a("reorder", plan=plan)
        self.assertEqual([c["subject"] for c in g.a_envoyer(self.r)], ["B", "D d'abord"])
        self.assertFalse((self.d / "c.txt").exists())
        self.assertEqual(self.noms(), {})
        b = [x for x in self.a("tools")["tools"]["backups"] if x["kind"] == "reorganisation"][0]
        self.a("backup", ref=b["ref"], name="avant")
        self.assertIn("c.txt", git(self.d, "ls-tree", "-r", "--name-only", "avant"))

    def test_v15_chercher(self):
        self.enr("contact.html", "c", "Ajoute la page")
        self.enr("a.txt", "a", "Corrige le Menu")
        self.assertEqual([x["subject"] for x in self.a("search", q="menu")["results"]], ["Corrige le Menu"])
        self.assertEqual([x["subject"] for x in self.a("search", q="CONTACT")["results"]], ["Ajoute la page"])
        self.assertEqual(self.a("search", q="rien du tout")["results"], [])

    def test_v15_decrire_les_changements(self):
        self.enr("p.txt", "".join("%d\n" % i for i in range(10)), "Base")
        self.ecrire("p.txt", "".join("%d\n" % i for i in range(10)).replace("3\n", "TROIS\n") + "fin\n")
        self.ecrire("dossier/neuf.txt", "a\nb\nc\n")
        r = {f["path"]: f for f in self.a("describe", paths=["p.txt", "dossier/neuf.txt"])["files"]}
        self.assertEqual((r["p.txt"]["added"], r["p.txt"]["removed"]), (2, 1))
        self.assertEqual((r["dossier/neuf.txt"]["state"], r["dossier/neuf.txt"]["lines"]), ("nouveau", 3))

    def test_v15_enregistrer_ligne_par_ligne(self):
        self.enr("p.txt", "".join("ligne %d\n" % i for i in range(1, 11)), "Base")
        t = "".join("ligne %d\n" % i for i in range(1, 11)).replace("ligne 2\n", "DEUX\n").replace("ligne 3\n", "TROIS\n")
        self.ecrire("p.txt", t + "fin\n")
        h = self.a("hunks", path="p.txt")["hunks"]
        choix = [[k, i] for k, m in enumerate(h) for i, l in enumerate(m.rstrip("\n").split("\n")[1:])
                 if l.rstrip("\r") in ("-ligne 2", "+DEUX", "+fin")]
        self.assertEqual(len(choix), 3)
        self.a("commitparts", path="p.txt", lines=choix, message="Deux et fin")
        enr = git(self.d, "show", "HEAD:p.txt").replace("\r\n", "\n")
        self.assertIn("DEUX\n", enr)
        self.assertIn("ligne 3\n", enr)
        self.assertNotIn("TROIS", enr)
        self.assertTrue(enr.endswith("fin\n"))
        self.assertIn("TROIS", (self.d / "p.txt").read_text())
        with self.assertRaises(g.Erreur):
            self.a("commitparts", path="p.txt", lines=[], message="rien")

    def test_v15_changements_ligne_par_ligne(self):
        base = "".join("ligne %d\n" % i for i in range(1, 11))
        self.enr("p.txt", base, "Base")
        self.ecrire("p.txt", base.replace("ligne 2\n", "DEUX\n").replace("ligne 9\n", "NEUF\n"))
        self.ecrire("neuf.txt", "bonjour\n")
        h = self.a("hunks", path="p.txt")["hunks"]
        choix = [[k, i] for k, m in enumerate(h) for i, l in enumerate(m.rstrip("\n").split("\n")[1:])
                 if l.rstrip("\r") in ("-ligne 2", "+DEUX")]
        self.a("commit", paths=["p.txt", "neuf.txt"], message="En partie", lines={"p.txt": choix})
        enr = git(self.d, "show", "HEAD:p.txt").replace("\r\n", "\n")
        self.assertIn("DEUX", enr)
        self.assertNotIn("NEUF", enr)
        self.assertIn("neuf.txt", git(self.d, "ls-files"))
        etat = {f["path"]: f["state"] for f in self.a("state")["state"]["files"]}
        self.assertEqual(etat, {"p.txt": "modifie"})
        self.assertIn("NEUF", (self.d / "p.txt").read_text())
        self.a("commit", paths=["p.txt"], message="Le reste", lines={})
        self.assertIn("NEUF", git(self.d, "show", "HEAD:p.txt"))

    def test_v16_fenetres_guide(self):
        self.assertEqual(g.api("repos", {}).get("guide"), {})
        r = g.api("guide", {"step": "save", "hide": True})["guide"]
        self.assertEqual(r, {"pages": True, "seen": []})          # l'ancien guide « Pour commencer » n'existe plus
        g.api("guide", {"seen": "s7"})
        r = g.api("guide", {"pages": False, "seen": "s7"})["guide"]
        self.assertEqual((r["pages"], r["seen"]), (False, ["s7"]))

    def test_v16_ce_qui_a_change_dans_le_code(self):
        self.enr("app.py", "import os\n\nTOTAL = 3\n\ndef lire(x):\n    # lit\n    return x\n\ndef vieux():\n    pass\n", "Base")
        self.ecrire("app.py", "import os\nimport json\n\nTOTAL = 4\n\ndef lire(x):\n    # lit le fichier\n    return x * 2\n")
        self.ecrire("page.html", '<h1>Bonjour</h1>\n<button id="envoyer" class="gros">OK</button>\n<!-- fin -->\n')
        r = {f["path"]: f["what"] for f in self.a("describe", paths=["app.py", "page.html"])["files"]}
        quoi = {(x["k"], x["a"], x.get("n") or x.get("c")) for x in r["app.py"]}
        self.assertTrue({("fonction", 1, "lire()"), ("fonction", 2, "vieux()"), ("variable", 1, "TOTAL"),
                         ("import", 0, "json"), ("note", 1, 1)} <= quoi, quoi)
        quoi = {(x["k"], x["a"], x.get("n") or x.get("c")) for x in r["page.html"]}
        self.assertTrue({("id", 0, "envoyer"), ("cls", 0, "gros"), ("titre", 0, "Bonjour"), ("note", 0, 1)} <= quoi, quoi)
        h = self.a("hunks", path="app.py")["hunks"]
        seul = [[k, i] for k, m in enumerate(h) for i, l in enumerate(m.rstrip("\n").split("\n")[1:]) if l.rstrip("\r") == "+import json"]
        r = self.a("describe", paths=["app.py"], lines={"app.py": seul})["files"][0]["what"]
        self.assertEqual([(x["k"], x["a"], x["n"]) for x in r], [("import", 0, "json")])

    def test_v16_analyse_css_json_md(self):
        m = lambda t: [(x["k"], x["a"], x.get("n"), x.get("m")) for x in g.analyser_changements(*t)]
        self.assertEqual(m(("s.css", ["@@ -1,3 +1,3 @@\n .titre {\n-  color: red;\n+  color: blue;\n }\n"])), [("style", 1, ".titre", None)])
        self.assertEqual(m(("c.json", ['@@ -1,2 +1,2 @@\n {\n-  "port": 80\n+  "port": 8080\n'])), [("cle", 1, "port", None)])
        self.assertEqual(m(("L.md", ["@@ -1 +1 @@\n-## Installer\n+## Installer sur Windows\n"])), [("titre", 3, "Installer", "Installer sur Windows")])
        self.assertEqual(m(("photo.png", ["@@ -1 +1 @@\n-a\n+b\n"])), [])

    def test_v16_numeros_des_lignes(self):
        h = ["@@ -1,10 +1,10 @@\n a\n-b\n+B\n-c\n+C\n d\n-e\n+E\n f\n g\n h\n+i\n"]
        self.assertEqual(g._numeros(h), [[2, 3], [5, 5], [9, 9]])
        self.assertEqual(g._numeros(h, {0: {2, 4}}), [[2, 3]])
        self.assertEqual(g._numeros(["@@ -5,3 +5,1 @@\n x\n-y\n-z\n"]), [[6, 6]])

    def test_v17_annuler_un_fichier(self):
        self.ecrire("a.txt", "un\ndeux\n")
        self.ecrire("b.txt", "garde")
        self.a("commit", paths=["a.txt", "b.txt"], message="base")
        self.ecrire("a.txt", "un\nDEUX\n")
        self.ecrire("b.txt", "change aussi")
        self.ecrire("neuf.txt", "nouveau")
        r = self.a("discard", paths=["a.txt", "neuf.txt"])
        self.assertEqual(r["count"], 2)
        self.assertEqual((self.d / "a.txt").read_text("utf-8"), "un\ndeux\n")
        self.assertFalse((self.d / "neuf.txt").exists())
        self.assertEqual(self.noms(), {"b.txt": "modifie"})
        copie = Path(r["trash"])
        self.assertTrue(any(x.name == "neuf.txt" for x in copie.rglob("*")))
        self.assertTrue(any(x.name == "a.txt" and "DEUX" in x.read_text("utf-8") for x in copie.rglob("a.txt")))

    def test_v17_ouvrir_fichier(self):
        self.ecrire("a.txt")
        os.environ["DEPOT_GIT_SANS_OUVRIR"] = "1"
        self.addCleanup(os.environ.pop, "DEPOT_GIT_SANS_OUVRIR", None)
        self.assertTrue(self.a("openfile", path="a.txt", mode="edit").get("opened"))
        with self.assertRaises(Exception):
            self.a("openfile", path="../dehors.txt", mode="edit")

    def test_v17_historique_parents_et_branches(self):
        self.ecrire("a.txt")
        self.a("commit", paths=["a.txt"], message="un", push=True)
        git(self.d, "checkout", "-q", "-b", "menu")
        self.ecrire("m.txt")
        self.a("commit", paths=["m.txt"], message="menu")
        git(self.d, "checkout", "-q", "main")
        self.ecrire("p.txt")
        self.a("commit", paths=["p.txt"], message="pied")
        git(self.d, "merge", "-q", "--no-ff", "menu", "-m", "fusion")
        log = self.a("state")["state"]["log"]
        self.assertEqual(len(log[0]["parents"]), 2)
        self.assertIn("main", log[0]["heads"])
        self.assertTrue(any("menu" in c["heads"] for c in log))
        self.assertEqual(self.a("branches")["default"], "main")

    def test_v18_espaces_et_lignes_autour(self):
        self.ecrire("a.py", "def f():\n    return 1\n" + "".join("%d\n" % i for i in range(40)))
        self.a("commit", paths=["a.py"], message="base")
        self.ecrire("a.py", "def f():\n        return 1\n" + "".join("%d\n" % i for i in range(40)).replace("20\n", "vingt\n"))
        normal = self.a("diff", path="a.py")["diff"]
        self.assertIn("+        return 1", normal)
        sans = self.a("diff", path="a.py", ws=True)["diff"]
        self.assertNotIn("+        return 1", sans)
        self.assertIn("+vingt", sans)
        tout = self.a("diff", path="a.py", ctx=-1)["diff"]
        self.assertIn(" 39", tout)
        self.assertNotIn(" 39", normal)
        self.ecrire("a.py", "def f():\n        return 1\n" + "".join("%d\n" % i for i in range(40)))
        self.assertIn("Seuls des espaces", self.a("diff", path="a.py", ws=True)["diff"])

    def test_v18_glisser_des_fichiers(self):
        import base64
        b = lambda t: base64.b64encode(t.encode()).decode()
        self.ecrire("web/a.txt", "ancien")
        self.a("commit", paths=["web/a.txt"], message="base")
        fs = [{"path": "a.txt", "data": b("nouveau")}, {"path": "img/b.txt", "data": b("bé")}]
        r = self.a("drop", dir=str(self.d / "web"), files=[{"path": f["path"]} for f in fs], check=True)
        self.assertEqual(r["exists"], ["web/a.txt"])
        r = self.a("drop", dir=str(self.d / "web"), files=fs)
        self.assertEqual(r["count"], 1)
        self.assertEqual((self.d / "web/a.txt").read_text("utf-8"), "ancien")
        self.assertEqual((self.d / "web/img/b.txt").read_text("utf-8"), "bé")
        r = self.a("drop", dir="web", files=fs, overwrite=True)
        self.assertEqual((self.d / "web/a.txt").read_text("utf-8"), "nouveau")
        self.assertTrue(any(x.read_text("utf-8") == "ancien" for x in Path(r["trash"]).rglob("a.txt")))
        for mauvais in ("../dehors.txt", ".git/config", "a/../../x", "c:x"):
            with self.assertRaises(Exception):
                self.a("drop", dir="", files=[{"path": mauvais, "data": b("x")}])
        with self.assertRaises(Exception):
            self.a("drop", dir=str(self.t), files=[{"path": "x.txt", "data": b("x")}])
        self.assertFalse((self.t / "dehors.txt").exists())

    def test_v18_nouvelle_version(self):
        f = self.t / "rel.json"
        f.write_text(json.dumps({"tag_name": "v99.0.1", "html_url": "https://github.com/Bouly47/sloop/releases/tag/v99.0.1"}))
        os.environ["DEPOT_GIT_MAJ_URL"] = f.as_uri()
        self.addCleanup(os.environ.pop, "DEPOT_GIT_MAJ_URL", None)
        r = g.api("newver", {"force": True})
        self.assertTrue(r["newer"])
        self.assertEqual(r["latest"], "99.0.1")
        g.api("newverset", {"skip": "99.0.1"})
        self.assertFalse(g.api("newver", {})["newer"])
        g.api("newverset", {"off": True})
        self.assertTrue(g.api("newver", {})["off"])
        f.write_text(json.dumps({"tag_name": "v0.1"}))
        self.assertFalse(g.api("newver", {"force": True})["newer"])

    def test_v18_demandes_de_fusion(self):
        self.a("settings", remote="https://github.com/moi/site.git")
        rep = {
            "/repos/moi/site/pulls?state=open&per_page=20": [{"number": 3, "title": "Menu", "html_url": "https://github.com/moi/site/pull/3",
                                                             "head": {"ref": "menu", "sha": "abc"}, "base": {"ref": "main"},
                                                             "user": {"login": "ami"}, "updated_at": "2026-12-29T10:00:00Z"}],
            "/repos/moi/site/pulls/3/reviews?per_page=100": [{"user": {"login": "x"}, "state": "APPROVED"},
                                                              {"user": {"login": "y"}, "state": "CHANGES_REQUESTED"}],
            "/repos/moi/site/commits/abc/check-runs?per_page=100": {"check_runs": [{"status": "completed", "conclusion": "success"},
                                                                                    {"status": "completed", "conclusion": "failure"}]},
            "/repos/moi/site/commits/abc/status": {"statuses": [{"state": "pending"}]}}
        vieux = (g.github, g.connexion_github)
        g.github = lambda j, m, c, corps=None: (200, rep[c])
        g.connexion_github = lambda repo, muet=False: ("jeton", None)
        self.addCleanup(lambda: (setattr(g, "github", vieux[0]), setattr(g, "connexion_github", vieux[1])))
        p = self.a("pulls")["pulls"][0]
        self.assertEqual((p["number"], p["branch"], p["review"], p["checks"]), (3, "menu", "changes", "fail"))
        self.assertEqual(p["counts"], {"ok": 1, "fail": 1, "run": 1})
        self.assertEqual(p["updated"], "2026-12-29 10:00")

    def test_v18_adresses_web(self):
        os.environ["DEPOT_GIT_SANS_OUVRIR"] = "1"
        self.addCleanup(os.environ.pop, "DEPOT_GIT_SANS_OUVRIR", None)
        vieux = g.webbrowser.open
        g.webbrowser.open = lambda u: True
        self.addCleanup(setattr, g.webbrowser, "open", vieux)
        for u in ("https://github.com/moi/site/pull/12", "https://github.com/moi/site/pulls",
                  "https://github.com/Bouly47/sloop/releases/tag/v1.9.0"):
            self.assertTrue(g.api("web", {"url": u})["ok"])
        with self.assertRaises(Exception):
            g.api("web", {"url": "https://exemple.com/pull/1"})

    def test_v19_annuler_et_refaire(self):
        self.ecrire("a.txt", "1\n")
        self.a("commit", paths=["a.txt"], message="un")
        self.ecrire("a.txt", "2\n")
        self.assertIn("deux", self.a("commit", paths=["a.txt"], message="deux")["undo"])
        self.a("undoaction")
        self.assertEqual(self.noms(), {"a.txt": "modifie"})
        self.assertEqual((self.d / "a.txt").read_text("utf-8"), "2\n")
        self.a("redoaction")
        self.assertEqual(self.noms(), {})
        self.assertEqual(git(self.d, "log", "-1", "--format=%s").strip(), "deux")
        self.a("branch", branch="essai")
        self.a("switch", branch="main")
        self.a("brdelete", branch="essai", force=True)
        self.a("undoaction")
        self.assertIn("essai", git(self.d, "branch", "--format=%(refname:short)").split())
        self.ecrire("a.txt", "3\n")
        self.ecrire("n.txt", "neuf")
        self.a("discard", paths=["a.txt", "n.txt"])
        self.assertEqual(self.noms(), {})
        self.a("undoaction")
        self.assertEqual(self.noms(), {"a.txt": "modifie", "n.txt": "nouveau"})
        self.a("discard", paths=["a.txt", "n.txt"])
        self.a("trash", paths=["a.txt"])
        self.assertEqual(self.noms(), {"a.txt": "supprime"})
        self.a("undoaction")
        self.assertEqual(self.noms(), {})
        self.a("commit", paths=["a.txt"], message="vide", push=True) if self.noms() else None
        self.ecrire("a.txt", "4\n")
        self.a("commit", paths=["a.txt"], message="quatre", push=True)
        with self.assertRaises(Exception):
            self.a("undoaction")

    def test_v19_coauteurs_et_images(self):
        git(self.d, "-c", "user.name=Marie", "-c", "user.email=marie@ex.com", "commit", "-q", "--allow-empty", "-m", "Marie")
        self.ecrire("b.txt")
        self.a("commit", paths=["b.txt"], message="ensemble", coauthors=[{"name": "Paul Roy", "email": "paul@ex.com"}])
        self.assertIn("Co-authored-by: Paul Roy <paul@ex.com>", git(self.d, "log", "-1", "--format=%B"))
        gens = {p["email"] for p in self.a("people")["people"]}
        self.assertEqual(gens, {"marie@ex.com", "paul@ex.com"})
        with self.assertRaises(Exception):
            self.a("commit", paths=["b.txt"], message="x", coauthors=[{"name": "A", "email": "pas-un-courriel"}])
        (self.d / "i.png").write_bytes(b"\x89PNG\r\n\x1a\nxx")
        self.a("commit", paths=["i.png"], message="img")
        (self.d / "i.png").write_bytes(b"\x89PNG\r\n\x1a\nyy")
        self.assertTrue(self.a("image", path="i.png", ref="HEAD")["data"].startswith("data:image/png;base64,"))
        self.assertNotEqual(self.a("image", path="i.png", ref="HEAD")["data"], self.a("image", path="i.png", ref="")["data"])
        with self.assertRaises(Exception):
            self.a("image", path="b.txt", ref="")

    def test_v19_arreter(self):
        import socket, threading
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(5)
        self.addCleanup(srv.close)
        attente = []
        threading.Thread(target=lambda: [attente.append(srv.accept()) for _ in range(3)], daemon=True).start()
        self.a("settings", remote="http://127.0.0.1:%d/x.git" % srv.getsockname()[1])
        res = {}
        def tirer():
            try:
                g.git(self.r, "fetch")
            except Exception as e:
                res["e"] = str(e)
        t = threading.Thread(target=tirer, daemon=True)     # ne bloque jamais la fin des tests
        t.start()
        fin = time.time() + 15
        while not g.EN_COURS and t.is_alive() and time.time() < fin:
            time.sleep(0.1)
        if not t.is_alive():
            self.skipTest("Git a refusé tout de suite ce serveur de test : rien à arrêter (%s)" % res.get("e", "")[:200])
        time.sleep(0.5)
        self.assertGreaterEqual(g.api("cancel", {})["stopped"], 1)
        t.join(30)
        self.assertFalse(t.is_alive())
        self.assertIn("arrêté", res.get("e", ""))
        g.ARRET["demande"] = False

    def test_v110_nettoyer_branches(self):
        self.ecrire("a.txt")
        self.a("commit", paths=["a.txt"], message="un", push=True)
        for b in ("fini", "aussi"):
            self.a("branch", branch=b)
            self.ecrire(b + ".txt")
            self.a("commit", paths=[b + ".txt"], message=b, push=True)
            self.a("switch", branch="main")
            self.a("brmerge", branch=b)
        self.a("branch", branch="encours")
        self.ecrire("e.txt")
        self.a("commit", paths=["e.txt"], message="e")
        self.a("switch", branch="main")
        r = self.a("brpurge", branches=["fini", "aussi", "encours", "main"], remote=True)
        self.assertEqual(sorted(r["deleted"]), ["aussi", "fini"])
        self.assertEqual(r["kept"], ["encours"])
        self.assertEqual(sorted(r["remote"]), ["aussi", "fini"])
        noms = lambda: set(git(self.d, "branch", "--format=%(refname:short)").split())
        self.assertEqual(noms(), {"main", "encours"})
        self.a("undoaction")
        self.assertEqual(noms(), {"main", "encours", "fini", "aussi"})

    def test_v110_compte_par_projet(self):
        self.assertEqual(self.a("state")["state"]["ghuser"], "")
        self.a("settings", ghuser="nordily")
        self.assertEqual(git(self.d, "config", "--get", "credential.https://github.com.username").strip(), "nordily")
        self.assertEqual(self.a("state")["state"]["ghuser"], "nordily")
        with self.assertRaises(Exception):
            self.a("settings", ghuser="pas un nom")
        self.a("settings", ghuser="")
        self.assertEqual(self.a("state")["state"]["ghuser"], "")
        self.assertIn("accounts", g.api("ghaccounts", {}))


class TestV1103(unittest.TestCase):
    def test_v1103_description_complete(self):
        d = Path(tempfile.mkdtemp())
        subprocess.run(["git", "init", "-q", "-b", "main", str(d)], check=True)
        subprocess.run(["git", "-C", str(d), "config", "user.name", "T"], check=True)
        subprocess.run(["git", "-C", str(d), "config", "user.email", "t@x"], check=True)
        (d / "a.txt").write_text("a\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(d), "add", "."], check=True)
        subprocess.run(["git", "-C", str(d), "commit", "-q", "-m", "version 1.10.3\n\n- ligne une\n- ligne deux"], check=True)
        j = g.etat(str(d))["log"][0]
        self.assertEqual(j["subject"], "version 1.10.3")
        self.assertIn("- ligne deux", j["body"])
        r = g.chercher(str(d), "ligne")["results"]
        self.assertTrue(r and "- ligne une" in r[0]["body"])


if __name__ == "__main__":
    unittest.main()


class TestV11012(unittest.TestCase):
    def test_v11012_message_pour_vscode(self):
        code = g.code_message()
        self.assertIn("function sugBuild(", code)
        self.assertIn("globalThis.sloopMessage", code)
        noeud = shutil.which("node")
        if not noeud:
            self.skipTest("Node.js absent : le code n'est pas exécuté")
        d = Path(tempfile.mkdtemp())
        subprocess.run(["git", "init", "-q", "-b", "main", str(d)], check=True)
        (d / "a.txt").write_text("un\n", encoding="utf-8")
        f = g.decrire(str(d), ["a.txt"], None)["files"]
        js = d / "m.js"
        js.write_text(code + "\nconsole.log(sloopMessage(%s))" % json.dumps(f), encoding="utf-8")
        r = subprocess.run([noeud, str(js)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("a.txt", r.stdout)


class TestV11025(unittest.TestCase):
    def test_v11025_remettre_des_lignes(self):
        d = Path(tempfile.mkdtemp())
        run = lambda *a: subprocess.run(["git", "-C", str(d), *a], check=True, capture_output=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(d)], check=True)
        run("config", "user.name", "T"); run("config", "user.email", "t@x")
        (d / "a.txt").write_text("".join("%d\n" % i for i in range(1, 13)), encoding="utf-8")
        run("add", "."); run("commit", "-qm", "base")
        (d / "a.txt").write_text("1\nDEUX\nNOUVELLE\n3\n5\n6\n7\n8\n9\n10\nONZE\n12\n", encoding="utf-8")
        m = g.parties_fichier(str(d), "a.txt")["hunks"]
        choix = []
        for k, h in enumerate(m):
            for i, l in enumerate(h.rstrip("\n").split("\n")[1:]):
                if l.rstrip("\r") in ("-2", "+DEUX", "-4"):
                    choix.append([k, i])
        g.annuler_lignes(str(d), "a.txt", choix)
        self.assertEqual((d / "a.txt").read_text(encoding="utf-8"), "1\n2\nNOUVELLE\n3\n4\n5\n6\n7\n8\n9\n10\nONZE\n12\n")
        with self.assertRaises(g.Erreur):
            g.annuler_lignes(str(d), "a.txt", [])

    def test_v11031_non_sauves_vscode(self):
        d = Path(tempfile.mkdtemp()).resolve()
        g.api("unsaved", {"files": [str(d / "a.py"), str(d / "sous" / "b.py"), "/ailleurs/c.py", 3]})
        self.assertEqual(g._non_sauves(str(d)), ["a.py", "sous/b.py"])
        g.api("unsaved", {"files": []})
        self.assertEqual(g._non_sauves(str(d)), [])

    def test_v11030_ligne_effacee(self):
        # une ligne dont tout le texte est effacé compte comme « enlevée », pas « modifiée »
        self.assertEqual(g._effacees(["@@ -1,4 +1,4 @@\n a\n-VERSION = 1\n+\n b\n-c\n+C\n"]), 1)
        self.assertEqual(g._effacees(["@@ -1,2 +1,2 @@\n-x\n+y\n"]), 0)
        d = Path(tempfile.mkdtemp())
        run = lambda *a: subprocess.run(["git", "-C", str(d), *a], check=True, capture_output=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(d)], check=True)
        run("config", "user.name", "T"); run("config", "user.email", "t@x")
        (d / "a.txt").write_bytes(b"a\nVERSION = 1\nb\n"); run("add", "."); run("commit", "-qm", "base")
        (d / "a.txt").write_bytes(b"a\n\nb\n")
        f = g.decrire(str(d), ["a.txt"])["files"][0]
        self.assertEqual((f["added"], f["removed"], f["erased"]), (1, 1, 1))

    def test_v11028_remettre_des_lignes_crlf(self):
        # Windows : fins de ligne « \r\n », avec ou sans core.autocrlf. Le fichier garde ses fins de ligne.
        for auto in ("true", "false"):
            d = Path(tempfile.mkdtemp())
            run = lambda *a: subprocess.run(["git", "-C", str(d), *a], check=True, capture_output=True)
            subprocess.run(["git", "init", "-q", "-b", "main", str(d)], check=True)
            run("config", "user.name", "T"); run("config", "user.email", "t@x"); run("config", "core.autocrlf", auto)
            (d / "a.txt").write_bytes(b"un\r\ndeux\r\ntrois\r\nquatre\r\n")
            run("add", "."); run("commit", "-qm", "base")
            (d / "a.txt").write_bytes(b"un\r\nDEUX\r\ntrois\r\n")
            m = g.parties_fichier(str(d), "a.txt")["hunks"]
            choix = [[k, i] for k, h in enumerate(m) for i, l in enumerate(h.rstrip("\n").split("\n")[1:]) if l[:1] in "+-"]
            g.annuler_lignes(str(d), "a.txt", choix)
            self.assertEqual((d / "a.txt").read_bytes(), b"un\r\ndeux\r\ntrois\r\nquatre\r\n", auto)
