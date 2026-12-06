<p align="center">
  <img src="logo.svg" alt="Lex360 logo" width="160" />
</p>

# Lex360

[![Tests](https://github.com/pgchenu/Lex360/actions/workflows/tests.yml/badge.svg)](https://github.com/pgchenu/Lex360/actions/workflows/tests.yml)
[![Licence MIT](https://img.shields.io/github/license/pgchenu/Lex360)](LICENSE)
[![Dernière version](https://img.shields.io/github/v/release/pgchenu/Lex360)](https://github.com/pgchenu/Lex360/releases/latest)

> **English summary.** Lex360 is an unofficial extension for Claude Desktop (MCPB bundle, plus a Python client and CLI) that lets Claude search and read French legal content (JurisClasseur doctrine, case law, annotated codes) from a **Lexis 360 Intelligence** subscription you already hold. It is not affiliated with or endorsed by LexisNexis and relies on a private API that may break at any time. Documentation is in French.

**Lex360** branche votre abonnement [Lexis 360 Intelligence](https://www.lexis360intelligence.fr/) sur Claude Desktop. Claude peut alors chercher et lire, pendant la conversation, les fascicules JurisClasseur, les revues, la jurisprudence et les codes annotés, puis s'appuyer dessus pour répondre, avec les références des documents consultés.

![Claude consulte le JurisClasseur Administratif via Lexis 360](screenshots/screenshot9.png)

Exemples de questions :

- « En t'aidant du JurisClasseur, trouve-moi toutes les causes de résiliation unilatérale des contrats administratifs. »
- « Retrouve l'arrêt de cassation n° 22-84.760 et dis-moi quelles décisions le commentent. »
- « Lis l'article 1240 du Code civil avec ses annotations et résume la jurisprudence récente. »
- « Quel était le texte de l'article L. 1234-9 du Code du travail au 1er juin 2015 ? »
- « Lis l'article 17 de la loi Sapin II (loi n° 2016-1691) et dis-moi ce que la doctrine en dit. »
- « Quelles sont les clauses abusives visées par le Code de la consommation ? Montre-moi le plan, puis l'article L. 212-1. »
- « Quels arrêts de la Cour de cassation citent l'article 1240 depuis 2024 ? »
- « Quels fascicules JurisClasseur commentent l'article L. 442-1 du Code de commerce ? »
- « Que dit la convention collective Syntec (IDCC 1486) ? »
- « Quel est le parcours procédural de cette affaire, du tribunal à la Cour de cassation ? »

**Textes de loi.** Lex360 lit les articles des codes (en vigueur ou, le plus souvent, à une date passée), les lois, ordonnances, décrets, arrêtés, circulaires et conventions collectives, avec ce qui fait la valeur de Lexis 360 : les **annotations LexisNexis** (commentaire, décisions citées, renvois au JurisClasseur). Claude désigne directement le texte voulu, sans recherche préalable. Deux limites à connaître : pour les articles **très cités** (art. 700 du CPC, art. 1240 du Code civil...), la liste des décisions n'est jamais exhaustive et l'historique des anciennes versions est parfois impossible à reconstituer ; pour les **textes non codifiés** (lois, décrets), seule la version consolidée actuelle est disponible. Dans ces cas, ou pour le **droit européen**, Claude le signale et vous renvoie vers Légifrance (un MCP Légifrance se combine très bien avec Lex360).

## Prérequis

- Un **abonnement actif à Lexis 360 Intelligence** (accès personnel ou via votre cabinet, université, etc.).
- [Claude Desktop](https://claude.ai/download) (Windows ou macOS).

Rien d'autre à installer : Claude Desktop embarque tout ce qu'il faut pour lancer l'extension.

## Installation

Le guide pas à pas, avec toutes les explications, est dans [INSTALL.md](INSTALL.md). En résumé :

1. **Télécharger** le fichier `lex360-<version>.mcpb` (par exemple `lex360-0.4.0.mcpb`) dans les « Assets » de la [dernière version publiée](https://github.com/pgchenu/Lex360/releases/latest).
2. **Installer** : dans Claude Desktop, ouvrez **Paramètres > Application de bureau > Extensions**, cliquez **« Gérer »**, puis **glissez le fichier `.mcpb` sur cette page** (ou : « Paramètres avancés » > « Install Extension… », qui ouvre un sélecteur de fichier). Cliquez **Installer**. Attention, ne le déposez ni dans la conversation, ni dans « Plug-ins », et ne double-cliquez pas dessus dans l'Explorateur : cela ne marche pas (voir [INSTALL.md](INSTALL.md#étape-3--installer-lextension)).
3. **Installer le bookmarklet** : créez un favori « Lex360 token » dans votre navigateur et collez comme adresse le contenu du fichier [`bookmarklet.txt`](bookmarklet.txt) (code complet dans [INSTALL.md](INSTALL.md#étape-4--récupérer-le-token-lexis-360)).
4. **Copier le token** : connectez-vous à [lexis360intelligence.fr](https://www.lexis360intelligence.fr/), puis cliquez sur le favori. Le token (jeton de connexion, valable 24 h) est copié dans le presse-papiers.
5. **Le coller dans l'extension** : Claude Desktop vous demande le token à l'installation. Collez-le et cliquez **Enregistrer**. L'extension apparaît ensuite dans la page **Plug-ins** (c'est aussi là qu'on la désinstalle) ; vérifiez qu'elle est **activée**.

Dans la conversation, vérifiez que Lex360 est coché parmi les outils, puis posez votre question. Si Claude n'utilise pas Lexis 360 de lui-même, demandez-le : « en t'aidant de Lexis 360... ».

## Renouveler le jeton

Le token expire après **24 heures** : chaque jour (ou après une reconnexion à Lexis 360), il faut en copier un nouveau. L'extension indique si le token est absent, mal formé, expiré ou refusé.

1. Connectez-vous à Lexis 360 et cliquez sur le bookmarklet pour copier un nouveau token.
2. Dans **Paramètres > Application de bureau > Extensions**, ouvrez les réglages de Lexis 360 Intelligence (bouton **Configurer** ou équivalent).
3. Collez le nouveau token et cliquez **Enregistrer**. Au besoin, ouvrez une nouvelle conversation.

## Dépannage

**Je ne trouve pas « Extensions » dans les paramètres.**
Les extensions nécessitent Claude Desktop (Windows ou macOS), pas la version web. Dans une organisation Team ou Enterprise, les administrateurs peuvent désactiver les extensions : la rubrique « Extensions » n'apparaît alors pas, il faut les contacter.

**Le fichier `.mcpb` n'est pas installé (il est refusé, joint à la conversation, ou Windows demande avec quelle application l'ouvrir).**
Seule la page **Application de bureau > Extensions** l'accepte. « Plug-ins > Importer un plug-in » le refuse (« Seuls les fichiers .zip, .plugin, .skill et .md sont acceptés »), le déposer dans la conversation ne fait que le joindre au message, et le double-clic dans l'Explorateur Windows ne fonctionne plus.

**L'extension ne démarre pas.**
**Quittez complètement Claude Desktop** (pas seulement fermer la fenêtre : « Quitter » depuis le menu ou la barre des tâches) et relancez-le. Aucune installation de `uv` ou de Python n'est nécessaire. Si le problème persiste, ouvrez une [issue](https://github.com/pgchenu/Lex360/issues) en joignant le message d'erreur.

**Les outils renvoient une erreur de token.**
Le message précise la cause : token absent, mal formé (copie incomplète, texte en trop), expiré (la date d'expiration est indiquée) ou refusé par Lexis 360. Dans la plupart des cas, il suffit de [renouveler le jeton](#renouveler-le-jeton). Vérifiez que vous collez le token en entier, sans autre texte.

**Le bookmarklet ne copie rien ou affiche « Aucun token ».**
Vous n'êtes pas connecté à Lexis 360 dans cet onglet : connectez-vous (portail, SSO ou ENT compris), attendez que la page s'affiche, puis cliquez à nouveau. Si le navigateur refuse la copie automatique, le token s'affiche dans une fenêtre : copiez-le à la main.

**Claude n'utilise pas Lexis 360.**
Vérifiez que l'extension est activée (page **Plug-ins**) et que Lex360 est coché dans les outils de la conversation. Vous pouvez aussi demander explicitement : « utilise Lexis 360 ».

**Ça marchait hier et plus aujourd'hui.**
Le token a probablement expiré (24 h). Sinon, Lexis 360 a pu modifier son service (voir l'[avertissement](#avertissement)) : consultez les [releases](https://github.com/pgchenu/Lex360/releases) pour une mise à jour, ou ouvrez une [issue](https://github.com/pgchenu/Lex360/issues).

**Un résultat semble faux ou incomplet.**
Claude peut se tromper. Relisez toujours la source dans Lexis 360 (voir l'[avertissement](#avertissement)).

## Avertissement

- **Projet non officiel.** Lex360 est un projet indépendant, non affilié à LexisNexis et non approuvé par lui. « Lexis 360 Intelligence » et « LexisNexis » sont des marques de leurs propriétaires.
- **Abonnement requis.** L'extension n'ouvre aucun accès : vous devez disposer de votre propre abonnement Lexis 360 Intelligence valide et utiliser votre propre token.
- **Usage personnel, dans le cadre des CGU.** Vérifiez que l'usage que vous en faites est compatible avec les conditions générales d'utilisation de Lexis 360 et les conditions de votre abonnement. N'utilisez pas Lex360 pour une extraction massive, et ne redistribuez ni ne republiez les contenus (doctrine, jurisprudence annotée...) obtenus : ils restent protégés.
- **API privée, susceptible de casser.** Lex360 repose sur une API non documentée, déduite par rétro-ingénierie. Elle peut changer ou être restreinte à tout moment, sans préavis.
- **Aucune garantie.** Le logiciel est fourni « en l'état », sans garantie d'aucune sorte, sous [licence MIT](LICENSE).
- **Vérifiez le contenu juridique.** Les réponses d'une IA peuvent contenir des erreurs, et le contenu peut être tronqué ou mal converti. Vous restez responsable de la vérification des sources et de vos obligations professionnelles.
- **Secret professionnel et confidentialité.** Vos questions et les documents consultés transitent par Claude (Anthropic). Ne saisissez pas de données couvertes par le secret professionnel ou de données personnelles de clients sans avoir vérifié que cet usage est conforme à vos obligations déontologiques, à vos engagements contractuels et aux conditions d'Anthropic.
- **Votre token est un secret.** Il donne accès à votre compte pendant 24 h : ne le partagez pas.

## Documentation technique

Pour les développeurs : [docs/technique.md](docs/technique.md) (architecture, authentification, liste des 16 outils MCP et de leurs paramètres, client Python, ligne de commande, tests, publication d'une version) et [docs/api-lexis360.md](docs/api-lexis360.md) (notes de rétro-ingénierie sur l'API de Lexis 360).

## Licence

[MIT](LICENSE).
