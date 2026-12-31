# Nouveautés de Sloop

## 1.10.38 — Le guide complet dans l'aide de VS Code, ouvert au bon endroit
- **VS Code : tout le guide illustré dans l'aide**, dans un onglet avec un sommaire, ouvert **à la partie du « ? »
  choisi** : le ? de « Sloop : Changements » ouvre « Choisir ce qu'on enregistre », celui de « Derniers
  enregistrements » ouvre « Revoir les derniers enregistrements », celui de Contrôle de code source ouvre
  « Enregistrer et envoyer », le lien de la vue du voilier ouvre « Ouvrir Sloop », et le lien **? Aide** de la bulle
  d'une ligne colorée (ou le clic droit dans l'éditeur) ouvre « Les couleurs ». La partie visée est surlignée un
  instant. **F1** dans une liste Sloop ouvre sa partie. Chaque ? a sa bulle (« Aide : … »).

## 1.10.37 — L'aide de Sloop pour VS Code, dans Sloop et dans VS Code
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

## 1.10.36 — Guide de l'extension VS Code
- **Guide de Sloop pour VS Code** : un guide complet de l'extension (installation, ouvrir Sloop, enregistrer et
  envoyer, couleurs, remettre une ligne, derniers enregistrements, réglages, problèmes fréquents), avec captures.
- Vue Sloop (le voilier) : « **Sloop** » s'affichait avec ses astérisques ; c'est corrigé.

## 1.10.35 — Choisir combien d'enregistrements montrer
- **Derniers enregistrements : choisir combien en montrer**. Un bouton en haut de la liste « Sloop : derniers
  enregistrements » (icône de liste numérotée) propose 1, 2, 3, 5, 10 ou 20. Le choix est gardé, et le titre de la
  liste le rappelle (« 2 derniers »).

## 1.10.34 — Ouvrir un fichier dans VS Code
- **VS Code : « Ouvrir dans mon éditeur » ouvre le fichier dans un onglet de VS Code**. Avant, Sloop demandait à
  Windows de l'ouvrir dans un autre programme ; ce programme restait souvent caché derrière VS Code, et on croyait
  que rien ne se passait. Hors de VS Code (Sloop dans le navigateur), rien ne change.

## 1.10.33 — Comparer un enregistrement avec maintenant
- **Derniers enregistrements : comparer avec maintenant**. Un clic sur un fichier d'un enregistrement ouvre la
  comparaison avec **à gauche le fichier tel qu'il est maintenant**, y compris les changements pas encore sauvegardés
  (vous pouvez même y écrire), et **à droite le fichier tel qu'il était dans l'enregistrement choisi**. Titre de
  l'onglet : « sloop.py : maintenant ↔ enregistrement 5ac3444 ».

## 1.10.32 — Les derniers enregistrements et leur auteur dans VS Code
- **VS Code : « Sloop : derniers enregistrements »**, sous « Sloop : changements ». Les deux derniers enregistrements,
  avec **le nom de la personne qui les a faits** et la date (« par Alain Boily, le 2026-12-30 21:08 »). Ceux qui ne
  sont pas encore sur GitHub sont marqués « pas encore envoyé ». Ouvrez un enregistrement pour voir ses fichiers
  (ajouté, modifié, supprimé, renommé) ; un clic sur un fichier montre ce qui a changé. La bulle montre le message
  complet. Le nombre d'enregistrements montrés se règle (réglage « sloop.derniersEnregistrements », 2 par défaut).
- **Correction (1.10.31)** : la note « pas encore sauvegardé » ne marchait pas dans VS Code, et l'extension produisait
  une erreur toutes les 4 secondes (deux fonctions portaient le même nom).

## 1.10.31 — Texte d'avant dans VS Code, note « pas encore sauvegardé »
- **VS Code : le texte d'avant des lignes modifiées** est écrit à droite de la ligne jaune (« ◂ avant : « MAX = 200 » »),
  comme dans l'onglet Changements de Sloop. Plus besoin de passer la souris dessus.
- **Note « Pas encore sauvegardé dans VS Code »** dans l'application Sloop : Sloop lit les fichiers sur le disque, donc
  un changement fait dans VS Code mais pas encore sauvegardé n'y apparaît pas. Sloop affiche maintenant le nom de ces
  fichiers et explique quoi faire (Ctrl + S, ou Fichier › Tout enregistrer). La note disparaît dès la sauvegarde.

## 1.10.30 — Ligne effacée en rouge
- **Ligne effacée** : si vous effacez tout le texte d'une ligne (la ligne reste, vide), Sloop ne dit plus
  « modifiée » (jaune). La ligne est en **rouge**, comme une ligne enlevée, avec son ancien texte :
  « ▲ ligne 37 effacée : « VERSION = "1.8.0" » » dans VS Code, « Ligne 37 (effacée) » dans la liste, et
  « ligne effacée, ancienne ligne 35 » dans l'onglet Changements de Sloop. Le message proposé la compte comme
  « ligne enlevée ». Le bouton ↩ remet son texte.

## 1.10.29 — La version Windows se compile de nouveau
- **Correction de la compilation Windows** (en échec depuis 1.10.25) : le bouton ↩ (remettre une ligne) passait par
  « git apply », qui refuse les fichiers aux fins de ligne Windows (CRLF). Le test de ce bouton échouait donc sur
  Windows seulement, et le bouton ne marchait pas sur les vrais fichiers Windows. Sloop remet maintenant les lignes
  lui-même, en gardant les fins de ligne du fichier. Nouveau test avec des fichiers CRLF.

## 1.10.28 — Envoyer explique quand le dépôt n'est pas relié
- **Envoyer et Récupérer ne sont plus gris quand le dépôt n'est pas relié à GitHub** (« Pas encore d'adresse
  distante »). Un clic explique pourquoi Sloop ne peut pas envoyer, et propose d'ouvrir **Lien GitHub** pour relier
  le dépôt. Avant, le bouton restait gris sans explication.

## 1.10.27 — Ligne enlevée : le bon numéro
- **Ligne enlevée : le bon numéro dans VS Code**. Le numéro affiché est maintenant celui de la ligne dans votre
  fichier, là où vous l'avez enlevée (exemple : « ▲ ligne 58 enlevée : « # ---------- Git ---------- » » et, dans la
  liste, « Ligne 58 (enlevée) »). Avant, Sloop montrait son numéro dans le dernier enregistrement (47), ce qui ne
  correspondait pas à ce qu'on voit à l'écran. Ce numéro d'avant reste dans la bulle d'aide. Le texte n'est plus barré.
  Plusieurs lignes enlevées l'une après l'autre ont chacune leur numéro (58, 59, 60…).

## 1.10.25 — Les mêmes couleurs dans Sloop, et ↩ par ligne
- **Onglet Changements de Sloop** : les lignes ont maintenant les mêmes couleurs que dans VS Code. Vert = ajoutée ;
  **jaune = modifiée**, une seule ligne avec son ancien texte écrit à droite (« ancienne ligne 4 : MAX = 200 ») ;
  **rouge barré = enlevée**, avec son ancien numéro (« ancienne ligne 2 »). Avant, une ligne modifiée apparaissait deux
  fois (en rouge puis en vert). La case d'une ligne modifiée coche ses deux moitiés ensemble.
- **Bouton ↩ sur chaque ligne** : remet cette ligne comme dans le dernier enregistrement, sans toucher au reste du
  fichier. Une copie du fichier va d'abord dans la corbeille de Sloop.
- Nouvelle action du serveur « unlines » et nouveau test (remettre des lignes choisies).
- Aide (F1) : les couleurs et le bouton ↩ sont expliqués dans « Écran Changements ».

## 1.10.24 — Bonne ligne marquée, et « Remettre » facile à trouver (VS Code)
- Une ligne enlevée est maintenant marquée **à l'endroit où elle était** : trait rouge au-dessus de la ligne qui suit,
  et son texte avec son ancien numéro sur cette ligne. Avant, la marque tombait sur la ligne d'avant (par exemple
  « class Erreur » au lieu de l'endroit où était « pass »).
- **Remettre comme avant**, trois façons : la souris sur une ligne verte, jaune ou rouge, puis **↩ Remettre comme
  avant** dans la bulle ; clic droit › **Sloop : remettre cette ligne comme avant** ; ou **Ctrl + Alt + Z**.
- L'arborescence « Sloop : changements » suit le texte de l'éditeur même avant Ctrl + S, avec l'ancien numéro des
  lignes enlevées.

## 1.10.23 — Ancien numéro de ligne et « Remettre comme avant » (VS Code)
- Le texte d'une ligne enlevée s'écrit maintenant **dans une colonne à part**, à droite et aligné, avec son **ancien
  numéro** : « − ancienne ligne 42 : MAX_DIFF = 200_000 ». La bulle d'une ligne modifiée (jaune) donne aussi l'ancien
  numéro et l'ancien texte.
- **↩ Remettre comme avant** au-dessus de chaque changement : un clic remet les lignes exactement comme dans le dernier
  enregistrement (ligne enlevée remise, ligne modifiée rétablie, ligne ajoutée retirée). Ctrl + Z défait.
- Dans l'arborescence « Sloop : changements », un bouton ↩ à côté de chaque ligne fait la même chose pour cette ligne.

## 1.10.22 — Vert, jaune, rouge dans l'éditeur de VS Code
- Les lignes changées depuis le dernier enregistrement ont maintenant trois couleurs : **vert** = ajoutée,
  **jaune** = modifiée (la souris montre l'ancien texte), **rouge** = enlevée (un trait rouge, et le texte enlevé est
  réécrit en rouge, barré, au bout de la ligne d'avant ; la souris montre toutes les lignes enlevées).
- L'arborescence « Sloop : changements » prend les mêmes couleurs, et une ligne modifiée n'y compte plus qu'une fois
  (une seule case, son ancien texte dans la bulle).
- Réglage « Surlignage » : couleurs (par défaut), rouge, vert, petites barres ou rien.

## 1.10.21 — Message proposé qui ne restait plus figé (VS Code)
- VS Code garde le texte de la case « Qu'avez-vous changé ? » quand on le ferme. Au redémarrage, l'extension ne
  reconnaissait plus son propre message et le prenait pour le vôtre : il ne se mettait plus à jour. Elle retient
  maintenant ses derniers messages proposés (et reconnaît ceux des anciennes versions) et les remplace comme prévu.
  Ce que vous écrivez vous-même n'est toujours jamais remplacé.

## 1.10.20 — Cases à cocher par fichier et par ligne dans VS Code
- Dans « Contrôle de code source », la liste devient une **arborescence avec cases à cocher** (« Sloop : changements ») :
  chaque fichier changé, et sous lui chaque ligne changée avec son **numéro** et son texte (+ ajoutée, − enlevée).
- **Un clic sur une ligne** ouvre le fichier et la montre au milieu de l'écran, sélectionnée.
- **Décocher** un fichier ou une ligne la garde en dehors de l'enregistrement, comme dans l'onglet Changements de Sloop
  (enregistrement ligne par ligne). Le message proposé suit les cases cochées. Bouton « Tout cocher ».
- Les erreurs de l'extension s'écrivent dans le panneau **Sortie › Sloop**, pour trouver vite un problème.

## 1.10.19 — Message proposé réparé sous Windows (VS Code)
- Sous Windows, la case « Qu'avez-vous changé ? » de VS Code rend les retours à la ligne en « \r\n ». Sloop croyait
  alors que vous aviez écrit votre propre message et ne le mettait plus à jour. Il compare maintenant le texte sans
  tenir compte des retours à la ligne ; le message envoyé à Git est aussi nettoyé.

## 1.10.18 — Message proposé en temps réel dans VS Code
- Dans « Contrôle de code source », le message proposé (« 1 ligne modifiée et 2 lignes ajoutées (lignes 31 à 33) »)
  suit maintenant le texte de l'éditeur pendant que vous tapez, même avant Ctrl + S. Avant, il ne comptait que ce qui
  était sauvegardé sur le disque. Un fichier remis exactement comme avant disparaît du message.

## 1.10.17 — Contrôle de code source en temps réel dans VS Code
- La liste de Sloop dans « Contrôle de code source » suit vos frappes : un fichier y apparaît dès que vous le modifiez,
  même avant Ctrl + S (marqué « pas encore sauvegardé dans l'éditeur »), et la lettre M s'affiche dans l'Explorateur.
- Après une sauvegarde, la liste, le nombre et le message proposé se mettent à jour en moins d'une demi-seconde.
  Ce qui change ailleurs (dans Sloop, un terminal…) est vu en quelques secondes quand VS Code est devant vous.
- Avant « Enregistrer », Sloop propose de sauvegarder d'abord les fichiers pas encore sauvegardés dans l'éditeur.

## 1.10.16 — Fin du guide « Pour commencer »
- Le cadre **« Pour commencer »** (les 3 étapes Ajouter, Enregistrer, Envoyer) est retiré partout : écran d'accueil,
  onglet Changements, case des préférences, bulle « Masquer ce guide », aide (F1), Guide de Sloop et traductions.
  Les fenêtres guide de chaque page restent.

## 1.10.15 — Le voilier de Sloop dans VS Code
- Extension VS Code : le bouton « Ouvrir Sloop » en haut de « Contrôle de code source » montre le voilier de Sloop
  au lieu du nuage (clair ou foncé selon le thème de VS Code).

## 1.10.14 — Surligneur rouge aussi dans les longs fichiers
- Extension VS Code : le surlignage des lignes changées ne marchait pas dans les fichiers de plus de quelques milliers
  de lignes (comme sloop.py). Il marche maintenant pour tous les fichiers, en direct pendant que vous tapez et après
  l'enregistrement du fichier.

## 1.10.13 — Surligneur rouge dans l'éditeur de VS Code
- Les lignes ajoutées ou changées depuis le dernier enregistrement sont **surlignées en rouge sur toute la ligne**,
  comme avec un marqueur, au lieu des petites barres vertes dans la marge. Un trait rouge montre où des lignes ont
  été enlevées, et des repères rouges apparaissent dans la barre de défilement. Le surlignage suit ce que vous tapez.
- Réglage de l'extension « Surlignage » : rouge (par défaut), vert, petites barres (comme avant) ou rien.
- Un fichier tout neuf n'est pas surligné en entier : la lettre N dans l'Explorateur suffit.

## 1.10.12 — Le contrôle de code source de Sloop dans VS Code
- **Vue « Contrôle de code source »** : l'extension y ajoute la liste de Sloop. Fichiers changés, case « Qu'avez-vous
  changé ? » remplie avec le message proposé par Sloop (jamais par-dessus ce que vous avez écrit), Enregistrer et
  envoyer (aussi Ctrl + Entrée), Actualiser, Ouvrir Sloop, et dans « … » : Enregistrer seulement, Récupérer, Envoyer.
  Un clic sur un fichier montre ses changements côte à côte ; Annuler mes changements met une copie dans la corbeille.
- **Explorateur de VS Code** : une lettre en couleur à côté de chaque fichier changé (N, M, R, C ; en anglais A, M, R, C),
  et la couleur remonte sur les dossiers. **Éditeur** : des traits de couleur dans la marge pour les lignes changées.
- **Barre du bas** : la branche, et le nombre d'enregistrements pas encore envoyés.
- Pour cela, Sloop donne à l'extension le code qui écrit le message proposé (adresse `/message.js`) : le message est
  exactement le même que dans Sloop, dans la même langue. L'extension parle à Sloop avec une clé secrète qu'elle
  choisit elle-même à chaque démarrage.
- L'extension garde Sloop ouvert tant que VS Code est ouvert.
- Nouveau test : le code du message fonctionne seul (avec Node.js, quand il est installé).

## 1.10.11 — Extension VS Code : un seul Git à l'écran
- Après l'installation, l'extension propose **une seule fois** de cacher le Git intégré de VS Code (vue « Contrôle
  de code source », lettres U et M à côté des fichiers). Rien ne change sans votre « Oui ». Pour revenir en arrière :
  commande **Sloop : Remettre le Git de VS Code**.

## 1.10.10 — Plus de place pour les fichiers
- **Changements** : la case « Qu'avez-vous changé ? » prend moins de place (4 lignes au plus au lieu de 10). La liste
  des fichiers et les lignes changées gagnent environ 130 pixels de hauteur, ce qui compte surtout dans un onglet de
  VS Code. Le message complet reste là : faites défiler la case, ou tirez son coin en bas à droite pour l'agrandir.

## 1.10.9 — Extension VS Code : Python trouvé tout seul
- L'extension utilise d'abord le Python que VS Code connaît déjà (celui affiché en bas à droite, choisi par
  l'extension Python de Microsoft). Plus besoin du PATH ni d'aucun réglage.

## 1.10.8 — Extension VS Code plus facile à trouver
- **Icône Sloop dans la barre de gauche** de VS Code (un voilier) : un clic ouvre Sloop. Le panneau rappelle aussi
  le bouton de la barre du bas et le raccourci Ctrl + Alt + S.
- **Python trouvé même hors du PATH** : l'extension cherche aussi dans les dossiers habituels de python.org
  (AppData\Local\Programs\Python) et de « uv » (.local\bin).

## 1.10.7 — Sloop dans Visual Studio Code
- **Nouvelle extension pour Visual Studio Code** (fichier `Sloop-1.10.7.vsix`) : Sloop s'ouvre dans un onglet de
  VS Code, directement sur le dossier ouvert. Bouton « Sloop » dans la barre du bas, raccourci Ctrl + Alt + S,
  « Ouvrir avec Sloop » au clic droit sur un dossier, et bouton dans la vue Contrôle de code source. Elle fonctionne
  avec Python 3 (sloop.py est fourni dedans) ou avec Sloop-Windows.exe. Textes en français, anglais et espagnol.
- **Questions de Sloop** : les questions « OK / Annuler » (par exemple avant d'annuler des changements ou de supprimer
  une branche) et les demandes de texte (nouveau nom de branche…) s'affichent maintenant dans une fenêtre de Sloop,
  au lieu des petites fenêtres du navigateur. Elles marchent ainsi aussi dans VS Code.
- La page de Sloop ne peut toujours pas être affichée par un autre site ; seul l'onglet de VS Code y a droit.
- Aide (F1) : une note sur l'extension dans « Bienvenue dans Sloop ».
- Fabrication : GitHub fabrique aussi le fichier `.vsix` et le met dans la page Releases.

## 1.10.6 — Préférences dans les réglages, fabrication Windows
- **Préférences de Sloop** : les cases qui étaient en bas de l'aide (fenêtres guide, guide « Pour commencer »,
  nouveautés sur GitHub toutes les 20 minutes, nouvelles versions) sont maintenant en bas de **Réglages du projet**
  (bouton ⚙), dans un cadre « Préférences de Sloop (pour tous vos projets) ». L'aide garde seulement un bouton
  **Préférences…** qui les ouvre, même quand aucun projet n'est ouvert.
- **Annuler (Ctrl + Z) après « Annuler mes changements » ou une suppression** : les fichiers remis en place
  reprennent l'heure actuelle. Avant, sous Windows, un fichier remis avec la même taille pouvait ne pas réapparaître
  dans « Changements ». C'est ce qui faisait échouer la fabrication Windows de la 1.10.5.
- Même correction quand Sloop met à jour un fichier depuis son emplacement d'origine.

## 1.10.5 — Des images dans l'aide
- **Aide (F1) et fenêtres guide** : 10 schémas, dans les trois langues et aux couleurs du thème clair ou sombre :
  le trajet de votre travail (Enregistrer, Envoyer, Récupérer), le plan de l'écran, la bulle d'attente avec
  « Arrêter », comment lire les différences, comparer deux images, les parties d'un bon message, les branches,
  le nettoyage des branches fusionnées, les deux façons d'annuler, et un conflit avec ses trois choix.
- Chaque schéma a une légende qui dit, en une ou deux phrases, ce qu'il faut retenir.
- **Guide de Sloop (document)** : ces schémas, plus 7 captures d'écran avec des repères numérotés.

## 1.10.4 — Bouton « Arrêter » lisible
- **Fenêtre d'attente** (envoi, récupération, copie) : le texte du bouton « Arrêter » était blanc sur fond blanc,
  donc invisible. Le bouton est maintenant blanc avec le texte bleu foncé, et devient jaune au survol, dans le thème
  clair comme dans le thème sombre.

## 1.10.3 — Description complète dans l'Historique
- **Historique** : sous le titre de chaque enregistrement, Sloop affiche maintenant tout le texte de la description
  (avant, seule la première ligne était visible). Si le texte est long, « Voir tout le texte » l'ouvre en entier et
  « Réduire le texte » le referme. La recherche montre aussi la description complète.
- Guide (F1) mis à jour en français, anglais et espagnol.

## 1.10.2 — Fabrication Windows et info-bulles
- **Fabrication Windows** : depuis la 1.9.0, l'étape « Tester le code » échouait sous Windows seulement, donc
  Sloop-Windows.exe n'était plus publié. Le test du bouton « Arrêter » dépendait d'un comportement réseau propre à
  Linux ; il attend maintenant que Git soit vraiment lancé, ne peut plus bloquer la fin des tests, et s'adapte si
  Windows refuse le serveur de test.
- **Bouton « Arrêter » plus sûr sous Windows** : si la fermeture des programmes de Git échoue, Sloop les arrête
  autrement, et il n'attend jamais plus de 20 secondes.
- **Fabrication** : si un test échoue, son message apparaît maintenant en clair sur la page de la fabrication
  (annotations), sans devoir ouvrir le journal.
- **Toutes les info-bulles revues** (46 réécrites, 8 ajoutées) : phrases courtes qui disent ce qui va se passer,
  raccourci clavier rappelé (Ctrl + 1 à 4, Ctrl + P, Ctrl + B, Ctrl + G, Ctrl + Entrée, F1), et des bulles propres
  à chaque fenêtre quand un même bouton fait autre chose (« Plus tard », « Ajouter », « Actualiser », « OK »).

## 1.10.1 — Guide et aide revus de A à Z
- **Guide intégré (F1) réécrit** dans les trois langues, pour apprendre pas à pas : « Bienvenue » (comment Sloop
  fonctionne en trois étapes), « Les mots à connaître », « Premiers pas : votre premier envoi » (6 étapes),
  « Le travail de tous les jours », puis une section par écran, qui commence toujours par « À quoi sert cet écran ».
- **Toutes les fonctions des versions 1.7 à 1.10** sont maintenant décrites au bon endroit : annuler avec Ctrl + Z,
  Arrêter, images, co-auteurs, demandes de fusion, nettoyage des branches, compte par projet, préférences…
- Nouveaux encadrés **« Bon à savoir »**, nouvelles sections « Régler un conflit », « Annuler, protéger et retrouver »
  et « Vos préférences » ; les raccourcis clavier sont réunis en une seule liste.
- **Corrigé** : une section « Co-auteurs » mal placée décalait la touche F1 et les fenêtres guide vers la mauvaise
  section. F1 et les fenêtres guide utilisent maintenant un nom de section, plus un numéro : le décalage ne peut plus revenir.
- LISEZ-MOI et document « Guide de Sloop » mis à jour.

## 1.10.0 — Nettoyer les branches, un compte GitHub par projet
- **Supprimer les branches déjà fusionnées** : nouveau bouton en bas de la fenêtre des branches. Il supprime d'un coup
  les branches dont tout le travail est déjà dans la branche actuelle (la branche principale et les branches pas encore
  fusionnées ne sont jamais touchées). Sloop demande s'il faut aussi les supprimer sur GitHub. Ctrl + Z les remet sur
  l'ordinateur, avec leur lien vers GitHub.
- **Compte GitHub pour ce projet** : nouveau champ dans « Réglages du projet », pour utiliser un autre compte GitHub
  (par exemple un compte d'entreprise) dans ce projet seulement. Sloop propose les comptes déjà connectés sur
  l'ordinateur. Vide : le compte habituel.
- Guide F1, info-bulles et traductions mis à jour ; 2 nouveaux tests automatiques.

## 1.9.0 — Annuler n'importe quoi, raccourcis, images et co-auteurs
- **Ctrl + Z annule la dernière action** : un enregistrement, une correction, une fusion, une récupération, une suppression
  de fichiers, de branche ou d'étiquette, un renommage, un changement de branche, une mise de côté, des fichiers glissés…
  Le message qui suit chaque action a aussi un bouton **↶ Annuler**. **Maj + Ctrl + Z** (ou Ctrl + Y) refait l'action.
  Ce qui est déjà envoyé sur GitHub n'est jamais défait ainsi (Sloop le dit et propose Historique › Annuler ce changement).
- **Sloop regarde sur GitHub toutes les 20 minutes** s'il y a du nouveau, sans rien changer à vos fichiers, et prévient :
  « 2 nouveaux enregistrements sont sur GitHub. Cliquez sur « Récupérer » ». Réglage en bas de l'aide.
- **Raccourcis clavier** : Ctrl + 1 à 4 (onglets), Ctrl + G (message), Ctrl + P (envoyer), Maj + Ctrl + P (récupérer),
  Ctrl + B (branches), Maj + Ctrl + F (dossier dans l'Explorateur), Ctrl + / (liste des raccourcis, nouvelle section du guide).
- **Bouton « Arrêter »** dans la bulle bleue pendant un envoi, une récupération ou une copie. Une copie arrêtée ne laisse
  pas de dossier à moitié rempli.
- **Images** : l'ancienne et la nouvelle version côte à côte, avec leur taille, et une vue **Différences** qui montre en
  clair ce qui a changé. Dans « Changements » et dans « Comparer deux versions d'un fichier ».
- **Co-auteurs** : bouton « Co-auteurs » à côté du message, pour ajouter les personnes qui ont travaillé avec vous
  (GitHub les affiche dans l'historique).
- Guide F1, info-bulles et traductions (anglais, espagnol) mis à jour ; 3 nouveaux tests automatiques.

## 1.8.0 — Six ajouts demandés par les utilisateurs de logiciels Git
- **Ignorer les espaces** : dans « Changements » et dans « Comparer deux versions d'un fichier », ce bouton cache les
  changements qui ne touchent que les espaces et les retraits. Un fichier où seuls des espaces ont changé le dit clairement.
- **Plus de lignes autour** : montre 10, puis 30 lignes autour de chaque changement, puis **Tout le fichier**.
  **Affichage normal** revient aux 3 lignes habituelles, où l'on choisit les lignes à enregistrer. Sloop retient votre choix.
- **Glisser des fichiers depuis l'Explorateur** : déposez des fichiers ou des dossiers entiers dans la fenêtre de Sloop.
  Ils sont copiés dans le dossier affiché de « Fichiers du projet » (ou dans le dossier principal). Si un fichier existe déjà,
  Sloop demande avant de le remplacer et garde une copie de l'ancien dans la corbeille de l'application.
- **Avis de nouvelle version** : une fois par jour, Sloop regarde sur GitHub (page Releases de Sloop) s'il existe une version
  plus récente, et l'annonce par une bande en haut de la fenêtre. Rien d'autre n'est envoyé. Réglage et bouton
  « Vérifier maintenant » en bas de l'aide.
- **Suivi des demandes de fusion** : nouveau bouton « Demandes de fusion » dans le cadre GitHub. Il liste les demandes
  ouvertes avec leurs vérifications (réussies, échouées, en cours) et leur relecture (approuvée, changements demandés,
  en attente). Toutes les 5 minutes, Sloop prévient quand une vérification échoue, qu'une relecture ou une nouvelle demande arrive.
- **Thème clair ou sombre au choix** : nouveau bouton ◐ dans la barre du haut : automatique (comme Windows), clair ou sombre.
- Guide F1, info-bulles et traductions (anglais, espagnol) mis à jour ; 5 nouveaux tests automatiques.

## 1.7.0 — Ce que les gens attendent d'un logiciel Git facile
Ajouts choisis après comparaison avec GitHub Desktop, GitButler et les demandes les plus fréquentes de leurs utilisateurs.
- **Annuler les changements d'un seul fichier** : bouton « Annuler mes changements » au-dessus du fichier affiché, ou « ↺ »
  au bout de sa ligne dans « Changements ». Le fichier revient comme au dernier enregistrement (un nouveau fichier est retiré).
  Sloop demande de confirmer et garde toujours une copie de votre version dans la corbeille de l'application.
- **Ouvrir dans mon éditeur / Afficher dans l'Explorateur** : au-dessus du fichier affiché dans « Changements » et dans la
  fenêtre d'un fichier (écran « Fichiers du projet »). Double-cliquer sur le nom d'un fichier dans « Changements » l'ouvre aussi.
  Les scripts (.py, .bat, .ps1…) s'ouvrent pour être modifiés, jamais lancés.
- **Vue côte à côte** : bouton « Côte à côte » (ancienne version à gauche, nouvelle à droite) dans « Changements » et dans
  « Comparer deux versions d'un fichier ». « Une colonne » revient à l'affichage où l'on choisit les lignes. Sloop retient votre choix.
- **Dessin des branches dans l'Historique** : un trait par branche, un point par enregistrement, les fusions bien visibles,
  et des étiquettes avec le nom des branches (foncées : sur votre ordinateur ; claires : sur GitHub).
- **Demande de fusion sur GitHub** (pull request) : dans la fenêtre des branches, pour une branche déjà envoyée qui n'est pas
  la branche principale. Ouvre la bonne page de GitHub, prête à remplir.
- Guide F1, info-bulles et traductions (anglais, espagnol) mis à jour ; 3 nouveaux tests automatiques.

## 1.6.15 — Nettoyage du code
- Vérification complète du code : fonctions Python, fonctions JavaScript, styles, info-bulles, traductions et actions du serveur.
- **Enlevé** (ne servait plus) :
  - l'ancien mode « enregistrer par parties entières » côté serveur (remplacé par le choix ligne par ligne) ;
  - une variable JavaScript inutilisée et les styles de l'ancien bouton « Afficher les outils avancés » et de l'ancienne aide des lignes ;
  - 2 info-bulles de boutons disparus (« Plus », « Afficher les outils avancés ») ;
  - 30 traductions anglaises et 30 espagnoles de textes qui n'existent plus (anciens « Tout sélectionner », menu Plus, etc.).
- **Simplifié** : la lecture des changements d'un fichier et de plusieurs fichiers partage maintenant le même code.
- **Corrigé** : la traduction du message « Sloop s'est arrêté à cause d'une erreur » ne correspondait plus au texte.
- Aucune fonction visible n'a changé. Fichier sloop.py : environ 80 lignes et 8 Ko de moins.

## 1.6.14
- **État du message proposé** : à côté de « Qu'avez-vous changé ? », une pastille jaune « Analyse des fichiers en cours… »
  s'affiche pendant que Sloop prépare le message détaillé, puis une pastille verte « ✓ Message prêt » quand il est complet.

## 1.6.13
- **Correction : le message proposé revenait à la version courte** (sans numéros de ligne ni détails du code).
  Cause : Sloop actualise l'écran toutes les quelques secondes et effaçait alors le message détaillé ; quand l'analyse
  des fichiers prenait plus de temps que l'actualisation (beaucoup de fichiers, ordinateur Windows plus lent),
  le message détaillé n'avait jamais le temps de s'afficher.
  Maintenant, le message détaillé reste affiché pendant qu'il est recalculé, et il se met à jour dès que le nouveau est prêt.
- **Analyse plus rapide** : les changements de tous les fichiers cochés sont lus en un seul appel à Git au lieu d'un par fichier.
- Si un fichier ne peut pas être analysé, les autres gardent leur message détaillé.

## 1.6.12
- **L'onglet « Outils » a deux sous-menus** : **Outils utiles (5)** — Corriger, Mettre de côté, Comparer,
  Enregistrer une partie, Retrouver un travail perdu — et **Outils avancés (7)** — Étiquettes, Gros fichiers,
  Prendre d'une autre branche, Réorganiser, Trouver un problème, Sous-projets, Dossiers de travail.
  Un seul groupe est affiché à la fois ; Sloop se souvient du dernier choisi. Le bouton « Afficher les outils avancés » est remplacé.

## 1.6.11
- « Enregistrer sur mon ordinateur », « Récupérer des fichiers disparus » et « Ajouter des fichiers ou des dossiers »
  apparaissent seulement dans « Fichiers du projet », le seul écran où ils servent. Les autres écrans sont plus dégagés.

## 1.6.10
- **La fenêtre guide se déplace** : glissez son titre (la poignée ⠿) pour la mettre où vous voulez et voir la page derrière.
  Elle garde sa place quand vous la rouvrez ; un double-clic sur le titre la remet au centre. Le fond derrière est moins assombri.

## 1.6.9
- Le bouton **Guide de cette page** est maintenant juste avant « Enregistrer sur mon ordinateur », sous le cadre bleu.
  Sur l'écran « Mes dépôts Git », il reste en bas à gauche.

## 1.6.8
- Le bouton « Pour commencer » est enlevé. Le cadre « Pour commencer » se masque avec « Masquer ce guide »
  et se revoit avec la case « Afficher le guide « Pour commencer » » en bas de l'aide (F1).
- Le bouton **Fenêtres guide** est monté sur la même ligne que « Fichiers du projet », au bout à droite.

## 1.6.7
- Les boutons **Pour commencer** et **Fenêtres guide** sont maintenant au bout à droite de la ligne des onglets,
  à la hauteur du cadre bleu (sur l'écran « Mes dépôts Git », à droite sous les boutons). La barre du haut est plus légère.
- L'aide F1, les fenêtres guide et les messages indiquent ce nouvel emplacement.

## 1.6.6
- **Plus de menu « Plus »** : « Vérifier le serveur » et « Actualiser » sont de nouveau dans le cadre bleu, juste après « Envoyer ».
- **Deux boutons en haut, juste avant « Lien GitHub »** : **Pour commencer** (affiche ou masque le cadre des 3 étapes)
  et **Fenêtres guide** (affiche ou masque les fenêtres guide et les boutons « ? »). Leur petite case est cochée quand c'est affiché.
  Sur un petit écran, seule la case reste visible ; le nom apparaît en gardant la souris dessus.
- **Aide F1 et fenêtres guide revues** pour reprendre exactement les textes des boutons et des fenêtres : barre du haut,
  cadre bleu (Branches, « + Nouvelle branche… », « Gérer les branches… »), Changements (Fichier chargé, numéros et cases
  de lignes, Utiliser ce message, Régler ce conflit…), Historique (Annuler ce changement, recherche), Vérifier le serveur
  (« N éléments ne sont pas sur le serveur », Envoyer, Voir sur GitHub), Lien GitHub (Votre compte, Dépôt sur GitHub),
  Réglages (Adresse du dépôt sur GitHub ou un autre serveur, Créer ce dépôt sur GitHub), Si quelque chose ne va pas
  (menace Windows), raccourci Ctrl + Entrée.

## 1.6.5
- **« Fichier chargé »** : dans « Changements », quand vous cliquez sur un fichier, une bande en haut de l'aperçu
  confirme « ✓ Fichier chargé : nom du fichier » avec son état (Modifié, Nouveau…). Elle s'allume en jaune un instant
  quand vous changez de fichier. Pendant le chargement, l'aperçu affiche « Chargement de « nom du fichier »… ».

## 1.6.4
- **Fenêtres guide pour chaque page et chaque fenêtre** : la première fois que vous ouvrez un écran (Fichiers du projet,
  Changements, Historique, Outils, liste des dépôts) ou une fenêtre (Branches, Envoyer, Réglages, Lien GitHub, Comparer,
  Réorganiser, Régler un conflit…), une fenêtre guide explique ses fonctions. « Voir tout le guide » ouvre l'aide complète
  à la bonne section ; « J'ai compris » la ferme.
- **Revoir un guide** : le bouton « ? » en haut à droite de chaque fenêtre, ou « Guide de cette page » en bas de l'écran.
- **Afficher ou masquer les fenêtres guide** : la case « Afficher les fenêtres guide » (dans la fenêtre guide ou en bas de l'aide F1),
  ou le menu **Plus** › « Masquer / Afficher les fenêtres guide ». Masquées, elles ne s'ouvrent plus et les boutons « ? » disparaissent.

## 1.6.3
- **Numéros des lignes changées dans le message proposé** : « 1 ligne modifiée et 3 lignes ajoutées (lignes 1 à 8, 12 et 20 à 22) ».
  Les lignes qui se suivent sont groupées (« lignes 1 à 8 » au lieu de 1, 2, 3, 4, 5, 6, 7, 8). Les numéros sont ceux
  du fichier tel qu'il est maintenant, et seules les lignes cochées comptent.
- Noms de types bien écrits en anglais (« Python script » au lieu de « python script »).

## 1.6.2
- La bulle bleue qui indique qu'une action est en cours (« Envoi sur GitHub… ») s'affiche maintenant
  au milieu de la fenêtre de Sloop, plus grande, pour être bien visible.

## 1.6.1
- **Le message proposé dit ce qui a changé dans le code** : sous chaque fichier, une ligne nomme les fonctions,
  classes, variables et imports ajoutés, modifiés ou enlevés, les commentaires, les éléments et classes HTML (#id, .classe),
  les titres (« Bienvenue » changé en « Bonjour »), les styles CSS et les réglages (JSON, YAML, .env, .ini…).
  Langages reconnus : Python, JavaScript/TypeScript, HTML et modèles (Vue, Svelte, Twig, Jinja, ERB…), XML/SVG, CSS/SCSS/Less,
  PHP, Go, Ruby, Rust, C/C++/C#/Java, Kotlin, Swift, Dart, Scala, Objective-C, Lua, SQL (tables, fonctions, procédures),
  R, Perl, Visual Basic/VBA, Pascal/Delphi, Shell, PowerShell, .bat, Markdown, JSON, YAML, TOML, .ini, .env.
- **Numéros de ligne** : devant chaque ligne quand vous ouvrez un fichier (« Fichiers du projet »), dans l'aperçu
  des changements et dans « Comparer deux versions ». Les numéros ne sont pas copiés quand vous copiez le texte.
- Cette ligne suit aussi les lignes cochées : une ligne décochée n'est pas comptée.
- **Voir ou masquer le guide « Pour commencer »** quand vous voulez : menu **Plus** › « Afficher le guide… » /
  « Masquer le guide… », ou la case en bas de l'aide (F1). Il peut être revu même quand les 3 étapes sont faites.
- Correction : l'aperçu des changements ne clignote plus pendant le rechargement.
- Noms de types plus clairs : « script Python », « script JavaScript », « fichier de réglages JSON »…

## 1.6.0 — Plus facile à utiliser
Inspiré des règles reconnues de facilité d'utilisation (Jakob Nielsen) et de la « divulgation progressive ».
- **Pour commencer** : un cadre montre les 3 étapes (ajouter votre dossier, enregistrer, envoyer sur GitHub), coche
  celles qui sont faites et propose un bouton pour la suivante. « Masquer ce guide » le fait disparaître pour de bon.
  Si le dépôt n'est pas encore relié à GitHub, l'étape 3 propose « Relier à GitHub ».
- **Les mêmes mots partout** : « coché » partout (« 2 sur 2 cochés », « Tout cocher », « Tout décocher »), comme pour les lignes.
- **Barre bleue plus simple** : « Vérifier le serveur » et « Actualiser » sont rangés dans le menu **Plus**.
  GitHub, Branches, Récupérer et Envoyer restent visibles.
- **Outils en deux niveaux** : les 5 outils les plus utiles en haut (Corriger, Mettre de côté, Comparer, Enregistrer une partie,
  Retrouver). Les 7 autres apparaissent avec « Afficher les outils avancés » ; Sloop se souvient de votre choix.
- **Indicateur de progression** : pendant une action longue, une bulle bleue dit ce que fait Sloop
  (« Envoi sur GitHub… »), depuis combien de secondes, et rappelle de ne pas fermer Sloop.
- **Correction** : dans « Changements », la liste des fichiers et l'aperçu des changements sont de nouveau côte à côte
  (ils étaient l'un sous l'autre depuis la 1.4.0, et les boutons « Enregistrer » pouvaient sortir de l'écran).

## 1.5.8
- **Choisir les lignes dans « Changements »** : cliquez sur un fichier modifié ; chaque ligne ajoutée ou enlevée a sa case.
  Décochez celles à garder pour plus tard. « Toutes les lignes » coche ou décoche tout le fichier, et « Tout sélectionner »
  remet toutes les lignes de tous les fichiers. La case du fichier montre un trait quand seulement une partie est cochée.
- **Le message proposé suit les lignes cochées** : le nombre de lignes ajoutées, modifiées ou enlevées change selon vos choix.
- Les lignes non cochées restent dans « Changements » après « Enregistrer » ou « Enregistrer et envoyer ».

## 1.5.7
- **Enregistrer ligne par ligne** : dans Outils › « Enregistrer seulement une partie d'un fichier », chaque ligne ajoutée
  ou enlevée a sa propre case. Cochez seulement les lignes à enregistrer maintenant ; la case « Partie » coche ou décoche
  toute la partie. Les lignes non cochées restent dans « Changements ».

## 1.5.6
- **Message proposé détaillé** : la case « Qu'avez-vous changé ? » montre en gris un résumé (« Ajoute 2 fichiers, modifie 1 fichier… »),
  puis une ligne par fichier : son type, son dossier, et le nombre de lignes ajoutées, modifiées ou enlevées
  (ex. : « Modifie index.html (page web) : 2 lignes modifiées et 1 ligne ajoutée. »). La case s'agrandit pour tout montrer.

## 1.5.5
- **Windows** : moins de fausses alertes de l'antivirus. Le fichier Windows est maintenant fabriqué avec un lanceur propre à Sloop,
  et une deuxième version est offerte : `Sloop-Windows-dossier.zip` (à décompresser), qui ne se décompresse pas à chaque lancement.
  Aucun changement dans l'application.

## 1.5.4
- **Message proposé** : la case « Qu'avez-vous changé ? » montre en gris un message écrit à partir des fichiers cochés. Le bouton « Utiliser ce message » le confirme ; il disparaît dès que vous écrivez le vôtre.

## 1.5.3
- **Comparer deux versions d'un fichier** : le bouton « Choisir un fichier… » vient en premier, et le fichier se choisit seulement par ce bouton (plus de case à taper ni de liste de choix). Le nom du fichier choisi s'affiche à côté.

## 1.5.2
- **Comparer deux versions d'un fichier** : le bouton « Choisir dans les fichiers du projet… » ouvre les fichiers comme dans l'Explorateur Windows (dossiers, recherche, double-clic) au lieu de taper le nom.

## 1.5.1
- Correction : la version Windows n'était pas fabriquée (un test ne tenait pas compte des fins de ligne de Windows). Aucun changement dans l'application.

## 1.5.0 : protéger, annuler et retrouver

Ces ajouts répondent aux plaintes les plus fréquentes des utilisateurs de Git (défaire une erreur, conflits,
mots de passe envoyés par erreur, historique difficile à retrouver).

| Nouveauté | Où | Ce qu'elle fait |
|---|---|---|
| Vérification avant l'envoi | Fenêtre « Envoyer » | Cherche mots de passe, clés (GitHub, Google, Amazon, Slack…), fichiers comme `.env` et fichiers de plus de 100 Mo. Bande rouge ; envoi bloqué tant que vous n'avez pas coché « J'ai vérifié ». |
| Retirer ce fichier des envois | Fenêtre « Envoyer » | Enlève le fichier des enregistrements pas encore envoyés ; il reste sur l'ordinateur et est ajouté à `.gitignore`. Copie gardée. |
| Annuler cet enregistrement | Outils › Corriger | Défait le dernier enregistrement pas encore envoyé ; ses changements reviennent dans « Changements ». |
| Annuler ce changement | Historique | Nouvel enregistrement qui défait un changement, même déjà sur GitHub. |
| Chercher dans l'historique | Historique | Par message, auteur ou nom de fichier. |
| Régler ce conflit | Changements | Les deux versions côte à côte : garder la mienne, la reçue, les deux, ou « je l'ai corrigé ». |
| Proposer un message | Changements | Message écrit à partir des fichiers cochés. |
| Enregistrer seulement une partie d'un fichier | Outils | Choisir les parties d'un fichier à enregistrer maintenant. |
| Réorganiser (amélioré) | Outils | Changer l'ordre (↑ ↓) et retirer un enregistrement, en plus des messages et des regroupements. |

### À vérifier ensemble (1.5.0)

1. Créez un fichier `config.txt` contenant `motdepasse = "essai1234"`, enregistrez sans envoyer, puis **Envoyer** : la bande rouge apparaît et « Envoyer » est grisé.
2. **Retirer ce fichier des envois** : `config.txt` reste sur l'ordinateur, il est dans `.gitignore`, et il n'est plus dans la liste à envoyer.
3. Dans **Historique**, tapez un mot dans la case de recherche, puis **Annuler ce changement** sur un enregistrement.
4. **Outils › Corriger › Annuler cet enregistrement** : les fichiers reviennent dans « Changements ».
5. Modifiez le début et la fin d'un long fichier ; **Outils › Enregistrer seulement une partie** : cochez une seule partie.
6. Créez un conflit (même ligne changée sur deux branches, puis **Fusionner ici**) ; dans « Changements », **Régler ce conflit…**.
7. Cochez des fichiers et cliquez **Proposer un message**.
8. **Réorganiser** : montez un enregistrement avec ↑, retirez-en un, **Appliquer**.
9. Changez la langue (English, Español) et appuyez sur F1 : section 17 « Protéger, annuler et retrouver ».

## 1.4.2
- **Mettre de côté** : la liste des fichiers changés s'affiche dans le cadre, tous cochés ; décochez ceux à garder.
  S'il n'y a aucun changement, le cadre l'explique au lieu de griser le bouton sans raison.
- **Corriger le dernier enregistrement** : même liste, pour cocher les fichiers à ajouter.

## 1.4.1
- Correction : « Trouver quand un problème est apparu » ne trouvait pas le résultat avec les versions récentes de Git
  (le texte affiché par Git a changé). Sloop vérifie maintenant le résultat lui-même, quelle que soit la version de Git.

## 1.4.0 : l'onglet « Outils »

Un nouvel onglet **Outils**, à côté de « Historique », regroupe les fonctions avancées de Git.
Avant chaque opération qui change l'historique ou jette quelque chose, Sloop garde une copie :
tout se retrouve dans **Retrouver un travail perdu**.

| Outil | Ce qu'il fait |
|---|---|
| Corriger le dernier enregistrement | Change le message, ou ajoute les fichiers cochés dans « Changements ». Seulement s'il n'est pas encore sur GitHub. |
| Mettre de côté | Range les changements en cours (tous ou seulement les cochés), puis « Remettre » ou « Jeter » (une copie est gardée). |
| Comparer deux versions d'un fichier | Lignes ajoutées en vert, enlevées en rouge. Peut comparer avec le fichier sur le disque. |
| Qui a écrit chaque ligne | Auteur et date de chaque ligne ; le message de l'enregistrement s'affiche au survol. |
| Étiquettes | Créer (ex. « v1.0 »), envoyer sur GitHub, supprimer. Visibles aussi dans « Historique ». |
| Retrouver un travail perdu | Les copies faites par Sloop et les dernières actions de Git ; « Récupérer cette version » dans une nouvelle branche. |
| Gros fichiers (Git LFS) | Choisir les types de fichiers confiés à Git LFS ; liste les fichiers de plus de 50 Mo. |
| Prendre un changement d'une autre branche | Copie un seul enregistrement, sans tout fusionner. Annule tout s'il y a un conflit. |
| Réorganiser | Changer les messages ou regrouper les enregistrements pas encore envoyés. Les fichiers ne changent pas. |
| Trouver quand un problème est apparu | Bande bleue : « Ça marche », « Ça ne marche pas », « Je ne peux pas tester », « Arrêter la recherche ». |
| Sous-projets | Ajouter un autre projet GitHub dans un dossier, mettre à jour, retirer. Les copies de GitHub les téléchargent aussi. |
| Dossiers de travail | Ouvrir une autre branche dans un autre dossier ; « Ouvrir dans Sloop » ; « Retirer » met les fichiers dans la corbeille de l'application. |

Aussi : les étiquettes suivent leurs enregistrements après une correction ou une réorganisation ;
pendant une recherche de problème, l'enregistrement et l'envoi sont bloqués ; tout est en français,
anglais et espagnol, avec info-bulles et la section 16 « Les outils » du guide (touche F1).

### À vérifier ensemble

1. Ouvrez l'onglet **Outils** : 11 cadres s'affichent.
2. Modifiez deux fichiers, décochez-en un dans **Mettre de côté**, puis cliquez le bouton : seul le fichier coché est mis de côté : « Changements » se vide. **Remettre** : le changement revient.
3. Faites un enregistrement sans l'envoyer, puis **Corriger** avec un autre message : l'Historique montre le nouveau message.
4. **Comparer deux versions** : écrivez `index.html`, choisissez deux versions, **Comparer**, puis **Qui a écrit chaque ligne**.
5. **Nouvelle étiquette** `v1.0`, puis **Envoyer** : elle apparaît sur GitHub (onglet Tags) et dans l'Historique.
6. **Retrouver un travail perdu** : la copie faite à l'étape 3 est là ; **Récupérer cette version** crée une branche.
7. **Gros fichiers** : ajoutez `*.mp4`, puis enregistrez `.gitattributes` dans « Changements ».
8. Sur une autre branche, faites un enregistrement ; revenez, **Prendre un changement** depuis cette branche.
9. Faites deux enregistrements, **Réorganiser**, cochez « Regrouper avec celui du dessus » : il n'en reste qu'un.
10. **Trouver quand un problème est apparu** : choisissez une vieille version, répondez dans la bande bleue jusqu'au résultat.
11. **Ajouter un sous-projet** (adresse d'un de vos dépôts GitHub), puis **Retirer**.
12. **Nouveau dossier de travail** avec une nouvelle branche, **Ouvrir dans Sloop**, revenez, puis **Retirer**.
13. Changez la langue en English et Español : tout l'onglet est traduit. Appuyez sur F1 dans l'onglet : le guide s'ouvre à « Les outils ».

## 1.3.34
- **Envoyer** ouvre une fenêtre qui liste les enregistrements pas encore envoyés, avec leurs fichiers ; on choisit lesquels envoyer.

## 1.3.33
- **Fusionner ici** prend aussi les derniers changements de GitHub : plus besoin de « Récupérer » avant.

## 1.3.32
- La largeur des colonnes est gardée pour chaque projet.

## 1.3.31
- **Répertoire de sauvegarde** dans les Réglages du projet : dossier où « Enregistrer sur mon ordinateur » s'ouvre.
