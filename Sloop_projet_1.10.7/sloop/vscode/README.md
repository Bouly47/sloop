# Sloop pour Visual Studio Code — guide illustré

**Mettez vos fichiers en sécurité sur GitHub sans quitter VS Code, et sans taper une seule commande.**

Ce guide vous apprend à installer l'extension, à enregistrer votre travail, à le revoir et à l'envoyer sur GitHub.
Comptez 10 minutes pour le lire, et 5 minutes pour faire le premier essai.

Ce guide est aussi l'aide de l'extension, ouverte à la bonne partie : le bouton **?** de chaque liste Sloop (ou
**F1** dans cette liste), le **?** de Contrôle de code source, le lien **? Aide** dans la bulle d'une ligne colorée.
La commande **Sloop : Guide illustré** l'ouvre au début. Dans l'onglet Sloop, **F1** ouvre l'aide de l'écran affiché.

## Le chemin d'un changement

![Le chemin d'un changement : vous tapez, vous sauvegardez, vous enregistrez, vous envoyez](media/aide/chemin.png)

Retenez ces quatre étapes : tout le reste en découle.

| Étape | Où vous la voyez |
| --- | --- |
| 1. Vous tapez | Les couleurs dans l'éditeur, la liste « Sloop : Changements » |
| 2. Vous sauvegardez | Le point ● disparaît de l'onglet du fichier |
| 3. Vous enregistrez | « Sloop : Derniers enregistrements », avec votre nom |
| 4. Vous envoyez | La flèche ↑ de la barre du bas revient à 0 |

**Les mots à connaître**

| Mot | Ce que c'est | Comparaison |
| --- | --- | --- |
| Sauvegarder | Écrire le fichier sur le disque (Ctrl + S). | Ranger la feuille dans le tiroir. |
| Enregistrer | Garder une version datée de vos fichiers, avec un message et votre nom (« commit »). | Coller une photo de la feuille dans un album. |
| Envoyer | Mettre vos enregistrements sur GitHub. | Envoyer l'album à un coffre-fort en ligne. |
| Dépôt | Le dossier du projet que Sloop suit. | L'album lui-même. |

## Installer l'extension

**Vérifiez d'abord** : VS Code 1.74 ou plus récent ; Git installé ; Python 3 (si l'extension Python de Microsoft
est dans VS Code, c'est déjà bon).

1. Ouvrez **Sloop-extension-VSCode.zip** et glissez le fichier **Sloop-x.y.z.vsix** sur le Bureau.
2. Dans VS Code, cliquez sur **Extensions** (repère 1), ou Ctrl + Maj + X.
3. Cliquez sur les **trois points …** en haut de la vue (repère 2).
4. Choisissez **Installer à partir de VSIX…** (repère 3), puis le fichier .vsix, puis **Installer**.
5. Si VS Code propose **Recharger**, cliquez dessus.

![Installer l'extension : Extensions, les trois points, Installer à partir de VSIX](media/aide/installer.jpg)

**C'est réussi quand** « Sloop » est dans la liste Installé (repère 4) et qu'un voilier apparaît à gauche.

**Au premier lancement**, Sloop propose de cacher le Git intégré de VS Code pour n'avoir qu'une liste : répondez
**Oui, laisser Sloop s'en occuper** si vous débutez. Pour revenir en arrière : **Sloop : Remettre le Git de VS Code**.
Si Sloop ne trouve pas Python, il propose **Télécharger Python** (cochez « Add python.exe to PATH ») ou
**Choisir le programme Sloop…**.

**Mettre à jour** : refaites les étapes 2 à 5 avec le nouveau .vsix ; vos réglages restent.

## Ouvrir Sloop

| Façon | Quand l'utiliser |
| --- | --- |
| Le **voilier** à gauche, puis **Ouvrir Sloop** | La première fois : c'est la plus visible. |
| **Ctrl + Alt + S** (Mac : Cmd + Alt + S) | Quand vous avez l'habitude : la plus rapide. |
| **Sloop** dans la barre du bas | Quand votre main est sur la souris. |
| Clic droit sur un dossier › **Ouvrir avec Sloop** | Pour ouvrir directement un autre projet. |

![La vue Sloop : le voilier, Ouvrir Sloop et l'onglet](media/aide/voilier.jpg)

L'onglet contient la même application Sloop que sur votre ordinateur. **F1** y ouvre l'aide de l'écran où vous êtes.
**Ouvrir dans mon éditeur** y ouvre le fichier dans un onglet de VS Code.

![L'application Sloop dans un onglet de VS Code](media/aide/onglet.jpg)

## Premier essai : votre premier enregistrement en 5 minutes

Faites-le sur un fichier sans importance :

- [ ] Créez `essai.txt` dans votre projet et tapez `Bonjour`. Une lettre **N** apparaît dans l'Explorateur.
- [ ] Sauvegardez (Ctrl + S) : le point ● de l'onglet disparaît.
- [ ] Ouvrez Contrôle de code source (Ctrl + Maj + G) : le message proposé dit « Ajoute 1 fichier ».
- [ ] Menu **…** › **Enregistrer seulement** : l'enregistrement apparaît dans « Derniers enregistrements », avec votre
      nom et un nuage jaune.
- [ ] Remplacez `Bonjour` par `Bonjour Sloop` : la ligne devient **jaune**, avec « ◂ avant : « Bonjour » ».
- [ ] Cliquez sur **↩ Remettre comme avant** au-dessus de la ligne : `Bonjour` revient.

Vous avez fait tout le cycle sauf l'envoi. Le bouton **✓** enregistre **et** envoie d'un seul clic.

## Enregistrer et envoyer

Tout se passe dans **Contrôle de code source** (Ctrl + Maj + G). La vue se lit de haut en bas, dans l'ordre où vous
travaillez.

![Contrôle de code source : le message, le fichier, ses lignes et les derniers enregistrements](media/aide/panneau.jpg)

**Le message (repère 1)** est écrit par Sloop d'après vos changements, et suit ce que vous tapez. Vous pouvez le
réécrire : Sloop ne le remplace plus. Ajoutez en tête **pourquoi** vous avez changé quelque chose ; Sloop dit déjà
**quoi**. **Ctrl + Entrée** dans la case : enregistrer et envoyer.

| Bouton | Ce qu'il fait | Quand le choisir |
| --- | --- | --- |
| ✓ | Enregistre ce qui est coché, puis l'envoie | Le plus souvent. |
| … › Enregistrer seulement | Enregistre, sans envoyer | Pour garder une étape sans la partager. |
| … › Envoyer | Envoie ce qui n'est pas encore sur GitHub | Après plusieurs « Enregistrer seulement ». |
| … › Récupérer | Reçoit ce qui a changé sur GitHub | Quand quelqu'un d'autre a travaillé sur le projet. |
| ↻ | Relit l'état des fichiers | Rarement : Sloop le fait toutes les 4 secondes. |

La barre du bas montre la branche : **↑ 5** = 5 enregistrements à envoyer, **↓ 2** = 2 à récupérer.

## Choisir ce qu'on enregistre : « Sloop : Changements »

Chaque fichier changé, et sous lui chaque ligne, a une case. **Coché** part dans le prochain enregistrement ;
**décoché** attend le suivant, sans être perdu. Exemple : vous avez corrigé une faute et commencé une fonction pas
finie ; décochez la fonction, enregistrez la correction.

| Icône | Exemple | Sens |
| --- | --- | --- |
| + vert | Ligne 36 · VERSION = "1.8.0" | Ligne ajoutée |
| ● jaune | Ligne 42 (modifiée) | Texte changé ; la bulle montre l'avant |
| − rouge | Ligne 58 (enlevée) | Ligne enlevée ; 58 est sa place dans votre fichier |
| − rouge | Ligne 39 (effacée) | Ligne toujours là, mais vide |

Clic sur une ligne : VS Code la montre. **↩** au bout : la remet comme avant. Passez la souris sur une ligne : la
bulle rappelle tout cela.

## Les couleurs dans l'éditeur, et remettre une ligne

![Les couleurs : vert ajouté, rouge effacé, jaune modifié avec son texte d'avant, et les liens ↩](media/aide/couleurs.jpg)

| Couleur | Sens | Écrit sur la ligne |
| --- | --- | --- |
| Vert | Ligne ajoutée | — |
| Jaune | Ligne modifiée | ◂ avant : « l'ancien texte » |
| Trait rouge en haut d'une ligne | Une ligne enlevée juste au-dessus | ▲ ligne 58 enlevée : « son texte » |
| Fond rouge | Ligne effacée (vide) | ▲ ligne 39 effacée : « son ancien texte » |

**Remettre une ligne comme avant** : le lien **↩ Remettre comme avant** au-dessus de la ligne ; ou la bulle ; ou
**Ctrl + Alt + Z** ; ou clic droit › **Sloop : remettre cette ligne comme avant**. Rien n'est sauvegardé tout de
suite : **Ctrl + Z** annule.

Les vagues sous les mots viennent de VS Code (erreurs du code, onglet Problèmes), pas de Sloop.

## Revoir les derniers enregistrements

« Sloop : Derniers enregistrements » montre le message, **l'auteur** et la date de chaque enregistrement. Nuage jaune
= pas encore envoyé. Le bouton en forme de liste numérotée choisit combien en voir (1 à 20).

Un clic sur un fichier d'un enregistrement ouvre une comparaison : **à gauche, le fichier maintenant** (avec vos
changements pas encore sauvegardés, et vous pouvez y écrire) ; **à droite, l'enregistrement choisi**.

![Comparer : maintenant à gauche, l'enregistrement à droite](media/aide/comparer.jpg)

## Les lettres, et les fichiers pas encore sauvegardés

Dans l'Explorateur : **N** nouveau, **M** modifié, **S** supprimé, **R** renommé, **C** conflit. Un dossier qui
contient un fichier changé prend la même couleur.

Sloop lit les fichiers **sur le disque**. Tant que vous n'avez pas fait Ctrl + S, votre changement n'existe que dans
VS Code : l'onglet Sloop affiche une note jaune « Pas encore sauvegardé dans VS Code ». Faites **Ctrl + S**.

## Réglages et raccourcis

Fichier › Préférences › Paramètres (Ctrl + virgule), tapez **sloop**. Rien à régler pour commencer.

| Réglage | Par défaut | À changer si… |
| --- | --- | --- |
| Dans VS Code | Coché | vous préférez Sloop dans le navigateur |
| Barre du bas | Coché | le bouton « Sloop » vous gêne |
| Contrôle source | Coché | vous ne voulez que l'onglet Sloop (redémarrez VS Code) |
| Surlignage | couleurs | vous voulez rouge, vert, barres ou aucun |
| Remettre | Coché | les liens ↩ vous encombrent (Ctrl + Alt + Z marche toujours) |
| Derniers enregistrements | 2 | vous voulez en voir plus (jusqu'à 20) |
| Chemin Python / Programme | Vide | Sloop ne trouve pas Python, ou vous voulez Sloop-Windows.exe |

| Touches | Effet |
| --- | --- |
| Ctrl + Alt + S | Ouvrir Sloop |
| Ctrl + Alt + Z | Remettre la ligne du curseur comme avant |
| F1 (dans une liste Sloop) | Aide de Sloop pour VS Code |
| F1 (dans l'onglet Sloop) | Aide de l'écran affiché |
| Ctrl + Maj + P, puis « Sloop » | Toutes les commandes Sloop |

## Problèmes fréquents

Deux gestes règlent la plupart des soucis : **sauvegarder** (Ctrl + S), puis **actualiser** (↻).

| Ce que vous voyez | Que faire |
| --- | --- |
| Le navigateur refuse le .vsix | Prenez-le dans Sloop-extension-VSCode.zip. |
| Pas de voilier à gauche | Réinstallez le .vsix, puis fermez et rouvrez VS Code. |
| « Sloop a besoin de Python 3 » | Installez l'extension Python de Microsoft, ou Python (cochez Add python.exe to PATH), ou choisissez Sloop-Windows.exe. |
| L'onglet Sloop ne montre pas un changement | Ctrl + S. |
| Envoyer ne fait rien | Dans l'onglet Sloop, Lien GitHub : reliez le dépôt. |
| GitHub refuse l'envoi | Récupérez d'abord. Ne forcez jamais l'envoi. |
| « Ces lignes ne peuvent pas être remises seules » | Remettez toute la partie, ou « Annuler mes changements ». |
| Plus rien ne répond | Sloop : Arrêter Sloop, puis Ctrl + Alt + S. |

Pour demander de l'aide : onglet **Sortie** en bas de VS Code › **Sloop** dans la liste à droite, puis une capture.

---

Sloop © 2026 Nordily (Alain Boily).
