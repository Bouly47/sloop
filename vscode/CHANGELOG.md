# Nouveautés

## 1.10.38
- **VS Code : tout le guide illustré dans l'aide**, dans un onglet avec un sommaire, ouvert **à la partie du « ? »
  choisi** : le ? de « Sloop : Changements » ouvre « Choisir ce qu'on enregistre », celui de « Derniers
  enregistrements » ouvre « Revoir les derniers enregistrements », celui de Contrôle de code source ouvre
  « Enregistrer et envoyer », le lien de la vue du voilier ouvre « Ouvrir Sloop », et le lien **? Aide** de la bulle
  d'une ligne colorée (ou le clic droit dans l'éditeur) ouvre « Les couleurs ». La partie visée est surlignée un
  instant. **F1** dans une liste Sloop ouvre sa partie. Chaque ? a sa bulle (« Aide : … »).

## 1.10.37
- **Aide F1 : nouvelle partie « Sloop dans Visual Studio Code »** (français, anglais, espagnol), avec le schéma du
  chemin d'un changement : installer, ouvrir, enregistrer et envoyer, les cases, les couleurs, remettre une ligne, les
  derniers enregistrements, les lettres, la note « pas encore sauvegardé », les réglages.
- **VS Code : l'aide comme dans Sloop**. Un bouton **?** en haut des listes « Sloop : Changements » et « Sloop :
  Derniers enregistrements » (et dans le menu … de Contrôle de code source) ouvre cette partie de l'aide. **F1** fait
  de même quand vous êtes dans une liste Sloop ; dans l'onglet Sloop, F1 ouvre l'aide de l'écran affiché.
- **VS Code : guide illustré** livré avec l'extension (captures annotées) : commande **Sloop : Guide illustré**, bouton
  livre dans le menu … des listes, lien dans la vue du voilier. C'est aussi la page de l'extension.
- **VS Code : bulles d'aide** comme dans Sloop : chaque fichier, ligne, enregistrement et la branche de la barre du
  bas disent maintenant ce que fait un clic, la case et ↩.

## 1.10.36
- Vue Sloop (le voilier) : « Sloop » ne s'affiche plus avec des astérisques.

## 1.10.35
- **Derniers enregistrements : choisir combien en montrer**. Un bouton en haut de la liste « Sloop : derniers
  enregistrements » (icône de liste numérotée) propose 1, 2, 3, 5, 10 ou 20. Le choix est gardé, et le titre de la
  liste le rappelle (« 2 derniers »).

## 1.10.34
- **VS Code : « Ouvrir dans mon éditeur » ouvre le fichier dans un onglet de VS Code**. Avant, Sloop demandait à
  Windows de l'ouvrir dans un autre programme ; ce programme restait souvent caché derrière VS Code, et on croyait
  que rien ne se passait. Hors de VS Code (Sloop dans le navigateur), rien ne change.

## 1.10.33
- **Derniers enregistrements : comparer avec maintenant**. Un clic sur un fichier d'un enregistrement ouvre la
  comparaison avec **à gauche le fichier tel qu'il est maintenant**, y compris les changements pas encore sauvegardés
  (vous pouvez même y écrire), et **à droite le fichier tel qu'il était dans l'enregistrement choisi**. Titre de
  l'onglet : « sloop.py : maintenant ↔ enregistrement 5ac3444 ».

## 1.10.32
- **VS Code : « Sloop : derniers enregistrements »**, sous « Sloop : changements ». Les deux derniers enregistrements,
  avec **le nom de la personne qui les a faits** et la date (« par Alain Boily, le 2026-12-30 21:08 »). Ceux qui ne
  sont pas encore sur GitHub sont marqués « pas encore envoyé ». Ouvrez un enregistrement pour voir ses fichiers
  (ajouté, modifié, supprimé, renommé) ; un clic sur un fichier montre ce qui a changé. La bulle montre le message
  complet. Le nombre d'enregistrements montrés se règle (réglage « sloop.derniersEnregistrements », 2 par défaut).
- **Correction (1.10.31)** : la note « pas encore sauvegardé » ne marchait pas dans VS Code, et l'extension produisait
  une erreur toutes les 4 secondes (deux fonctions portaient le même nom).

## 1.10.31
- **VS Code : le texte d'avant des lignes modifiées** est écrit à droite de la ligne jaune (« ◂ avant : « MAX = 200 » »),
  comme dans l'onglet Changements de Sloop. Plus besoin de passer la souris dessus.
- **Note « Pas encore sauvegardé dans VS Code »** dans l'application Sloop : Sloop lit les fichiers sur le disque, donc
  un changement fait dans VS Code mais pas encore sauvegardé n'y apparaît pas. Sloop affiche maintenant le nom de ces
  fichiers et explique quoi faire (Ctrl + S, ou Fichier › Tout enregistrer). La note disparaît dès la sauvegarde.

## 1.10.30
- **Ligne effacée** : si vous effacez tout le texte d'une ligne (la ligne reste, vide), Sloop ne dit plus
  « modifiée » (jaune). La ligne est en **rouge**, comme une ligne enlevée, avec son ancien texte :
  « ▲ ligne 37 effacée : « VERSION = "1.8.0" » » dans VS Code, « Ligne 37 (effacée) » dans la liste, et
  « ligne effacée, ancienne ligne 35 » dans l'onglet Changements de Sloop. Le message proposé la compte comme
  « ligne enlevée ». Le bouton ↩ remet son texte.

## 1.10.29
- Le bouton ↩ de Sloop marche avec les fichiers Windows (fins de ligne CRLF).

## 1.10.28
- Envoyer et Récupérer proposent de relier le dépôt à GitHub quand il ne l'est pas.

## 1.10.27
- **Ligne enlevée : le bon numéro dans VS Code**. Le numéro affiché est maintenant celui de la ligne dans votre
  fichier, là où vous l'avez enlevée (exemple : « ▲ ligne 58 enlevée : « # ---------- Git ---------- » » et, dans la
  liste, « Ligne 58 (enlevée) »). Avant, Sloop montrait son numéro dans le dernier enregistrement (47), ce qui ne
  correspondait pas à ce qu'on voit à l'écran. Ce numéro d'avant reste dans la bulle d'aide. Le texte n'est plus barré.
  Plusieurs lignes enlevées l'une après l'autre ont chacune leur numéro (58, 59, 60…).

## 1.10.25
- L'onglet Sloop dans VS Code montre maintenant les mêmes couleurs que l'éditeur : voir les nouveautés de Sloop 1.10.25.

## 1.10.24
- Correction : le trait rouge d'une ligne enlevée se mettait sur la ligne d'avant (par exemple sur « class Erreur »
  au lieu de l'endroit où était « pass »). Il se met maintenant **juste au-dessus de la ligne qui suit l'endroit
  enlevé**, et le texte enlevé s'écrit sur cette ligne, avec son ancien numéro.
- **Remettre une ligne, plus facile à trouver** : passez la souris sur une ligne verte, jaune ou rouge, puis cliquez
  sur **↩ Remettre comme avant** dans la bulle ; ou clic droit sur la ligne › **Sloop : remettre cette ligne comme
  avant** ; ou **Ctrl + Alt + Z**. Les liens au-dessus des changements et le bouton ↩ de l'arborescence restent.
- L'arborescence suit maintenant le texte de l'éditeur **avant Ctrl + S** (lignes, numéros et anciens numéros).

## 1.10.23
- **Texte enlevé dans une colonne à part** : il s'écrit à droite, aligné, avec son **ancien numéro de ligne**
  (« − ancienne ligne 42 : MAX_DIFF = 200_000 »). La bulle d'une ligne jaune donne aussi son ancien numéro.
- **↩ Remettre comme avant** : au-dessus de chaque changement, un lien remet les lignes comme dans le dernier
  enregistrement (« Remettre la ligne enlevée (ancienne ligne 42) »). Ctrl + Z défait si vous changez d'avis.
- Dans l'arborescence, un bouton ↩ à côté de chaque ligne fait la même chose pour cette ligne.
- Réglage « Remettre » pour cacher ces liens.

## 1.10.22
- **Trois couleurs dans l'éditeur** : ligne ajoutée en **vert**, ligne modifiée en **jaune** (passez la souris pour voir
  l'ancien texte), ligne enlevée en **rouge** : un trait rouge et son texte réécrit en rouge, barré, au bout de la ligne
  d'avant (passez la souris pour voir toutes les lignes enlevées).
- **Mêmes couleurs dans l'arborescence** : « Ligne 2 (modifiée) » en jaune, « Ligne 3 » ajoutée en vert, « Ligne 5
  (enlevée) » en rouge. Une ligne modifiée n'apparaît plus deux fois (enlevée puis ajoutée) : une seule case.
- Réglage « Surlignage » : couleurs (par défaut), rouge, vert, petites barres ou rien.

## 1.10.21
- Correction : le message proposé restait figé. VS Code garde le texte de la case quand on le ferme ; au
  redémarrage, Sloop ne reconnaissait plus son propre message et le prenait pour le vôtre. Sloop retient maintenant
  ses derniers messages (et reconnaît ceux des versions précédentes), et les remplace comme prévu.

## 1.10.20
- **Arborescence avec cases à cocher** dans « Contrôle de code source » (« Sloop : changements ») : chaque fichier
  changé, et sous lui chaque ligne changée avec son numéro et son texte (+ ajoutée, − enlevée).
- Un clic sur une ligne ouvre le fichier et montre cette ligne au milieu de l'écran, sélectionnée.
- Décochez un fichier ou une ligne : il ne part pas avec « Enregistrer », et le message proposé se met à jour
  (nombres de lignes et numéros). Bouton « Tout cocher » en haut de l'arborescence.
- Les erreurs éventuelles sont écrites dans le panneau Sortie, choix « Sloop ».

## 1.10.19
- Correction (Windows) : le message proposé ne se mettait plus à jour. Sous Windows, la case du message rend les
  retours à la ligne autrement, et Sloop croyait que vous aviez écrit votre propre message. Il compare maintenant
  sans tenir compte des retours à la ligne.

## 1.10.18
- Le message proposé compte les lignes **pendant que vous tapez** : nombre de lignes modifiées, ajoutées, enlevées et
  leurs numéros suivent le texte de l'éditeur, même avant Ctrl + S (mise à jour après une petite pause de frappe).

## 1.10.17
- **Contrôle de code source en temps réel** : un fichier apparaît dans la liste dès la première lettre tapée, même
  avant Ctrl + S (« pas encore sauvegardé dans l'éditeur »), avec sa lettre dans l'Explorateur. Après une sauvegarde,
  la liste et le message proposé se mettent à jour en moins d'une demi-seconde. Ce qui change ailleurs (dans Sloop,
  un terminal, un autre programme) est vu en quelques secondes quand VS Code est devant vous.
- Avant d'enregistrer, Sloop propose de sauvegarder les fichiers pas encore sauvegardés dans l'éditeur.

## 1.10.15
- Le bouton « Ouvrir Sloop » en haut de « Contrôle de code source » montre le voilier de Sloop au lieu du nuage.

## 1.10.14
- Correction : le surligneur rouge ne s'affichait pas dans les longs fichiers (par exemple sloop.py, plus de 9 000 lignes).
  Le calcul ignore maintenant les lignes pareilles au début et à la fin : il est instantané, même pour un grand fichier.

## 1.10.13
- Dans l'éditeur, les lignes changées depuis le dernier enregistrement sont surlignées **en rouge sur toute la ligne**,
  comme avec un marqueur ; un trait rouge montre où des lignes ont été enlevées. Les repères rouges apparaissent aussi
  dans la barre de défilement. Le surlignage suit ce que vous tapez, même avant d'enregistrer le fichier.
- Réglage « Surlignage » : rouge, vert, petites barres dans la marge (comme avant) ou rien.

## 1.10.12
- **Le contrôle de code source de Sloop** : dans la vue « Contrôle de code source », Sloop a sa propre liste des
  fichiers changés, la case « Qu'avez-vous changé ? » déjà remplie avec le message proposé par Sloop, et les boutons
  Enregistrer et envoyer, Actualiser, Ouvrir Sloop (et dans « … » : Enregistrer seulement, Récupérer, Envoyer).
- Un clic sur un fichier montre ses changements côte à côte. Boutons Ouvrir le fichier et Annuler mes changements.
- **Les lettres de Sloop** à côté des fichiers dans l'Explorateur (N nouveau, M modifié, R renommé, C conflit),
  en couleur, jusque sur les dossiers ; et les traits de couleur dans la marge de l'éditeur.
- La branche et les enregistrements à envoyer s'affichent dans la barre du bas.

## 1.10.11
- Après l'installation, Sloop propose une fois de cacher le Git intégré de VS Code (vue « Contrôle de code source »,
  lettres U et M), pour ne pas avoir deux fois les mêmes boutons. Commande « Sloop : Remettre le Git de VS Code » pour revenir.

## 1.10.10
- La case « Qu'avez-vous changé ? » prend moins de place : plus de hauteur pour les fichiers et les lignes changées.

## 1.10.9
- Sloop utilise d'abord le Python que VS Code connaît déjà (celui affiché en bas à droite). Plus rien à régler.

## 1.10.8
- Une icône **Sloop** dans la barre de gauche de VS Code : un clic ouvre Sloop.
- Python est trouvé même s'il n'est pas dans le PATH (installation de python.org sans la case cochée, ou installé par « uv »).

## 1.10.7
- Première version de l'extension : Sloop s'ouvre dans un onglet de Visual Studio Code, sur le dossier ouvert.
- Bouton « Sloop » dans la barre du bas, raccourci Ctrl + Alt + S, « Ouvrir avec Sloop » au clic droit sur un dossier,
  et bouton dans la vue Contrôle de code source.
- Fonctionne avec Python 3 (sloop.py est fourni avec l'extension) ou avec le programme Sloop-Windows.exe.
