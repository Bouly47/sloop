![Sloop](icones/logo.png)

# Sloop

*Vos fichiers ont le vent en poupe. / Smooth sailing for your files.*

Une application simple pour enregistrer ses fichiers et les envoyer sur GitHub, sous Windows, Mac et Linux.

Créé par **Nordily** (Alain Boily). En français, anglais et espagnol.

## Ce que fait Sloop

- Montre vos projets comme l'Explorateur Windows, avec l'état de chaque fichier.
- Enregistre et envoie sur GitHub ; avant l'envoi, une fenêtre montre les enregistrements et laisse choisir
  lesquels envoyer. Récupère les changements faits en ligne.
- Retrouve les fichiers disparus et vérifie que tout est bien sur le serveur.
- Gère les branches : aller sur une branche, fusionner, renommer, supprimer, récupérer celles de GitHub.
- Retient d'où viennent les fichiers ajoutés et signale une **nouvelle version** de l'original,
  aussi dans le dossier commun et tous ses sous-dossiers ; « Mettre à jour » la copie dans le projet.
- Enregistre une copie des fichiers cochés où vous voulez sur l'ordinateur (ou dans le répertoire de sauvegarde
  choisi dans les Réglages du projet), retient le dernier dossier choisi
  et suit la copie : si elle change, « Mettre à jour » la ramène dans le projet.
- Revient à une version passée de tout le projet, depuis l'Historique, sans rien effacer.
- Onglet **Outils** (1.4.0) : corriger le dernier enregistrement, mettre de côté, comparer deux versions
  d'un fichier et voir qui a écrit chaque ligne, étiquettes, retrouver un travail perdu, gros fichiers (Git LFS),
  prendre un changement d'une autre branche, réorganiser les enregistrements pas encore envoyés,
  trouver quand un problème est apparu, sous-projets et dossiers de travail.
  Avant chaque opération qui change l'historique, Sloop garde une copie : rien n'est perdu.
- **Protection et corrections** (1.5.0) : avant chaque envoi, Sloop cherche les mots de passe, les clés et les
  fichiers trop gros, et peut retirer un fichier des envois ; annuler le dernier enregistrement ou n'importe quel
  changement ; régler un conflit en choisissant sa version ; enregistrer seulement une partie d'un fichier, ligne par ligne ;
  changer l'ordre des enregistrements ; chercher dans l'historique ; message proposé automatiquement.
- Info-bulles partout, guide intégré (bouton « ? » ou touche **F1**) dans les trois langues.

## Installer

Il faut d'abord **Git** : https://git-scm.com

Puis téléchargez, dans la page **Releases** de ce dépôt, le fichier de votre système :

| Système | Fichier |
|---|---|
| Windows | `Sloop-Windows.exe`, ou `Sloop-Windows-dossier.zip` si l'antivirus bloque le premier (décompressez-le, puis ouvrez `Sloop.exe`) |
| Mac récent (puce Apple) | `Sloop-Mac-Apple-Silicon.zip` |
| Mac plus ancien (Intel) | `Sloop-Mac-Intel.zip` |
| Linux (PC 64 bits) | `Sloop-Linux.tar.gz` |

Python n'est pas nécessaire.

**Premier lancement.** L'application n'est pas signée, donc le système affiche un avertissement.

- Windows : « Informations complémentaires », puis « Exécuter quand même ».
- Mac : ouvrez l'application une fois, puis Réglages Système, « Confidentialité et sécurité », « Ouvrir quand même ».
- Linux : décompressez l'archive, puis lancez `./Sloop`.

**Connexion à GitHub.** Sous Windows, elle est fournie avec Git. Sous Mac et Linux, installez GitHub CLI
(https://cli.github.com) et tapez une fois `gh auth login` dans un terminal.

## Modifier et publier une nouvelle version

1. Modifiez `sloop.py`.
2. Changez le numéro au début du fichier, par exemple `VERSION = "1.6.15"`.
3. Envoyez les changements sur GitHub.

GitHub teste le code, fabrique les applications et les ajoute à la page Releases, en environ dix minutes.
Pour relancer la fabrication à la main : onglet **Actions**, « Fabriquer les applications », « Run workflow ».

## Lancer sans fabriquer

Avec Python 3.8 ou plus : `python sloop.py`

---

![Nordily](icones/nordily.png)

*Des logiciels qui gardent le cap. / Software that stays on course.*

© 2026 Nordily
