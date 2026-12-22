<p align="center">
  <img src="logo.svg" alt="Lex360 logo" width="160" />
</p>

# Lex360

[![Tests](https://github.com/pgchenu/Lex360/actions/workflows/tests.yml/badge.svg)](https://github.com/pgchenu/Lex360/actions/workflows/tests.yml)
[![Licence MIT](https://img.shields.io/github/license/pgchenu/Lex360)](LICENSE)
[![Dernière version](https://img.shields.io/github/v/release/pgchenu/Lex360)](https://github.com/pgchenu/Lex360/releases/latest)

> **English summary.** Lex360 is an unofficial extension for Claude Desktop (Windows and macOS) that lets Claude search and read French legal content (JurisClasseur doctrine, case law, annotated codes) from a **Lexis 360 Intelligence** subscription you already hold. You need your own subscription; the content and the documentation are in French. Technically it is an MCP server (the standard Claude uses to talk to external tools) shipped as an `.mcpb` bundle (a one-file package that Claude Desktop installs). It also works in any other MCP client, first of all CLI coding agents such as Claude Code and Mistral Vibe, with the token passed in the `LEX_TOKEN` environment variable: see [docs/agents-cli.md](docs/agents-cli.md). Developers also get a Python client. Lex360 is not affiliated with or endorsed by LexisNexis and relies on a private API that may break at any time.

**Lex360** branche votre abonnement [Lexis 360 Intelligence](https://www.lexis360intelligence.fr/) sur Claude Desktop. Claude peut alors chercher et lire, pendant la conversation, les fascicules JurisClasseur, les revues, la jurisprudence et les codes annotés, puis s’appuyer dessus pour répondre, avec les références des documents consultés. Pour une question de fond, Claude part du **fascicule JurisClasseur** (la carte de la matière, rédigée par des universitaires et des praticiens), puis vérifie les textes en vigueur, la jurisprudence récente et les revues.

Lex360 est une **extension Claude Desktop**, à ne pas confondre avec les « plug-ins », un autre système de Claude.

> **Pas seulement Claude Desktop.** Lex360 est un serveur MCP standard&nbsp;: il fonctionne aussi dans les **agents en ligne de commande** comme **Claude Code** et **Mistral Vibe**, et dans les autres clients MCP (Cursor, VS Code, Codex CLI, Gemini CLI…). Le jeton se transmet alors par la variable d’environnement `LEX_TOKEN`. Voir [Autres clients que Claude Desktop](#autres-clients-que-claude-desktop).

![Claude consulte le JurisClasseur Administratif via Lexis 360](screenshots/screenshot9.png)

Exemples de questions&nbsp;:

- «&nbsp;Quelles sont les causes de résiliation unilatérale des contrats administratifs&#8239;? Appuie-toi sur le JurisClasseur.&nbsp;»
- «&nbsp;Quel était le texte de l’article L.&nbsp;1234-9 du Code du travail au 1er juin 2015&#8239;?&nbsp;»
- «&nbsp;Quels arrêts de la Cour de cassation citent l’article 1240 du Code civil depuis 2024&#8239;?&nbsp;»
- «&nbsp;Que dit la convention collective Syntec (IDCC&nbsp;1486)&#8239;?&nbsp;»
- «&nbsp;Quelles décisions récentes citent l’article 700 du CPC&#8239;?&nbsp;»
- «&nbsp;Quel est le parcours procédural de l’arrêt de cassation n°&nbsp;22-84.760, du tribunal à la Cour de cassation&#8239;?&nbsp;»

**Textes de loi.** Lex360 lit les articles des codes (en vigueur ou, le plus souvent, à une date passée), les lois, ordonnances, décrets, arrêtés, circulaires et conventions collectives, avec l’autre apport propre à Lexis&nbsp;360 après la doctrine&nbsp;: les **annotations LexisNexis** (commentaire, décisions citées, renvois au JurisClasseur). Claude désigne directement le texte voulu, sans recherche préalable. Deux limites à connaître&nbsp;: pour les articles **très cités** (art.&nbsp;700 du CPC…), la liste des décisions citantes est plafonnée à 10&#8239;000 et certaines anciennes versions sont introuvables&nbsp;: l’extension le signale&#8239;; pour les **textes non codifiés** (lois, décrets), seule la version consolidée actuelle est disponible. Dans ces cas, ou pour le **droit européen**, Claude le signale et vous renvoie vers Légifrance (un connecteur Légifrance se combine très bien avec Lex360).

## Prérequis

- Un **abonnement actif à Lexis 360 Intelligence** (accès personnel ou via votre cabinet, votre université, etc.).
- [Claude Desktop](https://claude.ai/download) (Windows ou macOS)&#8239;; ou un autre client MCP, voir [Autres clients que Claude Desktop](#autres-clients-que-claude-desktop).

Avec Claude Desktop, rien d’autre à installer&nbsp;: l’application embarque tout ce qu’il faut pour lancer l’extension.

## Installation

Le guide pas à pas, avec toutes les explications, est dans [INSTALL.md](INSTALL.md). En résumé&nbsp;:

1. **Télécharger** le fichier `lex360-<version>.mcpb` (`<version>` est le numéro de la version)&nbsp;: sur la page de la [dernière version publiée](https://github.com/pgchenu/Lex360/releases/latest), descendez tout en bas jusqu’à la liste «&nbsp;Assets&nbsp;» et cliquez sur le fichier. Il arrive dans votre dossier Téléchargements.
2. **Installer**&nbsp;: dans Claude Desktop, ouvrez **Paramètres → Application de bureau → Extensions**, cliquez sur **«&nbsp;Gérer&nbsp;»**, puis, depuis l’Explorateur de fichiers, **faites glisser le fichier `.mcpb` à la souris sur cette page** (ou&nbsp;: «&nbsp;Paramètres avancés&nbsp;» → «&nbsp;Install Extension…&nbsp;», qui ouvre un sélecteur de fichier). Un avertissement standard s’affiche&#8239;; cliquez sur **Installer**. Si «&nbsp;Gérer&nbsp;» ou «&nbsp;Extensions&nbsp;» n’apparaît pas, redémarrez Claude Desktop. Ne déposez pas le fichier dans la conversation ni dans «&nbsp;Plug-ins&nbsp;», et ne double-cliquez pas dessus&nbsp;: cela ne marche pas (voir [INSTALL.md](INSTALL.md#étape-3-installer-lextension)).
3. **Créer le favori «&nbsp;Lex360 token&nbsp;»**&nbsp;: affichez la barre des favoris de votre navigateur (Ctrl+Maj+B dans Chrome et Edge), ajoutez un favori nommé «&nbsp;Lex360 token&nbsp;» et collez le contenu du fichier [`bookmarklet.txt`](bookmarklet.txt) dans son champ **URL (adresse)**, jamais dans la barre d’adresse du navigateur, qui en retire le début (code complet et détails dans [INSTALL.md](INSTALL.md#étape-4-récupérer-le-jeton-lexis-360)).
4. **Copier le jeton**&nbsp;: le jeton est une longue suite de caractères qui prouve à Lexis&nbsp;360 que vous êtes connecté. Connectez-vous à [lexis360intelligence.fr](https://www.lexis360intelligence.fr/), puis cliquez sur le favori&nbsp;: le jeton, valable environ 24&nbsp;h, est copié dans le presse-papiers.
5. **Le coller dans l’extension**&nbsp;: Claude Desktop vous demande le jeton à l’installation. Collez-le et cliquez sur **Enregistrer**. Si la demande n’est pas apparue, ouvrez les réglages de Lex360 sur la page Extensions (bouton **«&nbsp;Configurer&nbsp;»**) et collez-le là. L’extension apparaît ensuite dans la page **Plug-ins** (c’est aussi là qu’on la désinstalle)&#8239;; vérifiez qu’elle est **activée**.

**Ne collez jamais le jeton dans une conversation, un e-mail ou un fichier&nbsp;: il se colle uniquement dans le réglage de l’extension.**

Dans la conversation, vérifiez que Lex360 est coché parmi les outils, puis posez votre question. Si Claude n’utilise pas Lexis&nbsp;360 de lui-même, demandez-le&nbsp;: «&nbsp;en t’aidant de Lexis&nbsp;360…&nbsp;».

## Renouveler le jeton

Le jeton expire environ 24&nbsp;h après sa création&#8239;; l’extension vous dit quand il est expiré. Il faut alors en copier un nouveau&nbsp;: connectez-vous à Lexis&nbsp;360, cliquez sur le favori «&nbsp;Lex360 token&nbsp;», puis, dans **Paramètres → Application de bureau → Extensions**, ouvrez les réglages de Lex360 (**«&nbsp;Configurer&nbsp;»**), collez le nouveau jeton et enregistrez. Les étapes détaillées sont dans [INSTALL.md](INSTALL.md#renouveler-le-jeton).

## Autres clients que Claude Desktop

Lex360 fonctionne dans tout client MCP, et d’abord dans les agents en ligne de commande comme [Claude Code](https://code.claude.com/docs) et [Mistral Vibe](https://docs.mistral.ai/vibe/). Pas de fichier `.mcpb` ni de clone dans ce cas&nbsp;: le client lance Lex360 directement depuis GitHub avec `uvx` (seul [`uv`](https://docs.astral.sh/uv/getting-started/installation/) est à installer), et vous transmettez le jeton au client par la **variable d’environnement `LEX_TOKEN`**. Le jeton se récupère avec le même favori «&nbsp;Lex360 token&nbsp;» (étape 3 ci-dessus).

**Le plus simple&nbsp;: demandez à votre agent de l’installer.** Copiez-lui cette demande&nbsp;:

> Installe le serveur MCP Lex360 depuis https://github.com/pgchenu/Lex360 en suivant la section « Instructions pour les agents » de docs/agents-cli.md.

L’agent configure Lex360, puis vous dit comment fournir le jeton. **Ne collez jamais le jeton dans la conversation avec l’agent**&nbsp;: elle est transmise au fournisseur du modèle. C’est vous qui le placez dans `LEX_TOKEN`, dans votre terminal.

**À la main**, par exemple dans Claude Code sur macOS (autres systèmes et Mistral Vibe dans le guide)&nbsp;:

```bash
claude mcp add -e 'LEX_TOKEN=${LEX_TOKEN}' --scope user --transport stdio lex360 \
  -- uvx --from git+https://github.com/pgchenu/Lex360 lex360-mcp
export LEX_TOKEN="$(pbpaste)"   # après avoir cliqué sur le favori « Lex360 token »
claude
```

Le premier lancement télécharge et prépare Lex360 (4 à 5&nbsp;secondes)&#8239;; les suivants réutilisent le cache (environ 1&nbsp;seconde, avec une vérification rapide auprès de GitHub, qui doit donc être joignable). Les nouvelles versions sont prises automatiquement au lancement suivant&nbsp;: aucune mise à jour à faire. Les bibliothèques dont Lex360 dépend ne changent, elles, qu’avec Lex360&nbsp;: leurs versions exactes sont fixées dans le projet (voir [Versions des dépendances](#versions-des-dépendances)).

Le guide complet est dans [docs/agents-cli.md](docs/agents-cli.md)&nbsp;: Claude Code, Mistral Vibe (qui demande le jeton dans sa configuration), autres clients (Cursor, VS Code, Codex CLI, Gemini CLI…), mises à jour, renouvellement quotidien du jeton, vérification et précautions pour ne jamais commiter le jeton.

## Versions des dépendances

Lex360 fixe la version exacte de chaque bibliothèque Python qu’il utilise, dépendances indirectes comprises, et en particulier de `curl_cffi` (la connexion à Lexis&nbsp;360 dépend de sa version). Extension Claude Desktop, `uvx`, `uv tool install` ou `pip`&nbsp;: toutes ces installations reçoivent les mêmes versions, celles que les tests du projet utilisent, et une nouvelle publication d’une bibliothèque n’y change rien tant que Lex360 ne l’a pas adoptée. Cela vaut pour les versions de Lex360 publiées après la 0.5.1 et, avec `uvx` sans version figée, pour le code actuel du dépôt. L’extension vérifie en plus l’empreinte des fichiers téléchargés (fichier de verrouillage `uv.lock`). La version de Python, elle, dépend de votre machine (3.12 ou plus récente).

## Dépannage

Les cas courants&nbsp;: «&nbsp;Extensions&nbsp;» introuvable, fichier `.mcpb` refusé, extension qui ne démarre pas, erreur de jeton, favori qui ne copie rien, Claude qui n’utilise pas Lexis&nbsp;360, «&nbsp;ça marchait hier&nbsp;». Premier réflexe&nbsp;: quitter complètement Claude Desktop (menu «&nbsp;Quitter&nbsp;», pas seulement la fenêtre) et le relancer&#8239;; si le problème est un jeton, [renouvelez-le](#renouveler-le-jeton). Ensuite, demandez à Claude «&nbsp;lance le diagnostic Lex360&nbsp;»&nbsp;: il vérifie le jeton, la connexion à Lexis&nbsp;360 et les certificats, et dit quoi faire. La liste complète est dans le [dépannage d’INSTALL.md](INSTALL.md#dépannage). Si le problème persiste, demandez à Claude de «&nbsp;signaler le problème&nbsp;»&nbsp;: il prépare une [issue](https://github.com/pgchenu/Lex360/issues) GitHub pré-remplie, que vous relisez puis soumettez.

## Avertissement

- **Projet non officiel.** Lex360 est un projet indépendant, non affilié à LexisNexis et non approuvé par lui. «&nbsp;Lexis 360 Intelligence&nbsp;» et «&nbsp;LexisNexis&nbsp;» sont des marques de leurs propriétaires.
- **Abonnement requis.** L’extension n’ouvre aucun accès&nbsp;: vous devez disposer de votre propre abonnement Lexis 360 Intelligence valide et utiliser votre propre jeton.
- **Usage personnel, dans le cadre des CGU.** Vérifiez que l’usage que vous en faites est compatible avec les conditions générales d’utilisation de Lexis&nbsp;360 et les conditions de votre abonnement. N’utilisez pas Lex360 pour une extraction massive, et ne redistribuez ni ne republiez les contenus (doctrine, jurisprudence annotée…) obtenus&nbsp;: ils restent protégés.
- **API privée, susceptible de casser.** Lex360 repose sur une API non documentée, déduite par rétro-ingénierie. Elle peut changer ou être restreinte à tout moment, sans préavis.
- **Aucune garantie.** Le logiciel est fourni «&nbsp;en l’état&nbsp;», sans garantie d’aucune sorte, sous [licence MIT](LICENSE).
- **Vérifiez le contenu juridique.** Les réponses d’une IA peuvent contenir des erreurs, et le contenu peut être tronqué ou mal converti. Vous restez responsable de la vérification des sources et de vos obligations professionnelles.
- **Secret professionnel et confidentialité.** Lex360 n’envoie vos données qu’à Lexis&nbsp;360&#8239;; le jeton est conservé par Claude Desktop (ou, avec un autre client, là où vous l’avez placé&nbsp;: variable d’environnement ou configuration personnelle). Une fois par jour au plus, Lex360 demande aussi à GitHub s’il existe une nouvelle version&nbsp;: GitHub ne voit que votre adresse IP et la version installée, et le réglage «&nbsp;Désactiver la vérification des mises à jour&nbsp;» supprime cet appel. Vos questions et les extraits lus passent par Claude (Anthropic). Ne saisissez pas de données couvertes par le secret professionnel ou de données personnelles de clients sans avoir vérifié que cet usage est conforme à vos obligations déontologiques, à vos engagements contractuels et aux conditions d’Anthropic.
- **Votre jeton est un secret.** Il donne accès à votre compte pendant environ 24&nbsp;h&nbsp;: ne le partagez pas et ne le collez jamais dans une conversation, un e-mail ou un fichier (seule exception&nbsp;: la configuration personnelle d’un client en ligne de commande, jamais commitée, voir [docs/agents-cli.md](docs/agents-cli.md#protéger-le-jeton)).

## Documentation technique

Pour utiliser Lex360 dans Claude Code, Mistral Vibe ou un autre client MCP&nbsp;: [docs/agents-cli.md](docs/agents-cli.md). Pour les développeurs&nbsp;: [docs/technique.md](docs/technique.md) (architecture, authentification, liste des 19 outils MCP et de leurs paramètres, client Python, commandes `login` et `diagnostic`, tests hors réseau, d’intégration et corpus local de conversion, intégration continue Linux/macOS/Windows, publication d’une version), [docs/legislation.md](docs/legislation.md) (outils de législation) et [docs/api-lexis360.md](docs/api-lexis360.md) (notes de rétro-ingénierie sur l’API de Lexis&nbsp;360).

## Licence

[MIT](LICENSE).
