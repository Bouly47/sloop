![Sloop](icones/logo.png)

# Sloop

*Vos fichiers ont le vent en poupe. / Smooth sailing for your files.*

Une application simple pour enregistrer ses fichiers et les envoyer sur GitHub, sous Windows, Mac et Linux.

Créé par **Nordily** (Alain Boily). En français, anglais et espagnol.

## Ce que fait Sloop

Sloop met vos fichiers en sécurité sur GitHub sans aucune commande à taper. Votre travail passe par trois endroits :
**votre dossier** → **Enregistrer** (une photo de vos fichiers, gardée sur l'ordinateur avec un message) →
**Envoyer** (la photo part sur GitHub). **Récupérer** ramène ce qui a changé en ligne.

**Le travail de tous les jours**
- **Fichiers du projet** : vos fichiers comme dans l'Explorateur Windows, avec l'état de chacun ; glisser-déposer depuis
  l'Explorateur ; copie vers un autre dossier ; fichiers disparus retrouvés.
- **Changements** : ce qui a changé, ligne par ligne, avec les numéros de ligne ; vue côte à côte, espaces ignorés,
  plus de lignes autour, images comparées ; choix des fichiers et des lignes à enregistrer ; message proposé
  automatiquement (fichiers, lignes, fonctions et variables touchées) ; co-auteurs.
- **Historique** : tous les enregistrements avec le dessin des branches ; recherche ; annuler un ancien changement ;
  revenir à une version passée.
- **GitHub** : envoyer en choisissant les enregistrements, récupérer, vérifier que tout est en ligne, suivre les
  demandes de fusion (vérifications et relecture), un compte GitHub différent par projet si besoin.

**Les filets de sécurité**
- **Ctrl + Z** annule la dernière action (enregistrement, fusion, suppression de fichiers ou de branches…), Maj + Ctrl + Z la refait.
- Tout ce que Sloop supprime ou remplace passe d'abord par la corbeille de l'application.
- Avant chaque envoi, Sloop cherche les mots de passe, les clés et les fichiers trop gros.
- Un bouton **Arrêter** interrompt un envoi, une récupération ou une copie trop longue.

**Pour aller plus loin** (onglet **Outils**) : corriger le dernier enregistrement, mettre de côté, comparer deux versions
d'un fichier et voir qui a écrit chaque ligne, retrouver un travail perdu, étiquettes, gros fichiers (Git LFS),
prendre un changement d'une autre branche, réorganiser les enregistrements, trouver quand un problème est apparu,
sous-projets et dossiers de travail. Les branches se créent, se fusionnent et se nettoient d'un clic.

**Pour apprendre** : un guide complet intégré (bouton **?** ou touche **F1**, qui ouvre la bonne section), des fenêtres
guide sur chaque page, des info-bulles sur chaque bouton et des raccourcis clavier (**Ctrl + /**), en français, anglais
et espagnol. Le guide commence par « Premiers pas : votre premier envoi » : six étapes pour mettre un dossier sur GitHub.

Thème clair, sombre ou automatique. Sloop prévient quand une nouvelle version existe.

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
2. Changez le numéro au début du fichier, par exemple `VERSION = "1.10.38"`.
3. Envoyez les changements sur GitHub.

GitHub teste le code, fabrique les applications et les ajoute à la page Releases, en environ dix minutes.
Pour relancer la fabrication à la main : onglet **Actions**, « Fabriquer les applications », « Run workflow ».

## Lancer sans fabriquer

Avec Python 3.8 ou plus : `python sloop.py`

---

![Nordily](icones/nordily.png)

*Des logiciels qui gardent le cap. / Software that stays on course.*

© 2026 Nordily

## Sloop dans Visual Studio Code

Le dossier `vscode/` contient l'extension. Pour fabriquer le fichier à installer :

```
python outils/faire_vsix.py vscode . sloop.py
```

Cela crée `Sloop-<version>.vsix` (le numéro vient de `sloop.py`). Sur GitHub, la fabrication le fait toute seule et le
met dans la page Releases. Pour l'installer : dans VS Code, ouvrez **Extensions** (Ctrl + Maj + X), cliquez sur
**…** en haut, puis **Installer à partir d'un VSIX…** et choisissez le fichier.

