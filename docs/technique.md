# Guide technique lex360

Documentation destinée aux développeurs. Pour l’installation « grand public » dans Claude Desktop, voir le [README](../README.md) et [INSTALL.md](../INSTALL.md)&#8239;; dans Claude Code, Mistral Vibe ou un autre client MCP, voir [agents-cli.md](agents-cli.md). Pour la référence des endpoints de l’API Lexis 360, voir [api-lexis360.md](api-lexis360.md). Pour les outils de législation « tels que construits », voir [legislation.md](legislation.md).

> Projet non officiel, non affilié à LexisNexis. L’API utilisée est privée et peut changer sans préavis (voir l’[avertissement](../README.md#avertissement)).

## Sommaire

1. [Architecture](#architecture)
2. [Authentification](#authentification)
3. [Outils MCP](#outils-mcp-19)
4. [Utilisation avec Claude Code et autres clients MCP](#utilisation-avec-claude-code-et-autres-clients-mcp)
5. [Client Python](#client-python)
6. [Ligne de commande](#ligne-de-commande)
7. [Développement et tests](#développement-et-tests)
8. [Débogage des erreurs](#débogage-des-erreurs)
9. [Fiabilité réseau](#fiabilité-réseau)
10. [Journal des requêtes](#journal-des-requêtes)
11. [Cache disque](#cache-disque)
12. [Diagnostic et signalement](#diagnostic-et-signalement)
13. [Politique de dépendances](#politique-de-dépendances)
14. [Publier une version](#publier-une-version)
15. [Contribuer](#contribuer)

## Architecture

Package Python `lex360` (Python >= 3.12, dépendances : `curl_cffi`, `pydantic`, `click`, `beautifulsoup4`, `mcp`, `anyio`, `certifi`).

| Module | Rôle |
|--------|------|
| `lex360/client.py` | `Lex360Client` : façade orchestrant transport, authentification et modules API |
| `lex360/auth.py` | `TokenManager`, décodage et expiration du JWT |
| `lex360/transport/` | Accès HTTP à Lexis, voir [Paquets](#paquets) |
| `lex360/search.py` | Recherche full-text, recherche par numéro de décision, facettes, alias `typeDoc` (`resolve_typedoc`) |
| `lex360/legis/` | Législation et réglementation : résolution d’un texte à partir de champs structurés, versions datées d’un article, annotations LexisNexis, jurisprudence et doctrine citantes, voir [Paquets](#paquets) |
| `lex360/data/codes.json` | Instantané livré des 77 codes (libellé Lexis, identifiant `NC_…`, identifiant d’arbre `SLD-LEGITEXT…`) ; surchargé par `~/.lex360/codes.json` s’il existe |
| `lex360/data/guide.md` | Texte du guide d’orientation (outil `guide` et prompt `guide_lexis360`) |
| `lex360/doc_ids.py` | Seule source sur les identifiants de documents : forme acceptée, familles par préfixe (durée de cache, rendu), masquage dans les tickets |
| `lex360/documents.py` | Métadonnées et contenu des documents |
| `lex360/navigation.py` | Liens croisés, frise chronologique, table des matières générée |
| `lex360/text/` | Du flux brut de Lexis au Markdown ou au texte, voir [Paquets](#paquets) |
| `lex360/pagination.py` | Découpage en pages des réponses longues |
| `lex360/settings.py` | Dossier `~/.lex360` (`USER_DIR`) et lecture des variables `LEX360_*` |
| `lex360/models.py` | Modèles Pydantic |
| `lex360/exceptions.py` | Hiérarchie d’exceptions et utilitaires de diagnostic (voir ci-dessous) |
| `lex360/cli.py` | Commandes `lex360 login` et `lex360 diagnostic` (Click) |
| `lex360/mcp_server.py` | Point d’entrée du serveur MCP `lex360-mcp` (stdio), déclaré dans `manifest.json` |
| `lex360/server/` | Outils MCP, mise en forme de leurs réponses et de leurs erreurs, voir [Paquets](#paquets) |
| `lex360/update_check.py` | Avis de nouvelle version publiée sur GitHub, ajouté en fin de réponse des outils (voir [Avis de mise à jour](#avis-de-mise-à-jour)) |
| `lex360/request_log.py` | Journal local borné et sans donnée personnelle des requêtes Lexis 360 (voir [Journal des requêtes](#journal-des-requêtes)) |
| `lex360/disk_cache.py` | Cache disque SQLite des réponses brutes de Lexis, durée de fraîcheur par type de contenu, copie périmée servie pendant une panne (voir [Cache disque](#cache-disque)) |
| `lex360/typography.py` | Apostrophes, guillemets, tirets et espaces d’une saisie ramenés à une forme unique (`clean`), avant toute comparaison |
| `lex360/notices.py` | Avis « ⚠ Anomalie : … » en tête d’une réponse inhabituelle ou incomplète (voir [Avis d’anomalie](#avis-danomalie)) |
| `lex360/wording.py` | Nombres accordés (« 1 résultat », « 2 résultats ») et mention de ce qu’une limite laisse de côté (voir [Réponses abrégées](#réponses-abrégées)) |
| `lex360/diagnostic/` | Rapport de diagnostic commun à l’outil MCP `diagnostic` et à `lex360 diagnostic` : version, certificats, jeton, test de connexion, journal, cache, réglages, interprétation (voir [Diagnostic et signalement](#diagnostic-et-signalement)) |
| `lex360/issue_report.py` | Outil `signaler_probleme` : lien GitHub « nouvelle issue » pré-rempli avec le diagnostic |
| `lex360/private_files.py` | Fichiers privés sous `~/.lex360` : dossier 0700, fichiers 0600 écrits atomiquement (fichier temporaire propre au processus et au thread, puis `os.replace`), droits trop ouverts resserrés à la lecture (`restrict`) ; sans effet sous Windows (ACL du profil) |
| `scripts/bump_version.py` | Met à jour la version dans `pyproject.toml`, `manifest.json` et l’exemple « figer une version » d’agents-cli.md (voir [Publier une version](#publier-une-version)) |
| `scripts/corpus.py` | Constitue le corpus local de conversion, hors dépôt (voir [Corpus local de conversion](#corpus-local-de-conversion)) |
| `scripts/refresh_codes.py` | Régénère la table des codes (voir [Rafraîchir la table des codes](#rafraîchir-la-table-des-codes)) |

### Paquets

`lex360/server/` — un module d’outils ne fait qu’appeler le client ou `legis`, puis un module `format_*` :

| Module | Rôle |
|--------|------|
| `app.py` | Instance FastMCP (`StrictFastMCP`, qui refuse un paramètre inconnu) et instructions du serveur |
| `stdio.py` | Transport stdio qui survit à une annulation croisant une réponse, provisoire (voir [Appels d’outils concurrents](#appels-doutils-concurrents)) |
| `tooling.py` | Décorateur `tool` : exécution dans un thread, limiteur, durée totale, erreurs, avis de mise à jour, notes de copie périmée et de délai atteint |
| `session.py` | Client Lexis unique du processus |
| `errors.py` | Exception → message français, indice OpenLégi, invitation à lancer le diagnostic |
| `arguments.py` | Valeur refusée par le schéma d’un outil → message français |
| `guide.py` | Guide d’orientation selon le contexte juridique |
| `search.py` | Recherche de doctrine filtrée par collection |
| `format_search.py`, `format_document.py`, `format_fascicule.py` | Mise en forme des résultats, des documents et des fascicules |
| `tools/` | Déclaration des 19 outils : `guide`, `legislation`, `search`, `documents`, `support` ; l’ordre des imports de `tools/__init__.py` est celui de la liste envoyée au client |

`lex360/legis/` — `__init__.py` expose ce qu’appelle le serveur :

| Module | Rôle |
|--------|------|
| `resolution.py` | Champs structurés → cible (article, texte, code, section), avec une réserve éventuelle (`doubt`), ou candidats |
| `titles.py` | Nature, numéro et date propres à un texte, lus dans son titre ; concordance avec la référence |
| `reference.py`, `normalize.py`, `ids.py` | Lecture d’une citation collée, normalisation des numéros et libellés, identifiants Lexis et Légifrance |
| `codes.py` | Table des 77 codes et abréviations (`ABBR`) |
| `search.py`, `fetch.py` | Recherche brute et HTML d’un document (cache mémoire) |
| `reading.py`, `article.py`, `annotations.py`, `html_text.py` | Lecture d’un texte ou d’un article et de ses annotations |
| `versions.py`, `links_graph.py` | Versions datées d’un article ; garde-fous autour de `/links` |
| `uncodified.py`, `outline.py`, `tree.py` | Textes non codifiés, plans, arbre d’un code (cache mémoire, et 7 jours dans `~/.lex360/cache` : 20 fichiers au plus, en 0600 ; rien avec `LEX360_NO_CACHE`) |
| `citing.py`, `cards.py` | Jurisprudence et doctrine citantes, présentation des résultats |
| `courts.py` | Libellés de juridiction de Lexis et abréviations ; un nom inconnu est refusé avec les plus proches |

`lex360/transport/` :

| Module | Rôle |
|--------|------|
| `base.py` | Protocole `Transport` (`start`, `close`, `update_token`, `get`, `post`, `get_text`) et `build_url`, qui refuse tout chemin contenant autre chose que lettres, chiffres, `/`, `_` et `-` |
| `curl.py` | `CurlCffiTransport` : session `curl_cffi`, empreinte TLS de Chrome épinglée (`IMPERSONATE = "chrome152"`) |
| `policies.py` | Délais, tentatives et budget par classe d’appel |
| `deadline.py` | [Durée totale d’un appel](#durée-totale-dun-appel) d’outil, partagée par toutes ses requêtes |
| `attempts.py`, `curl_errors.py` | Boucle de tentatives sur connexion neuve, nature d’un échec curl |
| `responses.py` | Statuts HTTP → exceptions |
| `caching.py` | Lecture et écriture du cache disque, copie périmée en cas de panne |
| `validation.py` | Contenu d’une réponse 200 : forme attendue de chaque point d’accès, message d’erreur ou document incomplet (`is_expected`) |
| `certificates.py` | Choix du bundle de certificats racines (`ca_bundle`) |

`lex360/text/` : `sse.py` (flux → HTML), `dom.py` (aides communes), `plain.py` (texte brut), `markdown.py`, `toc.py` (table des matières et sections), `fascicule.py` (paragraphes `§ n`, titre, dates).

`lex360/diagnostic/` : `facts.py` (données collectées), `connection_test.py` (test de connexion), `findings.py` (`interpret`), `report.py` (`render`), `labels.py`, `actions.py` (`collect`, `run`, `maintenance`).

### Exceptions

Définies dans `lex360/exceptions.py`, toutes dérivées de `Lex360Error` :

- `AuthError` : `MissingTokenError` (aucun jeton), `MalformedTokenError` (pas un JWT), `ExpiredTokenError` (`exp` dépassé), `TokenRejectedError` (401/403 avec un corps JSON ou vide alors que le jeton n’est pas expiré) ;
- `UserInputError` (aussi une `ValueError`) : paramètre d’outil invalide (identifiant, date, numéros de paragraphes), refusé avant toute requête ;
- `TransportError` : `NetworkError` (réseau, DNS, TLS, délai), dont `LexisHangError` (toutes les tentatives expirées : requête ignorée ou figée par Lexis, ou connexion impossible), `CallTimeoutError` (durée totale de l’appel d’outil épuisée) et `CertificateError` (certificat de Lexis non vérifiable) ; `FingerprintBlockedError` (403 HTML : empreinte TLS non reconnue) ;
- `NotFoundError` (404) ;
- `APIError` : `RateLimitError` (429), `ServerError` (5xx), dont `GraphTimeoutError` (500 « Gateway Timeout » de l’api-graph des liens), `IncompleteResponseError` (statut 200, mais message d’erreur ou document incomplet).

Points clés :

- Lexis 360 protège son API par un **filtrage d’empreinte TLS (JA3/JA4)** au niveau d’un proxy Envoy : `curl` ou `requests` reçoivent un **403 avec un corps HTML** (`FingerprintBlockedError`), même avec un jeton valide. Un 401 ou un 403 avec un corps JSON ou vide signifie en revanche que le jeton a été refusé (`TokenRejectedError`). `lex360` utilise `curl_cffi` avec l’empreinte `chrome152`. Détails dans [api-lexis360.md](api-lexis360.md#6-protection-anti-bot--tls-fingerprinting).
- Il n’y a pas de cookie d’authentification : le JWT seul, en `Authorization: Bearer`, suffit.
- Conventions de sortie du client : liens, navigation et métadonnées sont des objets Pydantic sérialisables en JSON ; le contenu d’un document est une `str` (Markdown pour les documents structurés, texte brut pour la jurisprudence).
- Le serveur MCP maintient un client unique (singleton paresseux, créé sous verrou) et relit le jeton à chaque appel d’outil.

### Avis d’anomalie

Une réponse inhabituelle ou incomplète le dit, au lieu d’avoir l’air normale : une ligne `⚠ Anomalie : …` par avis, **en tête** de la réponse, suivie d’une ligne vide (`lex360/notices.py`, seul endroit qui connaît ce format). Les instructions du serveur demandent à l’agent d’en informer l’utilisateur ; un avis sur une réponse normale serait donc du bruit. N’en portent pas : une recherche sans résultat, un article sans NOTA, une liste de candidats, un message `❌`.

| Cas | Émis par |
|-----|----------|
| Texte, métadonnées, plan ou table des matières vides ; document long sans aucun titre | `client.py`, `server/tools/documents.py`, `format_document.py`, `legis/reading.py`, `legis/outline.py` |
| Sections, paragraphes `§ n` ou parties d’annotation demandés mais absents, vides, ou au-delà du plafond | `text/toc.py`, `text/fascicule.py`, `legis/annotations.py` |
| NOTA présente dans la page mais non rendue ; annotations illisibles | `legis/article.py` |
| Référence incertaine, champ ignoré parce qu’un autre l’emporte | `legis/resolution.py` (`Resolution.doubt`) |
| Version à une date introuvable ou incertaine, abrogée ou remplacée à cette date ; historique incomplet ; `date` ou `article` sans effet | `legis/reading.py` |
| Décisions citant l’article d’une loi, cherché de façon approchée ou non pris en compte | `legis/citing.py` |
| Résultats annoncés par Lexis mais non renvoyés, en tout ou partie ; type absent des premiers résultats (tri à la réception) | `format_search.py`, `legis/citing.py` |
| Recherche d’un texte interrompue après une première étape qui a donné des candidats | `legis/resolution.py` (`Resolution.doubt`) |
| Copie en cache servie pendant une panne | `disk_cache.stale_note` |
| Durée totale de l’appel atteinte, réponse peut-être incomplète | `transport/deadline.py` (`CallLimit.notice`) |

Dans les outils de lecture paginés (`lire_texte_legal`, `lire_doctrine`, `lire_decision`, `lire_texte`), l’avis est répété sur chaque page. Tests : `tests/test_27_mcp_notices.py`, qui vérifie aussi que les réponses normales et les documents du corpus local n’en portent pas.

### Réponses abrégées

Aucune réponse n’est coupée en silence. Tout ce que Lex360 limite dit ce qui manque et comment l’obtenir (`lex360/wording.py`, `lex360/pagination.py`) ; ce que Lexis n’a pas renvoyé vaut un avis d’anomalie. Tests : `tests/test_30_mcp_truncation.py`.

| Limite | Ce que dit la réponse |
|--------|-----------------------|
| Textes, plans (`plan_texte`, `lire_texte_legal` sans `article`), liens (`liens_document`) | pages d’environ 8 000 caractères : `[page 1/3 — suite : même appel avec page=2]` |
| `taille` (25 décisions, 20 documents de doctrine), `profondeur` (4) | « `taille` : 25 au lieu de 100 (de 1 à 25). » |
| `limite` de `rechercher` et `rechercher_decision` (50 au plus : au-delà, l’appel est refusé) | « … 130 autres résultats : `limite` plus grand (50 au plus) ou requête plus précise. » |
| Tri à la réception (type, collection) | nombre retenu, nombre affiché, nombre examiné et total de Lexis |
| Plafond de Lexis, 10 000 résultats | « ≥ 10 000 résultats (plafond Lexis) » |
| Candidats d’une référence ambiguë (5), libellés de codes proches (5), collections (6 ou 8) | « … et 4 autres » |
| Documents de même titre dans une page de décisions citantes | leur nombre et leurs identifiants |
| Paragraphes d’un fascicule (40 par appel) | avis d’anomalie, avec le paramètre à passer pour la suite |
| Valeur refusée, corps d’une réponse en erreur, titre très long, auteurs (3) | « … » ou « et al. » à l’endroit de la coupure |
| Ticket de `signaler_probleme`, limité par la longueur du lien | « texte raccourci pour tenir dans le lien », « rapport de diagnostic raccourci » ou « à coller » |

### Appels d’outils concurrents

Le corps des outils est synchrone (`curl_cffi` bloquant, jusqu’à ~25&nbsp;s pour un document récalcitrant et [45&nbsp;s par appel](#durée-totale-dun-appel)). FastMCP (`mcp` 1.x) appelle une fonction synchrone **directement dans la boucle d’événements** (`func_metadata.call_fn_with_arg_validation`)&#8239;: un seul appel lent figeait tout le serveur, les appels parallèles d’un agent étaient sérialisés, et ni les pings ni les annulations n’étaient traités.

Le décorateur `tool` (`lex360/server/tooling.py`) enregistre donc une coroutine qui exécute le corps dans un thread de travail (`anyio.to_thread.run_sync`). Nom, description et schéma des paramètres sont ceux de la fonction synchrone (`functools.wraps`)&#8239;; le nom du module reste la fonction synchrone (tests, appel direct).

- **Limiteur&nbsp;: 4 appels réseau simultanés** (`MAX_CONCURRENT_CALLS`, `anyio.CapacityLimiter`), les suivants attendent sans bloquer le serveur. Un agent lance rarement plus de 3 à 5 appels parallèles, et chacun enchaîne déjà plusieurs requêtes et jusqu’à 4 tentatives&#8239;; au-delà, on multiplierait les connexions simultanées sur un même jeton nominatif (429, soupçon d’automatisation) sans gain, le temps étant dominé par la latence de Lexis. `guide`, `lister_codes`, `diagnostic`, `effacer_donnees_locales` et `signaler_probleme` ne passent pas par ce limiteur (le test de connexion de `diagnostic`, une requête plafonnée à 6 s, doit répondre même quand 4 appels sont bloqués chez Lexis).
- **Annulation** (`notifications/cancelled`)&nbsp;: une requête curl ne s’interrompt pas&#8239;; le thread va au bout et garde sa place dans le limiteur, puis un point d’annulation (`anyio.lowlevel.checkpoint_if_cancelled`) écarte le résultat. Sans lui, le SDK MCP tentait une seconde réponse («&nbsp;Request already responded to&nbsp;») et le serveur s’arrêtait ; il vaut aussi quand un outil local lève une exception après l’annulation. À la fermeture du serveur, un appel en cours est de même attendu.
- **Annulation qui croise la réponse** : avec `mcp` 1.30.0, une annulation reçue entre la fin d’un appel et l’écriture de sa réponse arrête le serveur ([python-sdk #4059](https://github.com/modelcontextprotocol/python-sdk/pull/4059)). Lex360 y était exposé : client qui lit lentement, plusieurs longues réponses annulées ensemble, ou client qui annule à son propre délai juste quand la réponse arrive (reproduit le 2026-12-22 sur le vrai processus stdio). `lex360/server/stdio.py` met donc les réponses dans une file sans jamais rendre la main : la requête est close aussitôt, et l’annulation tardive est ignorée. Seules des interfaces publiques d’`anyio` et de `mcp` servent, sauf l’attribut `_mcp_server` de FastMCP. **À supprimer avec `mcp` 1.30.1**, qui corrige le défaut (publié sur GitHub le 2026-12-21, absent de PyPI le 2026-12-22) : `tests/test_28_mcp_cancellation.py` contient un test `xfail(strict=True)` du SDK seul, qui échouera à la montée de version pour le rappeler.
- **État partagé**&nbsp;: `curl_cffi.Session` utilise un handle curl par thread (`use_thread_local_curl=True` par défaut)&#8239;; une session remplacée après un échec réseau n’est pas fermée (un autre thread peut encore l’utiliser) et un seul thread la remplace. La relecture du jeton (`TokenManager`, verrou réentrant), la création du client, le cache HTML de `legis` (13 documents, LRU, lecture/insertion/éviction sous verrou) et l’arbre des codes en mémoire (8 au plus, LRU sous verrou) et l’avis de mise à jour («&nbsp;une seule fois&nbsp;» sous verrou) sont protégés&#8239;; l’arbre d’un code et le jeton s’écrivent sur disque en 0600 par fichier temporaire puis `os.replace` (`lex360/private_files.py`) ; le [cache disque](#cache-disque) partage une connexion SQLite sous verrou. L’ensemble `_links_permanent` (articles cités plus d’un million de fois, d’après le décompte de Lexis) n’a besoin que des opérations atomiques du GIL ; plafonné à 1 000 articles, il repart de zéro au-delà. Tous les caches en mémoire sont bornés : HTML 13, arbres 8, bundles de certificats analysés 8 (`lru_cache`), mémos 1 000.

Mesure (2026-12-15, jeton réel, 4 `lire_decision` par `FastMCP.call_tool`)&nbsp;: 0,54&nbsp;s en séquence, 0,14&nbsp;s en parallèle (×&nbsp;3,8)&#8239;; la boucle reste réactive (retard max 3&nbsp;ms sur des ticks de 10&nbsp;ms). Tests hors réseau&nbsp;: `tests/test_26_mcp_concurrency.py`.

## Authentification

Le jeton est le JWT `access_token` du `localStorage` d’une session Lexis 360 connectée. Il est valide **24 heures**. Les guillemets éventuels en début et fin de valeur (renvoyés par `localStorage.getItem`) et les espaces sont retirés automatiquement.

Sources, par ordre de priorité (`TokenManager.load`) :

1. variable d’environnement `LEX_TOKEN` (c’est ce que l’extension Claude Desktop renseigne à partir du champ de configuration) ;
2. fichier `~/.lex360/token.json` (créé par `lex360 login`), de la forme `{"access_token": "...", "expires_at": 1234567890}`, en 0600 dans un dossier 0700 (un ancien fichier plus ouvert est ramené à 0600 à la lecture) ;
3. jeton passé explicitement (`TokenManager.set_token`).

Le JWT est décodé sans vérification de signature pour lire `exp`. Un outil accepte le jeton jusqu’à `exp` : dans les 5 dernières minutes (`EXPIRY_BUFFER_SECONDS`), il l’utilise encore et écrit seulement un avertissement dans le journal du serveur. `lex360 login` et la suite de tests, eux, le considèrent déjà comme expiré pendant ces 5 minutes (`is_token_expired`). Le serveur MCP explique la cause d’un échec d’authentification (jeton absent, mal formé, expiré ou refusé).

Pour récupérer le jeton sans ouvrir la console, un **bookmarklet** est fourni dans [`bookmarklet.txt`](../bookmarklet.txt) : il lit `localStorage.getItem('access_token')` sur lexis360intelligence.fr, retire les guillemets et copie le résultat dans le presse-papiers. Les étapes destinées aux utilisateurs (récupérer et renouveler le jeton chaque jour) sont décrites une seule fois, dans [INSTALL.md](../INSTALL.md#renouveler-le-jeton). Équivalent manuel dans la console du navigateur :

```js
localStorage.getItem('access_token')
```

Le mécanisme complet (OIDC, WAM par IP, `refresh_token`…) est décrit dans [api-lexis360.md](api-lexis360.md#mécanisme-dauthentification).

### Réglages de l’extension (Claude Desktop)

`manifest.json` déclare quatre réglages (`user_config`), transmis au serveur par des variables d’environnement (`server.mcp_config.env`) :

| Réglage | Type, défaut | Variable |
|---|---|---|
| Jeton Lexis 360 | texte masqué, obligatoire | `LEX_TOKEN` |
| Désactiver le cache local | case à cocher, non | `LEX360_NO_CACHE` |
| Désactiver le journal des requêtes | case à cocher, non | `LEX360_NO_REQUEST_LOG` |
| Désactiver la vérification des mises à jour | case à cocher, non | `LEX360_NO_UPDATE_CHECK` |

Claude Desktop remplace un booléen par la chaîne `true` ou `false` et applique la valeur par défaut aux réglages jamais modifiés (y compris après la mise à jour d’une ancienne installation) : les variables `LEX360_NO_*` valent donc toujours `false` par défaut. `settings.env_flag` traite `false` (comme `0`, `no`, `off` et la chaîne vide) comme « non défini », et le diagnostic n’affiche un `LEX360_NO_*` dans ses réglages que s’il est actif. Vérifié par `tests/test_20_mcp_contract.py` (correspondance manifeste ↔ variables ↔ `disabled()`).

### Variables d’environnement

| Variable | Défaut | Effet |
|---|---|---|
| `LEX_TOKEN` | aucun | Jeton Lexis 360, prioritaire sur `~/.lex360/token.json` |
| `LEX360_NO_CACHE` | non | Ni [cache disque](#cache-disque), ni arbres de codes sur disque |
| `LEX360_CACHE_MAX_MB` | 100 (1 à 10 000) | Taille maximale du cache disque, en Mo |
| `LEX360_NO_REQUEST_LOG` | non | Pas de [journal des requêtes](#journal-des-requêtes) |
| `LEX360_NO_UPDATE_CHECK` | non | Ni appel à GitHub, ni [avis de mise à jour](#avis-de-mise-à-jour) |
| `LEX360_CALL_TIMEOUT` | 45 (10 à 3 600) | [Durée totale d’un appel](#durée-totale-dun-appel) d’outil, en secondes |
| `LEX360_TIMEOUT_SCALE` | 1 (0,01 à 20) | Multiplie tous les délais, dont la durée totale par défaut (voir [Fiabilité réseau](#fiabilité-réseau)) |
| `LEX360_MAX_ATTEMPTS` | selon l’appel (1 à 6) | Abaisse le nombre maximal de tentatives par appel |
| `LEX360_DEBUG` | non | Pile d’appels et tentatives sur stderr (voir [Débogage des erreurs](#débogage-des-erreurs)) |
| `SSL_CERT_FILE`, `CURL_CA_BUNDLE`, `REQUESTS_CA_BUNDLE` | `certifi` | Fichier de certificats racines, par exemple derrière un proxy d’entreprise |
| `LEX360_CORPUS_DIR` | `~/.lex360/corpus` | Tests seulement : dossier du [corpus de conversion](#corpus-local-de-conversion) |

Les variables `LEX360_NO_*` sont actives avec toute valeur autre que `0`, `false`, `no`, `off` ou vide ; `LEX360_DEBUG` demande `1`, `true`, `yes` ou `on`. Seules les quatre du tableau précédent se règlent dans Claude Desktop.

## Outils MCP (19)

Le serveur (`lex360-mcp`, transport stdio) expose 19 outils (déclarés dans `lex360/server/tools/` et `manifest.json`, dont la liste est vérifiée par `tests/test_20_mcp_contract.py`) et un prompt `guide_lexis360` qui injecte un guide d’orientation en français : pourquoi mobiliser Lexis 360, conventions de `doc_id`, workflows recommandés, économie de jetons.

Les outils de législation (`lex360/legis/`) sont conçus pour un agent : le texte se désigne par des **champs structurés** (aucune recherche préalable, aucune analyse de citation obligatoire) et la résolution a lieu dans l’outil. Voir [legislation.md](legislation.md) pour le détail de ce qui a été construit et des limites.

Chaque outil porte un titre lisible et des annotations MCP (décorateur `tool`, vérifiées par `tests/test_20_mcp_contract.py`), qu’un client peut utiliser pour ne pas demander de confirmation : `readOnlyHint` partout sauf `effacer_donnees_locales`, qui vide le cache ou efface le journal (`destructiveHint`, `idempotentHint`) ; `openWorldHint` partout sauf `guide`, `lister_codes`, `effacer_donnees_locales` et `signaler_probleme`, qui ne contactent aucun service.

### Contrôle des paramètres

Un paramètre refusé ne déclenche aucune requête vers Lexis.

- **Identifiants** (`doc_id`, `id`, `noeud`) : l’identifiant devient un morceau de l’URL appelée avec le jeton de l’utilisateur. Sans contrôle, `../../user/whoami` atteignait un autre point d’accès de Lexis. `legis.require_id` n’accepte que la forme d’un identifiant Lexis (`EN_…`, `LG_…`, `SLD-…` : lettres, chiffres, `_` et `-`) ou Légifrance (`LEGIARTI…`), décrite dans `lex360/doc_ids.py` ; les espaces et guillemets d’un copier-coller sont retirés. Le contrôle porte sur la forme et non sur une liste de préfixes, car Lexis en emploie que Lex360 ne connaît pas. En second rempart, `build_url` refuse tout chemin qui contiendrait autre chose. Un nouvel outil qui reçoit un identifiant doit appeler `require_id` ; `tests/test_25_mcp_errors.py` échoue si un paramètre d’identifiant n’y est pas couvert.
- **Paramètre inconnu** : le SDK MCP l’ignore en silence. Avec `date_version="2015-01-01"` au lieu de `date`, l’outil rendait donc la version actuelle d’un article sans le dire. `StrictFastMCP` (`lex360/server/app.py`) refuse l’appel en nommant le paramètre fautif et ceux qui sont acceptés, et déclare `additionalProperties: false` dans les schémas. Un refus plutôt qu’un avis : un agent se corrige en un appel, alors qu’un avis peut se perdre sous un texte juridique qui a l’air valable. Les métadonnées d’un client passent par `_meta`, hors des paramètres, et ne sont pas touchées.

- **Valeur refusée par le schéma** (`limite=0`, `nature="traité"`) : `lex360/server/arguments.py` traduit l’erreur de Pydantic en un message français qui donne les valeurs admises. `nature` est lue sans tenir compte de la casse ni des accents.

### Recherche

| Outil | Paramètres | Description |
|-------|-----------|-------------|
| `guide` | `contexte_juridique: str = ""` | Recommande les outils selon le contexte juridique (à appeler en premier) et rappelle la méthode « JurisClasseur d’abord » (fascicule, puis textes en vigueur, jurisprudence, revues). Sans argument : panorama général. |
| `rechercher` | `requete: str`, `type_doc: str = ""`, `limite: int = 10` (1 à 50), `tri = "pertinence"` ou `"date"`, `collection: str = ""` | Recherche full-text. `type_doc` : `JURISPRUDENCE`, `DOCTRINE`, `REVUES`, `FICHES_PRATIQUES`, `CODES`, `LEGISLATION_FRANCAISE`, `JORF`, `CONVENTION_COLLECTIVE` (casse, accents, espaces et singulier acceptés ; les codes affichés dans les résultats, `SOURCES_CODE`, `DOCTRINE_FASCICULE`…, et les noms courants, « fascicule », « fiche pratique », sont convertis par `search.TYPEDOC_ALIASES`, seule table d’alias ; fascicules et synthèses, que l’API ne sait pas filtrer, sont triés à la réception). Tri par `pertinence` ou `date`. Retourne titre, type, date et `doc_id` ; pour la doctrine, aussi la collection (`encyclo.codePublicationLabel`), le n° de fascicule (`encyclo.matricule`, sinon `document.signatures`), les auteurs (3 au plus), la date d’un fascicule libellée « publié le » ou « mis à jour le » (même règle que `metadata_document`, avec en plus `taxo.contrib_date`, date exacte de première publication présente dans les résultats de recherche ; sans donnée, date sans libellé), la revue et son numéro pour un article de revue, et en tête les collections représentées. `collection` (libellé même partiel, sans accents ni préfixe « JurisClasseur »/« JCl. », ou code `ENOI_…`) : **filtre local** sur les 50 premiers résultats (implique `type_doc=DOCTRINE`) — aucun filtre API par collection d’encyclopédie n’est documenté, et la réponse de `/search` ne contient pas les agrégats demandés (`CODEPUBLICATIONENCYCLO` reste inexploité). |
| `rechercher_decision` | `numero: str`, `strict: bool = True`, `limite: int = 10` (1 à 50) | Recherche par numéro : pourvoi (`22-84.760`), JurisData (`2025-017611`), RG (`19/01466`), avec ou sans préfixe (« JurisData n° »). Un numéro JurisData est lu dans `jurisprudence.numeroJurisprudence` et `document.ror`. `strict=True` ne garde que les décisions portant ce numéro ; `False` inclut celles qui le citent. |

### Législation et réglementation

Champs communs de ciblage (tous optionnels, aucun obligatoire individuellement) : `code` (libellé exact Lexis, voir `lister_codes` ; abréviations `C. civ.`, `CPC`, `CSP`… acceptées), `article` (`1240`, `L. 1234-9`, `17`), `nature` (énumération : loi, loi organique, loi constitutionnelle, ordonnance, décret, décret-loi, arrêté, circulaire, instruction, convention collective), `numero` (`2016-1691`, ou IDCC), `nor`, `id` (id Lexis ou Légifrance `LEGIARTI`/`LEGISCTA`/`JORFTEXT`/`LEGITEXT`, prioritaire), `reference` (citation collée telle quelle, repli). Une référence ambiguë ou introuvable renvoie une liste courte de candidats avec leur `id`, jamais une erreur.

| Outil | Paramètres propres | Description |
|-------|-------------------|-------------|
| `lire_texte_legal` | `date`, `annotations = "plan"`, `historique = False`, `max_car = 8000`, `page = 1` | Article de code, loi, ordonnance, décret, arrêté, circulaire ou fiche de convention collective, avec les **annotations LexisNexis** : `plan` (titres numérotés `s1`, `s2`… et taille), `tout`, `non`, `s3,s5` ou un mot-clé. `date` (AAAA-MM-JJ, codes seulement) lit la version en vigueur à cette date (voir limites). Sans `article`, un texte non codifié renvoie son plan. Sortie paginée. |
| `plan_texte` | `noeud`, `profondeur = 1` (à 4), `page = 1` | Table des matières paresseuse : parties/livres puis, avec `noeud=<id>`, les sous-sections et leurs plages d’articles (`[L. 211-1 → L. 253-2]`). Sortie paginée. |
| `jurisprudence_citant` | `juridiction`, `depuis`, `jusqua`, `q`, `page`, `taille`, `tri = "date"` | Décisions citant un article ou un texte (recherche `legiFiltre`), plus récentes d’abord. Au-delà de 10 000 résultats (plafond Lexis), le total est présenté comme `≥ 10 000` et l’agent est invité à filtrer. Les doublons texte intégral / analyse JurisData ne sont pas répétés ; leurs identifiants sont donnés en fin de liste. |
| `doctrine_liee` | `type_doc = "fascicules"` ou `"revues"`, `page`, `taille` | Fascicules JurisClasseur (ou revues) commentant l’article ; ceux qui le citent expressément (vérifié sur `taxo.leg_refcited_article`) sont marqués `✓` et classés en tête. |
| `lister_codes` | `filtre` | Les 77 libellés de codes et leurs abréviations. |
| `lire_article_code` | `doc_id`, `annotations = True` | **Déprécié**, supprimé dans une prochaine version : redirige vers `lire_texte_legal(id=doc_id)`. |
| `lire_texte` | `doc_id`, `page = 1`, `max_car = 30000` | Document brut non couvert par les outils ci-dessus (publications officielles, documents JORF…). Sortie paginée. |

**Table des codes.** Les libellés et les identifiants d’arbre (`SLD-LEGITEXT…`) viennent de Lexis (agrégat `CODE` du filtre `typeDoc=CODES`), livrés sous forme d’instantané `lex360/data/codes.json` ; `scripts/refresh_codes.py` le régénère dans `~/.lex360/codes.json` (prioritaire). Seules les abréviations sont saisies à la main (`ABBR`, vérifiées par les tests). Le libellé du code est aussi un filtre de recherche (`{"name": "code", "values": ["Code civil"]}`) : une résolution coûte un appel `search`.

**Pourquoi `/api/navigation/links` n’est jamais essentiel.** Cet endpoint (graphe interne `api-graph`) échoue de façon déterministe (500 « Gateway Timeout ») sur les articles cités par des centaines de milliers de décisions (art. 700 CPC…). Il n’est utilisé qu’en dernier recours pour les versions datées ; les décisions citantes passent par `search` + `legiFiltre`, la doctrine par `search` + `typeDoc=DOCTRINE`, le plan par `/api/navigation/codes/{SLD-LEGITEXT…}` (élagué côté serveur MCP, mis en cache 7 jours dans `~/.lex360/cache`).

### Doctrine et jurisprudence

| Outil | Paramètres | Description |
|-------|-----------|-------------|
| `lire_doctrine` | `doc_id: str`, `sections: list[str] \| None = None`, `paragraphes: str = ""`, `page: int = 1`, `max_car: int = 8000` | Fascicule JurisClasseur ou article de revue (`EN_*`, `PS_*`, `FP_*`). Sans `sections` : table des matières JSON (uid hiérarchiques `s1`, `s1.1`, `s2`…) économe en jetons, non paginée, dont le `title` est, pour un fascicule, son titre « Fasc. 18-40 : Droit disciplinaire » lu dans la méta `hierlev` (le premier titre du corps est « Points-clés » ; vérifié sur 24 fascicules), et pour un article de revue son premier titre ; pour un fascicule, elle porte aussi `premiere_publication`, `derniere_mise_a_jour` (lues dans l’en-tête `dateDoc`), `paragraphes` (« § 1 à § 148 ») et `paragraphes_mis_a_jour`. Avec `sections=["s2","s4.1"]` : Markdown des sous-arbres demandés. Avec `["*"]` : document entier. `paragraphes="16-18"` (ou `"16,22"`, 40 au plus, prioritaire sur `sections`) : les paragraphes `§ n` (rendus en début de ligne depuis `<span class="pnum">`), chacun avec ses blocs de mise à jour (titres « § n… ») et précédé de sa section. Tout Markdown est paginé comme `lire_texte_legal` (`page=`). Un document court ou sans titres est renvoyé en entier. |
| `lire_decision` | `doc_id: str`, `page: int = 1`, `max_car: int = 30000` | Texte brut d’une décision : cassation (`JP_*`), cours d’appel (`JU_*`), autres juridictions (`JK_*`). Sortie paginée ; la page par défaut est assez longue pour qu’une décision ordinaire tienne en entier, dispositif compris. |
| `metadata_document` | `doc_id: str` | Titre, type, date, auteur, juridiction, solution, thématique. Pour un fascicule : collection (libellé et code `ENOI_…`), n° de fascicule, auteurs, et `document.date` (date de l’en-tête du fascicule : dernière mise à jour, sinon première publication) libellée « Dernière mise à jour » si elle suit `document.creationDate` (intégration chez Lexis) de plus de 60 jours, « Date de publication » sinon, libellé neutre sans `creationDate`. Règle vérifiée en direct le 2026-12-16 sur 24 fascicules contre l’en-tête « Première publication / Dernière mise à jour » du document : une première publication est intégrée de 5 jours avant à 40 jours après sa date, une mise à jour vient des années après (l’ancienne règle « date ≤ creationDate » se trompait sur `EN_KEJC-243299_0KR9`, intégré 5 jours avant sa publication). Dates lues en UTC (minuit UTC chez Lexis). Thématique : libellé `doctrine.thematique` (« Social ») plutôt que le code `document.thematique` (`CT_CTFR`). Tous types de documents. |

### Navigation inter-documents

| Outil | Paramètres | Description |
|-------|-----------|-------------|
| `liens_document` | `doc_id: str`, `jurisprudence: bool = False`, `page: int = 1` | Doctrine citant, décisions liées, textes visés, articles connexes. Sortie paginée. `jurisprudence=True` active le mode JP (commentaires, décisions dans le même sens). Pour un article de code très cité, l’appel peut échouer côté Lexis : utiliser `jurisprudence_citant` / `doctrine_liee`. |
| `frise_chronologique` | `doc_id: str` | Parcours procédural de l’affaire (TGI, CA, Cass.) avec dates, solutions, numéros. |
| `table_des_matieres` | `doc_id: str` | Arborescence des sections d’un document de doctrine (fascicule, fiche pratique), lue sous la clé `root` de la réponse (`[]` pour une décision, qui n’en a pas). Pour un code ou un texte : `plan_texte`. |

### Diagnostic et signalement

| Outil | Paramètres | Description |
|-------|-----------|-------------|
| `diagnostic` | `test_reseau: bool = True` | Rapport Markdown, en lecture seule (version, certificats, jeton, test de connexion, journal, cache, réglages, interprétation). Voir [Diagnostic et signalement](#diagnostic-et-signalement). |
| `effacer_donnees_locales` | `vider_cache: bool = False`, `effacer_journal: bool = False` | Vide le cache des documents, efface le journal des requêtes : uniquement sur demande explicite de l’utilisateur. Sans l’un des deux paramètres, ne supprime rien et le dit. |
| `signaler_probleme` | `description: str = ""`, `outil_concerne: str = ""`, `message_erreur: str = ""` | Lien GitHub « nouvelle issue » pré-rempli (description technique, message d’erreur nettoyé, diagnostic) ; rien n’est envoyé, l’utilisateur relit et soumet. |

## Utilisation avec Claude Code et autres clients MCP

Le bundle `.mcpb` lance le serveur avec `uv run --no-dev --directory ${__dirname} lex360-mcp` (sans `--no-dev`, `uv run` installerait aussi `pytest`, du groupe `dev`) en passant `LEX_TOKEN` et les [réglages de l’extension](#réglages-de-lextension-claude-desktop) (voir `manifest.json`). Claude Desktop utilise le `uv` du `PATH` s’il y en a un, sinon le `uv` qu’il embarque (0.9.7 ; toujours lui sous Windows), installe l’environnement avec `--frozen` à partir de `uv.lock` et insère lui-même `--frozen` après `run` : les utilisateurs n’ont rien à installer. `uv` n’est à installer que pour le développement et pour les autres clients.

Pour les autres clients, le guide utilisateur est [agents-cli.md](agents-cli.md) (Claude Code, Mistral Vibe, autres clients, mises à jour, renouvellement du jeton, et une section «&nbsp;Instructions pour les agents&nbsp;» qu’un agent peut suivre pour s’installer Lex360 lui-même). Le client y lance Lex360 sans clone par `uvx --from git+https://github.com/pgchenu/Lex360 lex360-mcp`, avec le jeton dans `LEX_TOKEN`.

**Choix retenu : `uvx` sans version figée.** Rien d’autre à installer que `uv`, aucune commande de mise à jour : un nouveau commit sur `main` est pris au lancement suivant. Contreparties acceptées : environ 1 s de démarrage (au lieu de 0,3 à 0,4 s) et GitHub doit être joignable au lancement. Un tag (`@vX.Y.Z`) reste possible pour figer une version ; on met à jour en changeant le tag. Mesures de référence (15 décembre 2026, macOS arm64, uv 0.13.15, cache vide puis chaud, temps jusqu’à la réponse à `initialize`) :

| Lancement | 1er lancement | Lancements suivants | Hors ligne | Nouveau commit sur `main` |
|-----------|---------------|---------------------|------------|---------------------------|
| `uvx --from git+…/Lex360` | ≈ 4,6 s | ≈ 0,9 s (`git fetch` à chaque lancement) | échec | installé automatiquement au lancement suivant (≈ 2 s, reconstruction) |
| `uvx --from git+…/Lex360@v0.4.0` | ≈ 3,9 s | ≈ 1,3 s (`git fetch` à chaque lancement : un tag est mutable) | échec | ignoré |
| `uvx --from git+…/Lex360@<sha complet>` | ≈ 3,3 s | ≈ 0,4 s, sans réseau | OK | ignoré |
| `uv tool install git+…/Lex360` puis `lex360-mcp` | installation ≈ 3 s | ≈ 0,3 s, sans réseau | OK | pris par `uv tool upgrade lex360` (≈ 0,6 s s’il n’y a rien de neuf) |

`uvx --refresh` coûte ≈ 0,9 s sans reconstruction si rien n’a changé. La ligne `uv tool install` est donnée pour comparaison (plus rapide et utilisable hors ligne, mais une installation et des mises à jour manuelles `uv tool upgrade lex360`) ; elle n’est pas proposée aux utilisateurs. L’avis de mise à jour ([ci-dessous](#avis-de-mise-à-jour)) compare la version installée à la dernière release et décrit pour l’instant la procédure `.mcpb` de Claude Desktop ; le guide CLI demande d’ignorer cette partie.

Points vérifiés en décembre 2026 :

- **Claude Code** (2.1.347) : les serveurs stdio héritent de l’environnement de `claude`, et `-e 'LEX_TOKEN=${LEX_TOKEN}'` est stocké tel quel dans `~/.claude.json` puis résolu à chaque lancement. Une variable absente laisse `${LEX_TOKEN}` brut, que `TokenManager` traite comme un gabarit non substitué (`is_placeholder`).
- **Mistral Vibe** (3.2.3) : le serveur ne reçoit que `PATH`, `HOME`, `USER`, `SHELL`, `LOGNAME` et la table `env` de `[[mcp_servers]]`, sans substitution de `${…}`. Le jeton doit y figurer en clair (configuration utilisateur `~/.vibe/config.toml`). Vérifié de bout en bout le 15 décembre 2026 : serveur ajouté par la commande du guide, 16 outils découverts, regroupés dans un connecteur `mcp_lex360` (appel `mcp_lex360.rechercher` via l’outil `run_typescript` de Vibe) ; le réglage `[tools.lex360_rechercher] permission = "always"` est bien appliqué ; le jeton reçu provient de `LEX_TOKEN` (le message d’erreur de jeton indique « source : LEX_TOKEN »).
- Le serveur reçoit `LEX_TOKEN` au démarrage : un nouveau jeton suppose de relancer le client.
- La ligne de commande `lex360` ne sert qu’à enregistrer un jeton (`login`) et à lancer le `diagnostic` ; le guide utilisateur ne présente que la seconde.

Pour travailler sur le code, pointez le client vers un clone : commande `uv`, arguments `run --directory /chemin/vers/lex360 lex360-mcp`, même variable `LEX_TOKEN`.

## Client Python

Installation depuis un clone du dépôt :

```bash
uv sync            # ou : pip install -e ".[dev]"
```

Usage :

```python
from lex360.client import Lex360Client

# Le jeton est lu depuis LEX_TOKEN ou ~/.lex360/token.json
with Lex360Client() as client:
    results = client.search("licenciement abusif", size=5)
    meta = client.get_metadata("JP_KODCASS-0519779_0KRH")
    text = client.get_document("JP_KODCASS-0519779_0KRH")
```

Méthodes principales de `Lex360Client` :

| Méthode | Retour | Rôle |
|---------|--------|------|
| `search(query, *, filters=None, sort="SCORE", sort_order="DESC", offset=0, size=10)` | `SearchResponse` | Recherche full-text |
| `search_by_number(number, *, size=5, strict=True)` | `SearchResponse` | Recherche par pourvoi, JurisData, RG |
| `get_metadata(doc_id)` | `DocumentMetadata` | Métadonnées |
| `get_document(doc_id, *, format="auto")` | `str` | Contenu (Markdown, texte ou HTML) |
| `get_doctrine(doc_id, ...)` | `str \| dict` | Table des matières ou sections d’un fascicule (utilisé par `lire_doctrine`) |
| `get_links(doc_id, jp=False)` | `list[NavigationSection]` | Liens croisés |
| `get_toc(doc_id)` | `dict` | Table des matières |
| `get_timeline(doc_ids)` | `dict[str, list[TimelineEntry]]` | Frise procédurale |

Le jeton peut aussi être géré directement :

```python
from lex360.auth import TokenManager, is_token_expired

tm = TokenManager()
tm.save("eyJ...")                         # écrit ~/.lex360/token.json (0600)
is_token_expired(tm.validated_token())    # validated_token lève ExpiredTokenError après `exp`
```

## Ligne de commande

Deux commandes d’installation et de diagnostic ; la recherche et la lecture passent par le serveur MCP (Claude Desktop, ou un agent en ligne de commande, voir [agents-cli.md](agents-cli.md)). Installées avec le paquet (`lex360 = lex360.cli:main`) :

```bash
lex360 login        # sauvegarde un jeton dans ~/.lex360/token.json (ou --token)
lex360 diagnostic   # même rapport que l'outil MCP diagnostic (--hors-ligne, --effacer, --vider-cache)
```

Avec `uv`, préfixez par `uv run` depuis le clone (`uv run lex360 diagnostic`). Le serveur MCP se lance avec `uv run lex360-mcp`.

## Développement et tests

```bash
git clone https://github.com/pgchenu/Lex360.git
cd Lex360
uv sync
uv run pytest
```

Trois familles de tests :

- **hors réseau** (la grande majorité) : réponses de Lexis rejouées (`tests/fixtures/`, transport simulé), aucun fichier écrit dans le vrai `~/.lex360` (fixtures de session de `tests/conftest.py`) ;
- **intégration** (marqueur `integration`, 32 tests) : vrai service, jeton requis, voir [Lancer les tests live sans risque](#lancer-les-tests-live-sans-risque) ;
- **corpus** (marqueur `corpus`) : conversion HTML sur de vrais documents gardés hors du dépôt, voir [Corpus local de conversion](#corpus-local-de-conversion).

Deux niveaux, visibles au numéro du fichier :

- **`test_01` à `test_19`** : briques internes (jetons, transport, cache, analyse du HTML, références légales) ;
- **`test_20` à `test_30`** : les outils tels qu’un client les voit. `mcp.call("lire_decision", doc_id=…)` passe par une vraie session client MCP reliée en mémoire au vrai serveur (`tests/mcp_client.py`) ; seul Lexis est simulé, à la place de la session HTTP de curl_cffi (`tests/fake_lexis.py`, contenus de `tests/samples.py`). Le comportement d’un outil se teste ici, pas en appelant sa fonction Python.

```python
def test_exemple(mcp, lexis):
    lexis.fail("/document", Resp(503))          # Lexis en panne…
    assert mcp.call("lire_decision", doc_id="JP_X").startswith("❌")
```

- **Contrat des outils** (`tests/test_20_mcp_contract.py`) : noms et schémas d’entrée comparés à `tests/fixtures/mcp_contract.json`, longueurs maximales des instructions, descriptions et noms, annotations. Après un changement voulu d’un outil : `uv run pytest tests/test_20_mcp_contract.py --update-contract`, puis relire le diff du fichier.
- **Bogues connus** : aucun dans Lex360 (celui de `mcp` 1.30.0 est contourné, voir `tests/test_28_mcp_cancellation.py`). Un bogue qui n’est pas corrigé tout de suite se décrit par le comportement correct attendu, marqué `xfail(strict=True)` : le corriger fait échouer son test tant que le marqueur n’est pas retiré.
- **Garde réseau** (`tests/network_guard.py`) : toute connexion sortante d’un test non marqué `integration` est refusée et le fait échouer, même si le code testé avale l’exception.
- **Temps** : les délais et reprises se testent en temps virtuel (`fake_lexis.Clock`), la concurrence avec des barrières (`lexis.hold`) ; aucune assertion ne mesure le temps réel.

Les tests d’intégration et du corpus sont ignorés (`skip`) quand le jeton ou le corpus manque. L’en-tête de la session et, même avec `-q`, la dernière ligne disent si les tests d’intégration tournent et sinon pourquoi (« LEX_TOKEN non défini », « LEX_TOKEN expiré le … ») ; `pytest -rs` détaille chaque test ignoré. Fixtures et identifiants de test : `tests/conftest.py`. Voir aussi [Contribuer](#contribuer).

Lint et types, avec les versions de la CI :

```bash
uvx ruff@0.17.7 check .                                   # règles de [tool.ruff.lint]
uv sync --locked && uvx mypy@2.5.0 --python-executable .venv/bin/python   # [tool.mypy]
```

Ruff vérifie E, W, F, B, I, UP, SIM et RUF ; sont écartées, avec leur raison dans `pyproject.toml`, les lignes longues (E501 : pas de formateur imposé, longs messages français) et les caractères « ambigus » (RUF001 à 003 : guillemets français, apostrophe typographique et espaces insécables voulus). mypy tourne en mode raisonnable (`check_untyped_defs`, `warn_unreachable`, `strict_equality`, sans `strict`) contre l’environnement verrouillé, pour typer pydantic, curl_cffi, bs4 et mcp avec leurs vraies versions.

### Intégration continue

`.github/workflows/tests.yml` (sur `main`, les pull requests, et avant chaque publication) :

- **`pytest`** : matrice `ubuntu-latest`, `macos-latest`, `windows-latest` × Python 3.12 (minimum du projet) et 3.14, plus 3.13 sous Ubuntu, `fail-fast: false`, `uv run --locked` (un `uv.lock` périmé fait échouer le job). Sans jeton ni corpus : tests hors réseau seulement. `PYTHONUTF8` n’est volontairement pas défini : sous Windows, un fichier ouvert sans `encoding="utf-8"` doit échouer en CI avant d’échouer chez un utilisateur.
- **`lint`** : `scripts/pin_deps.py` (épingles de `pyproject.toml` conformes au verrou), ruff et mypy (versions épinglées ci-dessus), puis `uvx uv@0.9.7 lock --check` (le uv embarqué par Claude Desktop doit lire le verrou).
- **`manifest`** : `mcpb validate manifest.json` (version épinglée, comme `release.yml`), construction du bundle et contrôle de son contenu (`scripts/check_bundle.py`).
- **`all-checks`** : réussit si tous les autres jobs ont réussi ; c’est le seul contrôle à exiger dans la protection de `main`.

Les actions GitHub sont épinglées par le SHA complet du commit (version en commentaire), `uv` à une version exacte (`UV_VERSION`), et aucun job n’a plus que la lecture du dépôt, sauf la publication (`release.yml`).

Portabilité des tests : chemins construits avec `pathlib` et comparés avec le séparateur du système, contrôles de droits POSIX (0600/0700) ignorés sous Windows seulement, fichiers lus et écrits en UTF-8, `.gitattributes` qui garde les fins de ligne LF à l’extraction (fixtures rejouées identiques), `O_BINARY` pour les fichiers ouverts par `os.open` (sinon le CRT de Windows doublerait les `\r`).

### Corpus local de conversion

Le passage HTML → Markdown/texte (`lex360/text/`, et `parse_article_html` de `lex360/legis/article.py` pour les articles annotés) suit un principe : **un espace en trop vaut mieux qu’un mot soudé ou un paragraphe perdu**. Les tests unitaires utilisent de petits extraits ; le corpus vérifie la conversion sur de vrais documents, sans jamais faire entrer de contenu Lexis dans le dépôt (contenu protégé, réservé à l’abonné).

- **Emplacement** : `LEX360_CORPUS_DIR`, sinon `~/.lex360/corpus/` (dossier 0700, fichiers 0600), un flux SSE brut `<doc_id>.sse` par document. `corpus/` et `*.sse` sont ignorés par git et par le bundle.
- **Constitution** (`scripts/corpus.py`) :
  ```bash
  uv run python scripts/corpus.py build --from-cache   # copie depuis ~/.lex360/cache.sqlite3, sans réseau
  uv run python scripts/corpus.py build --search       # ~20 documents variés, ~35 requêtes (jeton requis)
  uv run python scripts/corpus.py build JU_KODCA-0577615_1_0KRJ EN_KEJC-243299_0KR9   # ids choisis
  uv run python scripts/corpus.py list
  ```
  `--search` suit un plan de requêtes : fascicules de collections JurisClasseur différentes (une par collection), articles de revue, décisions (Cour de cassation, cours d’appel, Conseil d’État), fiches pratiques, articles de code annotés. Un document déjà présent n’est pas redemandé. Le jeton vient de `LEX_TOKEN` ou de `~/.lex360/token.json`.
- **Lancement** : `uv run pytest -m corpus` (ou toute la suite : les tests du corpus tournent dès qu’il existe, environ 10 s pour 40 documents).
- **Vérifications** (`tests/test_17_corpus.py`), par document : rendu non vide ; aucun mot soudé introduit par la conversion (`contratLe`, `contrat.Le`), comparé à un texte de référence « navigateur » (blancs du HTML, saut de ligne autour des blocs), si bien que les soudures présentes chez Lexis elles-mêmes (« domaniauxObligation » dans le Fasc. 212 Alsace-Moselle, « Poste<sup>Note 2</sup> ») sont tolérées ; aucun « § 12 » collé au texte ; aucun paragraphe, élément de liste, cellule ou titre perdu, en Markdown comme en texte ; pour un fascicule, plage « § min à § max » de la table des matières égale aux `<span class="pnum">` du HTML, et titre de la table des matières égal au titre « Fasc. … » de la méta `hierlev`.
- **Résultat (2026-12-16, 41 documents : 24 fascicules, 4 articles de revue, 2 fiches pratiques, 5 décisions, 6 articles de code annotés)** : un défaut trouvé et corrigé, le texte propre d’un élément de liste qui contient une sous-liste (« 3. Les frais d’entretien…, c’est-à-dire : ») était perdu en Markdown ; aucun mot soudé par la conversion.

## Débogage des erreurs

Les outils MCP renvoient le message français, suivi d’un bloc « Détails techniques » (méthode et chemin, statut HTTP, en-têtes utiles comme `x-request-id` ou `retry-after`, corps de réponse tronqué à 800 caractères, code curl pour les erreurs réseau, liste des tentatives avec leur durée et leur erreur, ou type d’exception et dernière ligne de la pile pour les erreurs inattendues). Tout passe par `redact()` : aucun jeton, cookie ni en-tête `Authorization`.

Avec la variable d’environnement `LEX360_DEBUG=1`, la pile d’appels complète (redactée) et une ligne par nouvelle tentative (`[lex360] GET /api/... tentative 1/4 : aucun octet reçu (curl 28) après 6.00 s (plafond 6.00 s)`) sont écrites sur stderr, donc dans le journal MCP de Claude Desktop.

Erreurs réseau et serveur distinguées :

| Classe | Cause | Réessayée ? |
|---|---|---|
| `LexisHangError` (`NetworkError`) | la dernière tentative expire (curl 28) : connexion non établie, aucun octet, réponse figée en cours de route ou budget épuisé ; la nature de chaque tentative figure dans les détails | oui, jusqu’à épuisement, sans attente |
| `CallTimeoutError` (`NetworkError`) | [durée totale de l’appel](#durée-totale-dun-appel) épuisée, pendant une requête ou avant son envoi | non |
| `CertificateError` (`NetworkError`) | curl 60 (`CertificateVerifyError`) : certificat de Lexis non vérifiable avec le bundle de certificats racines utilisé (bundle trop ancien, proxy ou antivirus qui intercepte TLS) | non |
| `FingerprintBlockedError` (`TransportError`) | 403 dont le corps est du HTML (ou non JSON) : filtre d’empreinte TLS d’Envoy, le jeton n’est pas en cause | non |
| `TokenRejectedError` | 401/403 JSON ou à corps vide | non |
| `GraphTimeoutError` (`ServerError`) | `/api/navigation/links/{id}` : 500 « api-graph Gateway Timeout », déterministe pour les documents très cités | une seule fois |
| `ServerError` | autres 5xx | 502/503/504 et 500 « Gateway Timeout » seulement |

En cas d’échec **côté Lexis** uniquement (`NetworkError` dont `LexisHangError` et `CertificateError`, `ServerError` 5xx, `IncompleteResponseError` réponse sans contenu, coupée ou message d’erreur envoyé avec un statut 200), le message renvoyé par l’outil ajoute, après les détails techniques, un indice invitant l’agent à utiliser un serveur MCP **OpenLégi** (Légifrance) connecté comme repli — jamais en première intention, et jamais pour les erreurs de jeton, document introuvable ou saisie invalide. Les outils doctrinaux (`lire_doctrine`, `doctrine_liee`, recherche `type_doc="DOCTRINE"`) reçoivent une variante indiquant qu’OpenLégi ne contient pas de doctrine ; le nom de l’outil en cours est posé par le décorateur `tool` dans une `ContextVar` (`current_tool`), dans le thread qui exécute l’outil et pour la durée de l’appel, sans inspection de la pile. L’indice est produit en un seul endroit (`_openlegi_fallback_hint` dans `lex360/server/errors.py`) ; l’avis de mise à jour reste en toute fin de message. Pour ces mêmes échecs, si le [cache disque](#cache-disque) détient une copie périmée de la réponse, elle est servie à la place de l’erreur, précédée d’une note datée : pas d’erreur, donc pas d’indice OpenLégi.

Certificats racines : le transport passe explicitement `verify=` à la session curl_cffi (`ca_bundle()` dans `lex360/transport/certificates.py`) : `SSL_CERT_FILE`, `CURL_CA_BUNDLE` ou `REQUESTS_CA_BUNDLE` s’ils désignent un fichier existant, sinon `certifi.where()`. Le bundle retenu figure dans le journal de démarrage. Sans cela, curl_cffi ≥ 0.17 prend `ssl.get_default_verify_paths().cafile`, soit `/private/etc/ssl/cert.pem` sur macOS, à qui manque GlobalSign Root R46 (racine de la chaîne de certificats de Lexis) : curl 60 sur toutes les requêtes.

## Fiabilité réseau

Constat (2026-12-06) : le backend de Lexis ignore parfois une requête (0 octet, puis rien jusqu’au délai de 30 s de curl_cffi). Environ 4 % des `GET /api/document/metadata/{id}` sur une rafale ; une nouvelle requête répond en 20 ms. Le site web de Lexis se comporte de même (clic sans effet, un rafraîchissement règle le problème). La recherche et `whoami` n’ont jamais bloqué.

Latences mesurées (110 requêtes, 2 en parallèle, jeton valide, session `chrome152`) :

| Classe | Exemple | n | p50 | max |
|---|---|---|---|---|
| métadonnées | `/api/document/metadata/{id}` | 40 | 20 ms | 25 ms |
| utilisateur / arborescence code | `whoami` | 6 | 12 ms | 15 ms |
| frise, ToC de jurisprudence | `time-line`, `jurisprudence/toc` | 14 | 35-53 ms | 129 ms |
| liens | `/api/navigation/links/{id}` | 8 (+2 article très cité) | 53 ms (723 ms) | 58 ms (760 ms) |
| ToC générée | `generate-toc/{id}` | 10 | 161 ms | 186 ms |
| recherche | `POST /api/recherche//search` | 20 | 143 ms | 258 ms |
| contenu (SSE) | `/api/document/records/{id}` | 10 | 329 ms | 506 ms |

Une connexion neuve coûte environ 55 ms (TLS compris).

Contenu (`records`), mesures du 2026-12-15 (~140 requêtes, puis 102 lectures avec les réglages actuels) : premier octet en 0,08 à 0,52 s, réponse complète en 1,11 s au plus (220 Ko, `CC_…`). Environ 4 à 7 % des requêtes se figent après les en-têtes ou les premiers Ko (3 à 11 Ko reçus, puis plus rien) ; laissées à elles-mêmes, Lexis les coupe vers 60 s (curl 92, flux HTTP/2 réinitialisé). Le blocage ne dépend pas du document ; attendre plus longtemps n’aide jamais, une requête neuve répond en ~0,2 s (10 sur 10). Même blocage observé sur l’export DOCX.

Stratégie retenue : plafond dur par tentative (connexion et réponse complète), puis nouvelle tentative immédiate sur connexion neuve, sous un budget total par appel. Plafonds par classe (secondes, avant mise à l’échelle ; connexion DNS + TCP + TLS : 3 s, ou le plafond de la tentative s’il est plus court) :

| Classe | Plafond par tentative | Tentatives | Budget total |
|---|---|---|---|
| légère (métadonnées, utilisateur, frise, ToC JP, code) | 1,5 | 3 | 8 |
| recherche | 2,5 | 3 | 10 |
| ToC générée, encyclopédies | 3 | 3 | 10 |
| liens | 8 (le 500 api-graph arrive après ~2,0 s côté serveur ; un succès « à chaud » peut prendre 3,7 à 4,4 s) | 2 | 14 (2 s + attente de 3 à 3,5 s + 8 s : 13,5 s au pire) |
| contenu SSE (`records`) | 6 (5,4 fois le téléchargement sain le plus lent) | 4 | 25 (4 × 6 s + reprises ≈ 24,5 s) |

Le plafond est le `CURLOPT_TIMEOUT_MS` de curl (requête sans `stream`, `timeout=(connexion, reste)`), respecté à la milliseconde : blocage détecté en 6,00 s mesurées pour 6 s configurées, puis la reprise aboutit en 6,2 à 6,3 s au total (4 blocages sur 102 lectures, 100 % de réussite, p50 0,09 s, p95 0,35 s). Avant, le contenu passait par `stream=True`, où curl_cffi traduit le délai en `LOW_SPEED_LIMIT=1` / `LOW_SPEED_TIME` : curl mesure la vitesse sur une fenêtre glissante d’environ 6 s qui inclut les octets déjà reçus, si bien qu’un blocage n’était détecté qu’au bout de ~10 s pour 3 s configurées (~22 s avec `LEX360_TIMEOUT_SCALE=5`), et `legis.fetch_html` rejouait encore deux fois l’appel : jusqu’à ~60 s pour un article. Un plafond dur coupe aussi un téléchargement lent mais vivant : 220 Ko en 6 s supposent moins de ~40 Ko/s ; pour une liaison aussi lente, augmenter `LEX360_TIMEOUT_SCALE`.

Diagnostic : chaque tentative expirée est qualifiée d’après le message de curl, dans l’avertissement du journal (`Lexis n'a pas répondu à GET … (4 tentatives en 24,5 s) : #1 6.00 s : aucun octet reçu (curl 28) ; …`) et dans les détails techniques de l’erreur : `connexion non établie`, `aucun octet reçu`, `bloqué en cours de réception (N octets reçus)`, `budget total épuisé` (plafond réduit de plus de 10 % au reste du budget ; rogné de quelques millisecondes, il garde sa nature). Le message de `LexisHangError` suit : connexion impossible, réponse interrompue, ou requête ignorée.

Pourquoi pas la requête « hedgée » (seconde requête parallèle après un court délai, la plus rapide gagne) : un appel perdu coûte `délai + 20 ms` dans les deux cas. Les latences saines étant 15 à 60 fois plus basses que le délai (p99 métadonnées 25 ms pour 1,5 s), le délai court ne produit pas de faux positifs. Le hedging n’apporterait un gain (hedge à ~0,4 s) qu’au prix d’un doublement des requêtes sur l’API privée d’un compte nominatif, et de threads et sessions supplémentaires. Coût d’une requête perdue : environ 1,6 s pour les appels légers, au pire 3 tentatives (≈ 4,7 s), toujours sous le budget de 8 s.

Nouvelles tentatives : GET et POST de lecture (recherche, frise), sur curl 7/16/18/28/35/52/55/56/92 et HTTP 502/503/504 ou 500 « Gateway Timeout », avec un délai aléatoire de 20 à 150 ms (200 à 500 ms pour les 5xx) et une session curl neuve après un échec réseau. Jamais pour 400/401/403/404. Un 429 n’est rejoué qu’une fois, si `Retry-After` ≤ 2 s. Le 500 api-graph des liens n’est rejoué qu’une fois, après une attente de 3 à 3,5 s (mise à l’échelle) : le calcul continue côté Lexis et se met en cache, donc un nouvel essai immédiat échouerait de nouveau ; si la seconde tentative échoue aussi, `GraphTimeoutError`.

### Durée totale d’un appel

Le budget ci-dessus borne une requête, pas un outil : `lire_texte_legal(historique=True)` peut en enchaîner une vingtaine (recherche, texte, versions voisines, décompte, liens, ancienne version), soit plus de 2 min 30 si chacune frôlait son budget. `lex360/transport/deadline.py` borne donc l’appel entier, à **45 s** par défaut.

- **Pourquoi 45 s.** Au-dessus du besoin : les appels sains les plus lents mesurés (2026-12-22, sans cache) sont ceux du graphe de liens, 7,9 s (art. 696 du CPC avec historique) et 5,5 s (liens de l’art. 455) ; un article dont on interroge jusqu’à 19 requêtes répond en 0,9 s. Le pire cas d’un document (25 s) suivi du pire cas des liens (14 s) tient aussi. En dessous des clients : l’application de bureau de Claude annule un appel vers 60 s sans réglage possible (constat d’utilisateurs, [claude-code #63379](https://github.com/anthropics/claude-code/issues/63379) ; c’est aussi le défaut du SDK MCP TypeScript). L’agent reçoit donc une explication de Lex360 plutôt qu’un « Request timed out ». Claude Code en ligne de commande n’a pas de limite gênante (`MCP_TOOL_TIMEOUT` : environ 28 h ; 30 min sans réponse d’un serveur stdio).
- **Départ à la réception de l’appel** : l’attente derrière les 4 appels simultanés compte, comme pour le client. Un appel qui obtient sa place trop tard répond aussitôt, sans requête (sauf copie fraîche dans le cache disque).
- **Dans le transport** : l’échéance est dans une `ContextVar`, qu’anyio copie dans le thread de l’outil. `RequestRun` prend le plus court du budget de la requête et du temps restant ; s’il reste moins de 0,4 s, la requête ne part pas. Ces cas lèvent `CallTimeoutError`, une `NetworkError` : copie périmée, indice OpenLégi et traitement des échecs partiels sont ceux d’une panne de Lexis.
- **Réponse** : si l’outil peut répondre quand même (article lu mais historique incomplet, copie en cache), la réponse porte en tête `⚠ Anomalie : délai total de l’appel atteint (45 s)…`, ajouté par le décorateur `tool`, donc pour tout outil. Sinon, c’est une erreur `❌ Délai total de l’appel dépassé (45 s…)`.
- **Recherche par étapes d’un texte non codifié** (jour de signature, puis année, puis sans borne) : avec deux requêtes ignorées à chaque étape et deux autres pour le document, l’appel aboutit en moins de 40 s, sans avis. Si une étape échoue alors qu’une précédente a trouvé des textes voisins, ils sont proposés avec un avis « recherche interrompue » ; sinon, c’est une erreur, jamais « aucun texte ». Tests : `TestStagedSearch` (`tests/test_25_mcp_errors.py`).
- **Annulation** : un appel annulé garde sa place jusqu’à la fin de son thread, donc 45 s au plus après sa réception ; de même à la fermeture du serveur.
- **Hors champ** : les outils locaux, `diagnostic` (test plafonné à 6 s) et le client Python n’ont pas de durée totale. L’analyse des réponses, une fois reçues, n’est pas interrompue.

Variables d’environnement :

- `LEX360_CALL_TIMEOUT` (secondes, bornes 10 à 3 600) : durée totale d’un appel d’outil. Sans la variable : 45 s, multipliées par `LEX360_TIMEOUT_SCALE` ; une valeur donnée est prise telle quelle. À augmenter seulement si le client MCP attend plus longtemps. En dessous de 25 s, un document n’a plus toutes ses tentatives (le diagnostic le signale).
- `LEX360_TIMEOUT_SCALE` (défaut `1`, bornes 0,01 à 20) : multiplie tous les plafonds et budgets. Seulement pour une liaison réellement lente (téléchargements de plus de quelques secondes) ; inutile, voire nuisible, contre les requêtes ignorées par Lexis : chaque blocage coûterait autant de fois plus cher avant la reprise.
- `LEX360_MAX_ATTEMPTS` (bornes 1 à 6) : abaisse le nombre maximal de tentatives par appel ; sans la variable, celui de la classe (4 pour le contenu, 2 pour les liens, 3 sinon).

L’empreinte imitée est épinglée dans `IMPERSONATE = "chrome152"` (`lex360/transport/curl.py`) : l’alias `chrome` de curl_cffi change de cible à chaque version. À ne modifier qu’après un test avec jeton.

### Articles très cités : le graphe de citations de Lexis

`GET /api/navigation/links/{id}` (« Autre(s) version(s) », « Visé par la décision »…) échoue sur les articles les plus cités : HTTP 500, corps `Client 'http://api-graph:8080': Gateway Timeout`, en-tête `x-envoy-decorator-operation: api-link…`. Étude du 6 décembre 2026 (dimanche, 11 h 45-12 h 51, 337 requêtes séquentielles, les trois adresses d’entrée de Lexis) :

| Décisions citant l’article (version en vigueur) | Exemples | Comportement de `/links` |
|---|---|---|
| ≥ 1,4 million | CPC 700 (2,3 M), CPC 450 (1,46 M) | échec systématique (CPC 700 : 33 appels sur 33, toutes variantes de requête) |
| ~170 000 à ~600 000 | CPC 514, 696, 699, 455 | échec au premier appel « à froid », puis succès quelques secondes à une minute plus tard, et rapide pendant plus d’une heure |
| ≤ ~110 000 | C. civ. 1240, 1103 ; C. trav. L. 1235-3… | pas d’échec observé |
| exception | C. com. L. 442-1 (1 641 décisions) | échec à froid, puis succès |

- **Délai fixe** : 42 des 45 échecs surviennent entre 2 000 et 2 015 ms de temps amont (`x-envoy-upstream-service-time`). C’est une limite de 2 s posée sur l’appel `api-link` → `api-graph`, pas une lenteur variable.
- **Rien d’autre n’est lent** pour ces articles : métadonnées 8 ms, texte (`records`) 65 ms, recherche filtrée sur l’article 150-170 ms.
- **Hypothèse « article martelé par un traitement interne » (clé chaude) : non retenue** sur la période observée. Elle prédirait des temps variables et des succès occasionnels ; on observe un échec constant à 2,01 s, et le CPC 450, jamais sollicité auparavant, se comporte exactement comme le CPC 700. Une seule heure un dimanche a été couverte : un effet nocturne ou de semaine n’est pas exclu.
- **Lecture technique (déduction, non confirmée par LexisNexis)** :
  - *Supernœud* : dans une base orientée graphe, un article cité 2,3 millions de fois est un sommet de très haut degré. La requête « citations entrantes, puis filtrage sur un type de lien » doit parcourir toutes les arêtes avant de filtrer, faute d’index sur les propriétés des arêtes : le coût est proportionnel au degré du sommet. LexisNexis utilise Amazon Neptune pour le graphe Shepard’s aux États-Unis ; rien de public ne confirme le moteur utilisé pour Lexis 360.
  - *Délai qui n’annule pas le travail* : quand `api-link` abandonne au bout de 2 s, `api-graph` continue le calcul et met le résultat en cache. D’où le succès au deuxième appel pour les articles moyens.
  - *Au-delà d’un seuil* (quelque part entre 600 000 et 1,4 million), le calcul n’aboutit jamais (limite de temps ou de mémoire côté graphe, ou résultat trop gros pour le cache) : rien n’est mis en cache et chaque appel échoue.
- **Conséquences pour Lex360** : `jurisprudence_citant` passe par la recherche filtrée (`legiFiltre`), jamais par `/links` ; l’historique des versions est reconstitué d’abord par les identifiants Légifrance voisins, `/links` en dernier recours ; un échec du graphe est signalé par `GraphTimeoutError`.
- **Seuil de 1 million** (`GRAPH_UNCOMPUTABLE_THRESHOLD`, `lex360/exceptions.py`) : avant d’appeler `/links` pour un article de code (repli de l’historique des versions, `liens_document`), Lex360 lit le nombre de décisions citantes (agrégat `TYPEDOC` avec `legiFiltre`, exact ; le `search` plafonne à 10 000). À partir de 1 000 000, `/links` n’est pas appelé et le résultat dégradé est immédiat. `GraphTimeoutError.permanent` distingue deux messages : *transitoire* (échec après la nouvelle tentative, compte < 1 M ou inconnu : « réessayez dans quelques secondes à une minute ») et *permanent* (compte ≥ 1 M ou identifiant déjà écarté dans le processus : limite connue de Lexis, « inutile de réessayer », renvoi vers `jurisprudence_citant`).

Le script de mesure n’est pas versionné ; une mesure de nuit (une requête toutes les 10 minutes pendant 8 h) permettrait de confirmer l’absence d’effet horaire.

## Journal des requêtes

Pour mesurer le comportement réel de Lexis 360 (latences, nouvelles tentatives, blocages), le transport écrit une ligne JSON par requête logique (après reprises) dans `~/.lex360/requests.jsonl` (`lex360/request_log.py`). C’est un **journal strictement borné et sans donnée personnelle** :

- **Écrit** : horodatage UTC (seconde), politique (`light`, `search`, `toc`, `links`, `document`), méthode HTTP, résultat (`ok`, `http_4xx`/`http_5xx` avec le statut, ou l’issue de la dernière tentative en échec : nature d’expiration `connect`, `no_byte`, `stall`, `budget`, sinon `curl_<code>` ou `error`), durée totale, nombre de tentatives et liste `[durée, code curl, nature]` par tentative, octets reçus, version de lex360, plateforme.
- **Jamais écrit** : URL, chemin, identifiants de documents, paramètres de requête, termes de recherche, corps de requête, en-têtes, jetons, noms d’utilisateur, chemins personnels (les utilisateurs sont des avocats : une requête ou un `doc_id` peut révéler une affaire client).
- **Taille** : au plus 500 entrées et ~256 Ko ; au-delà, le fichier est réécrit en ne gardant que les 400 dernières entrées (remplacement atomique, verrou interne, aucune donnée synchronisée sur disque). Fichier en 0600 dans `~/.lex360` en 0700 (un ancien journal 0644 est resserré à l’écriture suivante). Le journal ne lève jamais d’exception dans le chemin des requêtes. Il est écrit depuis les threads de travail des outils (voir [Appels d’outils concurrents](#appels-doutils-concurrents)) : son verrou ne couvre que l’écriture du fichier, sans autre verrou pris pendant ce temps.
- **Désactivation** : `LEX360_NO_REQUEST_LOG=1` (dans Claude Desktop : interrupteur « Désactiver le journal des requêtes » des réglages de l’extension, voir [Réglages de l’extension](#réglages-de-lextension-claude-desktop)). Les tests la définissent pour toute la session (`tests/conftest.py`) et pointent le journal vers un dossier temporaire ; `tests/test_14_request_log.py` la retire pour ses propres tests.
- **Lecture** : la section « Journal des requêtes » du [diagnostic](#diagnostic-et-signalement) (outil `diagnostic` ou `lex360 diagnostic`) donne le nombre d’entrées, la période, les dernières 24 h, et par politique le taux de succès, les durées p50/p95/max, la part de requêtes relancées et les échecs, puis le dernier échec (un 404 est compté à part, « documents introuvables » : la recherche des anciennes versions d’un article s’arrête sur un id inexistant) ; `effacer_donnees_locales(effacer_journal=True)` ou `lex360 diagnostic --effacer` supprime le journal.

## Cache disque

Un agent relit souvent les mêmes documents, dans une session comme d’une session à l’autre. `lex360/disk_cache.py` garde les réponses de Lexis dans `~/.lex360/cache.sqlite3` pour ne pas les redemander, et sert une copie périmée quand Lexis est en panne.

**Couche : le transport.** `CurlCffiTransport.get`, `post` et `get_text` consultent le cache avant toute requête (`lex360/transport/caching.py`). Toutes les lectures de l’API passent par là (outils MCP, `legis`) : un seul point d’entrée, et ce qui est stocké est exactement la réponse de Lexis (pas un rendu, donc pas de bug de conversion figé, et le cache survit aux changements du parsing). Les caches existants restent en place : HTML en mémoire de `legis` (13 documents, 1 heure ; une copie périmée n’y est pas gardée, pour que la note « version en cache » accompagne chaque lecture) et arbres de codes en mémoire et sur disque (7 jours, 20 fichiers `tree_*.json` au plus ; ni lus ni écrits avec `LEX360_NO_CACHE` ; un arbre tiré d’une copie périmée n’est pas enregistré). `vider_cache` efface l’ensemble.

**Clé.** SHA-256 de (compte, méthode, chemin, paramètres triés, corps JSON trié). Le *compte* est un condensat de `sub` + `accountUniqueId` du JWT, **jamais le jeton** : un jeton renouvelé retrouve le cache ; deux comptes (abonnements différents, donc contenus accessibles différents, cf. 403 « votre abonnement ne donne pas accès ») ne le partagent pas. Jeton illisible : compte « anon ». Les corps de recherche portent `to` = l’instant présent en millisecondes : une valeur à moins de 2 jours de maintenant est remplacée par `"now"` dans la clé, sinon aucune recherche ne serait jamais retrouvée. Clés et corps sont opaques : ni chemin ni identifiant de document en clair dans les clés.

**Durées par type de contenu** (`KINDS`) — le type vient du chemin, et pour un document du préfixe de son identifiant (`FAMILIES` de `lex360/doc_ids.py`) :

| Type | Requêtes | Fraîcheur | Copie périmée gardée | Servie en panne |
|---|---|---|---|---|
| décision | `records`, `metadata`, ToC d’un `J?_…` (`JP_`, `JU_`, `JK_`…, Journal officiel `JO_` compris) ou `CE_` (CEDH) | 30 jours (une décision publiée ne change pas) | 90 jours | oui |
| doctrine | idem pour `EN_`, `EF_`, `PS_`, `FP_`, `FO_`, `KC_` | 7 jours (fascicules et revues mis à jour quelques fois par an) | 90 jours | oui |
| codes et textes | idem pour `LG_`, `CC_` et tout préfixe inconnu ; arbres `navigation/codes` ; recherches internes de résolution (`legis.search.raw_search`) | 1 jour (le droit consolidé change à chaque publication au JO) | 90 jours | oui |
| liens et citations | `navigation/links`, `time-line`, agrégats (`citing_count`), listes `jurisprudence_citant` et `doctrine_liee` | 1 jour : le graphe grandit avec chaque décision indexée (quotidien) et coûte cher à calculer (jusqu’à ~14 s), une journée de retard est sans conséquence | 90 jours | oui |
| recherches | `POST /api/recherche//search` des outils `rechercher`, `rechercher_decision` | 10 minutes | non | **non** |

Les recherches ne sont pas servies périmées : une liste de résultats est censée refléter l’état courant de la base (dernières décisions, tri par date), et une liste ancienne sans avertissement visible pour chaque résultat induirait en erreur ; la clé exacte (requête, filtres, page) n’est d’ailleurs retrouvée que si l’agent répète la même recherche. Les recherches internes de `legis` (trouver l’identifiant d’un article ou d’un texte) et les listes citantes, en revanche, relèvent des types « codes et textes » et « liens » (`disk_cache.kind_override`).

**Jamais stocké** : erreurs et statuts ≥ 400 (dont 401/403 dépendant du jeton), réponses non JSON sur un endpoint JSON, et tout statut 200 dont le contenu n’est pas celui attendu (`lex360/transport/validation.py`) :

- **document** (`records`) : il faut un `<body` et une marque de fin, `</html>` ou l’événement `COMPLETE` du flux. Une page HTML envoyée à la place du flux ou une décision coupée en route donne `IncompleteResponseError` ;
- **JSON** : chaque point d’accès a sa forme (par exemple `data.hits` pour une recherche, `document` pour des métadonnées). Un message d’erreur ou une réponse nulle donne `IncompleteResponseError` ; une forme inconnue sans signe d’erreur est rendue à l’appelant, mais pas gardée.

Le même contrôle s’applique à la lecture du cache (une copie incomplète enregistrée par une ancienne version est ignorée et redemandée) et avec `LEX360_NO_CACHE`. Marques de fin vérifiées sur les 41 flux du [corpus local](#corpus-local-de-conversion).

**Copie périmée (repli).** Quand Lexis échoue avec une des pannes qui valent l’indice OpenLégi (`LexisHangError` et autres `NetworkError` dont `CertificateError`, `ServerError` 5xx dont `GraphTimeoutError`, `IncompleteResponseError`) et qu’une copie expirée mais conservée existe, elle est renvoyée à la place de l’erreur. Le décorateur `tool` collecte ces événements dans une `ContextVar` (`disk_cache.track_stale`, dans le thread de l’outil) et place **en tête** de la réponse :

> ⚠ Anomalie : Lexis 360 ne répond pas : version en cache du 12/12/2026 (peut ne pas refléter les dernières modifications).

En tête, alors que l’avis de mise à jour est en fin : la note qualifie le contenu juridique lui-même et ne doit pas se perdre après une page de 8 000 caractères ou une troncature. Date : celle de la plus ancienne copie servie pendant l’appel. Pas de note sur un message d’erreur (une autre requête de l’outil a échoué sans copie : l’erreur et son indice suffisent), ni sur une copie fraîche (log debug seulement). Les erreurs non imputables à Lexis (jeton, 404, 429, saisie) ne déclenchent jamais le repli. Le repli intervient après l’échec du transport, donc après ses reprises (jusqu’à ~25 s pour un document).

**Stockage.** SQLite en mode WAL, une table `entries` (clé, type, dates d’enregistrement, d’expiration, de fin de conservation et de dernier accès, taille, corps compressé zlib) et une table `stats` (compteurs `hit`, `miss`, `expired`, `stale`, `store`, `evicted`). Une connexion par processus, partagée par les threads sous un verrou (`check_same_thread=False`) : les opérations durent quelques millisecondes, négligeables devant une requête réseau. Deux processus (Claude Desktop et Claude Code) partagent le fichier grâce au WAL et à `busy_timeout` (2 s).

- **Taille** : plafond `LEX360_CACHE_MAX_MB` (défaut 100, bornes 1 à 10 000) sur la somme des corps compressés ; au-delà, éviction des entrées les moins récemment lues jusqu’à 90 % du plafond. Une réponse plus grosse que le quart du plafond n’est pas stockée, mais elle est rendue en entier. Les entrées dont la conservation a expiré sont purgées à chaque écriture. Mesuré : une décision fait 3 à 5 Ko compressés, un article de code annoté ~20 Ko, soit plusieurs milliers de documents pour 100 Mo.
- **Jamais de copie partielle** : chaque écriture est une transaction. Une erreur ou l’arrêt du processus en cours d’écriture laisse l’ancienne copie, ou aucune ; l’éviction supprime des entrées entières (`TestNeverCut`, `tests/test_15_disk_cache.py`).
- **Droits** : fichier créé en 0600 avant ouverture par SQLite (les fichiers `-wal` et `-shm` en héritent), répertoire `~/.lex360` créé ou ramené en 0700.
- **Défaillances** : toute erreur (disque plein, emplacement inutilisable, verrou) fait retomber silencieusement sur « pas de cache » (log debug ; 60 s de pause après une erreur inattendue, une simple base occupée n’ignore que la requête en cours). Une base corrompue (« not a database », « malformed ») est supprimée et recréée.
- **Confidentialité** : le contenu reste sur la machine de l’utilisateur, pour son propre usage, comme une page consultée dans le navigateur ; aucune clé, aucun chemin ni identifiant n’est écrit dans les logs ou le [journal des requêtes](#journal-des-requêtes), qui ne compte que les vraies requêtes réseau (un succès du cache n’y figure pas).
- **Désactivation** : `LEX360_NO_CACHE=1` (dans Claude Desktop : interrupteur « Désactiver le cache local »). Les tests la définissent pour toute la session et pointent le cache vers un dossier temporaire (`tests/conftest.py`) : les tests d’intégration interrogent toujours vraiment Lexis. `tests/test_15_disk_cache.py` la retire pour ses propres tests.
- **Diagnostic et purge** : le [diagnostic](#diagnostic-et-signalement) affiche les entrées par type (dont à jour), la taille, le plafond, la part de lectures servies par le cache et le nombre de copies périmées servies ; `effacer_donnees_locales(vider_cache=True)` ou `lex360 diagnostic --vider-cache` le vide (DELETE puis VACUUM, sans supprimer le fichier qu’un autre processus peut tenir ouvert) et supprime les arbres de codes `~/.lex360/cache/tree_*.json`. Sans la CLI : quitter Claude Desktop et supprimer `~/.lex360/cache.sqlite3*` et `~/.lex360/cache/`.

Mesure (2026-12-16, jeton réel, cache temporaire) : `lire_decision` sur 5 décisions, 1<sup>re</sup> lecture 0,08 à 0,16 s, 2<sup>e</sup> 2,3 à 3,2 ms (conversion en texte comprise) ; `lire_texte_legal` (C. civ. 1240) 0,32 s puis 3 ms. Panne simulée (`LexisHangError` sur toutes les requêtes) : `lire_decision` et `lire_texte_legal` renvoient la copie avec la note, `rechercher` renvoie l’erreur et l’indice OpenLégi.

## Diagnostic et signalement

Les utilisateurs de Claude Desktop n’ont pas accès à la ligne de commande : le diagnostic est donc un **outil MCP** (`diagnostic`), que l’agent appelle sur erreurs répétées ou à la demande («&nbsp;lance le diagnostic Lex360&nbsp;»). `lex360/diagnostic/` est la seule implémentation : `collect()` (données structurées) → `interpret()` (constats) → `render()` (Markdown français) ; l’outil et `lex360 diagnostic` appellent tous deux `diagnostic.run()`.

**Contenu du rapport** (une section chacun, l’interprétation en tête) :

- **Version et environnement** : version de Lex360 et dernière version publiée connue (mémoire du processus ou `update_check.json`, sans appel à GitHub), mode d’installation deviné d’après l’emplacement du paquet (extension `.mcpb`, `uvx`, `uv tool`, pip, sources), Python, OS, `curl_cffi`/libcurl et empreinte imitée, `certifi` ; bundle de certificats effectivement utilisé (`ca_bundle()`), sa source (`certifi` ou la variable qui l’a désigné), son nombre de racines et la présence de **GlobalSign Root R46**, racine de la chaîne de Lexis (lecture par `ssl.SSLContext.get_ca_certs()`, mise en cache par chemin, date et taille) : c’est exactement la classe de panne du bug macOS (curl 60, bundle système trop ancien) ; durée depuis le démarrage du serveur et appels Lexis en cours / plafond du limiteur.
- **Jeton** : état (absent, champ de l’extension vide — gabarit `${user_config…}` brut —, mal formé avec sa longueur, illisible, expiré, expire dans moins d’une heure, valide), dates d’émission et d’expiration, source (`LEX_TOKEN` ou fichier, et état de chacune), et un **condensat court du compte** (8 premiers caractères de `disk_cache.account_id`). Jamais le jeton ni ses claims.
- **Test de connexion** (`test_reseau`, par défaut oui ; `--hors-ligne` en CLI) : une requête `GET /api/user/whoami` (réponse ~400 octets, jetée sans être lue) faite directement avec un objet `Curl` : **ni cache disque, ni journal des requêtes, ni nouvelle tentative**, connexion ≤ 3 s, total ≤ 6 s, même empreinte et même bundle que le transport. Durées cumulées DNS, connexion, TLS, premier octet et total (`CURLINFO_*_TIME`), version HTTP. Issue classée : jeton accepté, jeton refusé (401/403 JSON), client bloqué (403 HTML), certificat (curl 60), DNS (curl 5/6), connexion (curl 7, délai de connexion), TLS (curl 35), délai dépassé (nature `no_byte`/`stall` comme le transport), erreur serveur, réponse inattendue. Sans jeton utilisable, la requête part sans en-tête d’autorisation : un 401 prouve que Lexis est joignable.
- **Journal des requêtes** : tableau par politique (requêtes, succès, p50/p95/max, part relancée, échecs en clair), dernières 24 h, dernier échec.
- **Cache disque** et **réglages** : variables `LEX360_*` définies (avec leur valeur, aucune n’est secrète) ; variables de proxy (`HTTPS_PROXY`…) par leur seule présence (une URL de proxy peut contenir un mot de passe).

**Interprétation** (`interpret`, ❌ puis ⚠️ puis ℹ️) : action à faire pour chaque état du jeton ; jeton refusé au test alors qu’il n’est pas expiré (session fermée ou ouverte ailleurs) ; bundle sans R46 → mettre à jour Lex360 (ou, si le bundle vient d’une variable, avertissement : il ne convient que derrière un proxy qui réémet les certificats) ; variable de certificats désignant un fichier absent ; certificat refusé au test avec un bundle à jour → proxy ou antivirus qui inspecte HTTPS, `SSL_CERT_FILE` ; DNS, connexion impossible (en citant le proxy s’il y en a un), délai dépassé côté Lexis, 5xx ; politique avec au moins 5 requêtes et moins de 90 % de succès sur 24 h (ou sur tout le journal s’il y a moins de 5 requêtes en 24 h), avec l’échec dominant ; 20 % de requêtes relancées ou plus ; mise à jour disponible ; `LEX360_TIMEOUT_SCALE` < 1, `LEX360_MAX_ATTEMPTS` ≤ 2. Sinon « Aucun problème détecté ».

**Confidentialité** : ni jeton (tests : aucun des trois blocs du JWT dans la sortie), ni claims, ni identifiant de document, ni requête, ni corps de réponse ; le dossier personnel est remplacé par `~` dans tout le rapport. Il se termine par une mention indiquant qu’il peut être transmis tel quel au développeur.

**Maintenance** : vider le cache et effacer le journal passent par un outil séparé, `effacer_donnees_locales`. Tant que `diagnostic` les proposait en paramètres, il devait s’annoncer comme destructif, et un client pouvait demander une confirmation pour un simple rapport. La description du nouvel outil précise de ne l’appeler que sur demande explicite de l’utilisateur ; il renvoie le compte rendu des suppressions. La CLI garde ses options (`lex360 diagnostic --vider-cache`, `--effacer`), avec la même implémentation (`diagnostic.maintenance`).

**Exécution** : `network=False` dans `tool` (hors du limiteur des 4 appels Lexis : diagnostiquer doit marcher quand 4 appels sont bloqués ; le test est lui-même plafonné à 6 s) et `notice=False` (pas d’avis de mise à jour ajouté : le rapport donne déjà la version et la mise à jour disponible).

**Signalement** (`signaler_probleme`, `lex360/issue_report.py`) : construit un lien `https://github.com/pgchenu/Lex360/issues/new?title=…&labels=bug&body=…`. Rien n’est envoyé : l’utilisateur ouvre le lien, relit, complète, et soumet depuis son compte GitHub (l’étiquette `bug` existe dans le dépôt ; GitHub ne l’applique que si l’auteur en a le droit). Corps : description technique rédigée par l’agent (la description de l’outil lui interdit noms de parties, faits d’une affaire, termes de recherche, identifiants), outil concerné, message d’erreur nettoyé (jeton masqué par `redact`, identifiants Lexis de tout préfixe et Légifrance `LEGIARTI…` masqués par `doc_ids.mask`, dans la description aussi, dossier personnel en `~`, bloc de code à clôture plus longue que celles du message), rubriques « à compléter », puis le diagnostic sans test réseau (titres abaissés ; le test de connexion d’un `diagnostic` de moins de 15 min est repris, daté). Longueur : URL ≤ 7 500 caractères ; au-delà, diagnostic réduit à l’interprétation, la version, le jeton et la connexion, puis, si besoin, retiré du lien et renvoyé à part dans la réponse de l’outil, à coller dans l’issue. Aucun contact e-mail n’étant publié, GitHub est la seule voie proposée (sans compte : copier le texte et le transmettre autrement).

**Invitation dans les erreurs** : `handle_error` ajoute une ligne unique — «&nbsp;Si le problème persiste : l’outil `diagnostic` en cherche la cause, et `signaler_probleme` prépare un ticket GitHub pré-rempli (proposez-le à l’utilisateur).&nbsp;» — après l’indice OpenLégi et avant l’avis de mise à jour. Immédiatement pour les erreurs déterministes (certificat, client bloqué, `APIError` générique, exception inattendue), à partir de la deuxième panne passagère de Lexis dans le processus (blocage, réseau, 5xx, réponse incomplète). Jamais pour ce que l’utilisateur corrige lui-même (jeton absent, expiré ou refusé, document introuvable, saisie invalide, 429) ni pour la limite connue du graphe de liens (`GraphTimeoutError`). `guide`, le prompt `guide_lexis360` et les instructions du serveur mentionnent les deux outils.

**Tests** : `tests/test_16_diagnostic.py` (états du jeton, bundle sans R46 fabriqué à partir d’un seul certificat de certifi, test de connexion simulé par un faux `Curl` pour 200 / 401 / 403 HTML / curl 60 / délais / DNS, confidentialité, maintenance, implémentation commune CLI/outil, lien d’issue décodé, plafond de longueur) ; `tests/test_24_mcp_support.py` et `tests/test_26_mcp_concurrency.py` (outils appelés par MCP, réponse pendant un limiteur saturé). `tests/conftest.py` remplace `diagnostic.connection_test._curl_factory` pour toute la session : aucun test ne contacte Lexis par ce chemin.

## Politique de dépendances

Lex360 est une application, pas une bibliothèque : **tous les modes d’installation reçoivent les mêmes versions exactes**. `uv.lock` est versionné, mais seuls l’extension `.mcpb` et `uv sync` / `uv run` depuis un clone le lisent (et vérifient les empreintes des fichiers) ; `uvx`, `uv tool install` et `pip` ne lisent que les métadonnées du paquet. Toute la fermeture des dépendances d’exécution, indirectes comprises, est donc épinglée en `==` dans `[project] dependencies`, aux versions du verrou (`[tool.uv] constraint-dependencies` ne conviendrait pas : `uvx` l’ignore). Contreparties assumées : `pip install` dans un environnement partagé peut entrer en conflit avec d’autres paquets, et un correctif de sécurité d’une dépendance n’arrive qu’avec une mise à jour de Lex360. Une version de Python plus récente que les roues verrouillées (3.12 à 3.15 aujourd’hui) peut exiger une montée de versions.

Les dépendances directes et leurs plages sont dans `[tool.lex360] direct-dependencies` ; le bloc `[project] dependencies` en est généré et ne se modifie pas à la main :

```bash
python3 scripts/pin_deps.py                    # vérifie épingles et verrou (lancé par la CI)
python3 scripts/pin_deps.py write              # après avoir modifié [tool.lex360] : aucune montée de version
python3 scripts/pin_deps.py write --upgrade --exclude-newer <date d’il y a 7 jours>
python3 scripts/pin_deps.py write --upgrade-package <nom> --exclude-newer <date>   # alerte de sécurité
```

Un `uv lock --upgrade` seul ne monte rien : les épingles l’en empêchent. Pas de mise à jour automatique : les tests d’intégration exigent un jeton valide, donc une mise à jour se vérifie à la main. Tous les un ou deux mois : la montée de versions ci-dessus (`--exclude-newer` écarte les versions trop récentes, garde-fou contre les paquets compromis), puis la suite complète avec un jeton (`uv run pytest`), puis commit. Les alertes de sécurité GitHub restent actives.

**curl_cffi** est fixé à `0.17.0` (première version avec `chrome152`) et la montée de versions ne le touche pas : pour en changer, modifier `[tool.lex360]`, lancer `pin_deps.py write` puis les tests d’intégration. Empreinte et certificats revérifiés en direct le 2026-12-16 avec curl_cffi 0.17.0 (`chrome152`, bundle certifi passé explicitement) : les 22 tests d’intégration passent, sans 403 d’empreinte ni curl 60. `mcp` est borné à `<2` (la 2.x renomme `FastMCP`) ; la migration est à faire séparément. Prochaine montée attendue : `mcp` 1.30.1, dès qu’elle a 7 jours sur PyPI (`python3 scripts/pin_deps.py write --upgrade-package mcp --exclude-newer <date d’il y a 7 jours>`), avec la suppression de `lex360/server/stdio.py`. Les minimums de `[tool.lex360]` sont ceux que la suite hors réseau valide (vérifié le 2026-12-16) : `mcp>=1.17` (en dessous, `test_26` échoue : ping et annulation pendant un appel lent), `anyio>=4.5` et `pydantic>=2.11` (exigés par `mcp`).

Le paquet est construit à chaque installation, et `uv.lock` ne couvre pas cette étape : le backend et ses dépendances sont épinglés dans `[build-system] requires`, à monter à la main en même temps que le reste.

`uv.lock` se régénère avec un `uv` récent (format `revision = 5`) : tous les `uv` de 0.4.30 à 0.13.x lisent indifféremment les révisions 3 et 5 et ne réécrivent pas le fichier en `--frozen` (testé le 2026-12-16), y compris le uv 0.9.7 embarqué par Claude Desktop. Vérifier seulement, avant une publication, que `uvx uv@0.9.7 lock --check` passe.

## Publier une version

```bash
git switch -c release/vX.Y.Z                      # main est protégée : la version passe par une pull request
python scripts/bump_version.py X.Y.Z && uv lock   # pyproject.toml, manifest.json, exemple d’agents-cli.md et uv.lock
uvx uv@0.9.7 lock --check                         # le uv embarqué par Claude Desktop lit le verrou
uvx ruff@0.17.7 check . && uvx mypy@2.5.0 --python-executable .venv/bin/python
LEX_TOKEN=… uv run --locked pytest                # avec un jeton frais : intégration comprise (et le corpus s’il existe)
git commit -am "version X.Y.Z"
git push -u origin HEAD && gh pr create --base main --fill
# après la fusion, seulement quand vous décidez de publier :
git switch main && git pull --ff-only
git tag vX.Y.Z
git push origin vX.Y.Z                            # le tag déclenche release.yml
```

L’exemple « figer une version » de `main` désigne ce tag dès la fusion : poussez-le sans tarder.

`release.yml` rejoue tout `tests.yml` sur le commit du tag et ne publie que si tout passe (seule exception : [panne de runners](#publier-une-version), plus bas). Les versions de `mcpb` et de `uv` figurent dans `tests.yml` (`release.yml` reprend celle de `mcpb`) : les mettre à jour ensemble. Après une montée de versions, relancer `uvx uv@0.9.7 lock --check`.

Claude Desktop installe l’extension avec le `uv` du `PATH` s’il y en a un, sinon avec le uv 0.9.7 qu’il embarque (toujours lui sous Windows), et toujours en `--frozen` : `uv.lock` doit être à jour et complet. Les `uv` de 0.4.30 à 0.13.x lisent les révisions 3 et 5 du verrou (testé le 2026-12-16) : aucun format à préserver.

Le push du tag déclenche le workflow `.github/workflows/release.yml`, qui :

1. vérifie que le tag correspond à la version de `pyproject.toml` et de `manifest.json`&#8239;;
2. rejoue tout `tests.yml` sur ce commit (trois systèmes, épingles et verrou, ruff, mypy, manifeste, bundle&#8239;; sans jeton : les tests live sont ignorés)&#8239;;
3. valide le manifeste et construit `lex360-X.Y.Z.mcpb` avec `@anthropic-ai/mcpb` (version épinglée), dans un job sans droit d’écriture ni secret, puisqu’il exécute du code tiers (`npx`)&#8239;;
4. dans un job distinct, contrôle le bundle par liste blanche (`scripts/check_bundle.py`) : exactement les fichiers suivis par git parmi ceux cités ci-dessous, identiques à ceux du tag&#8239;;
5. crée la release GitHub avec le `.mcpb`, son empreinte `.sha256` et des notes générées à partir des commits.

Pour refaire une release existante : onglet *Actions* → *release* → *Run workflow*, avec le tag (les fichiers sont remplacés). Les tags avec tiret (`v0.5.0-rc1`) seraient publiés en préversion, mais `bump_version.py` n’accepte pour l’instant que `X.Y.Z`. Pour tester le bundle avant de taguer, depuis une copie propre (`git archive HEAD | tar -x -C <dossier>`, pour ne pas embarquer de fichier local non suivi) : `npx -y @anthropic-ai/mcpb@2.1.2 validate manifest.json` puis `npx -y @anthropic-ai/mcpb@2.1.2 pack . lex360-X.Y.Z.mcpb`.

**Publier sans la barrière des tests.** Réservé à une panne de runners (par exemple « job was not acquired » faute de runners macOS disponibles), pour un commit déjà testé ailleurs, et par le propriétaire du dépôt seulement. Vérifier d’abord que les tests passent sur le commit exact du tag, puis :

```bash
gh workflow run release.yml -f tag=vX.Y.Z -f skip_tests=true
```

Une exécution encore en cours ou en attente pour ce tag retient la nouvelle : l’annuler d’abord (`gh run cancel <id>`). Le job `test` est alors ignoré ; la vérification de version et le contrôle du bundle restent faits. L’exécution affiche un avertissement et les notes de la release signalent que les tests ont été sautés. Un push de tag exécute toujours les tests.

Les liens de téléchargement du README et d’INSTALL.md renvoient vers la dernière release publiée, et les commandes `uvx` par défaut ne portent pas de version. Seul l’exemple facultatif « figer une version » d’[agents-cli.md](agents-cli.md) en a une (`github.com/pgchenu/Lex360@v…`) : `bump_version.py` la fait avancer, et `tests/test_18_bump_version.py` vérifie qu’elle désigne la version du projet.

Le fichier `.mcpbignore` (syntaxe `.gitignore`) exclut du bundle les tests, `scripts/`, `docs/`, `screenshots/`, `bookmarklet.txt`, `logo.svg`, les environnements virtuels et caches d’outils, `.python-version`, tout fichier de jeton, les données locales (`*.sqlite3*`, `*.jsonl`), un éventuel corpus de conversion (`corpus/`, `*.sse`) et `.gitattributes`. Le bundle ne garde que `manifest.json`, `logo.png`, `pyproject.toml`, `uv.lock`, `LICENSE` (requis par hatchling, `license-files`), `README.md`, `INSTALL.md` et le paquet `lex360/` avec `lex360/data/` (~185 Ko compressés).

### Avis de mise à jour

`lex360/update_check.py`. Au démarrage du serveur MCP (et, à défaut, au premier appel d’outil), un thread démon lit la dernière release publiée&nbsp;: `GET https://api.github.com/repos/pgchenu/Lex360/releases/latest`, délai de 4&nbsp;s, `User-Agent: lex360/<version>`. Requête anonyme&nbsp;: ni jeton, ni identifiant, ni donnée de l’utilisateur&#8239;; GitHub ne voit que l’adresse IP et la version installée. Les brouillons et préversions sont ignorés (`releases/latest` les exclut déjà).

- **Cache**&nbsp;: `~/.lex360/update_check.json` (`checked_at`, `installed_version`, `latest_version`, `url`, `published_at`). GitHub n’est rappelé qu’au-delà de 24&nbsp;h ou si la version installée a changé. Écrit en 0600 par un fichier temporaire propre au processus (Claude Desktop et Claude Code peuvent écrire en même temps).
- **Comparaison**&nbsp;: tags `vX.Y.Z` ou `X.Y.Z` comparés numériquement (`0.10.0` > `0.9.0`)&#8239;; tout autre format (préversion, `0+unknown` d’une exécution hors paquet) ne produit aucun avis.
- **Jamais bloquant**&nbsp;: un outil lit seulement le résultat déjà connu&#8239;; tant que la vérification n’a pas abouti, pas d’avis. Toute erreur (hors ligne, 403 de quota, délai, JSON invalide, cache illisible ou non inscriptible) est ignorée, avec une trace de débogage sur stderr sous `LEX360_DEBUG=1`.
- **Injection**&nbsp;: les outils sont déclarés par `@tool(...)` (`lex360/server/tooling.py`), qui enveloppe `@mcp.tool` et ajoute l’avis à la **fin** de la chaîne renvoyée, réussite ou erreur. L’avis (français, Markdown, après un `---`, avec le lien `releases/latest`, le chemin Paramètres → Application de bureau → Extensions et «&nbsp;Signalez-le à l’utilisateur&nbsp;») n’apparaît qu’**une fois par processus serveur**, sauf dans `guide`, qui le répète tant qu’une version plus récente est connue. Le wrapper agit sur la valeur de retour, et non sur `FastMCP.call_tool` : le texte et le `structuredContent` restent identiques, sans dépendre d’une API interne de FastMCP.
- **Désactivation**&nbsp;: `LEX360_NO_UPDATE_CHECK=1` (dans Claude Desktop : interrupteur «&nbsp;Désactiver la vérification des mises à jour&nbsp;») supprime l’appel à GitHub et l’avis. Les tests la définissent pour toute la session (`tests/conftest.py`) et pointent le cache vers un dossier temporaire.

## Contribuer

### Lancer les tests live sans risque

Les tests d’intégration sont marqués `@pytest.mark.integration` et ignorés (`skip`) si `LEX_TOKEN` est absent, mal formé ou expiré (`pytest_collection_modifyitems` de `tests/conftest.py`, sur le marqueur). Ils sont tous dans `tests/test_29_mcp_live.py` et appellent les outils par MCP, avec le vrai transport.

Le jeton n’est lu que dans `LEX_TOKEN`, à passer à la commande sans l’écrire dans le dépôt :

```bash
LEX_TOKEN="$(cat /chemin/vers/fichier)" uv run pytest -m integration
# ou depuis un gestionnaire de mots de passe, par ex. le trousseau macOS :
LEX_TOKEN="$(security find-generic-password -s lex360 -w)" uv run pytest -m integration
# ou depuis ~/.lex360/token.json (écrit par `lex360 login`) : clé "access_token"
LEX_TOKEN="$(python3 -c 'import json,os;print(json.load(open(os.path.expanduser("~/.lex360/token.json")))["access_token"])')" \
  uv run --locked pytest
```

Si les 32 tests restent ignorés, lisez la raison affichée en fin de session : le plus souvent le jeton a expiré (validité ~24 h, et la marge de 5 minutes avant `exp` compte déjà comme expiré). Dernier passage avec un jeton frais : le 2026-12-22, 32 tests sur 32 (environ 13 s).

Pendant la session de tests, `~/.lex360/token.json` est neutralisé (chemin par défaut redirigé vers un fichier inexistant) : aucun test ne peut utiliser ce fichier par accident.

Ces tests envoient de vraies requêtes depuis votre compte nominatif. Gardez le volume faible, ne les lancez jamais en CI ni depuis un compte partagé, et ne les relancez pas en boucle.

### Rafraîchir la table des codes

```bash
LEX_TOKEN=eyJ... uv run python scripts/refresh_codes.py   # environ 80 requêtes (1 agrégat + 1 par code)
```

Cela écrit `~/.lex360/codes.json`, prioritaire sur l’instantané livré. Pour mettre à jour l’instantané du dépôt : copier ce fichier vers `lex360/data/codes.json`, lancer le test de dérive (`LEX_TOKEN=eyJ... uv run pytest tests/test_29_mcp_live.py::test_code_table_matches_lexis`), puis commiter. Les abréviations (`ABBR` dans `lex360/legis/codes.py`) restent à compléter à la main.

### Déboguer dans Claude Desktop

- Journaux du serveur : `%LOCALAPPDATA%\Claude\Logs\mcp-server-Lex360.log` et `main.log` (Windows) ; `~/Library/Logs/Claude/` (macOS).
- Fichiers de l’extension installée : `%APPDATA%\Claude\Claude Extensions\local.mcpb.<auteur>.lex360\`.
- Runtime `uv` fourni par l’application : `%APPDATA%\Claude\uv-runtime\`.
- `LEX360_DEBUG` n’a pas de réglage dans l’interface de l’extension : le manifeste ne transmet pas cette variable (voir [Réglages de l’extension](#réglages-de-lextension-claude-desktop)). Pour obtenir la pile complète et les tentatives, lancez le serveur en ligne de commande depuis un clone avec la variable positionnée, par exemple `LEX360_DEBUG=1 LEX_TOKEN=eyJ... uv run lex360-mcp` (le serveur parle MCP sur stdin/stdout, utilisez un client MCP pour reproduire le problème). Dans l’extension elle-même, seuls les « Détails techniques » affichés avec chaque erreur sont disponibles.
