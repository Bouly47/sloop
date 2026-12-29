"""Tests exécutés sous Windows, Mac et Linux à chaque fabrication."""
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


if __name__ == "__main__":
    unittest.main()
