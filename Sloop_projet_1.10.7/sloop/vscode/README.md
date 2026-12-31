# Sloop pour Visual Studio Code

**Mettez vos fichiers en sécurité sur GitHub sans taper une seule commande.**
Sloop s'ouvre dans un onglet de VS Code, directement sur le dossier où vous travaillez :
vous voyez ce qui a changé, vous écrivez un message (Sloop vous en propose un), et vous envoyez.

![Sloop dans un onglet : la liste des fichiers changés, les lignes changées et le message proposé](media/apercu.png)

## Ouvrir Sloop

- Cliquez sur l'icône **Sloop** (un voilier) dans la barre de gauche.
- Ou cliquez sur **Sloop** dans la barre du bas, à gauche, ou appuyez sur **Ctrl + Alt + S** (Mac : Cmd + Alt + S).
- Clic droit sur un dossier dans l'Explorateur : **Ouvrir avec Sloop**.
- Dans la vue **Contrôle de code source**, le bouton Sloop en haut.
- Palette de commandes (Ctrl + Maj + P) : **Sloop : Ouvrir Sloop**, **Ouvrir Sloop dans le navigateur**, **Arrêter Sloop**.

La première fois, si le dossier n'est pas encore suivi par Git, Sloop vous demande s'il doit commencer à le suivre.

## Le contrôle de code source de Sloop

Dans la vue **Contrôle de code source** (Ctrl + Maj + G), Sloop a sa propre liste :

- les **fichiers changés**, avec Nouveau, Modifié, Supprimé, Renommé ou Conflit, **en temps réel** : un fichier
  apparaît dès que vous le modifiez, même avant Ctrl + S ;
- la case **« Qu'avez-vous changé ? »**, déjà remplie avec le message proposé par Sloop (ce que vous écrivez n'est
  jamais remplacé) ;
- en haut : **Enregistrer et envoyer** (ou Ctrl + Entrée dans la case), **Actualiser**, **Ouvrir Sloop** ; dans « … » :
  Enregistrer seulement, Récupérer, Envoyer ;
- l'arborescence **« Sloop : changements »** avec des **cases à cocher** : chaque fichier, et sous lui chaque ligne
  changée avec son **numéro** et son texte (+ ajoutée, − enlevée). Un clic sur une ligne **montre la ligne** dans
  l'éditeur. Décochez ce qui ne doit pas partir : « Enregistrer » n'enregistre que ce qui est coché, et le message
  proposé suit vos cases ;
- un clic sur un fichier montre ses changements **côte à côte** ; à côté de chaque fichier : Ouvrir le fichier et
  **Annuler mes changements** (une copie va dans la corbeille de Sloop).

Dans l'**Explorateur**, une lettre en couleur s'affiche à côté de chaque fichier changé (N nouveau, M modifié,
R renommé, C conflit), et les dossiers qui en contiennent prennent la couleur. Dans l'éditeur, les lignes changées depuis
le dernier enregistrement sont surlignées sur toute la ligne : **vert** pour une ligne ajoutée, **jaune** pour une ligne
modifiée (la souris montre l'ancien texte), **rouge** pour une ligne enlevée (un trait rouge, et son texte réécrit en
rouge, dans une colonne à part, avec son ancien numéro de ligne). Pour **remettre une ligne** comme dans le dernier
enregistrement : passez la souris dessus et cliquez sur **↩ Remettre comme avant** dans la bulle, ou clic droit ›
**Sloop : remettre cette ligne comme avant**, ou **Ctrl + Alt + Z** (Ctrl + Z défait). Réglage **Surlignage** : couleurs, rouge, vert,
petites barres ou rien.

C'est vraiment Sloop qui enregistre et envoie : même message, même corbeille, et la dernière action se défait dans
Sloop (Ctrl + Z). Pour les branches, l'historique, les outils et les conflits : **Ouvrir Sloop**.

## Ce qu'il faut sur l'ordinateur

- **Git** (gratuit, sur git-scm.com).
- **Python 3** (gratuit, sur python.org ; sous Windows, cochez « Add python.exe to PATH »).
  L'extension prend d'abord le Python que VS Code utilise déjà (affiché en bas à droite) ; sinon elle le cherche
  dans le PATH et dans les dossiers habituels.
  Sans Python, indiquez le programme **Sloop-Windows.exe** : l'extension vous le propose.

## Réglages (Fichier › Préférences › Paramètres, puis « Sloop »)

| Réglage | À quoi il sert |
|---|---|
| Chemin Python | Si Python est installé à un endroit particulier. |
| Programme | Le chemin de Sloop-Windows.exe, pour se passer de Python. |
| Dans VS Code | Décochez pour ouvrir Sloop dans votre navigateur plutôt que dans un onglet. |
| Barre du bas | Afficher ou masquer le bouton Sloop. |
| Surlignage | Couleurs (vert, jaune, rouge ; par défaut), tout en rouge, tout en vert, petites barres dans la marge, ou rien. |
| Contrôle de code source | Afficher ou non la liste de Sloop dans « Contrôle de code source ». |

## Bon à savoir

- Après l'installation, Sloop propose une fois de cacher le Git intégré de VS Code, pour ne pas avoir deux listes
  dans « Contrôle de code source ». Pour le remettre : commande **Sloop : Remettre le Git de VS Code**.

- Sloop tourne seulement sur votre ordinateur : personne d'autre n'y a accès.
- Fermer l'onglet Sloop arrête Sloop au bout de quelques secondes.
- Quand le curseur est dans Sloop, certains raccourcis de VS Code (Ctrl + P, par exemple) peuvent passer avant ceux de Sloop.
  Les boutons de Sloop font la même chose.
- L'aide complète est dans Sloop : touche **F1**.

---

**English** — Sloop puts your files safely on GitHub without typing commands. It opens in a VS Code tab on your
folder: click **Sloop** in the status bar or press **Ctrl + Alt + S**. Needs Git and Python 3 (or Sloop-Windows.exe).

**Español** — Sloop pone sus archivos a salvo en GitHub sin escribir comandos. Se abre en una pestaña de VS Code
en su carpeta: pulse **Sloop** en la barra inferior o **Ctrl + Alt + S**. Necesita Git y Python 3 (o Sloop-Windows.exe).

Nordily · nordily.logiciels@gmail.com
